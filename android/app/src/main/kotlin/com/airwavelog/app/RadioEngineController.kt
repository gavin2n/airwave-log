package com.airwavelog.app

import android.content.Context
import android.content.Intent
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

data class RadioUiState(
    val activeMode: String = "HOME",
    val isHolding: Boolean = false,
    val rtlConnected: Boolean = false,
    val hostPort: String = "10.0.2.2:1234",
    val tunedFreqHz: Long = 156_800_000L,
    val tunedModType: Int = 1,
    val tunedBandwidthHz: Int = 12_500,
    val tunedLabel: String = "Marine Ch 16",
    val listenAudio: Boolean = false,
    val regionLabel: String = "UK · English Channel",
    val lastAction: String = "Ready — rtl_tcp or Bench Sim",
    val peakReadout: String = "Bench Sim active",
    val overloadFlag: Boolean = false,
    val detectedLine: String = "",
    val spectrum: List<Float> = List(96) { -85f },
    val batteryTempC: Float = 25f
)

interface RadioServiceDelegate {
    fun connectRtlTcp(host: String, port: Int)
    fun disconnectRtlTcp()
    fun tune(freqHz: Long, modType: Int, bandwidthHz: Int, label: String)
    fun setMode(mode: String)
    fun setHolding(holding: Boolean)
    fun setListenAudio(enabled: Boolean)
    fun replayLastClip()
    fun lockoutCurrentChannel()
    fun pinGpsBookmark()
    suspend fun calibrateRfiJson(): Pair<Boolean, String>
}

/**
 * Shared state holder bridging [RadioForegroundService] (which owns [com.airwavelog.dsp.NativeDspEngine]
 * and [com.airwavelog.ai.LiveAudioPlayer]) with Jetpack Compose UI so native DSP handles survive
 * Activity recreation and configuration changes.
 */
object RadioEngineController {
    private val _state = MutableStateFlow(RadioUiState())
    val state: StateFlow<RadioUiState> = _state.asStateFlow()

    @Volatile
    private var delegate: RadioServiceDelegate? = null

    fun attach(serviceDelegate: RadioServiceDelegate) {
        delegate = serviceDelegate
    }

    fun detach(serviceDelegate: RadioServiceDelegate) {
        if (delegate === serviceDelegate) {
            delegate = null
        }
    }

    fun updateState(transform: (RadioUiState) -> RadioUiState) {
        _state.update(transform)
    }

    fun setStatus(message: String) {
        _state.update { it.copy(lastAction = message) }
    }

    fun setHostPort(hostPort: String) {
        _state.update { it.copy(hostPort = hostPort) }
    }

    fun connect(context: Context, hostPort: String) {
        val parts = hostPort.trim().split(":")
        val host = parts.getOrNull(0).orEmpty().ifBlank { "10.0.2.2" }
        val port = parts.getOrNull(1)?.toIntOrNull()?.coerceIn(1, 65535) ?: 1234
        _state.update { it.copy(hostPort = "$host:$port", lastAction = "Connecting $host:$port…") }
        val active = delegate
        if (active != null) {
            active.connectRtlTcp(host, port)
        } else {
            val intent = Intent(context.applicationContext, RadioForegroundService::class.java).apply {
                action = RadioForegroundService.ACTION_START_CAPTURE
                putExtra(RadioForegroundService.EXTRA_RTL_HOST, host)
                putExtra(RadioForegroundService.EXTRA_RTL_PORT, port)
                putExtra(RadioForegroundService.EXTRA_FREQ_HZ, _state.value.tunedFreqHz)
            }
            context.applicationContext.startForegroundService(intent)
        }
    }

    fun disconnect(context: Context) {
        val active = delegate
        if (active != null) {
            active.disconnectRtlTcp()
        } else {
            val intent = Intent(context.applicationContext, RadioForegroundService::class.java).apply {
                action = RadioForegroundService.ACTION_STOP_CAPTURE
            }
            context.applicationContext.startService(intent)
            _state.update { it.copy(rtlConnected = false, lastAction = "Disconnected rtl_tcp") }
        }
    }

    fun tune(freqHz: Long, modType: Int, bandwidthHz: Int, label: String) {
        _state.update {
            it.copy(
                tunedFreqHz = freqHz,
                tunedModType = modType,
                tunedBandwidthHz = bandwidthHz,
                tunedLabel = label,
                lastAction = "Tuned ${"%.3f".format(freqHz / 1_000_000.0)} MHz · $label"
            )
        }
        delegate?.tune(freqHz, modType, bandwidthHz, label)
    }

    fun setMode(mode: String) {
        _state.update { it.copy(activeMode = mode, lastAction = "Mode switched to $mode") }
        delegate?.setMode(mode)
    }

    fun toggleHold() {
        val next = !_state.value.isHolding
        _state.update {
            it.copy(
                isHolding = next,
                lastAction = if (next) "HOLDING current channel" else "Resumed Park-Window scan"
            )
        }
        delegate?.setHolding(next)
    }

    fun setListenAudio(enabled: Boolean) {
        _state.update { it.copy(listenAudio = enabled) }
        delegate?.setListenAudio(enabled)
    }

    fun replayLast() {
        _state.update { it.copy(lastAction = "Replaying last denoised voice clip…") }
        delegate?.replayLastClip()
    }

    fun lockoutCurrent() {
        _state.update { it.copy(lastAction = "Channel locked out temporarily") }
        delegate?.lockoutCurrentChannel()
    }

    fun pinGps() {
        _state.update { it.copy(lastAction = "GPS bookmark pinned for sync") }
        delegate?.pinGpsBookmark()
    }

    suspend fun calibrateRfiJson(): Pair<Boolean, String> {
        val active = delegate
        return if (active != null) {
            active.calibrateRfiJson()
        } else {
            false to """[{"freq_hz":446048000,"power_db":-53.4}]"""
        }
    }

    fun notifyPermissionsUpdated(context: Context) {
        val intent = Intent(context.applicationContext, RadioForegroundService::class.java).apply {
            action = RadioForegroundService.ACTION_REFRESH_PERMISSIONS
        }
        runCatching { context.applicationContext.startService(intent) }
    }

    fun modulationCode(modulation: String, freqHz: Long): Int = when (modulation.uppercase()) {
        "AM" -> 0
        "WFM", "FM_BROADCAST" -> 2
        "NFM", "FM" -> 1
        else -> if (freqHz in 118_000_000L..137_000_000L) 0 else 1
    }

    fun defaultBandwidthHz(modulation: String, fallbackHz: Int): Int =
        if (fallbackHz > 0) fallbackHz else when (modulation.uppercase()) {
            "WFM", "FM_BROADCAST" -> 200_000
            "AM" -> 25_000
            else -> 12_500
        }
}
