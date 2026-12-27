package com.airwavelog.app

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.BatteryManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import com.airwavelog.ai.AudioEncoder
import com.airwavelog.ai.AudioGatePipeline
import com.airwavelog.ai.LiveAudioPlayer
import com.airwavelog.ai.LocalEntityTagger
import com.airwavelog.ai.Pcm16WavEncoder
import com.airwavelog.ai.WhisperTranscriber
import com.airwavelog.car.RadioBusCommand
import com.airwavelog.car.RadioSessionBus
import com.airwavelog.data.AirwaveDatabaseProvider
import com.airwavelog.data.TrackPointEntity
import com.airwavelog.data.TransmissionEntity
import com.airwavelog.dsp.DualDongleManager
import com.airwavelog.dsp.NativeDspEngine
import com.airwavelog.sync.CotPublisher
import com.airwavelog.sync.HeltecTxGuard
import com.airwavelog.sync.SyncScheduler
import com.airwavelog.sync.SyncWorker
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.UUID

/**
 * Foreground service owning both RTL2832U receivers, [NativeDspEngine], [LiveAudioPlayer],
 * live GPS track recording, AudioGatePipeline utterance capture -> Room -> WorkManager sync,
 * offline ATAK CoT emission, Heltec V4 868 MHz exclusion guard, thermal guard, and Android Auto
 * RadioSessionBus commands so DSP state survives Activity recreation.
 */
class RadioForegroundService : LifecycleService(), RadioServiceDelegate {
    private lateinit var dongleManager: DualDongleManager
    private lateinit var dspEngine: NativeDspEngine
    private lateinit var audioPlayer: LiveAudioPlayer
    private lateinit var cotPublisher: CotPublisher
    private var locationManager: LocationManager? = null
    private var captureJob: Job? = null
    private val audioGate = AudioGatePipeline()
    private val audioEncoder: AudioEncoder = Pcm16WavEncoder
    private val transcriber = WhisperTranscriber()
    private val heltecGuard = HeltecTxGuard()

    @Volatile var batteryTempC: Float = 25f
        private set
    @Volatile var activeProfile: String = "HOME"
        private set
    @Volatile var lastLocation: Location? = null
        private set
    @Volatile private var lastCapturedPcm: FloatArray? = null

    private val thermalReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val tenthsC = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 250) ?: 250
            batteryTempC = tenthsC / 10f
            RadioEngineController.updateState { it.copy(batteryTempC = batteryTempC) }
        }
    }

    private val gpsListener = LocationListener { loc ->
        lastLocation = loc
        val region = runCatching { dspEngine.classifyGeofence(loc.latitude, loc.longitude) }.getOrNull()
        if (!region.isNullOrBlank()) {
            RadioEngineController.updateState { it.copy(regionLabel = region) }
        }
        lifecycleScope.launch(Dispatchers.IO) {
            runCatching {
                AirwaveDatabaseProvider.get(this@RadioForegroundService).trackDao().insert(
                    TrackPointEntity(
                        tripId = "trip-live-${activeProfile.lowercase()}",
                        observedUtc = Instant.now().toString(),
                        lat = loc.latitude,
                        lon = loc.longitude,
                        altM = if (loc.hasAltitude()) loc.altitude else null,
                        headingDeg = if (loc.hasBearing()) loc.bearing.toDouble() else null,
                        speedMps = if (loc.hasSpeed()) loc.speed.toDouble() else null
                    )
                )
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        dongleManager = DualDongleManager(this)
        dspEngine = NativeDspEngine()
        audioPlayer = LiveAudioPlayer(16_000)
        audioPlayer.muted = !RadioEngineController.state.value.listenAudio
        audioPlayer.start()
        cotPublisher = CotPublisher(appContext = applicationContext)

        val initialRegion = runCatching {
            dspEngine.classifyGeofence(51.1279, 1.3134)
        }.getOrDefault("UK · English Channel")
        RadioEngineController.updateState { it.copy(regionLabel = initialRegion) }
        RadioEngineController.attach(this)

        registerReceiver(thermalReceiver, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        ensureChannel()
        val fgsType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            if (hasLocationPermission()) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION
            } else {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
            }
        } else {
            0
        }
        runCatching {
            ServiceCompat.startForeground(
                this,
                NOTIFICATION_ID,
                buildNotification("Standby — waiting for RTL2832U or rtl_tcp"),
                fgsType
            )
        }.onFailure {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                runCatching {
                    ServiceCompat.startForeground(
                        this,
                        NOTIFICATION_ID,
                        buildNotification("Standby — waiting for RTL2832U or rtl_tcp"),
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
                    )
                }.onFailure { stopSelf() }
            }
        }
        startLocationUpdatesIfPermitted()
        observeAutoCommands()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        val count = dongleManager.discoverRtlSdrDevices().size
        val status = if (count > 0) "Active — $count RTL2832U detected" else "No USB SDR attached (rtl_tcp ready)"
        updateStatusNotification(status)

        when (intent?.action) {
            ACTION_START_CAPTURE -> {
                val host = intent.getStringExtra(EXTRA_RTL_HOST) ?: "10.0.2.2"
                val port = intent.getIntExtra(EXTRA_RTL_PORT, 1234)
                val freqHz = intent.getLongExtra(EXTRA_FREQ_HZ, RadioEngineController.state.value.tunedFreqHz)
                RadioEngineController.updateState { it.copy(tunedFreqHz = freqHz) }
                connectRtlTcp(host, port)
            }
            ACTION_STOP_CAPTURE -> disconnectRtlTcp()
            ACTION_REFRESH_PERMISSIONS -> startLocationUpdatesIfPermitted()
        }
        return START_STICKY
    }

    override fun connectRtlTcp(host: String, port: Int) {
        captureJob?.cancel()
        captureJob = lifecycleScope.launch(Dispatchers.IO) {
            val ok = dspEngine.openRtlTcp(host, port)
            if (!ok) {
                RadioEngineController.updateState {
                    it.copy(rtlConnected = false, lastAction = "Failed to reach $host:$port")
                }
                return@launch
            }
            RadioEngineController.updateState {
                it.copy(
                    rtlConnected = true,
                    hostPort = "$host:$port",
                    lastAction = "Live rtl_tcp: $host:$port"
                )
            }
            audioGate.reset()
            var lastFreqHz = -1L
            var lastRate = -1
            while (isActive) {
                val snapshot = RadioEngineController.state.value
                val freqHz = snapshot.tunedFreqHz
                val rate = if (freqHz == 1_090_000_000L) 2_000_000 else 2_048_000
                if (freqHz != lastFreqHz || rate != lastRate) {
                    dspEngine.setSampleRate(rate)
                    dspEngine.setCenterFreq(freqHz)
                    lastFreqHz = freqHz
                    lastRate = rate
                    updateStatusNotification("Monitoring %.3f MHz via %s:%d".format(freqHz / 1_000_000.0, host, port))
                }

                if (freqHz == 1_090_000_000L) {
                    val call = dspEngine.detectAdsbCallsign()
                    RadioEngineController.updateState {
                        it.copy(
                            peakReadout = "1090 MHz ADS-B Mode-S RX active",
                            overloadFlag = false,
                            detectedLine = call ?: it.detectedLine
                        )
                    }
                    delay(120L)
                    continue
                }

                val bins = dspEngine.readSpectrumDbfs(freqHz, rate)
                val ovl = dspEngine.isAdcOverloaded()
                val modType = snapshot.tunedModType
                val bwHz = snapshot.tunedBandwidthHz.coerceAtLeast(2_500)
                val band = classifyBand(freqHz)

                val pcm = dspEngine.demodulateAudio(freqHz, freqHz, rate, modType, bwHz)
                if (pcm != null && pcm.isNotEmpty()) {
                    if (snapshot.listenAudio) {
                        audioPlayer.writeFloatPcm(pcm)
                    }
                    val utterance = audioGate.processChunk(pcm)
                    if (utterance != null) {
                        lastCapturedPcm = utterance.pcm16k
                        persistCapturedUtterance(
                            freqHz,
                            modType,
                            bwHz,
                            band,
                            snapshot.tunedLabel,
                            utterance.pcm16k,
                            utterance.durationMs
                        )
                    }
                }

                val cc = if (bins != null) {
                    val hits = dspEngine.detectCloseCall(bins, freqHz, rate)
                    if (hits.isNotEmpty()) "Close Call: ${"%.3f".format(hits[0] / 1_000_000.0)} MHz" else null
                } else {
                    null
                }

                if (bins != null && bins.size >= 96) {
                    val downsampled = ArrayList<Float>(96)
                    var bestIdx = 0
                    var bestDb = -999f
                    val step = bins.size / 96
                    for (i in 0 until 96) {
                        var maxBin = -120f
                        val start = i * step
                        val end = minOf(bins.size, start + step)
                        for (j in start until end) {
                            if (bins[j] > maxBin) maxBin = bins[j]
                            if (bins[j] > bestDb) {
                                bestDb = bins[j]
                                bestIdx = j
                            }
                        }
                        downsampled.add(maxBin.coerceIn(-100f, 0f))
                    }
                    val binHz = rate.toDouble() / bins.size.toDouble()
                    val peakHz = (freqHz - rate / 2.0) + bestIdx * binHz
                    RadioEngineController.updateState {
                        it.copy(
                            spectrum = downsampled,
                            overloadFlag = ovl,
                            peakReadout = "Peak ${"%.3f".format(peakHz / 1_000_000.0)} MHz (${"%.1f".format(bestDb)} dBFS)",
                            detectedLine = cc ?: it.detectedLine
                        )
                    }
                } else {
                    RadioEngineController.updateState {
                        it.copy(overloadFlag = ovl, detectedLine = cc ?: it.detectedLine)
                    }
                }

                delay(if (snapshot.listenAudio) 35L else 120L)
            }
        }
    }

    override fun disconnectRtlTcp() {
        captureJob?.cancel()
        captureJob = null
        lifecycleScope.launch(Dispatchers.IO) {
            dspEngine.closeSource()
            audioGate.reset()
            RadioEngineController.updateState {
                it.copy(
                    rtlConnected = false,
                    overloadFlag = false,
                    peakReadout = "Bench Sim active",
                    lastAction = "Disconnected rtl_tcp"
                )
            }
            updateStatusNotification("Standby — rtl_tcp disconnected")
        }
    }

    override fun tune(freqHz: Long, modType: Int, bandwidthHz: Int, label: String) {
        RadioSessionBus.publishNowPlaying(
            freqMhz = freqHz / 1_000_000.0,
            label = label,
            transcript = "Tuned ${"%.3f".format(freqHz / 1_000_000.0)} MHz",
            profile = activeProfile
        )
        if (RadioEngineController.state.value.rtlConnected) {
            lifecycleScope.launch(Dispatchers.IO) {
                val rate = if (freqHz == 1_090_000_000L) 2_000_000 else 2_048_000
                dspEngine.setSampleRate(rate)
                dspEngine.setCenterFreq(freqHz)
                audioGate.reset()
            }
        }
    }

    override fun setMode(mode: String) {
        activeProfile = mode
        RadioSessionBus.publishNowPlaying(
            freqMhz = RadioEngineController.state.value.tunedFreqHz / 1_000_000.0,
            label = "Profile: $activeProfile",
            transcript = "Switched to $activeProfile monitoring profile",
            profile = activeProfile
        )
    }

    override fun setHolding(holding: Boolean) {
        updateStatusNotification(if (holding) "Holding active channel" else "Scanning active profile")
    }

    override fun setListenAudio(enabled: Boolean) {
        audioPlayer.muted = !enabled
    }

    override fun replayLastClip() {
        val pcm = lastCapturedPcm
        if (pcm != null && pcm.isNotEmpty()) {
            lifecycleScope.launch(Dispatchers.IO) {
                val prevMuted = audioPlayer.muted
                audioPlayer.muted = false
                audioPlayer.writeFloatPcm(pcm)
                audioPlayer.muted = prevMuted
            }
            updateStatusNotification("Replaying last captured clip")
        } else {
            RadioEngineController.setStatus("No captured voice clip yet to replay")
        }
    }

    override fun lockoutCurrentChannel() {
        val freqHz = RadioEngineController.state.value.tunedFreqHz
        lifecycleScope.launch(Dispatchers.IO) {
            val updated = AirwaveDatabaseProvider.get(this@RadioForegroundService)
                .presetDao()
                .setLockoutByFreq(freqHz, true)
            val msg = if (updated > 0) {
                "Locked out ${"%.3f".format(freqHz / 1_000_000.0)} MHz ($updated preset)"
            } else {
                "Channel ${"%.3f".format(freqHz / 1_000_000.0)} MHz skipped temporarily"
            }
            RadioEngineController.setStatus(msg)
            updateStatusNotification(msg)
        }
    }

    override fun pinGpsBookmark() {
        lifecycleScope.launch(Dispatchers.IO) {
            val snap = RadioEngineController.state.value
            val loc = lastLocation
            val nowIso = Instant.now().toString()
            val cuuid = "pin-${UUID.randomUUID()}"
            val lat = loc?.latitude
            val lon = loc?.longitude
            AirwaveDatabaseProvider.get(this@RadioForegroundService).transmissionDao().upsert(
                TransmissionEntity(
                    clientUuid = cuuid,
                    tripId = "trip-live-${activeProfile.lowercase()}",
                    threadId = "thr-bookmark",
                    startedUtc = nowIso,
                    endedUtc = nowIso,
                    durationMs = 0L,
                    freqHz = snap.tunedFreqHz,
                    modulation = when (snap.tunedModType) {
                        0 -> "AM"
                        2 -> "WFM"
                        else -> "NFM"
                    },
                    bandwidthHz = snap.tunedBandwidthHz,
                    channelLabel = "GPS Bookmark · ${snap.tunedLabel}",
                    band = classifyBand(snap.tunedFreqHz),
                    mode = activeProfile,
                    tunerId = if (snap.rtlConnected) "RTL_TCP" else "MOBILE_PIN",
                    rssiDb = null,
                    snrDb = null,
                    lat = lat,
                    lon = lon,
                    altM = if (loc?.hasAltitude() == true) loc.altitude else null,
                    headingDeg = if (loc?.hasBearing() == true) loc.bearing.toDouble() else null,
                    speedMps = if (loc?.hasSpeed() == true) loc.speed.toDouble() else null,
                    gpsAccuracyM = if (loc?.hasAccuracy() == true) loc.accuracy.toDouble() else null,
                    transcript = "Manual GPS bookmark pinned while monitoring ${"%.3f".format(snap.tunedFreqHz / 1_000_000.0)} MHz.",
                    starred = true
                )
            )
            SyncScheduler.enqueueImmediateSync(this@RadioForegroundService)
            RadioEngineController.setStatus("GPS bookmark pinned for sync")
        }
    }

    override suspend fun calibrateRfiJson(): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val snap = RadioEngineController.state.value
        if (snap.rtlConnected && snap.tunedFreqHz != 1_090_000_000L) {
            dspEngine.resetRfiMask()
            repeat(5) {
                val frame = dspEngine.readSpectrumDbfs(snap.tunedFreqHz, 2_048_000)
                if (frame != null) dspEngine.calibrateRfiFrame(frame, snap.tunedFreqHz, 2_048_000)
            }
            val masked = dspEngine.finalizeRfiMask()
            val arr = JSONArray()
            masked.take(12).forEach { freq ->
                arr.put(JSONObject().put("freq_hz", freq).put("power_db", -50.0))
            }
            true to arr.toString()
        } else {
            false to """[{"freq_hz":446048000,"power_db":-53.4}]"""
        }
    }

    private fun observeAutoCommands() {
        lifecycleScope.launch {
            RadioSessionBus.commands.collect { cmd ->
                when (cmd) {
                    is RadioBusCommand.SetProfile -> RadioEngineController.setMode(cmd.profile)
                    RadioBusCommand.SkipLockout -> lockoutCurrentChannel()
                    RadioBusCommand.ReplayLast -> replayLastClip()
                }
            }
        }
    }

    private fun classifyBand(freqHz: Long): String = when {
        freqHz in 87_500_000..108_000_000 -> "BROADCAST"
        freqHz in 118_000_000..137_000_000 -> "AIRBAND"
        freqHz in 156_000_000..162_050_000 -> "MARINE"
        freqHz in 446_000_000..446_200_000 -> "PMR446"
        else -> "OTHER"
    }

    private suspend fun persistCapturedUtterance(
        freqHz: Long,
        modType: Int,
        bwHz: Int,
        band: String,
        label: String,
        pcm16k: FloatArray,
        durationMs: Long
    ) {
        val prefs = getSharedPreferences(SyncWorker.PREFS_NAME, Context.MODE_PRIVATE)
        heltecGuard.excludeEu868 = prefs.getBoolean("heltec_exclude_868", true)
        if (heltecGuard.shouldSuppress(freqHz)) {
            updateStatusNotification("Suppressed Heltec V4 LoRa band %.3f MHz".format(freqHz / 1_000_000.0))
            return
        }

        val nowIso = Instant.now().toString()
        val cuuid = "live-${UUID.randomUUID()}"
        val audioFile = File(filesDir, "audio/${cuuid}_denoised.${audioEncoder.fileExtension}")
        audioEncoder.encode(audioFile, pcm16k, 16_000)
        val stt = transcriber.transcribe(pcm16k, band = band, batteryTempC = batteryTempC)
        val (urgency, _) = LocalEntityTagger.classify(stt.text)

        val loc = lastLocation
        val txEntity = TransmissionEntity(
            clientUuid = cuuid,
            tripId = "trip-live-${activeProfile.lowercase()}",
            threadId = "thr-$band-${freqHz / 1000}",
            startedUtc = nowIso,
            endedUtc = nowIso,
            durationMs = durationMs,
            freqHz = freqHz,
            modulation = when (modType) {
                0 -> "AM"
                2 -> "WFM"
                else -> "NFM"
            },
            bandwidthHz = bwHz,
            channelLabel = label.ifBlank { "%.3f MHz Live".format(freqHz / 1_000_000.0) },
            band = band,
            mode = activeProfile,
            tunerId = "SDR_VOICE",
            rssiDb = null,
            snrDb = null,
            lat = loc?.latitude,
            lon = loc?.longitude,
            altM = if (loc?.hasAltitude() == true) loc.altitude else null,
            headingDeg = if (loc?.hasBearing() == true) loc.bearing.toDouble() else null,
            speedMps = if (loc?.hasSpeed() == true) loc.speed.toDouble() else null,
            gpsAccuracyM = if (loc?.hasAccuracy() == true) loc.accuracy.toDouble() else null,
            transcript = stt.text,
            urgency = urgency.name,
            denoisedAudioPath = audioFile.absolutePath
        )

        AirwaveDatabaseProvider.get(this).transmissionDao().upsert(txEntity)
        if (loc != null && prefs.getBoolean("cot_enabled", false)) {
            cotPublisher.enabled = true
            cotPublisher.host = prefs.getString("cot_host", CotPublisher.DEFAULT_MULTICAST_HOST)
                ?: CotPublisher.DEFAULT_MULTICAST_HOST
            cotPublisher.port = prefs.getInt("cot_port", CotPublisher.DEFAULT_MULTICAST_PORT)
            cotPublisher.publishTransmission(
                clientUuid = cuuid,
                freqHz = freqHz,
                modulation = txEntity.modulation,
                band = band,
                urgency = urgency.name,
                transcript = stt.text,
                lat = loc.latitude,
                lon = loc.longitude,
                altM = txEntity.altM,
                headingDeg = txEntity.headingDeg,
                speedMps = txEntity.speedMps,
                observedIso = nowIso
            )
        }
        RadioSessionBus.publishNowPlaying(
            freqMhz = freqHz / 1_000_000.0,
            label = band,
            transcript = stt.text.ifBlank { "Captured ${durationMs}ms voice clip" },
            profile = activeProfile
        )
        SyncScheduler.enqueueImmediateSync(this)
    }

    private fun hasFineLocationPermission(): Boolean =
        ContextCompat.checkSelfPermission(this, android.Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED

    private fun hasLocationPermission(): Boolean =
        hasFineLocationPermission() ||
            ContextCompat.checkSelfPermission(this, android.Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

    @SuppressLint("MissingPermission")
    private fun startLocationUpdatesIfPermitted() {
        if (!hasLocationPermission()) return
        runCatching {
            val lm = getSystemService(LocationManager::class.java) ?: return
            locationManager = lm
            val provider = when {
                hasFineLocationPermission() && lm.isProviderEnabled(LocationManager.GPS_PROVIDER) ->
                    LocationManager.GPS_PROVIDER
                lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER) ->
                    LocationManager.NETWORK_PROVIDER
                else -> return
            }
            lm.removeUpdates(gpsListener)
            lm.requestLocationUpdates(provider, 15_000L, 50f, gpsListener)
        }
    }

    private fun updateStatusNotification(text: String) {
        getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, buildNotification(text))
    }

    private fun ensureChannel() {
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Airwave Log Receiver",
            NotificationManager.IMPORTANCE_LOW
        )
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }

    private fun buildNotification(text: String): Notification =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Airwave Log")
            .setContentText(text)
            .setOngoing(true)
            .build()

    override fun onDestroy() {
        RadioEngineController.detach(this)
        captureJob?.cancel()
        runCatching { locationManager?.removeUpdates(gpsListener) }
        runCatching { unregisterReceiver(thermalReceiver) }
        runCatching { audioPlayer.stop() }
        runCatching { dspEngine.closeSource() }
        runCatching { dspEngine.close() }
        dongleManager.closeAll()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_ID = "airwave_receiver"
        const val NOTIFICATION_ID = 1001
        const val ACTION_START_CAPTURE = "com.airwavelog.action.START_CAPTURE"
        const val ACTION_STOP_CAPTURE = "com.airwavelog.action.STOP_CAPTURE"
        const val ACTION_REFRESH_PERMISSIONS = "com.airwavelog.action.REFRESH_PERMISSIONS"
        const val EXTRA_RTL_HOST = "rtl_host"
        const val EXTRA_RTL_PORT = "rtl_port"
        const val EXTRA_FREQ_HZ = "freq_hz"
    }
}
