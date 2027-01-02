package com.airwavelog.sync

import android.content.Context
import android.net.wifi.WifiManager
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
    @Volatile var enabled: Boolean = false,
    private val appContext: Context? = null
) {
    companion object {
        const val DEFAULT_MULTICAST_HOST = "239.2.3.1"
        const val DEFAULT_MULTICAST_PORT = 6969
        const val DEFAULT_STALE_SECONDS = 300L

        fun escapeXml(raw: String): String = buildString(raw.length) {
            for (c in raw) {
                when {
                    c == '\r' || c == '\n' || c == '\t' -> append(' ')
                    c.code < 0x20 || c.code == 0x7F -> Unit
                    c == '&' -> append("&amp;")
                    c == '<' -> append("&lt;")
                    c == '>' -> append("&gt;")
                    c == '"' -> append("&quot;")
                    c == '\'' -> append("&apos;")
                    else -> append(c)
                }
            }
        }

        private fun truncateSafe(raw: String, maxLen: Int): String {
            val s = raw.trim()
            if (s.length <= maxLen) return s
            if (maxLen < 4) return s.take(maxLen)
            var end = maxLen - 3
            if (end > 0 && Character.isHighSurrogate(s[end - 1])) end--
            return s.substring(0, end) + "..."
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
            require(lat.isFinite() && lat in -90.0..90.0) { "Invalid latitude: $lat" }
            require(lon.isFinite() && lon in -180.0..180.0) { "Invalid longitude: $lon" }
            val safeAlt = if (altM.isFinite()) altM else 0.0
            val start = runCatching {
                if (observedIso.isNullOrBlank()) Instant.now() else Instant.parse(observedIso)
            }.getOrElse { Instant.now() }
            val clampedStale = staleSeconds.coerceIn(30L, 86_400L)
            val stale = start.plus(clampedStale, ChronoUnit.SECONDS)
            val trackXml = if ((headingDeg != null && headingDeg.isFinite()) || (speedMps != null && speedMps.isFinite())) {
                val course = String.format(Locale.US, "%.1f", if (headingDeg != null && headingDeg.isFinite()) headingDeg else 0.0)
                val speed = String.format(Locale.US, "%.1f", if (speedMps != null && speedMps.isFinite()) speedMps else 0.0)
                "<track course=\"$course\" speed=\"$speed\"/>"
            } else {
                ""
            }
            val safeRemarks = truncateSafe(remarks, 200)
            return "<event version=\"2.0\" uid=\"${escapeXml(uid)}\" type=\"${escapeXml(cotType)}\" " +
                "time=\"$start\" start=\"$start\" stale=\"$stale\" how=\"m-g\">" +
                "<point lat=\"${String.format(Locale.US, "%.6f", lat)}\" " +
                "lon=\"${String.format(Locale.US, "%.6f", lon)}\" " +
                "hae=\"${String.format(Locale.US, "%.1f", safeAlt)}\" ce=\"9999999.0\" le=\"9999999.0\"/>" +
                "<detail><contact callsign=\"${escapeXml(callsign)}\"/>$trackXml" +
                "<remarks>${escapeXml(safeRemarks)}</remarks></detail></event>"
        }
    }

    /** Sends a single CoT XML datagram on the caller's thread (must be off the UI thread). */
    fun sendRawEvent(xml: String): Result<Unit> = runCatching {
        val targetPort = port
        require(targetPort in 1..65535) { "Invalid CoT UDP port: $targetPort" }
        val bytes = xml.toByteArray(Charsets.UTF_8)
        val addr = InetAddress.getByName(host.trim().ifBlank { DEFAULT_MULTICAST_HOST })
        val packet = DatagramPacket(bytes, bytes.size, addr, targetPort)
        if (addr.isMulticastAddress) {
            val wifi = appContext?.applicationContext?.getSystemService(Context.WIFI_SERVICE) as? WifiManager
            val lock = wifi?.createMulticastLock("airwave-cot")?.apply { setReferenceCounted(false) }
            try {
                runCatching { lock?.acquire() }
                MulticastSocket().use { sock ->
                    sock.timeToLive = 4
                    sock.send(packet)
                }
            } finally {
                runCatching { if (lock?.isHeld == true) lock.release() }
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
