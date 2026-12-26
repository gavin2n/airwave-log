package com.airwavelog.ai

enum class WhisperModelTier(val filename: String) {
    TINY_MULTILINGUAL("ggml-tiny-q5_1.bin"),
    BASE_MULTILINGUAL("ggml-base-q5_1.bin"),
    SMALL_MULTILINGUAL("ggml-small-q5_1.bin")
}

data class TranscriptResult(
    val text: String,
    val confidence: Float,
    val language: String,
    val modelTier: WhisperModelTier
)

/**
 * Offline whisper.cpp transcription adapter with UK/EU/North Africa band-specific prompt biasing
 * and thermal-guard model downgrading when tablet battery temperature climbs.
 */
class WhisperTranscriber(
    private var preferredTier: WhisperModelTier = WhisperModelTier.BASE_MULTILINGUAL
) {
    fun buildInitialPrompt(band: String, customHint: String = ""): String {
        val base = when (band.uppercase()) {
            "AIRBAND", "HF_VOLMET" ->
                "Mayday, Pan-Pan, QNH, flight level, squawk, London Information, Heathrow, Gatwick, Marrakech, cleared to land."
            "MARINE" ->
                "Mayday, Pan-Pan, Securite, Dover Coastguard, Tarifa Traffic, channel 16, channel 67, vessel, knots, over, out."
            "PMR446" ->
                "PMR446, convoy, radio check, dune, soft sand, recovery, bogged, waypoint, ridge, over, copy."
            "CB27" ->
                "Breaker, road closed, ferry, customs, motorway, convoy, 4x4, piste, channel 19."
            else ->
                "CQ, signal report, five and nine, QTH, CN8, M0, G0, EA7, F4."
        }
        return if (customHint.isBlank()) base else "$base $customHint"
    }

    fun selectTierForBatteryTemp(batteryTempC: Float): WhisperModelTier =
        when {
            batteryTempC >= 46f -> WhisperModelTier.TINY_MULTILINGUAL
            batteryTempC >= 41f && preferredTier == WhisperModelTier.SMALL_MULTILINGUAL ->
                WhisperModelTier.BASE_MULTILINGUAL
            else -> preferredTier
        }

    @Suppress("UNUSED_PARAMETER")
    suspend fun transcribe(
        pcm16k: FloatArray,
        band: String,
        promptHint: String = "",
        batteryTempC: Float = 30f
    ): TranscriptResult {
        val tier = selectTierForBatteryTemp(batteryTempC)
        val prompt = buildInitialPrompt(band, promptHint)
        // Hook point for whisper.cpp JNI bridge once ggml model weights are deployed on device.
        return TranscriptResult(
            text = "",
            confidence = 0f,
            language = "en",
            modelTier = tier
        ).also { _ -> prompt.length }
    }
}
