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
    private val maxUtteranceMs: Int = 45_000,
    private val minActiveSpeechMs: Long = 150L,
    private val denoiser: AudioDenoiser = PassthroughDenoiser,
    private val vad: VoiceActivityDetector = RmsVadDetector(rmsThreshold)
) {
    private val preRollCapacity = ((sampleRateHz.toLong() * preRollMs) / 1000L).toInt().coerceAtLeast(0)
    private val maxUtteranceSamples = ((sampleRateHz.toLong() * maxUtteranceMs) / 1000L).toInt().coerceAtLeast(1)
    private val preRollRing = ArrayDeque<Float>(preRollCapacity.coerceAtLeast(1))
    private val activeSamples = mutableListOf<Float>()
    private var inSpeech = false
    private var silentSamples = 0
    private var activeSpeechSamples = 0
    private val hangoverSamples = ((sampleRateHz.toLong() * hangoverMs) / 1000L).toInt().coerceAtLeast(1)

    val activeDenoiserBackend: String get() = denoiser.backendName
    val activeVadBackend: String get() = vad.backendName

    fun reset() {
        preRollRing.clear()
        activeSamples.clear()
        inSpeech = false
        silentSamples = 0
        activeSpeechSamples = 0
    }

    fun denoiseFrame(frame: FloatArray): FloatArray = denoiser.denoise(frame)

    fun isSpeechProbability(frame: FloatArray): Float = vad.speechProbability(frame)

    private fun finalizeUtterance(): GatedUtterance? {
        val pcm = activeSamples.toFloatArray()
        val speechMs = (activeSpeechSamples * 1000L) / sampleRateHz.coerceAtLeast(1)
        activeSamples.clear()
        inSpeech = false
        silentSamples = 0
        activeSpeechSamples = 0
        if (pcm.isEmpty() || speechMs < minActiveSpeechMs) return null
        val durationMs = (pcm.size * 1000L) / sampleRateHz.coerceAtLeast(1)
        var sumSq = 0.0
        for (s in pcm) sumSq += s * s
        return GatedUtterance(pcm, sqrt(sumSq / pcm.size).toFloat(), durationMs)
    }

    fun processChunk(rawFrame: FloatArray): GatedUtterance? {
        if (rawFrame.isEmpty()) return null
        val clean = denoiseFrame(rawFrame)
        val speech = isSpeechProbability(clean) >= 0.5f

        if (!inSpeech) {
            if (speech) {
                inSpeech = true
                silentSamples = 0
                activeSpeechSamples = clean.size
                activeSamples.clear()
                activeSamples.addAll(preRollRing)
                preRollRing.clear()
                clean.forEach { activeSamples.add(it) }
                if (activeSamples.size >= maxUtteranceSamples) return finalizeUtterance()
            } else if (preRollCapacity > 0) {
                for (s in clean) {
                    if (preRollRing.size >= preRollCapacity) preRollRing.removeFirst()
                    preRollRing.addLast(s)
                }
            }
            return null
        }

        clean.forEach { activeSamples.add(it) }
        if (activeSamples.size >= maxUtteranceSamples) {
            if (speech) activeSpeechSamples += clean.size
            return finalizeUtterance()
        }
        if (speech) {
            silentSamples = 0
            activeSpeechSamples += clean.size
        } else {
            silentSamples += clean.size
            if (silentSamples >= hangoverSamples) {
                return finalizeUtterance()
            }
        }
        return null
    }
}
