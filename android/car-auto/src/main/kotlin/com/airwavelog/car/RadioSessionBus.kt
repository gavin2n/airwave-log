package com.airwavelog.car

import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow

data class NowPlayingSnapshot(
    val freqMhz: Double = 156.8,
    val label: String = "Standby",
    val transcript: String = "Scanning…",
    val profile: String = "HOME"
)

sealed interface RadioBusCommand {
    data object SkipLockout : RadioBusCommand
    data object ReplayLast : RadioBusCommand
    data class SetProfile(val profile: String) : RadioBusCommand
}

/**
 * Lightweight in-process event bus connecting [AirwaveMediaLibraryService] (Android Auto)
 * with RadioForegroundService and Compose UI without circular Gradle dependencies.
 */
object RadioSessionBus {
    private val _nowPlaying = MutableStateFlow(NowPlayingSnapshot())
    val nowPlaying: StateFlow<NowPlayingSnapshot> = _nowPlaying.asStateFlow()

    private val _commands = MutableSharedFlow<RadioBusCommand>(extraBufferCapacity = 16)
    val commands: SharedFlow<RadioBusCommand> = _commands.asSharedFlow()

    fun publishNowPlaying(freqMhz: Double, label: String, transcript: String, profile: String = _nowPlaying.value.profile) {
        _nowPlaying.value = NowPlayingSnapshot(freqMhz, label, transcript, profile)
    }

    fun sendCommand(cmd: RadioBusCommand) {
        _commands.tryEmit(cmd)
    }
}
