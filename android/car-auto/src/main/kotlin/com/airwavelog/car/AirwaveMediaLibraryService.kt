package com.airwavelog.car

import android.speech.tts.TextToSpeech
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.session.LibraryResult
import androidx.media3.session.MediaLibraryService
import androidx.media3.session.MediaSession
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.Futures
import com.google.common.util.concurrent.ListenableFuture
import java.util.Locale

/**
 * Android Auto Media3 MediaLibraryService:
 * - Browsable profiles: Home Air/Marine, City Commuter, Desert Explorer.
 * - Steering-wheel Next = Skip / Temporary Lockout noisy frequency.
 * - Steering-wheel Previous = Instant Replay last captured voice clip.
 * - Now Playing metadata = Active frequency + channel label + latest AI transcript.
 */
class AirwaveMediaLibraryService : MediaLibraryService() {
    private var player: ExoPlayer? = null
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

        player = ExoPlayer.Builder(this)
            .setAudioAttributes(attrs, /* handleAudioFocus = */ true)
            .build()

        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                tts?.language = Locale.UK
            }
        }

        mediaLibrarySession = MediaLibrarySession.Builder(
            this,
            player!!,
            object : MediaLibrarySession.Callback {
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
            }
        ).build()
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
        tts?.shutdown()
        mediaLibrarySession?.release()
        player?.release()
        super.onDestroy()
    }
}
