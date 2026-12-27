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
import java.io.File
import java.time.Instant
import java.util.UUID

/**
 * Foreground service keeping both RTL2832U receivers, live GPS track recording,
 * AudioGatePipeline utterance capture -> Room -> WorkManager sync, offline ATAK CoT
 * emission, Heltec V4 868 MHz exclusion guard, thermal guard, and Android Auto
 * RadioSessionBus commands alive behind navigation apps.
 */
class RadioForegroundService : LifecycleService() {
    private lateinit var dongleManager: DualDongleManager
    private var locationManager: LocationManager? = null
    private var captureJob: Job? = null
    private val audioGate = AudioGatePipeline()
    private val audioEncoder: AudioEncoder = Pcm16WavEncoder
    private val transcriber = WhisperTranscriber()
    private val cotPublisher = CotPublisher()
    private val heltecGuard = HeltecTxGuard()

    @Volatile var batteryTempC: Float = 25f
        private set
    @Volatile var activeProfile: String = "HOME"
        private set
    @Volatile var lastLocation: Location? = null
        private set

    private val thermalReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val tenthsC = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 250) ?: 250
            batteryTempC = tenthsC / 10f
        }
    }

    private val gpsListener = LocationListener { loc ->
        lastLocation = loc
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
        registerReceiver(thermalReceiver, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        ensureChannel()
        val fgsType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            val hasLoc = hasLocationPermission()
            if (hasLoc) {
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
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, buildNotification(status))

        if (intent?.action == ACTION_START_CAPTURE) {
            val host = intent.getStringExtra(EXTRA_RTL_HOST) ?: "10.0.2.2"
            val port = intent.getIntExtra(EXTRA_RTL_PORT, 1234)
            val freqHz = intent.getLongExtra(EXTRA_FREQ_HZ, 156_800_000L)
            startRtlTcpCapture(host, port, freqHz)
        } else if (intent?.action == ACTION_STOP_CAPTURE) {
            captureJob?.cancel()
            captureJob = null
        }
        return START_STICKY
    }

    private fun observeAutoCommands() {
        lifecycleScope.launch {
            RadioSessionBus.commands.collect { cmd ->
                when (cmd) {
                    is RadioBusCommand.SetProfile -> {
                        activeProfile = cmd.profile
                        RadioSessionBus.publishNowPlaying(
                            freqMhz = RadioSessionBus.nowPlaying.value.freqMhz,
                            label = "Profile: $activeProfile",
                            transcript = "Switched to $activeProfile monitoring profile",
                            profile = activeProfile
                        )
                    }
                    RadioBusCommand.SkipLockout -> {
                        updateStatusNotification("Skipped/locked out active channel")
                    }
                    RadioBusCommand.ReplayLast -> {
                        updateStatusNotification("Replaying last captured clip")
                    }
                }
            }
        }
    }

    private fun startRtlTcpCapture(host: String, port: Int, freqHz: Long) {
        captureJob?.cancel()
        captureJob = lifecycleScope.launch(Dispatchers.IO) {
            val engine = NativeDspEngine()
            engine.use { dsp ->
                if (!dsp.openRtlTcp(host, port)) return@use
                dsp.setSampleRate(2_048_000)
                dsp.setCenterFreq(freqHz)
                updateStatusNotification("Recording %.3f MHz via %s:%d".format(freqHz / 1_000_000.0, host, port))
                val modType = if (freqHz in 118_000_000..137_000_000) 0 else 1
                val bwHz = if (modType == 0) 25_000 else 12_500
                val band = when {
                    freqHz in 118_000_000..137_000_000 -> "AIRBAND"
                    freqHz in 156_000_000..162_050_000 -> "MARINE"
                    freqHz in 446_000_000..446_200_000 -> "PMR446"
                    else -> "OTHER"
                }

                while (isActive) {
                    val pcm = dsp.demodulateAudio(freqHz, freqHz, 2_048_000, modType, bwHz)
                    if (pcm != null && pcm.isNotEmpty()) {
                        val utterance = audioGate.processChunk(pcm)
                        if (utterance != null) {
                            persistCapturedUtterance(freqHz, modType, bwHz, band, utterance.pcm16k, utterance.durationMs)
                        }
                    }
                    delay(20L)
                }
                dsp.closeSource()
            }
        }
    }

    private suspend fun persistCapturedUtterance(
        freqHz: Long,
        modType: Int,
        bwHz: Int,
        band: String,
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
            modulation = if (modType == 0) "AM" else "NFM",
            bandwidthHz = bwHz,
            channelLabel = "%.3f MHz Live".format(freqHz / 1_000_000.0),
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
            lm.requestLocationUpdates(provider, 15_000L, 50f, gpsListener)
        }
    }

    private fun updateStatusNotification(text: String) {
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, buildNotification(text))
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
        captureJob?.cancel()
        runCatching { locationManager?.removeUpdates(gpsListener) }
        runCatching { unregisterReceiver(thermalReceiver) }
        dongleManager.closeAll()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_ID = "airwave_receiver"
        const val NOTIFICATION_ID = 1001
        const val ACTION_START_CAPTURE = "com.airwavelog.action.START_CAPTURE"
        const val ACTION_STOP_CAPTURE = "com.airwavelog.action.STOP_CAPTURE"
        const val EXTRA_RTL_HOST = "rtl_host"
        const val EXTRA_RTL_PORT = "rtl_port"
        const val EXTRA_FREQ_HZ = "freq_hz"
    }
}
