package com.airwavelog.ai

import java.io.File
import kotlin.math.sqrt

/**
 * Clean abstraction ports decoupling Airwave Log's Android AI pipeline from concrete
 * native libraries (RNNoise, Silero VAD / sherpa-onnx, Opus, whisper.cpp).
 */

interface AudioDenoiser {
    val backendName: String
    fun denoise(frame: FloatArray): FloatArray
}

interface VoiceActivityDetector {
    val backendName: String
    fun speechProbability(frame: FloatArray): Float
}

interface AudioEncoder {
    val backendName: String
    val fileExtension: String
    val mimeType: String
    fun encode(dest: File, samples: FloatArray, sampleRateHz: Int = 16_000): File
}

interface SpeechToTextEngine {
    val backendName: String
    suspend fun transcribe(
        pcm16k: FloatArray,
        initialPrompt: String,
        modelTier: WhisperModelTier
    ): TranscriptResult
}

// ---- Default zero-dependency built-in shims ----

object PassthroughDenoiser : AudioDenoiser {
    override val backendName: String = "passthrough"
    override fun denoise(frame: FloatArray): FloatArray = frame
}

class RmsVadDetector(
    private val rmsThreshold: Float = 0.025f
) : VoiceActivityDetector {
    override val backendName: String = "rms"
    override fun speechProbability(frame: FloatArray): Float {
        if (frame.isEmpty()) return 0f
        var sumSq = 0.0
        for (s in frame) sumSq += s * s
        val rms = sqrt(sumSq / frame.size).toFloat()
        return (rms / (rmsThreshold * 2f)).coerceIn(0f, 1f)
    }
}

object Pcm16WavEncoder : AudioEncoder {
    override val backendName: String = "pcm16_wav"
    override val fileExtension: String = "wav"
    override val mimeType: String = "audio/wav"
    override fun encode(dest: File, samples: FloatArray, sampleRateHz: Int): File =
        WavAudioWriter.writePcm16Wav(dest, samples, sampleRateHz)
}

object NoOpSttEngine : SpeechToTextEngine {
    override val backendName: String = "none"
    override suspend fun transcribe(
        pcm16k: FloatArray,
        initialPrompt: String,
        modelTier: WhisperModelTier
    ): TranscriptResult = TranscriptResult(
        text = "",
        confidence = 0f,
        language = "en",
        modelTier = modelTier
    )
}
