package com.airwavelog.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.os.BatteryManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import com.airwavelog.dsp.DualDongleManager

/**
 * Foreground service keeping both RTL2832U receivers, GPS tagging, thermal guard,
 * and opportunistic self-hosted sync alive with screen off or behind navigation apps.
 */
class RadioForegroundService : LifecycleService() {
    private lateinit var dongleManager: DualDongleManager
    @Volatile var batteryTempC: Float = 25f
        private set

    private val thermalReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val tenthsC = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 250) ?: 250
            batteryTempC = tenthsC / 10f
        }
    }

    override fun onCreate() {
        super.onCreate()
        dongleManager = DualDongleManager(this)
        registerReceiver(thermalReceiver, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        ensureChannel()
        val fgsType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            val hasLoc = ContextCompat.checkSelfPermission(
                this,
                android.Manifest.permission.ACCESS_FINE_LOCATION
            ) == PackageManager.PERMISSION_GRANTED ||
                ContextCompat.checkSelfPermission(
                    this,
                    android.Manifest.permission.ACCESS_COARSE_LOCATION
                ) == PackageManager.PERMISSION_GRANTED
            if (hasLoc) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK or ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION
            } else {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
            }
        } else {
            0
        }
        ServiceCompat.startForeground(
            this,
            NOTIFICATION_ID,
            buildNotification("Standby — waiting for RTL2832U or rtl_tcp"),
            fgsType
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        val count = dongleManager.discoverRtlSdrDevices().size
        val status = if (count > 0) "Active — $count RTL2832U detected" else "No USB SDR attached (rtl_tcp ready)"
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTIFICATION_ID, buildNotification(status))
        return START_STICKY
    }

    private fun ensureChannel() {
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Airwave Log Receiver",
            NotificationManager.IMPORTANCE_LOW
        )
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }

    private fun buildNotification(text: String): Notification =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Airwave Log")
            .setContentText(text)
            .setOngoing(true)
            .build()

    override fun onDestroy() {
        runCatching { unregisterReceiver(thermalReceiver) }
        dongleManager.closeAll()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_ID = "airwave_receiver"
        const val NOTIFICATION_ID = 1001
    }
}
