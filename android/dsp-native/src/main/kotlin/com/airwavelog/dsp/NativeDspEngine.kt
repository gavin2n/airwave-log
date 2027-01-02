package com.airwavelog.dsp

import java.io.Closeable
import java.util.concurrent.locks.ReentrantReadWriteLock
import kotlin.concurrent.read
import kotlin.concurrent.write

enum class TunerRole {
    VOICE,
    HUNTER_TELEMETRY
}

class NativeDspEngine : Closeable {
    private val lock = ReentrantReadWriteLock()
    private var handle: Long = nativeCreate()

    fun openFileIq(path: String, loop: Boolean = false): Boolean =
        lock.read { if (handle == 0L) false else nativeOpenFileIq(handle, path, loop) }

    fun openRtlTcp(host: String, port: Int = 1234): Boolean =
        lock.read { if (handle == 0L) false else nativeOpenRtlTcp(handle, host, port) }

    fun configureUsbFd(fd: Int, ppmOffset: Int, role: TunerRole): Boolean =
        lock.read {
            if (handle == 0L) false else nativeConfigureUsbFd(handle, fd, ppmOffset, role == TunerRole.HUNTER_TELEMETRY)
        }

    fun readSpectrumDbfs(centerFreqHz: Long, sampleRateHz: Int = 2_048_000): FloatArray? =
        lock.read { if (handle == 0L) null else nativeReadSpectrumDbfs(handle, centerFreqHz, sampleRateHz) }

    fun isAdcOverloaded(): Boolean =
        lock.read { if (handle == 0L) false else nativeIsAdcOverloaded(handle) }

    fun resetRfiMask() {
        lock.read { if (handle != 0L) nativeResetRfiMask(handle) }
    }

    fun calibrateRfiFrame(spectrumDbfs: FloatArray, centerFreqHz: Long, sampleRateHz: Int = 2_048_000) {
        lock.read {
            if (handle != 0L) nativeCalibrateRfiFrame(handle, spectrumDbfs, centerFreqHz, sampleRateHz)
        }
    }

    fun finalizeRfiMask(): LongArray =
        lock.read { if (handle == 0L) LongArray(0) else nativeFinalizeRfiMask(handle) }

    fun detectCloseCall(spectrumDbfs: FloatArray, centerFreqHz: Long, sampleRateHz: Int = 2_048_000): LongArray =
        lock.read {
            if (handle == 0L) LongArray(0) else nativeDetectCloseCall(handle, spectrumDbfs, centerFreqHz, sampleRateHz)
        }

    fun closeSource() {
        lock.read { if (handle != 0L) nativeCloseSource(handle) }
    }

    fun setCenterFreq(freqHz: Long): Boolean =
        lock.read { if (handle == 0L) false else nativeSetCenterFreq(handle, freqHz) }

    fun setSampleRate(rateHz: Int): Boolean =
        lock.read { if (handle == 0L) false else nativeSetSampleRate(handle, rateHz) }

    fun setGainTenthsDb(gainTenthsDb: Int): Boolean =
        lock.read { if (handle == 0L) false else nativeSetGainTenthsDb(handle, gainTenthsDb) }

    fun setPpmOffset(ppm: Int): Boolean =
        lock.read { if (handle == 0L) false else nativeSetPpmOffset(handle, ppm) }

    fun detectAdsbCallsign(): String? =
        lock.read { if (handle == 0L) null else nativeDetectAdsbCallsign(handle) }

    fun demodulateAudio(
        centerFreqHz: Long,
        targetFreqHz: Long,
        sampleRateHz: Int = 2_048_000,
        modType: Int = 1,
        bandwidthHz: Int = 12_500
    ): FloatArray? = lock.read {
        if (handle == 0L) null
        else nativeDemodulateAudio(handle, centerFreqHz, targetFreqHz, sampleRateHz, modType, bandwidthHz)
    }

    fun classifyGeofence(lat: Double, lon: Double): String = nativeClassifyGeofence(lat, lon)

    override fun close() {
        lock.write {
            if (handle != 0L) {
                val ptr = handle
                handle = 0L
                nativeDestroy(ptr)
            }
        }
    }

    private external fun nativeCreate(): Long
    private external fun nativeDestroy(ptr: Long)
    private external fun nativeOpenFileIq(ptr: Long, path: String, loop: Boolean): Boolean
    private external fun nativeOpenRtlTcp(ptr: Long, host: String, port: Int): Boolean
    private external fun nativeConfigureUsbFd(ptr: Long, fd: Int, ppmOffset: Int, isHunterRole: Boolean): Boolean
    private external fun nativeReadSpectrumDbfs(ptr: Long, centerFreqHz: Long, sampleRateHz: Int): FloatArray?
    private external fun nativeIsAdcOverloaded(ptr: Long): Boolean
    private external fun nativeResetRfiMask(ptr: Long)
    private external fun nativeCalibrateRfiFrame(ptr: Long, spectrumDbfs: FloatArray, centerFreqHz: Long, sampleRateHz: Int)
    private external fun nativeFinalizeRfiMask(ptr: Long): LongArray
    private external fun nativeDetectCloseCall(ptr: Long, spectrumDbfs: FloatArray, centerFreqHz: Long, sampleRateHz: Int): LongArray
    private external fun nativeCloseSource(ptr: Long)
    private external fun nativeSetCenterFreq(ptr: Long, freqHz: Long): Boolean
    private external fun nativeSetSampleRate(ptr: Long, rateHz: Int): Boolean
    private external fun nativeSetGainTenthsDb(ptr: Long, gainTenthsDb: Int): Boolean
    private external fun nativeSetPpmOffset(ptr: Long, ppm: Int): Boolean
    private external fun nativeDetectAdsbCallsign(ptr: Long): String?
    private external fun nativeDemodulateAudio(
        ptr: Long,
        centerFreqHz: Long,
        targetFreqHz: Long,
        sampleRateHz: Int,
        modType: Int,
        bandwidthHz: Int
    ): FloatArray?
    private external fun nativeClassifyGeofence(lat: Double, lon: Double): String

    companion object {
        init {
            System.loadLibrary("airwavelog_jni")
        }
    }
}
