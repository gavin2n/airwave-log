package com.airwavelog.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.airwavelog.ai.WavAudioWriter
import com.airwavelog.data.RfiMaskEntity
import com.airwavelog.data.TransmissionEntity
import com.airwavelog.dsp.NativeDspEngine
import com.airwavelog.sync.AirwaveSyncApi
import com.airwavelog.sync.CotPublisher
import com.airwavelog.sync.HeltecTxGuard
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.time.Instant
import java.util.UUID
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import kotlin.math.sin

/**
 * Layer 2 Android Emulator instrumented E2E test suite.
 *
 * Exercises:
 *   1. Real Compose UI navigation, Room preset seeding (48 UK/EU/N.Africa channels),
 *      Lock/Unlock persistence, Car Dash HOLD/RESUME controls, and Sync tab local
 *      WAV clip logging + RFI calibration storage.
 *   2. Live Emulator host-bridge (10.0.2.2) integration against Virtual Dual RTL2832U
 *      (KLM1023 ADS-B decode via JNI -> C++20 dsp-core) and self-hosted FastAPI server
 *      (batch metadata + RFI mask + SHA-256 WAV audio upload).
 *
 * Pass `-Pandroid.testInstrumentationRunnerArguments.airwave_live_e2e=true` to require
 * live host bridges (used by `tools/run_emulator_e2e.sh` and CI `android-e2e`).
 */
@RunWith(AndroidJUnit4::class)
class AirwaveEmulatorE2ETest {

    @get:Rule
    val composeRule = createAndroidComposeRule<MainActivity>()

    private fun isTcpOpen(host: String, port: Int, timeoutMs: Int = 1500): Boolean =
        runCatching {
            Socket().use { s ->
                s.connect(InetSocketAddress(host, port), timeoutMs)
            }
            true
        }.getOrDefault(false)

    @Test
    fun uiNavigationPresetsCarDashAndSyncQueue() {
        // 1. Verify geofence header rendered via C++20 JNI bridge
        composeRule.waitUntil(timeoutMillis = 10_000) {
            composeRule.onAllNodesWithText("Airwave Log ·", substring = true)
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onNodeWithText("Airwave Log ·", substring = true).assertIsDisplayed()

        // 2. Presets tab: verify 48 bundled UK/EU/N.Africa presets seeded into Room + Lock/Unlock roundtrip
        composeRule.onNodeWithText("Presets").performClick()
        composeRule.waitUntil(timeoutMillis = 15_000) {
            composeRule.onAllNodesWithText("UK / EU / North Africa Presets (48)", substring = true)
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onNodeWithText("UK / EU / North Africa Presets (48)", substring = true).assertIsDisplayed()

        composeRule.onAllNodesWithText("Lock").onFirst().performClick()
        composeRule.waitUntil(timeoutMillis = 5_000) {
            composeRule.onAllNodesWithText("Unlock").fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onAllNodesWithText("Unlock").onFirst().performClick()
        composeRule.waitUntil(timeoutMillis = 5_000) {
            composeRule.onAllNodesWithText("Unlock").fetchSemanticsNodes().isEmpty()
        }

        // 3. Car Dash tab: HOLD -> HOLDING/RESUME -> RESUME -> SCANNING
        composeRule.onNodeWithText("Car Dash").performClick()
        composeRule.onNode(hasText("SCANNING", substring = true)).assertIsDisplayed()
        composeRule.onNodeWithText("HOLD").performClick()
        composeRule.waitUntil(timeoutMillis = 5_000) {
            composeRule.onAllNodesWithText("HOLDING", substring = true)
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onNodeWithText("RESUME").performClick()
        composeRule.waitUntil(timeoutMillis = 5_000) {
            composeRule.onAllNodesWithText("SCANNING", substring = true)
                .fetchSemanticsNodes().isNotEmpty()
        }

        // 4. Sync tab: Log Sample Tx (writes real WAV clip to app filesDir + Room) & Calibrate RFI
        composeRule.onNodeWithText("Sync").performClick()
        composeRule.waitUntil(timeoutMillis = 5_000) {
            composeRule.onAllNodesWithText("Pending Queue:", substring = true)
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onNodeWithText("Log Sample Tx").performClick()
        composeRule.waitUntil(timeoutMillis = 10_000) {
            composeRule.onAllNodesWithText("Logged sample tx + WAV clip to Room", substring = true)
                .fetchSemanticsNodes().isNotEmpty()
        }
        composeRule.onNodeWithText("Calibrate RFI").performClick()
        composeRule.waitUntil(timeoutMillis = 10_000) {
            composeRule.onAllNodesWithText("RFI", substring = true)
                .fetchSemanticsNodes().size >= 2
        }
    }

    @Test
    fun liveEmulatorDualRtlAdsbAndServerSync() {
        val args = InstrumentationRegistry.getArguments()
        val requireLive = args.getString("airwave_live_e2e") == "true"
        val host = args.getString("airwave_host") ?: "10.0.2.2"
        val rtlPort = args.getString("airwave_rtl_port2")?.toIntOrNull() ?: 1235
        val serverPort = args.getString("airwave_server_port")?.toIntOrNull() ?: 8765

        val rtlUp = isTcpOpen(host, rtlPort)
        val serverUp = isTcpOpen(host, serverPort)
        if (!requireLive) {
            assumeTrue("Host virtual rtl_tcp ($host:$rtlPort) or server ($host:$serverPort) not reachable", rtlUp && serverUp)
        } else {
            assertTrue("Expected virtual rtl_tcp reachable at $host:$rtlPort", rtlUp)
            assertTrue("Expected Airwave server reachable at $host:$serverPort", serverUp)
        }

        // 1. JNI -> C++20 rtl_tcp -> 1090 MHz ADS-B decode from host Virtual Stick #2
        var decodedCallsign: String? = null
        var attempts = 0
        NativeDspEngine().use { dsp ->
            assertTrue("Failed to open rtl_tcp at $host:$rtlPort", dsp.openRtlTcp(host, rtlPort))
            assertTrue("Failed to set 2 MSPS sample rate", dsp.setSampleRate(2_000_000))
            assertTrue("Failed to tune 1090 MHz", dsp.setCenterFreq(1_090_000_000L))
            // Drain any pre-retune 446.1 MHz blocks buffered in the emulator 10.0.2.2 NAT socket.
            val deadlineMs = System.currentTimeMillis() + 8_000L
            while (attempts < 150 && System.currentTimeMillis() < deadlineMs) {
                attempts++
                val hit = dsp.detectAdsbCallsign()
                if (!hit.isNullOrBlank() && hit.contains("KLM1023")) {
                    decodedCallsign = hit
                    break
                }
            }
            dsp.closeSource()
        }
        assertNotNull(
            "Expected KLM1023 ADS-B decode from virtual rtl_tcp at $host:$rtlPort after $attempts blocks",
            decodedCallsign
        )

        // 2. Write real PCM16 WAV clip and push Transmission + RFI mask + WAV via AirwaveSyncApi
        val ctx = InstrumentationRegistry.getInstrumentation().targetContext
        val clientUuid = "avd-e2e-${UUID.randomUUID().toString().take(12)}"
        val nowIso = Instant.now().toString()
        val wavFile = File(ctx.filesDir, "audio/${clientUuid}_denoised.wav")
        val samples = FloatArray(16_000) { i ->
            val t = i / 16_000.0
            (0.35 * sin(2.0 * Math.PI * 880.0 * t)).toFloat()
        }
        WavAudioWriter.writePcm16Wav(wavFile, samples, 16_000)
        assertTrue("WAV file should be non-empty", wavFile.length() > 1000L)

        val api = AirwaveSyncApi("http://$host:$serverPort")
        val batchRes = api.pushBatch(
            deviceId = "android-emulator-e2e",
            deviceName = "Android AVD E2E",
            deviceModel = android.os.Build.MODEL ?: "Emulator",
            transmissions = listOf(
                TransmissionEntity(
                    clientUuid = clientUuid,
                    tripId = "trip-avd-e2e",
                    threadId = "thr-avd-e2e",
                    startedUtc = nowIso,
                    endedUtc = nowIso,
                    durationMs = 1000L,
                    freqHz = 156_800_000L,
                    modulation = "NFM",
                    bandwidthHz = 12_500,
                    channelLabel = "AVD E2E Marine Ch 16",
                    band = "MARINE",
                    mode = "HOME",
                    tunerId = "RTL_TCP_AVD",
                    rssiDb = -49.5,
                    snrDb = 26.0,
                    lat = 51.1279,
                    lon = 1.3134,
                    altM = 12.0,
                    headingDeg = 90.0,
                    speedMps = 0.0,
                    gpsAccuracyM = 3.0,
                    transcript = "Android Emulator E2E verified ADS-B $decodedCallsign and synced WAV audio.",
                    denoisedAudioPath = wavFile.absolutePath
                )
            ),
            telemetry = emptyList(),
            tracks = emptyList(),
            rfiMasks = listOf(
                RfiMaskEntity(
                    vehicleName = "AVD E2E Bench",
                    calibratedUtc = nowIso,
                    binsJson = """[{"freq_hz":446048000,"power_db":-53.0}]"""
                )
            )
        )
        assertTrue("Expected server to accept 1 transmission", batchRes.accepted == 1)
        assertTrue("Expected server to request audio upload for $clientUuid", batchRes.missingAudioUuids.contains(clientUuid))
        assertTrue("Expected WAV upload to succeed", api.uploadAudio(clientUuid, "denoised", wavFile))

        val status = api.checkStatus()
        assertTrue("Expected server transmissionCount >= 1", status.transmissionCount >= 1)
    }

    @Test
    fun atakCotUdpAndHeltecTxGuard() {
        // 1. Heltec V4 868/869 MHz self-exclusion & TX blanking guard
        val guard = HeltecTxGuard(excludeEu868 = true, excludeUs915 = false, blankWindowMs = 800L)
        assertTrue("Expected EU/UK 869.525 MHz LoRa excluded", guard.shouldSuppress(869_525_000L, nowEpochMs = 10_000L))
        assertFalse("Expected PMR446 allowed outside blanking window", guard.shouldSuppress(446_006_250L, nowEpochMs = 10_000L))
        guard.notifyLoRaTxBurst(nowEpochMs = 10_000L)
        assertTrue("Expected PMR446 suppressed during TX blanking window", guard.shouldSuppress(446_006_250L, nowEpochMs = 10_400L))
        assertFalse("Expected PMR446 allowed after TX blanking expires", guard.shouldSuppress(446_006_250L, nowEpochMs = 11_000L))

        // 2. Real loopback UDP listener inside Android Emulator acting as ATAK receiver
        DatagramSocket(0, InetAddress.getByName("127.0.0.1")).use { udp ->
            udp.soTimeout = 5_000
            val listenPort = udp.localPort

            val receivedFuture = CompletableFuture.supplyAsync {
                val buf = ByteArray(4096)
                val pkt = DatagramPacket(buf, buf.size)
                udp.receive(pkt)
                String(pkt.data, 0, pkt.length, Charsets.UTF_8)
            }

            // Exercise the real Compose Sync tab ATAK controls -> CoT Ping button
            composeRule.onNodeWithText("Sync").performClick()
            composeRule.onNodeWithText("CoT Host / Multicast")
                .performScrollTo()
                .performTextReplacement("127.0.0.1")
            composeRule.onNodeWithText("Port")
                .performScrollTo()
                .performTextReplacement(listenPort.toString())
            composeRule.onNodeWithText("Save CoT").performScrollTo().performClick()
            composeRule.onNodeWithText("CoT Ping").performScrollTo().performClick()

            composeRule.waitUntil(timeoutMillis = 8_000) {
                composeRule.onAllNodesWithText("Sent CoT test ping to 127.0.0.1:$listenPort.", substring = true)
                    .fetchSemanticsNodes().isNotEmpty()
            }

            val pingXml = receivedFuture.get(5, TimeUnit.SECONDS)
            assertTrue("Expected airwave-test-ping UID in $pingXml", pingXml.contains("uid=\"airwave-test-ping\""))
            assertTrue("Expected AIRWAVE-LOG callsign in $pingXml", pingXml.contains("callsign=\"AIRWAVE-LOG\""))

            // 3. Verify CotPublisher EMERGENCY & ADS-B track formatting + XML escaping
            val pub = CotPublisher(host = "127.0.0.1", port = listenPort, enabled = true)
            val emergFuture = CompletableFuture.supplyAsync {
                val buf = ByteArray(4096)
                val pkt = DatagramPacket(buf, buf.size)
                udp.receive(pkt)
                String(pkt.data, 0, pkt.length, Charsets.UTF_8)
            }
            val pubRes = pub.publishTransmission(
                clientUuid = "avd-emerg-1",
                freqHz = 156_800_000L,
                modulation = "NFM",
                band = "MARINE",
                urgency = "EMERGENCY",
                transcript = "MAYDAY <test> & \"quote\"",
                lat = 51.1234,
                lon = 1.3210,
                altM = 5.0,
                headingDeg = 180.0,
                speedMps = 6.5
            )
            assertTrue("Expected UDP CoT send success", pubRes.isSuccess)
            val emergXml = emergFuture.get(5, TimeUnit.SECONDS)
            assertTrue("Expected EMERGENCY type b-a-o-tbl in $emergXml", emergXml.contains("type=\"b-a-o-tbl\""))
            assertTrue("Expected track element in $emergXml", emergXml.contains("<track course=\"180.0\" speed=\"6.5\"/>"))
            assertTrue("Expected XML escaping in $emergXml", emergXml.contains("&lt;test&gt; &amp; &quot;quote&quot;"))
            assertEquals("a-n-A-C-F", CotPublisher.mapCotType("ADSB", "NORMAL"))
            assertEquals("a-n-S", CotPublisher.mapCotType("AIS", "NORMAL"))
        }
    }
}
