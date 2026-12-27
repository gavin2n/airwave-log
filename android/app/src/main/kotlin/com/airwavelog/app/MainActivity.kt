package com.airwavelog.app

import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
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
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.airwavelog.data.AirwaveDatabaseProvider
import com.airwavelog.data.PresetRepository
import com.airwavelog.data.RfiMaskEntity
import com.airwavelog.sync.AirwaveSyncApi
import com.airwavelog.sync.SyncScheduler
import com.airwavelog.sync.SyncWorker
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.Instant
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
                    initialServerUrl = prefs.getString(SyncWorker.KEY_SERVER_URL, "http://192.168.1.100:8765").orEmpty(),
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
    var lastAction by remember { mutableStateOf("Ready — dual RTL2832U standby") }
    val tabs = listOf("Home Monitor", "Car Dash", "Overland & Sync")

    Scaffold(
        modifier = Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)
    ) { padding ->
        Column(modifier = Modifier.padding(padding).fillMaxSize()) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Column {
                    Text("Airwave Log", fontWeight = FontWeight.Bold, fontSize = 18.sp)
                    Text(lastAction, fontFamily = FontFamily.Monospace, fontSize = 10.sp, color = MaterialTheme.colorScheme.secondary)
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Night Red", fontSize = 12.sp, modifier = Modifier.padding(end = 6.dp))
                    Switch(checked = nightVision, onCheckedChange = onToggleNightVision)
                }
            }

            TabRow(selectedTabIndex = tab) {
                tabs.forEachIndexed { idx, title ->
                    Tab(selected = tab == idx, onClick = { tab = idx }, text = { Text(title) })
                }
            }

            when (tab) {
                0 -> HomeMonitorTab(
                    activeMode = activeMode,
                    onModeChange = {
                        activeMode = it
                        lastAction = "Mode switched to $it"
                    }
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
                else -> OverlandSyncTab(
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
private fun HomeMonitorTab(activeMode: String, onModeChange: (String) -> Unit) {
    var benchSimEnabled by remember { mutableStateOf(true) }
    var tick by remember { mutableIntStateOf(0) }
    val spectrum = remember { mutableStateListOf<Float>().apply { repeat(96) { add(-85f) } } }
    val primaryColor = MaterialTheme.colorScheme.primary
    val secondaryColor = MaterialTheme.colorScheme.secondary

    LaunchedEffect(benchSimEnabled) {
        while (benchSimEnabled) {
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

    val sampleLog = listOf(
        "156.800 MHz · Marine Ch 16 · Priority Watch (UK/EU/NAfrica)",
        "121.500 MHz · Aviation Guard · Priority Watch",
        "144.800 MHz · EU APRS Telemetry · Tuner B",
        "446.09375 MHz · PMR446 Ch 8 · Overland Calling",
        "27.185 MHz · CEPT CB Ch 19 · Road / Truckers"
    )

    Column(modifier = Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Text("Live RF Spectrum (2.4 MHz Window)", fontWeight = FontWeight.SemiBold)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Bench Sim", fontSize = 11.sp, modifier = Modifier.padding(end = 6.dp))
                Switch(checked = benchSimEnabled, onCheckedChange = { benchSimEnabled = it })
            }
        }

        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .height(140.dp)
                .background(Color(0xFF0B1117))
        ) {
            val w = size.width
            val h = size.height
            val path = Path()
            spectrum.forEachIndexed { idx, db ->
                val x = (idx / (spectrum.size - 1f)) * w
                val norm = ((db + 100f) / 80f).coerceIn(0f, 1f)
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

        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("HOME", "CITY", "DESERT", "CAMP").forEach { mode ->
                if (activeMode == mode) Button(onClick = { onModeChange(mode) }) { Text(mode, fontSize = 11.sp) }
                else OutlinedButton(onClick = { onModeChange(mode) }) { Text(mode, fontSize = 11.sp) }
            }
        }

        Text("Active Watch Channels (48 regional presets loaded)", fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
        LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            items(sampleLog) { line ->
                Text(line, fontFamily = FontFamily.Monospace, fontSize = 12.sp)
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
    initialServerUrl: String,
    initialToken: String,
    onSaveSyncConfig: (String, String) -> Unit,
    onStatusMessage: (String) -> Unit
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var serverUrl by remember { mutableStateOf(initialServerUrl) }
    var apiToken by remember { mutableStateOf(initialToken) }
    var statusMsg by remember { mutableStateOf("") }
    var unsyncedCount by remember { mutableIntStateOf(0) }

    LaunchedEffect(Unit) {
        unsyncedCount = withContext(Dispatchers.IO) {
            AirwaveDatabaseProvider.get(ctx).transmissionDao().countUnsynced()
        }
    }

    Column(modifier = Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Self-Hosted Sync Hub · Pending Queue: $unsyncedCount", fontWeight = FontWeight.SemiBold)
        OutlinedTextField(
            value = serverUrl,
            onValueChange = { serverUrl = it },
            label = { Text("Server URL (LAN / Tailscale / WireGuard)") },
            modifier = Modifier.fillMaxWidth()
        )
        OutlinedTextField(
            value = apiToken,
            onValueChange = { apiToken = it },
            label = { Text("Optional Bearer API Token") },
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
                    withContext(Dispatchers.IO) {
                        AirwaveDatabaseProvider.get(ctx).rfiMaskDao().insert(
                            RfiMaskEntity(
                                vehicleName = "Overland 4x4",
                                calibratedUtc = Instant.now().toString(),
                                binsJson = """[{"freq_hz":145125000,"power_db":-49.0}]"""
                            )
                        )
                    }
                    statusMsg = "Saved RFI calibration mask (ready to sync)."
                    onStatusMessage(statusMsg)
                }
            }) { Text("Save RFI Calibration") }
        }
        if (statusMsg.isNotEmpty()) {
            Spacer(Modifier.height(4.dp))
            Text(statusMsg, fontFamily = FontFamily.Monospace, fontSize = 12.sp)
        }
    }
}
