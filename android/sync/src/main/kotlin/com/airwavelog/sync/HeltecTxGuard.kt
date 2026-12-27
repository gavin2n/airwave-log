package com.airwavelog.sync

import java.util.concurrent.atomic.AtomicLong

/**
 * Self-exclusion and TX-blanking guard for co-located Heltec V4 Meshtastic nodes
 * (~27-28 dBm GC1109 PA on 868/869 MHz in UK/EU). Prevents Close Call hunters from
 * flooding Room or ATAK whenever your own LoRa node transmits.
 */
class HeltecTxGuard(
    @Volatile var excludeEu868: Boolean = true,
    @Volatile var excludeUs915: Boolean = false,
    @Volatile var blankWindowMs: Long = DEFAULT_BLANK_WINDOW_MS
) {
    private val blankUntilEpochMs = AtomicLong(0L)

    data class FreqRange(val minHz: Long, val maxHz: Long, val label: String)

    companion object {
        const val DEFAULT_BLANK_WINDOW_MS = 1_500L

        // EU/UK SRD 868/869 MHz (includes 869.4-869.65 MHz 500 mW LoRa sub-band + margin)
        val EU_868_LORA = FreqRange(867_800_000L, 870_200_000L, "Heltec V4 EU/UK 868 MHz LoRa")

        // US/AU 915 MHz ISM (optional if travelling outside UK/EU)
        val US_915_LORA = FreqRange(902_000_000L, 928_000_000L, "Heltec V4 US/AU 915 MHz LoRa")
    }

    /** Call when the co-located Heltec V4 reports a TX burst over serial/BLE/TCP. */
    fun notifyLoRaTxBurst(nowEpochMs: Long = System.currentTimeMillis()) {
        val until = nowEpochMs + blankWindowMs.coerceIn(100L, 10_000L)
        blankUntilEpochMs.accumulateAndGet(until) { cur, next -> maxOf(cur, next) }
    }

    fun isBlanked(nowEpochMs: Long = System.currentTimeMillis()): Boolean =
        nowEpochMs < blankUntilEpochMs.get()

    fun isExcludedFrequency(freqHz: Long): Boolean {
        if (excludeEu868 && freqHz in EU_868_LORA.minHz..EU_868_LORA.maxHz) return true
        if (excludeUs915 && freqHz in US_915_LORA.minHz..US_915_LORA.maxHz) return true
        return false
    }

    /** True if a Close Call / unknown-signal event should be suppressed right now. */
    fun shouldSuppress(freqHz: Long, nowEpochMs: Long = System.currentTimeMillis()): Boolean =
        isBlanked(nowEpochMs) || isExcludedFrequency(freqHz)
}
