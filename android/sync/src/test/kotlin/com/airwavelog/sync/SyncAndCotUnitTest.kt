package com.airwavelog.sync

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SyncAndCotUnitTest {
    @Test
    fun cotEscapesXmlAndStripsControlChars() {
        val escaped = CotPublisher.escapeXml("a&b<c>\"d'e\u0000\u0007\n\t!")
        assertEquals("a&amp;b&lt;c&gt;&quot;d&apos;e  !", escaped)
    }

    @Test
    fun cotMapsTypesAndBuildsValidEventXml() {
        assertEquals("b-a-o-tbl", CotPublisher.mapCotType("MARINE", "EMERGENCY"))
        assertEquals("a-n-A-C-F", CotPublisher.mapCotType("ADS-B", "NORMAL"))
        assertEquals("a-n-S", CotPublisher.mapCotType("AIS", "NORMAL"))
        assertEquals("a-n-G-U-C", CotPublisher.mapCotType("APRS", "NORMAL"))
        assertEquals("b-m-p-s-m", CotPublisher.mapCotType("TPMS", "NORMAL"))

        val longRemarks = "R".repeat(250)
        val xml = CotPublisher.buildEventXml(
            uid = "tx-1",
            cotType = CotPublisher.mapCotType("MARINE", "NORMAL"),
            lat = 51.1279,
            lon = 1.3134,
            altM = 12.5,
            headingDeg = 90.0,
            speedMps = 7.5,
            callsign = "156.800 MARINE",
            remarks = longRemarks,
            observedIso = "2026-12-27T12:00:00Z",
            staleSeconds = 120L
        )
        assertTrue(xml.contains("uid=\"tx-1\""))
        assertTrue(xml.contains("lat=\"51.127900\" lon=\"1.313400\""))
        assertTrue(xml.contains("<track course=\"90.0\" speed=\"7.5\"/>"))
        assertTrue(xml.contains("..."))
        assertFalse(xml.contains(longRemarks))
    }

    @Test(expected = IllegalArgumentException::class)
    fun cotRejectsOutOfRangeLatitude() {
        CotPublisher.buildEventXml(
            uid = "bad",
            cotType = "b-m-p-s-p-loc",
            lat = 91.0,
            lon = 0.0,
            callsign = "BAD",
            remarks = "invalid"
        )
    }

    @Test
    fun heltecTxGuardExcludesEu868AndAppliesBlankWindow() {
        val guard = HeltecTxGuard(excludeEu868 = true, excludeUs915 = false, blankWindowMs = 800L)
        assertTrue(guard.isExcludedFrequency(869_525_000L))
        assertFalse(guard.isExcludedFrequency(915_000_000L))
        assertFalse(guard.shouldSuppress(446_093_750L, nowEpochMs = 1_000L))

        guard.notifyLoRaTxBurst(nowEpochMs = 1_000L)
        assertTrue(guard.shouldSuppress(446_093_750L, nowEpochMs = 1_500L))
        assertFalse(guard.shouldSuppress(446_093_750L, nowEpochMs = 1_801L))
    }
}
