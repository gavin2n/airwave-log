package com.airwavelog.app

import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Tab
import androidx.compose.material3.TabRow
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.airwavelog.ai.LiveAudioPlayer
import com.airwavelog.ai.WavAudioWriter
import com.airwavelog.data.AirwaveDatabaseProvider
import com.airwavelog.data.PresetRepository
import com.airwavelog.data.RfiMaskEntity
import com.airwavelog.data.TransmissionEntity
import com.airwavelog.dsp.NativeDspEngine
import com.airwavelog.sync.AirwaveSyncApi
import com.airwavelog.sync.CotPublisher
import com.airwavelog.sync.SyncScheduler
import com.airwavelog.sync.SyncWorker
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.Instant
import java.util.UUID
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sin

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences(SyncWorker.PREFS_NAME, Context.MODE_PRIVATE)
        startForegroundService(Intent(this, RadioForegroundService::class.java))
        SyncScheduler.schedulePeriodicSync(this)

        setContent {
            val ctx = LocalContext.current
            LaunchedEffect(Unit) {
                withContext(Dispatchers.IO) {
                    val db = AirwaveDatabaseProvider.get(ctx)
                    PresetRepository(db).seedBundledPresetsIfEmpty(ctx)
                }
            }

            var nightVision by remember { mutableStateOf(false) }
            val palette = if (nightVision) {
                darkColorScheme(
                    background = Color(0xFF0A0000),
                    surface = Color(0xFF140202),
                    primary = Color(0xFFB72B2B),
                    onBackground = Color(0xFFFF6B6B),
                    onSurface = Color(0xFFFF6B6B)
                )
            } else {
                darkColorScheme(
                    background = Color(0xFF0E1216),
                    surface = Color(0xFF151A20),
                    primary = Color(0xFFE5A13E),
                    secondary = Color(0xFF38B2AC),
                    onBackground = Color(0xFFE6EBF0),
                    onSurface = Color(0xFFE6EBF0)
                )
            }

            MaterialTheme(colorScheme = palette) {
                AirwaveClientScreen(
                    nightVision = nightVision,
                    onToggleNightVision = { nightVision = it },
                    initialServerUrl = prefs.getString(SyncWorker.KEY_SERVER_URL, "http://10.0.2.2:8765").orEmpty(),
                    initialToken = prefs.getString(SyncWorker.KEY_API_TOKEN, "").orEmpty(),
                    onSaveSyncConfig = { url, token ->
                        prefs.edit()
                            .putString(SyncWorker.KEY_SERVER_URL, url.trim())
                            .putString(SyncWorker.KEY_API_TOKEN, token.trim())
                            .apply()
                    }
                )
            }
        }
    }
}

@Composable
private fun AirwaveClientScreen(
    nightVision: Boolean,
    onToggleNightVision: (Boolean) -> Unit,
    initialServerUrl: String,
    initialToken: String,
    onSaveSyncConfig: (String, String) -> Unit
) {
    var tab by remember { mutableIntStateOf(0) }
    var activeMode by remember { mutableStateOf("HOME") }
    var isHolding by remember { mutableStateOf(false) }
    var lastAction by remember { mutableStateOf("Ready — rtl_tcp or Bench Sim") }
    var rtlConnected by remember { mutableStateOf(false) }
    var tunedFreqHz by remember { mutableLongStateOf(156_800_000L) }
    val dspEngine = remember { NativeDspEngine() }
    val audioPlayer = remember { LiveAudioPlayer(16_000) }
    val regionLabel = remember {
        runCatching { dspEngine.classifyGeofence(51.1279, 1.3134) }.getOrDefault("UK · English Channel")
    }

    DisposableEffect(Unit) {
        audioPlayer.start()
        onDispose {
            runCatching { audioPlayer.stop() }
            runCatching { dspEngine.closeSource() }
            runCatching { dspEngine.close() }
        }
    }

    val tabs = listOf("Monitor", "Car Dash", "Presets", "Sync")

    Scaffold(
        modifier = Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)
    ) { padding ->
        Column(modifier = Modifier.padding(padding).fillMaxSize()) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("Airwave Log · $regionLabel", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                    Text(
                        lastAction,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 10.sp,
                        color = MaterialTheme.colorScheme.secondary
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Red", fontSize = 12.sp, modifier = Modifier.padding(end = 6.dp))
                    Switch(checked = nightVision, onCheckedChange = onToggleNightVision)
                }
            }

            TabRow(selectedTabIndex = tab) {
                tabs.forEachIndexed { idx, title ->
                    Tab(selected = tab == idx, onClick = { tab = idx }, text = { Text(title, fontSize = 12.sp) })
                }
            }

            when (tab) {
                0 -> HomeMonitorTab(
                    dspEngine = dspEngine,
                    audioPlayer = audioPlayer,
                    activeMode = activeMode,
                    rtlConnected = rtlConnected,
                    tunedFreqHz = tunedFreqHz,
                    onRtlConnectedChange = { rtlConnected = it },
                    onTunedFreqChange = { tunedFreqHz = it },
                    onModeChange = {
                        activeMode = it
                        lastAction = "Mode switched to $it"
                    },
                    onStatusMessage = { lastAction = it }
                )
                1 -> CarDashboardTab(
                    activeMode = activeMode,
                    isHolding = isHolding,
                    onHoldToggle = {
                        isHolding = !isHolding
                        lastAction = if (isHolding) "HOLDING current channel" else "Resumed Park-Window scan"
                    },
                    onReplay = { lastAction = "Replaying last denoised voice clip…" },
                    onLockout = { lastAction = "Channel locked out temporarily" },
                    onPinGps = { lastAction = "GPS bookmark pinned for sync" },
                    onModeChange = {
                        activeMode = it
                        lastAction = "Mode switched to $it"
                    }
                )
                2 -> PresetsTab(
                    onTunePreset = { freqHz, label ->
                        tunedFreqHz = freqHz
                        tab = 0
                        lastAction = "Tuned ${"%.3f".format(freqHz / 1_000_000.0)} MHz · $label"
                    }
                )
                else -> OverlandSyncTab(
                    dspEngine = dspEngine,
                    rtlConnected = rtlConnected,
                    tunedFreqHz = tunedFreqHz,
                    initialServerUrl = initialServerUrl,
                    initialToken = initialToken,
                    onSaveSyncConfig = onSaveSyncConfig,
                    onStatusMessage = { lastAction = it }
                )
            }
        }
    }
}

@Composable
private fun HomeMonitorTab(
    dspEngine: NativeDspEngine,
    audioPlayer: LiveAudioPlayer,
    activeMode: String,
    rtlConnected: Boolean,
    tunedFreqHz: Long,
    onRtlConnectedChange: (Boolean) -> Unit,
    onTunedFreqChange: (Long) -> Unit,
    onModeChange: (String) -> Unit,
    onStatusMessage: (String) -> Unit
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var hostPort by remember { mutableStateOf("10.0.2.2:1234") }
    var benchSimEnabled by remember { mutableStateOf(true) }
    var listenAudio by remember { mutableStateOf(false) }
    var tick by remember { mutableIntStateOf(0) }
    var peakReadout by remember { mutableStateOf("Bench Sim active") }
    var overloadFlag by remember { mutableStateOf(false) }
    var detectedLine by remember { mutableStateOf("") }
    val spectrum = remember { mutableStateListOf<Float>().apply { repeat(96) { add(-85f) } } }
    val recentLogs by remember {
        AirwaveDatabaseProvider.get(ctx).transmissionDao().observeRecent(10)
    }.collectAsState(initial = emptyList())
    val primaryColor = MaterialTheme.colorScheme.primary
    val secondaryColor = MaterialTheme.colorScheme.secondary

    LaunchedEffect(listenAudio) {
        audioPlayer.muted = !listenAudio
    }

    // Stream real FFT spectrum + optional live demodulated audio from rtl_tcp when connected.
    LaunchedEffect(rtlConnected, tunedFreqHz, listenAudio) {
        if (!rtlConnected) return@LaunchedEffect
        val rate = if (tunedFreqHz == 1_090_000_000L) 2_000_000 else 2_048_000
        withContext(Dispatchers.IO) {
            dspEngine.setSampleRate(rate)
            dspEngine.setCenterFreq(tunedFreqHz)
        }
        while (isActive && rtlConnected) {
            val result = withContext(Dispatchers.IO) {
                if (tunedFreqHz == 1_090_000_000L) {
                    val call = dspEngine.detectAdsbCallsign()
                    Triple<FloatArray?, Boolean, String?>(null, false, call)
                } else {
                    val bins = dspEngine.readSpectrumDbfs(tunedFreqHz, rate)
                    val ovl = dspEngine.isAdcOverloaded()
                    if (listenAudio) {
                        val mod = if (tunedFreqHz in 118_000_000..137_000_000) 0 else 1
                        val bw = if (mod == 0) 25_000 else 12_500
                        dspEngine.demodulateAudio(tunedFreqHz, tunedFreqHz, rate, mod, bw)
                            ?.let { audioPlayer.writeFloatPcm(it) }
                    }
                    val cc = if (bins != null) {
                        val hits = dspEngine.detectCloseCall(bins, tunedFreqHz, rate)
                        if (hits.isNotEmpty()) "Close Call: ${"%.3f".format(hits[0] / 1_000_000.0)} MHz" else null
                    } else null
                    Triple(bins, ovl, cc)
                }
            }
            val bins = result.first
            overloadFlag = result.second
            result.third?.let { detectedLine = it }
            if (bins != null && bins.size >= 96) {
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
                    spectrum[i] = maxBin.coerceIn(-100f, 0f)
                }
                val binHz = rate.toDouble() / bins.size.toDouble()
                val peakHz = (tunedFreqHz - rate / 2.0) + bestIdx * binHz
                peakReadout = "Peak ${"%.3f".format(peakHz / 1_000_000.0)} MHz (${"%.1f".format(bestDb)} dBFS)"
            } else if (tunedFreqHz == 1_090_000_000L) {
                peakReadout = "1090 MHz ADS-B Mode-S RX active"
            }
            delay(if (listenAudio) 40L else 160L)
        }
    }

    // Fallback synthetic Bench Sim animation when not connected to rtl_tcp.
    LaunchedEffect(rtlConnected, benchSimEnabled) {
        if (rtlConnected) return@LaunchedEffect
        peakReadout = if (benchSimEnabled) "Bench Sim active" else "Spectrum paused"
        while (!rtlConnected && benchSimEnabled) {
            for (i in 0 until 96) {
                val base = -88f + abs(sin((i * 0.4 + tick * 0.25).toDouble()).toFloat()) * 8f
                val peak1 = 36f * exp(-((i - 28f) * (i - 28f)) / 10f)
                val peak2 = (22f + 10f * sin((tick * 0.5).toDouble()).toFloat()) * exp(-((i - 66f) * (i - 66f)) / 7f)
                spectrum[i] = (base + peak1 + peak2).coerceIn(-100f, -20f)
            }
            tick++
            delay(140L)
        }
    }

    val quickTunes = listOf(
        "156.800 Marine" to 156_800_000L,
        "121.500 Air" to 121_500_000L,
        "446.094 PMR" to 446_093_750L,
        "1090 ADS-B" to 1_090_000_000L
    )

    val watchList = listOf(
        "156.800 MHz · Marine Ch 16 · Priority Watch (UK/EU/NAfrica)",
        "121.500 MHz · Aviation Guard · Priority Watch",
        "144.800 MHz · EU APRS Telemetry · Tuner B",
        "446.09375 MHz · PMR446 Ch 8 · Overland Calling",
        "27.185 MHz · CEPT CB Ch 19 · Road / Truckers"
    )

    Column(modifier = Modifier.fillMaxSize().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        // rtl_tcp source bar for Virtual Dual RTL2832U / under-seat Pi box
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            OutlinedTextField(
                value = hostPort,
                onValueChange = { hostPort = it },
                label = { Text("rtl_tcp host:port") },
                singleLine = true,
                modifier = Modifier.weight(1f)
            )
            Button(
                onClick = {
                    if (rtlConnected) {
                        scope.launch {
                            withContext(Dispatchers.IO) { dspEngine.closeSource() }
                            onRtlConnectedChange(false)
                            onStatusMessage("Disconnected rtl_tcp")
                        }
                    } else {
                        val parts = hostPort.trim().split(":")
                        val host = parts.getOrNull(0).orEmpty().ifBlank { "10.0.2.2" }
                        val port = parts.getOrNull(1)?.toIntOrNull() ?: 1234
                        scope.launch {
                            onStatusMessage("Connecting $host:$port…")
                            val ok = withContext(Dispatchers.IO) { dspEngine.openRtlTcp(host, port) }
                            onRtlConnectedChange(ok)
                            onStatusMessage(if (ok) "Live rtl_tcp: $host:$port" else "Failed to reach $host:$port")
                        }
                    }
                }
            ) {
                Text(if (rtlConnected) "Disconnect" else "Connect")
            }
        }

        // Quick-tune chips
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp)
        ) {
            quickTunes.forEach { (lbl, freq) ->
                val active = tunedFreqHz == freq
                if (active) Button(onClick = { onTunedFreqChange(freq) }) { Text(lbl, fontSize = 11.sp) }
                else OutlinedButton(onClick = { onTunedFreqChange(freq) }) { Text(lbl, fontSize = 11.sp) }
            }
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Text(
                if (overloadFlag) "OVERLOAD · $peakReadout" else peakReadout,
                fontFamily = FontFamily.Monospace,
                fontSize = 11.sp,
                color = if (overloadFlag) Color(0xFFE05252) else MaterialTheme.colorScheme.onBackground
            )
            if (!rtlConnected) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Bench Sim", fontSize = 11.sp, modifier = Modifier.padding(end = 4.dp))
                    Switch(checked = benchSimEnabled, onCheckedChange = { benchSimEnabled = it })
                }
            }
        }

        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .height(132.dp)
                .background(Color(0xFF0B1117))
        ) {
            val w = size.width
            val h = size.height
            val path = Path()
            spectrum.forEachIndexed { idx, db ->
                val x = (idx / (spectrum.size - 1f)) * w
                val norm = ((db + 100f) / 100f).coerceIn(0f, 1f)
                val y = h - norm * h
                if (idx == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            drawLine(
                color = secondaryColor.copy(alpha = 0.25f),
                start = Offset(0f, h * 0.5f),
                end = Offset(w, h * 0.5f),
                strokeWidth = 1f
            )
            drawPath(path = path, color = primaryColor, style = Stroke(width = 2.5f))
        }

        if (detectedLine.isNotEmpty()) {
            Text(
                "LIVE HIT · $detectedLine",
                fontFamily = FontFamily.Monospace,
                fontSize = 12.sp,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.primary
            )
        }

        Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            listOf("HOME", "CITY", "DESERT", "CAMP").forEach { mode ->
                if (activeMode == mode) Button(onClick = { onModeChange(mode) }) { Text(mode, fontSize = 10.sp) }
                else OutlinedButton(onClick = { onModeChange(mode) }) { Text(mode, fontSize = 10.sp) }
            }
            Spacer(Modifier.weight(1f))
            if (rtlConnected) {
                if (listenAudio) {
                    Button(onClick = { listenAudio = false }) { Text("Mute", fontSize = 11.sp) }
                } else {
                    OutlinedButton(onClick = { listenAudio = true }) { Text("Listen", fontSize = 11.sp) }
                }
            }
        }

        LazyColumn(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            if (recentLogs.isNotEmpty()) {
                items(recentLogs) { tx ->
                    Text(
                        "${"%.3f".format(tx.freqHz / 1_000_000.0)} MHz · ${tx.channelLabel} — ${tx.transcript}",
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp,
                        color = if (tx.urgency == "EMERGENCY") Color(0xFFFF8A8A) else MaterialTheme.colorScheme.onBackground
                    )
                }
            } else {
                items(watchList) { line ->
                    Text(line, fontFamily = FontFamily.Monospace, fontSize = 11.5.sp)
                }
            }
        }
    }
}

@Composable
private fun PresetsTab(onTunePreset: (Long, String) -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val presets by remember {
        AirwaveDatabaseProvider.get(ctx).presetDao().observeAll()
    }.collectAsState(initial = emptyList())

    Column(modifier = Modifier.fillMaxSize().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("UK / EU / North Africa Presets (${presets.size})", fontWeight = FontWeight.SemiBold)
        LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            items(presets, key = { it.id }) { p ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(MaterialTheme.colorScheme.surface)
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            "${"%.4f".format(p.freqHz / 1_000_000.0)} MHz · ${p.label}",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 12.sp,
                            color = if (p.lockedOut) Color(0xFF6C7783) else MaterialTheme.colorScheme.onSurface
                        )
                        Text(
                            "${p.band} · ${p.modulation} · ${p.regionsCsv}${if (p.priority) " · PRIORITY" else ""}",
                            fontSize = 10.sp,
                            color = MaterialTheme.colorScheme.secondary
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        if (p.modulation != "TELEMETRY") {
                            OutlinedButton(onClick = { onTunePreset(p.freqHz, p.label) }) {
                                Text("Tune", fontSize = 11.sp)
                            }
                        }
                        OutlinedButton(onClick = {
                            scope.launch {
                                withContext(Dispatchers.IO) {
                                    AirwaveDatabaseProvider.get(ctx).presetDao().setLockout(p.id, !p.lockedOut)
                                }
                            }
                        }) {
                            Text(if (p.lockedOut) "Unlock" else "Lock", fontSize = 11.sp)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun CarDashboardTab(
    activeMode: String,
    isHolding: Boolean,
    onHoldToggle: () -> Unit,
    onReplay: () -> Unit,
    onLockout: () -> Unit,
    onPinGps: () -> Unit,
    onModeChange: (String) -> Unit
) {
    Column(modifier = Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text(
            "MODE: $activeMode  ·  ${if (isHolding) "HOLDING" else "SCANNING"}",
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Bold
        )
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Button(onClick = onHoldToggle, modifier = Modifier.weight(1f).height(96.dp)) {
                Text(if (isHolding) "RESUME" else "HOLD", fontSize = 20.sp)
            }
            Button(onClick = onReplay, modifier = Modifier.weight(1f).height(96.dp)) {
                Text("REPLAY", fontSize = 20.sp)
            }
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(onClick = onLockout, modifier = Modifier.weight(1f).height(96.dp)) {
                Text("LOCKOUT", fontSize = 18.sp)
            }
            OutlinedButton(
                onClick = onPinGps,
                modifier = Modifier.weight(1f).height(96.dp),
                colors = ButtonDefaults.outlinedButtonColors()
            ) {
                Text("PIN GPS", fontSize = 18.sp)
            }
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            OutlinedButton(onClick = { onModeChange("CITY") }, modifier = Modifier.weight(1f)) {
                Text("CITY PROFILE")
            }
            OutlinedButton(onClick = { onModeChange("DESERT") }, modifier = Modifier.weight(1f)) {
                Text("DESERT PROFILE")
            }
        }
    }
}

@Composable
private fun OverlandSyncTab(
    dspEngine: NativeDspEngine,
    rtlConnected: Boolean,
    tunedFreqHz: Long,
    initialServerUrl: String,
    initialToken: String,
    onSaveSyncConfig: (String, String) -> Unit,
    onStatusMessage: (String) -> Unit
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val prefs = remember { ctx.getSharedPreferences(SyncWorker.PREFS_NAME, Context.MODE_PRIVATE) }
    var serverUrl by remember { mutableStateOf(initialServerUrl) }
    var apiToken by remember { mutableStateOf(initialToken) }
    var cotEnabled by remember { mutableStateOf(prefs.getBoolean("cot_enabled", false)) }
    var cotHost by remember { mutableStateOf(prefs.getString("cot_host", CotPublisher.DEFAULT_MULTICAST_HOST) ?: CotPublisher.DEFAULT_MULTICAST_HOST) }
    var cotPort by remember { mutableStateOf(prefs.getInt("cot_port", CotPublisher.DEFAULT_MULTICAST_PORT).toString()) }
    var heltecExclude868 by remember { mutableStateOf(prefs.getBoolean("heltec_exclude_868", true)) }
    var statusMsg by remember { mutableStateOf("") }
    var unsyncedCount by remember { mutableIntStateOf(0) }

    suspend fun refreshPending() {
        unsyncedCount = withContext(Dispatchers.IO) {
            AirwaveDatabaseProvider.get(ctx).transmissionDao().countUnsynced()
        }
    }

    LaunchedEffect(Unit) { refreshPending() }

    Column(
        modifier = Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp)
    ) {
        Text("Self-Hosted Sync Hub · Pending Queue: $unsyncedCount", fontWeight = FontWeight.SemiBold)
        Text(
            "In Android Emulator use 10.0.2.2 for host PC (LAN/Tailscale IP on real tablet).",
            fontSize = 11.sp,
            color = MaterialTheme.colorScheme.secondary
        )
        OutlinedTextField(
            value = serverUrl,
            onValueChange = { serverUrl = it },
            label = { Text("Server URL") },
            modifier = Modifier.fillMaxWidth()
        )
        OutlinedTextField(
            value = apiToken,
            onValueChange = { apiToken = it },
            label = { Text("Optional Bearer API Token") },
            visualTransformation = PasswordVisualTransformation(),
            modifier = Modifier.fillMaxWidth()
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = {
                onSaveSyncConfig(serverUrl, apiToken)
                statusMsg = "Saved sync settings."
                onStatusMessage(statusMsg)
            }) { Text("Save") }
            OutlinedButton(onClick = {
                onSaveSyncConfig(serverUrl, apiToken)
                scope.launch {
                    statusMsg = "Checking server…"
                    val msg = withContext(Dispatchers.IO) {
                        runCatching {
                            val s = AirwaveSyncApi(serverUrl, apiToken).checkStatus()
                            "Connected · ${s.transmissionCount} archived logs (FTS5=${s.fts5Enabled})"
                        }.getOrElse { "Error: ${it.message}" }
                    }
                    statusMsg = msg
                    onStatusMessage(msg)
                }
            }) { Text("Test") }
            OutlinedButton(onClick = {
                onSaveSyncConfig(serverUrl, apiToken)
                SyncScheduler.enqueueImmediateSync(ctx)
                statusMsg = "Queued immediate sync via WorkManager."
                onStatusMessage(statusMsg)
            }) { Text("Sync Now") }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = {
                scope.launch {
                    val nowIso = Instant.now().toString()
                    val cuuid = "emu-${UUID.randomUUID().toString().take(12)}"
                    withContext(Dispatchers.IO) {
                        val samples = FloatArray(16_000) { i ->
                            val t = i / 16_000.0
                            (0.35 * sin(2.0 * Math.PI * 520.0 * t) * (0.5 + 0.5 * sin(2.0 * Math.PI * 4.0 * t))).toFloat()
                        }
                        val wavFile = File(ctx.filesDir, "audio/${cuuid}_denoised.wav")
                        WavAudioWriter.writePcm16Wav(wavFile, samples, 16_000)
                        AirwaveDatabaseProvider.get(ctx).transmissionDao().upsert(
                            TransmissionEntity(
                                clientUuid = cuuid,
                                tripId = "trip-morocco-atlas-2026",
                                threadId = "thr-emu",
                                startedUtc = nowIso,
                                endedUtc = nowIso,
                                durationMs = 1000L,
                                freqHz = tunedFreqHz,
                                modulation = if (tunedFreqHz in 118_000_000..137_000_000) "AM" else "NFM",
                                bandwidthHz = 12500,
                                channelLabel = "Emulator Bench Log",
                                band = "PMR446",
                                mode = "DESERT",
                                tunerId = "RTL_TCP_EMU",
                                rssiDb = -52.0,
                                snrDb = 24.0,
                                lat = 31.1400,
                                lon = -4.0200,
                                altM = 730.0,
                                headingDeg = 140.0,
                                speedMps = 12.0,
                                gpsAccuracyM = 4.0,
                                transcript = "Emulator test transmission with WAV audio synced from Android AVD via WorkManager.",
                                denoisedAudioPath = wavFile.absolutePath
                            )
                        )
                    }
                    refreshPending()
                    statusMsg = "Logged sample tx + WAV clip to Room. Tap Sync Now!"
                    onStatusMessage(statusMsg)
                }
            }) { Text("Log Sample Tx") }
            Spacer(Modifier.width(2.dp))
            OutlinedButton(onClick = {
                scope.launch {
                    val binsJson = withContext(Dispatchers.IO) {
                        if (rtlConnected && tunedFreqHz != 1_090_000_000L) {
                            dspEngine.resetRfiMask()
                            repeat(5) {
                                val frame = dspEngine.readSpectrumDbfs(tunedFreqHz, 2_048_000)
                                if (frame != null) dspEngine.calibrateRfiFrame(frame, tunedFreqHz, 2_048_000)
                            }
                            val masked = dspEngine.finalizeRfiMask()
                            val arr = JSONArray()
                            masked.take(12).forEach { freq ->
                                arr.put(JSONObject().put("freq_hz", freq).put("power_db", -50.0))
                            }
                            arr.toString()
                        } else {
                            """[{"freq_hz":446048000,"power_db":-53.4}]"""
                        }
                    }
                    withContext(Dispatchers.IO) {
                        AirwaveDatabaseProvider.get(ctx).rfiMaskDao().insert(
                            RfiMaskEntity(
                                vehicleName = if (rtlConnected) "Live rtl_tcp RFI Cal" else "Overland 4x4 (Sample)",
                                calibratedUtc = Instant.now().toString(),
                                binsJson = binsJson
                            )
                        )
                    }
                    SyncScheduler.enqueueImmediateSync(ctx)
                    statusMsg = if (rtlConnected) "Calibrated live RFI spurs & queued for sync." else "Saved sample RFI mask (connect rtl_tcp for live scan)."
                    onStatusMessage(statusMsg)
                }
            }) { Text("Calibrate RFI") }
        }
        Spacer(Modifier.height(6.dp))
        Text("ATAK CoT Feed & Heltec V4 Co-Location", fontWeight = FontWeight.SemiBold)
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Text("Send hits to ATAK (UDP CoT)", fontSize = 13.sp)
            Switch(checked = cotEnabled, onCheckedChange = { enabled ->
                cotEnabled = enabled
                prefs.edit().putBoolean("cot_enabled", enabled).apply()
            })
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            OutlinedTextField(
                value = cotHost,
                onValueChange = { cotHost = it },
                label = { Text("CoT Host / Multicast") },
                modifier = Modifier.weight(2f)
            )
            OutlinedTextField(
                value = cotPort,
                onValueChange = { cotPort = it },
                label = { Text("Port") },
                modifier = Modifier.weight(1f)
            )
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Text("Exclude Heltec V4 EU 868 MHz LoRa", fontSize = 13.sp)
            Switch(checked = heltecExclude868, onCheckedChange = { excl ->
                heltecExclude868 = excl
                prefs.edit().putBoolean("heltec_exclude_868", excl).apply()
            })
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = {
                val p = cotPort.toIntOrNull()?.coerceIn(1, 65535) ?: CotPublisher.DEFAULT_MULTICAST_PORT
                cotPort = p.toString()
                prefs.edit()
                    .putBoolean("cot_enabled", cotEnabled)
                    .putString("cot_host", cotHost.trim().ifBlank { CotPublisher.DEFAULT_MULTICAST_HOST })
                    .putInt("cot_port", p)
                    .putBoolean("heltec_exclude_868", heltecExclude868)
                    .apply()
                statusMsg = "Saved ATAK CoT ($cotHost:$p) & Heltec V4 guard."
                onStatusMessage(statusMsg)
            }) { Text("Save CoT") }
            OutlinedButton(onClick = {
                val p = cotPort.toIntOrNull()?.coerceIn(1, 65535) ?: CotPublisher.DEFAULT_MULTICAST_PORT
                val targetHost = cotHost.trim().ifBlank { CotPublisher.DEFAULT_MULTICAST_HOST }
                scope.launch {
                    val res = withContext(Dispatchers.IO) {
                        CotPublisher(host = targetHost, port = p, enabled = true).sendTestPing()
                    }
                    statusMsg = res.fold(
                        onSuccess = { "Sent CoT test ping to $targetHost:$p." },
                        onFailure = { "CoT error: ${it.message}" }
                    )
                    onStatusMessage(statusMsg)
                }
            }) { Text("CoT Ping") }
        }
        if (statusMsg.isNotEmpty()) {
            Spacer(Modifier.height(4.dp))
            Text(statusMsg, fontFamily = FontFamily.Monospace, fontSize = 12.sp)
        }
    }
}
