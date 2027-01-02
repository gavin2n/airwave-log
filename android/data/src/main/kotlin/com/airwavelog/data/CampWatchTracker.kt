package com.airwavelog.data

import kotlin.math.roundToInt

data class FollowerObservation(
    val targetId: String,
    val lat: Double,
    val lon: Double,
    val timestampMs: Long
)

data class CampDiffResult(
    val newTargets: Set<String>,
    val goneTargets: Set<String>,
    val recurringTargets: Set<String>
)

/**
 * On-device overland situational awareness helpers inspired by Chasing Your Tail / AntiHunter:
 * - [detectFollowers]: flags any target ID (TPMS wheel ID, radio ID, APRS callsign) seen across
 *   >= minLocations distinct ~500m GPS cells within windowMs.
 * - [diffCampBaseline]: compares current campsite RF/telemetry IDs against a learned baseline.
 */
object CampWatchTracker {
    fun detectFollowers(
        observations: List<FollowerObservation>,
        nowMs: Long,
        windowMs: Long = 2 * 60 * 60 * 1000L,
        minLocations: Int = 3
    ): List<String> {
        val cutoff = nowMs - windowMs
        return observations
            .filter { it.timestampMs >= cutoff }
            .groupBy { it.targetId }
            .filter { (_, items) ->
                val cells = items.map {
                    (it.lat / 0.005).roundToInt() to (it.lon / 0.005).roundToInt()
                }.toSet()
                cells.size >= minLocations
            }
            .keys
            .sorted()
    }

    fun diffCampBaseline(baselineIds: Set<String>, currentIds: Set<String>): CampDiffResult =
        CampDiffResult(
            newTargets = currentIds - baselineIds,
            goneTargets = baselineIds - currentIds,
            recurringTargets = currentIds intersect baselineIds
        )
}
