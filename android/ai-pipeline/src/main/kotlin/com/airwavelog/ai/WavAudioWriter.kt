package com.airwavelog.ai

import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Writes 16 kHz mono 16-bit PCM WAV clips directly on-device for instant replay,
 * Android Auto playback, and SHA-256 verified upload to the self-hosted Web Hub.
 */
object WavAudioWriter {
    fun writePcm16Wav(dest: File, samples: FloatArray, sampleRateHz: Int = 16_000): File {
        dest.parentFile?.mkdirs()
        val dataSize = samples.size * 2
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("RIFF".toByteArray(Charsets.US_ASCII))
            putInt(36 + dataSize)
            put("WAVE".toByteArray(Charsets.US_ASCII))
            put("fmt ".toByteArray(Charsets.US_ASCII))
            putInt(16) // PCM chunk size
            putShort(1) // AudioFormat PCM
            putShort(1) // Channels = mono
            putInt(sampleRateHz)
            putInt(sampleRateHz * 2) // ByteRate
            putShort(2) // BlockAlign
            putShort(16) // BitsPerSample
            put("data".toByteArray(Charsets.US_ASCII))
            putInt(dataSize)
        }
        val pcmBuf = ByteBuffer.allocate(dataSize).order(ByteOrder.LITTLE_ENDIAN)
        for (s in samples) {
            val clamped = s.coerceIn(-1f, 1f)
            pcmBuf.putShort((clamped * 32767f).toInt().toShort())
        }
        RandomAccessFile(dest, "rw").use { raf ->
            raf.setLength(0L)
            raf.write(header.array())
            raf.write(pcmBuf.array())
        }
        return dest
    }
}
