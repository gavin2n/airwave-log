package com.airwavelog.ai

enum class LocalUrgency { NORMAL, WATCH, EMERGENCY }

object LocalEntityTagger {
    private val emergencyTerms = listOf(
        "MAYDAY", "PAN-PAN", "PAN PAN", "MEDEVAC", "MAN OVERBOARD",
        "FLASH FLOOD", "ROLLOVER", "EMERGENCY", "FIRE", "DISTRESS"
    )
    private val watchTerms = listOf(
        "SECURITE", "GALE WARNING", "SMALL CRAFT WARNING",
        "ROAD CLOSED", "CONVOY", "BOGGED", "RECOVERY", "SOFT SAND"
    )
    private val emergencyPatterns = emergencyTerms.map { it to Regex("""\b${Regex.escape(it)}\b""") }
    private val watchPatterns = watchTerms.map { it to Regex("""\b${Regex.escape(it)}\b""") }

    fun classify(transcript: String): Pair<LocalUrgency, List<String>> {
        val upper = transcript.uppercase()
        val emerg = emergencyPatterns.filter { it.second.containsMatchIn(upper) }.map { it.first }
        if (emerg.isNotEmpty()) return LocalUrgency.EMERGENCY to emerg
        val watch = watchPatterns.filter { it.second.containsMatchIn(upper) }.map { it.first }
        if (watch.isNotEmpty()) return LocalUrgency.WATCH to watch
        return LocalUrgency.NORMAL to emptyList()
    }
}
