package com.airwavelog.dsp

import java.io.Closeable

enum class TunerRole {
    VOICE,
    HUNTER_TELEMETRY
}

class NativeDspEngine : Closeable {
    private var handle: Long = nativeCreate()

    fun openFileIq(path: String, loop: Boolean = false): Boolean =
        nativeOpenFileIq(handle, path, loop)

    fun openRtlTcp(host: String, port: Int = 1234): Boolean =
        nativeOpenRtlTcp(handle, host, port)

    fun configureUsbFd(fd: Int, ppmOffset: Int, role: TunerRole): Boolean =
        nativeConfigureUsbFd(handle, fd, ppmOffset, role == TunerRole.HUNTER_TELEMETRY)

    fun readSpectrumDbfs(centerFreqHz: Long, sampleRateHz: Int = 2_048_000): FloatArray? =
        nativeReadSpectrumDbfs(handle, centerFreqHz, sampleRateHz)

    fun isAdcOverloaded(): Boolean = nativeIsAdcOverloaded(handle)

    fun resetRfiMask() = nativeResetRfiMask(handle)

    fun calibrateRfiFrame(spectrumDbfs: FloatArray, centerFreqHz: Long, sampleRateHz: Int = 2_048_000) =
        nativeCalibrateRfiFrame(handle, spectrumDbfs, centerFreqHz, sampleRateHz)

    fun finalizeRfiMask(): LongArray = nativeFinalizeRfiMask(handle)

    fun detectCloseCall(spectrumDbfs: FloatArray, centerFreqHz: Long, sampleRateHz: Int = 2_048_000): LongArray =
        nativeDetectCloseCall(handle, spectrumDbfs, centerFreqHz, sampleRateHz)

    override fun close() {
        if (handle != 0L) {
            nativeDestroy(handle)
            handle = 0L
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

    companion object {
        init {
            System.loadLibrary("airwavelog_jni")
        }
    }
}
