package com.airwavelog.ai

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack

/**
 * Low-latency 16 kHz mono AudioTrack player for live demodulated SDR audio
 * with speech usage attributes so Android Auto/car stereos duck music cleanly.
 */
class LiveAudioPlayer(private val sampleRateHz: Int = 16_000) {
    private var track: AudioTrack? = null
    @Volatile var muted: Boolean = true

    fun start() {
        if (track != null) return
        val minBuf = AudioTrack.getMinBufferSize(
            sampleRateHz,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        ).coerceAtLeast(sampleRateHz / 2)

        val attrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        val format = AudioFormat.Builder()
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setSampleRate(sampleRateHz)
            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
            .build()

        track = AudioTrack.Builder()
            .setAudioAttributes(attrs)
            .setAudioFormat(format)
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(minBuf)
            .build()
            .apply { play() }
    }

    fun writeFloatPcm(samples: FloatArray) {
        if (muted || samples.isEmpty()) return
        val t = track ?: return
        val pcm16 = ShortArray(samples.size) { i ->
            (samples[i].coerceIn(-1f, 1f) * 32767f).toInt().toShort()
        }
        runCatching { t.write(pcm16, 0, pcm16.size) }
    }

    fun stop() {
        track?.let {
            runCatching {
                it.pause()
                it.flush()
                it.release()
            }
        }
        track = null
    }
}
