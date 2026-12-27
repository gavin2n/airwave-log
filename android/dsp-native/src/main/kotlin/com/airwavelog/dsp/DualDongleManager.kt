package com.airwavelog.dsp

import android.content.Context
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbDeviceConnection
import android.hardware.usb.UsbManager

data class DongleAssignment(
    val identityKey: String,
    val serial: String?,
    val usbPortPath: String,
    val role: TunerRole,
    val ppmOffset: Int,
    val connection: UsbDeviceConnection
)

/**
 * Enumerates up to two RTL2832U USB-OTG receivers (VID 0x0BDA, PID 0x2838 / 0x2832).
 * Uses EEPROM serial number when unique, automatically falling back to USB hub port path
 * so clone dongles sharing serial "00000001" still receive stable role + PPM bindings.
 */
class DualDongleManager(context: Context) {
    private val usbManager = context.getSystemService(Context.USB_SERVICE) as? UsbManager
    private val active = mutableMapOf<String, DongleAssignment>()

    fun discoverRtlSdrDevices(): List<UsbDevice> {
        val mgr = usbManager ?: return emptyList()
        return mgr.deviceList.values.filter { dev ->
            dev.vendorId == RTL_VENDOR_ID && dev.productId in RTL_PRODUCT_IDS
        }.sortedBy { it.deviceName }
    }

    @Synchronized
    fun openAll(ppmByKey: Map<String, Int> = emptyMap()): List<DongleAssignment> {
        val mgr = usbManager ?: return emptyList()
        val devices = discoverRtlSdrDevices().take(2)
        val serialCounts = mutableMapOf<String, Int>()
        val deviceSerials = devices.map { device ->
            val serial = runCatching { device.serialNumber }.getOrNull()?.takeIf { it.isNotBlank() }
            if (serial != null) serialCounts[serial] = (serialCounts[serial] ?: 0) + 1
            device to serial
        }

        val currentKeys = mutableSetOf<String>()
        deviceSerials.forEachIndexed { idx, (device, serial) ->
            if (!mgr.hasPermission(device)) return@forEachIndexed
            val uniqueSerial = serial?.takeIf { (serialCounts[it] ?: 0) == 1 }
            val identityKey = uniqueSerial ?: "usb:${device.deviceName}"
            currentKeys.add(identityKey)
            val conn = mgr.openDevice(device) ?: return@forEachIndexed
            active.remove(identityKey)?.let { prev -> runCatching { prev.connection.close() } }
            val role = if (idx == 0) TunerRole.VOICE else TunerRole.HUNTER_TELEMETRY
            val ppm = ppmByKey[identityKey] ?: 0
            active[identityKey] = DongleAssignment(
                identityKey = identityKey,
                serial = serial,
                usbPortPath = device.deviceName,
                role = role,
                ppmOffset = ppm,
                connection = conn
            )
        }

        val staleKeys = active.keys.filter { it !in currentKeys }
        staleKeys.forEach { key ->
            active.remove(key)?.let { prev -> runCatching { prev.connection.close() } }
        }
        return active.values.toList()
    }

    @Synchronized
    fun closeAll() {
        active.values.forEach { runCatching { it.connection.close() } }
        active.clear()
    }

    companion object {
        const val RTL_VENDOR_ID = 0x0BDA
        val RTL_PRODUCT_IDS = setOf(0x2838, 0x2832)
    }
}
