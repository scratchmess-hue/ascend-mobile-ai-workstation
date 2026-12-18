package com.antigravity.omni.service

import android.app.Notification
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import com.antigravity.omni.feature.platform.notifications.OmniNotificationCenter

/**
 * Resilient Foreground Service (`dataSync|mediaProjection|microphone|specialUse`) keeping
 * parallel coding agents, Ghost Virtual Displays, and Gemini Live voice sessions alive.
 */
class OmniMissionForegroundService : Service() {

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        OmniNotificationCenter(this).ensureChannels()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val statusText = intent?.getStringExtra(EXTRA_STATUS_TEXT) ?: "Autonomous agents active"
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, OmniNotificationCenter.CHANNEL_MISSIONS)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        val notification = builder
            .setSmallIcon(android.R.drawable.ic_menu_manage)
            .setContentTitle("Antigravity Omni Active")
            .setContentText(statusText)
            .setOngoing(true)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC or ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
        return START_STICKY
    }

    companion object {
        const val NOTIFICATION_ID = 7701
        const val EXTRA_STATUS_TEXT = "extra_status_text"
    }
}
