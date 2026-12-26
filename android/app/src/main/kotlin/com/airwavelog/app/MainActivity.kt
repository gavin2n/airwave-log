package com.airwavelog.app

import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.airwavelog.sync.SyncWorker

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val prefs = getSharedPreferences(SyncWorker.PREFS_NAME, Context.MODE_PRIVATE)
        startForegroundService(Intent(this, RadioForegroundService::class.java))

        setContent {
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
                Text("Airwave Log", fontWeight = FontWeight.Bold, fontSize = 18.sp)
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
                0 -> HomeMonitorTab(activeMode = activeMode, onModeChange = { activeMode = it })
                1 -> CarDashboardTab(activeMode = activeMode, onModeChange = { activeMode = it })
                else -> OverlandSyncTab(
                    initialServerUrl = initialServerUrl,
                    initialToken = initialToken,
                    onSaveSyncConfig = onSaveSyncConfig
                )
            }
        }
    }
}

@Composable
private fun HomeMonitorTab(activeMode: String, onModeChange: (String) -> Unit) {
    Column(modifier = Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Dual RTL2832U Orchestrator", fontWeight = FontWeight.SemiBold)
        Text("Tuner A (Voice): Park-Window Scanner · Tuner B (Data): Close Call / ADS-B / AIS", fontFamily = FontFamily.Monospace, fontSize = 12.sp)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("HOME", "CITY", "DESERT").forEach { mode ->
                if (activeMode == mode) Button(onClick = { onModeChange(mode) }) { Text(mode) }
                else OutlinedButton(onClick = { onModeChange(mode) }) { Text(mode) }
            }
        }
        Spacer(Modifier.height(8.dp))
        Text("156.800 MHz · Marine Ch 16 · Priority Watch", fontFamily = FontFamily.Monospace, fontSize = 13.sp)
        Text("121.500 MHz · Aviation Guard · Priority Watch", fontFamily = FontFamily.Monospace, fontSize = 13.sp)
        Text("446.09375 MHz · PMR446 Ch 8 · Overland Calling", fontFamily = FontFamily.Monospace, fontSize = 13.sp)
    }
}

@Composable
private fun CarDashboardTab(activeMode: String, onModeChange: (String) -> Unit) {
    Column(modifier = Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("ACTIVE MODE: $activeMode", fontFamily = FontFamily.Monospace, fontWeight = FontWeight.Bold)
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Button(onClick = {}, modifier = Modifier.weight(1f).height(88.dp)) { Text("HOLD", fontSize = 20.sp) }
            Button(onClick = {}, modifier = Modifier.weight(1f).height(88.dp)) { Text("REPLAY", fontSize = 20.sp) }
        }
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            OutlinedButton(onClick = {}, modifier = Modifier.weight(1f).height(88.dp)) { Text("LOCKOUT", fontSize = 18.sp) }
            OutlinedButton(
                onClick = { onModeChange(if (activeMode == "DESERT") "CITY" else "DESERT") },
                modifier = Modifier.weight(1f).height(88.dp),
                colors = ButtonDefaults.outlinedButtonColors()
            ) { Text("PIN GPS", fontSize = 18.sp) }
        }
    }
}

@Composable
private fun OverlandSyncTab(
    initialServerUrl: String,
    initialToken: String,
    onSaveSyncConfig: (String, String) -> Unit
) {
    var serverUrl by remember { mutableStateOf(initialServerUrl) }
    var apiToken by remember { mutableStateOf(initialToken) }
    var savedMsg by remember { mutableStateOf("") }

    Column(modifier = Modifier.fillMaxSize().padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Self-Hosted Sync Hub", fontWeight = FontWeight.SemiBold)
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
                savedMsg = "Saved sync target."
            }) { Text("Save Settings") }
            OutlinedButton(onClick = { savedMsg = "RFI calibration ready (run with engine + inverter ON)." }) {
                Text("RFI Calibrate")
            }
        }
        if (savedMsg.isNotEmpty()) Text(savedMsg, fontSize = 12.sp)
    }
}
