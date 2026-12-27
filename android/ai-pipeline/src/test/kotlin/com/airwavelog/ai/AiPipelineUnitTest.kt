package com.airwavelog.ai

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sin

class AiPipelineUnitTest {
    @Test
    fun localEntityTaggerEnforcesWordBoundaries() {
        val (uNormal, termsNormal) = LocalEntityTagger.classify("Engine backfire reported near misfire camp")
        assertEquals(LocalUrgency.NORMAL, uNormal)
        assertTrue(termsNormal.isEmpty())

        val (uEmerg, termsEmerg) = LocalEntityTagger.classify("Mayday mayday vessel taking water")
        assertEquals(LocalUrgency.EMERGENCY, uEmerg)
        assertTrue(termsEmerg.contains("MAYDAY"))

        val (uWatch, termsWatch) = LocalEntityTagger.classify("Convoy advisory: soft sand ahead")
        assertEquals(LocalUrgency.WATCH, uWatch)
        assertTrue(termsWatch.contains("CONVOY"))
    }

    @Test
    fun audioGateStitchesPreRollAndRejectsShortBlips() {
        val gate = AudioGatePipeline(
            sampleRateHz = 16_000,
            preRollMs = 100,
            rmsThreshold = 0.05f,
            hangoverMs = 100,
            minActiveSpeechMs = 150L
        )
        val quiet = FloatArray(1600) { 0.001f }
        val loud = FloatArray(1600) { i -> (0.4 * sin(2.0 * Math.PI * 440.0 * i / 16_000.0)).toFloat() }

        assertNull(gate.processChunk(quiet))
        // Short 100 ms blip (< 150 ms minimum) followed by 100 ms hangover must be dropped.
        assertNull(gate.processChunk(loud))
        assertNull(gate.processChunk(quiet))

        // Valid 200 ms speech after 100 ms pre-roll emits stitched 400 ms utterance.
        assertNull(gate.processChunk(quiet))
        assertNull(gate.processChunk(loud))
        assertNull(gate.processChunk(loud))
        val emitted = gate.processChunk(quiet)
        assertNotNull(emitted)
        assertEquals(400L, emitted!!.durationMs)
        assertTrue(emitted.rmsEnergy > 0.1f)
    }

    @Test
    fun audioGateFlushesAtMaxUtteranceMsAndResets() {
        val gate = AudioGatePipeline(
            sampleRateHz = 16_000,
            preRollMs = 0,
            rmsThreshold = 0.05f,
            hangoverMs = 200,
            maxUtteranceMs = 200,
            minActiveSpeechMs = 100L
        )
        val loud = FloatArray(1600) { 0.25f }
        assertNull(gate.processChunk(loud))
        val flushed = gate.processChunk(loud)
        assertNotNull(flushed)
        assertEquals(200L, flushed!!.durationMs)

        gate.reset()
        assertNull(gate.processChunk(FloatArray(1600) { 0.0f }))
    }

    @Test
    fun wavAudioWriterProducesValidRiffHeaderAndClampsSamples() {
        val tmp = File.createTempFile("airwave-wav-test", ".wav")
        try {
            val samples = floatArrayOf(-2.0f, -0.5f, 0.0f, 0.5f, 2.0f)
            WavAudioWriter.writePcm16Wav(tmp, samples, 16_000)
            val bytes = tmp.readBytes()
            assertEquals(44 + samples.size * 2, bytes.size)
            assertEquals("RIFF", String(bytes, 0, 4, Charsets.US_ASCII))
            assertEquals("WAVE", String(bytes, 8, 4, Charsets.US_ASCII))
            val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            assertEquals(36 + samples.size * 2, buf.getInt(4))
            assertEquals(16_000, buf.getInt(24))
            assertEquals((-32767).toShort(), buf.getShort(44))
            assertEquals(32767.toShort(), buf.getShort(44 + 8))
        } finally {
            tmp.delete()
        }
    }
}
