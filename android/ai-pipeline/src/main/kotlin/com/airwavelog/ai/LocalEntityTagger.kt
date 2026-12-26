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

    fun classify(transcript: String): Pair<LocalUrgency, List<String>> {
        val upper = transcript.uppercase()
        val emerg = emergencyTerms.filter { upper.contains(it) }
        if (emerg.isNotEmpty()) return LocalUrgency.EMERGENCY to emerg
        val watch = watchTerms.filter { upper.contains(it) }
        if (watch.isNotEmpty()) return LocalUrgency.WATCH to watch
        return LocalUrgency.NORMAL to emptyList()
    }
}
