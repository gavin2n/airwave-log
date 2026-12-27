package com.airwavelog.ai

import kotlin.math.sqrt

data class GatedUtterance(
    val pcm16k: FloatArray,
    val rmsEnergy: Float,
    val durationMs: Long
)

/**
 * Software gate combining pluggable [VoiceActivityDetector] + [AudioDenoiser]
 * with 500 ms pre-roll lookback stitching. Defaults to zero-dependency built-in
 * shims; swap in RNNoise / Silero VAD / sherpa-onnx adapters via constructor injection.
 */
class AudioGatePipeline(
    private val sampleRateHz: Int = 16_000,
    private val preRollMs: Int = 500,
    private val rmsThreshold: Float = 0.025f,
    private val hangoverMs: Int = 650,
    private val denoiser: AudioDenoiser = PassthroughDenoiser,
    private val vad: VoiceActivityDetector = RmsVadDetector(rmsThreshold)
) {
    private val preRollCapacity = (sampleRateHz * preRollMs) / 1000
    private val preRollRing = ArrayDeque<Float>(preRollCapacity)
    private val activeSamples = mutableListOf<Float>()
    private var inSpeech = false
    private var silentSamples = 0
    private val hangoverSamples = (sampleRateHz * hangoverMs) / 1000

    val activeDenoiserBackend: String get() = denoiser.backendName
    val activeVadBackend: String get() = vad.backendName

    fun denoiseFrame(frame: FloatArray): FloatArray = denoiser.denoise(frame)

    fun isSpeechProbability(frame: FloatArray): Float = vad.speechProbability(frame)

    fun processChunk(rawFrame: FloatArray): GatedUtterance? {
        val clean = denoiseFrame(rawFrame)
        val speech = isSpeechProbability(clean) >= 0.5f

        if (!inSpeech) {
            if (speech) {
                inSpeech = true
                silentSamples = 0
                activeSamples.clear()
                activeSamples.addAll(preRollRing)
                preRollRing.clear()
                clean.forEach { activeSamples.add(it) }
            } else {
                for (s in clean) {
                    if (preRollRing.size >= preRollCapacity) preRollRing.removeFirst()
                    preRollRing.addLast(s)
                }
            }
            return null
        }

        clean.forEach { activeSamples.add(it) }
        if (speech) {
            silentSamples = 0
        } else {
            silentSamples += clean.size
            if (silentSamples >= hangoverSamples) {
                inSpeech = false
                val pcm = activeSamples.toFloatArray()
                activeSamples.clear()
                val durationMs = (pcm.size * 1000L) / sampleRateHz
                if (durationMs < 350L) return null
                var sumSq = 0.0
                for (s in pcm) sumSq += s * s
                return GatedUtterance(pcm, sqrt(sumSq / pcm.size).toFloat(), durationMs)
            }
        }
        return null
    }
}
