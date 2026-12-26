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

    companion object {
        init {
            System.loadLibrary("airwavelog_jni")
        }
    }
}
