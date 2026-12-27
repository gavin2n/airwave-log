package com.airwavelog.sync

import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.MulticastSocket
import java.time.Instant
import java.time.temporal.ChronoUnit
import java.util.Locale

/**
 * Lightweight, zero-dependency Cursor-on-Target (CoT 2.0) UDP emitter for ATAK.
 *
 * Works completely offline inside a 4x4 alongside the Meshtastic Android 2.8+
 * loopback TAK Server (127.0.0.1:8089), letting Airwave Log plot ADS-B, AIS,
 * APRS, Close Call, and urgent voice hits straight onto the same ATAK map via
 * standard SA multicast (239.2.3.1:6969) or unicast UDP.
 */
class CotPublisher(
    @Volatile var host: String = DEFAULT_MULTICAST_HOST,
    @Volatile var port: Int = DEFAULT_MULTICAST_PORT,
    @Volatile var enabled: Boolean = false
) {
    companion object {
        const val DEFAULT_MULTICAST_HOST = "239.2.3.1"
        const val DEFAULT_MULTICAST_PORT = 6969
        const val DEFAULT_STALE_SECONDS = 300L

        fun escapeXml(raw: String): String = buildString(raw.length) {
            for (c in raw) {
                when (c) {
                    '&' -> append("&amp;")
                    '<' -> append("&lt;")
                    '>' -> append("&gt;")
                    '"' -> append("&quot;")
                    '\'' -> append("&apos;")
                    else -> append(c)
                }
            }
        }

        fun mapCotType(bandOrSource: String, urgency: String = "NORMAL"): String {
            if (urgency.equals("EMERGENCY", ignoreCase = true)) return "b-a-o-tbl"
            return when (bandOrSource.uppercase(Locale.ROOT)) {
                "ADSB", "ADS-B", "ACARS", "VDL2" -> "a-n-A-C-F"
                "AIS" -> "a-n-S"
                "APRS" -> "a-n-G-U-C"
                "TPMS" -> "b-m-p-s-m"
                else -> "b-m-p-s-p-loc"
            }
        }

        fun buildEventXml(
            uid: String,
            cotType: String,
            lat: Double,
            lon: Double,
            altM: Double = 0.0,
            headingDeg: Double? = null,
            speedMps: Double? = null,
            callsign: String,
            remarks: String,
            observedIso: String? = null,
            staleSeconds: Long = DEFAULT_STALE_SECONDS
        ): String {
            val start = runCatching {
                if (observedIso.isNullOrBlank()) Instant.now() else Instant.parse(observedIso)
            }.getOrElse { Instant.now() }
            val clampedStale = staleSeconds.coerceIn(30L, 86_400L)
            val stale = start.plus(clampedStale, ChronoUnit.SECONDS)
            val trackXml = if (headingDeg != null || speedMps != null) {
                val course = String.format(Locale.US, "%.1f", headingDeg ?: 0.0)
                val speed = String.format(Locale.US, "%.1f", speedMps ?: 0.0)
                "<track course=\"$course\" speed=\"$speed\"/>"
            } else {
                ""
            }
            val safeRemarks = remarks.trim().let { if (it.length > 200) it.take(197) + "..." else it }
            return "<event version=\"2.0\" uid=\"${escapeXml(uid)}\" type=\"${escapeXml(cotType)}\" " +
                "time=\"$start\" start=\"$start\" stale=\"$stale\" how=\"m-g\">" +
                "<point lat=\"${String.format(Locale.US, "%.6f", lat)}\" " +
                "lon=\"${String.format(Locale.US, "%.6f", lon)}\" " +
                "hae=\"${String.format(Locale.US, "%.1f", altM)}\" ce=\"9999999.0\" le=\"9999999.0\"/>" +
                "<detail><contact callsign=\"${escapeXml(callsign)}\"/>$trackXml" +
                "<remarks>${escapeXml(safeRemarks)}</remarks></detail></event>"
        }
    }

    /** Sends a single CoT XML datagram on the caller's thread (must be off the UI thread). */
    fun sendRawEvent(xml: String): Result<Unit> = runCatching {
        val bytes = xml.toByteArray(Charsets.UTF_8)
        val addr = InetAddress.getByName(host.trim().ifBlank { DEFAULT_MULTICAST_HOST })
        val packet = DatagramPacket(bytes, bytes.size, addr, port)
        if (addr.isMulticastAddress) {
            MulticastSocket().use { sock ->
                sock.timeToLive = 4
                sock.send(packet)
            }
        } else {
            DatagramSocket().use { sock ->
                sock.send(packet)
            }
        }
    }

    fun publishTransmission(
        clientUuid: String,
        freqHz: Long,
        modulation: String,
        band: String,
        urgency: String,
        transcript: String,
        lat: Double,
        lon: Double,
        altM: Double? = null,
        headingDeg: Double? = null,
        speedMps: Double? = null,
        observedIso: String? = null
    ): Result<Unit> {
        if (!enabled) return Result.success(Unit)
        val freqMhz = String.format(Locale.US, "%.3f", freqHz / 1_000_000.0)
        val callsign = "$freqMhz $band"
        val remarks = "[Airwave $urgency] $freqMhz MHz $modulation" +
            if (transcript.isNotBlank()) " | $transcript" else ""
        val xml = buildEventXml(
            uid = "airwave-tx-$clientUuid",
            cotType = mapCotType(band, urgency),
            lat = lat,
            lon = lon,
            altM = altM ?: 0.0,
            headingDeg = headingDeg,
            speedMps = speedMps,
            callsign = callsign,
            remarks = remarks,
            observedIso = observedIso
        )
        return sendRawEvent(xml)
    }

    fun sendTestPing(lat: Double = 51.5074, lon: Double = -0.1278): Result<Unit> {
        val xml = buildEventXml(
            uid = "airwave-test-ping",
            cotType = "b-m-p-s-p-loc",
            lat = lat,
            lon = lon,
            callsign = "AIRWAVE-LOG",
            remarks = "Airwave Log CoT link check (ATAK multicast/unicast OK)",
            staleSeconds = 120L
        )
        return sendRawEvent(xml)
    }
}
