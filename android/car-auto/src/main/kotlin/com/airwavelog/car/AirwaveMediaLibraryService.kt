package com.airwavelog.car

import android.speech.tts.TextToSpeech
import androidx.annotation.OptIn
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaSession
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.util.Locale

/**
 * Android Auto Media3 MediaLibraryService:
 * - Browsable profiles: Home Air/Marine, City Commuter, Desert Explorer.
 * - ForwardingPlayer maps steering-wheel Next -> Skip/Lockout, Previous -> Replay last clip.
 * - Collects [RadioSessionBus.nowPlaying] to keep head-unit Now Playing metadata current.
 * - Enforces an allowlist in onConnect() for trusted Android Auto / SystemUI / companion callers.
 */
@OptIn(UnstableApi::class)
class AirwaveMediaLibraryService : MediaLibraryService() {
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var exoPlayer: ExoPlayer? = null
    private var mediaLibrarySession: MediaLibrarySession? = null
    private var tts: TextToSpeech? = null
    var lastTranscript: String = "Scanning…"
    var onSkipLockout: (() -> Unit)? = null
    var onReplayLast: (() -> Unit)? = null

    override fun onCreate() {
        super.onCreate()
        val attrs = AudioAttributes.Builder()
            .setUsage(C.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)
            .setContentType(C.AUDIO_CONTENT_TYPE_SPEECH)
            .build()

        val base = ExoPlayer.Builder(this)
            .setAudioAttributes(attrs, /* handleAudioFocus = */ true)
            .build()
        exoPlayer = base

        val scannerPlayer = object : ForwardingPlayer(base) {
            override fun getAvailableCommands(): Player.Commands =
                super.getAvailableCommands().buildUpon()
                    .addAll(
                        Player.COMMAND_SEEK_TO_NEXT,
                        Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM,
                        Player.COMMAND_SEEK_TO_PREVIOUS,
                        Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM
                    )
                    .build()

            override fun isCommandAvailable(command: Int): Boolean =
                when (command) {
                    Player.COMMAND_SEEK_TO_NEXT,
                    Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM,
                    Player.COMMAND_SEEK_TO_PREVIOUS,
                    Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM -> true
                    else -> super.isCommandAvailable(command)
                }

            override fun seekToNext() {
                onSkipLockout?.invoke()
                RadioSessionBus.sendCommand(RadioBusCommand.SkipLockout)
            }

            override fun seekToNextMediaItem() {
                onSkipLockout?.invoke()
                RadioSessionBus.sendCommand(RadioBusCommand.SkipLockout)
            }

            override fun seekToPrevious() {
                onReplayLast?.invoke()
                RadioSessionBus.sendCommand(RadioBusCommand.ReplayLast)
            }

            override fun seekToPreviousMediaItem() {
                onReplayLast?.invoke()
                RadioSessionBus.sendCommand(RadioBusCommand.ReplayLast)
            }
        }

        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.UK
            }
        }

        mediaLibrarySession = MediaLibrarySession.Builder(
            this,
            scannerPlayer,
            object : MediaLibrarySession.Callback {
                override fun onConnect(
                    session: MediaSession,
                    controller: MediaSession.ControllerInfo
                ): MediaSession.ConnectionResult {
                    val pkg = controller.packageName
                    val allowed = pkg == packageName ||
                        pkg in ALLOWED_CALLER_PACKAGES ||
                        session.isMediaNotificationController(controller) ||
                        session.isAutoCompanionController(controller) ||
                        session.isAutomotiveController(controller)
                    if (!allowed) {
                        return MediaSession.ConnectionResult.reject()
                    }
                    return MediaSession.ConnectionResult.AcceptedResultBuilder(session).build()
                }

                override fun onGetLibraryRoot(
                    session: MediaLibrarySession,
                    browser: MediaSession.ControllerInfo,
                    params: LibraryParams?
                ): ListenableFuture<LibraryResult<MediaItem>> {
                    val root = MediaItem.Builder()
                        .setMediaId("root")
                        .setMediaMetadata(
                            MediaMetadata.Builder()
                                .setIsBrowsable(true)
                                .setIsPlayable(false)
                                .setTitle("Airwave Log")
                                .build()
                        ).build()
                    return Futures.immediateFuture(LibraryResult.ofItem(root, params))
                }

                override fun onGetChildren(
                    session: MediaLibrarySession,
                    browser: MediaSession.ControllerInfo,
                    parentId: String,
                    page: Int,
                    pageSize: Int,
                    params: LibraryParams?
                ): ListenableFuture<LibraryResult<ImmutableList<MediaItem>>> {
                    val items = if (parentId == "root") {
                        listOf(
                            profileItem("profile:home", "Home Air & Marine", "Airband + Marine Ch 16/67"),
                            profileItem("profile:city", "City Commuter", "Overload guard + digital buzz skip"),
                            profileItem("profile:desert", "Desert Explorer", "PMR446 + CB27 + Close Call hunter")
                        )
                    } else emptyList()
                    return Futures.immediateFuture(
                        LibraryResult.ofItemList(ImmutableList.copyOf(items), params)
                    )
                }

                override fun onSetMediaItems(
                    mediaSession: MediaSession,
                    controller: MediaSession.ControllerInfo,
                    mediaItems: MutableList<MediaItem>,
                    startIndex: Int,
                    startPositionMs: Long
                ): ListenableFuture<MediaSession.MediaItemsWithStartPosition> {
                    val firstId = mediaItems.firstOrNull()?.mediaId.orEmpty()
                    if (firstId.startsWith("profile:")) {
                        val profile = firstId.removePrefix("profile:").uppercase(Locale.US)
                        RadioSessionBus.sendCommand(RadioBusCommand.SetProfile(profile))
                    }
                    return super.onSetMediaItems(mediaSession, controller, mediaItems, startIndex, startPositionMs)
                }
            }
        ).build()

        serviceScope.launch {
            RadioSessionBus.nowPlaying.collect { snap ->
                updateNowPlaying(snap.freqMhz, snap.label, snap.transcript)
            }
        }
    }

    fun updateNowPlaying(freqMhz: Double, label: String, transcript: String) {
        lastTranscript = transcript
        val item = MediaItem.Builder()
            .setMediaId("live:%.4f".format(freqMhz))
            .setMediaMetadata(
                MediaMetadata.Builder()
                    .setTitle("%.3f MHz · %s".format(freqMhz, label))
                    .setArtist(transcript.take(120))
                    .setIsPlayable(true)
                    .setIsBrowsable(false)
                    .build()
            ).build()
        exoPlayer?.setMediaItem(item)
    }

    fun speakTranscriptIfEnabled(text: String, enabled: Boolean) {
        lastTranscript = text
        if (enabled && text.isNotBlank()) {
            tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "airwave-tx")
        }
    }

    private fun profileItem(id: String, title: String, subtitle: String): MediaItem =
        MediaItem.Builder()
            .setMediaId(id)
            .setMediaMetadata(
                MediaMetadata.Builder()
                    .setTitle(title)
                    .setSubtitle(subtitle)
                    .setIsBrowsable(false)
                    .setIsPlayable(true)
                    .build()
            ).build()

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaLibrarySession? =
        mediaLibrarySession

    override fun onDestroy() {
        serviceScope.cancel()
        tts?.shutdown()
        mediaLibrarySession?.release()
        exoPlayer?.release()
        super.onDestroy()
    }

    companion object {
        private val ALLOWED_CALLER_PACKAGES = setOf(
            "com.google.android.projection.gearhead",
            "com.android.systemui",
            "com.google.android.googlequicksearchbox",
            "com.android.car.media",
            "com.google.android.apps.automotive.templates.host",
            "com.google.android.apps.auto.media"
        )
    }
}
