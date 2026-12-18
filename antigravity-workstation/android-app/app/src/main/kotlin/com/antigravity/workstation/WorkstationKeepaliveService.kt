package com.antigravity.workstation

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit

object WorkstationBridgeState {
    @Volatile
    var bridgeOnline: Boolean = false
    @Volatile
    var desktopOnline: Boolean = false
    @Volatile
    var sessionCount: Int = 0
    @Volatile
    var lastError: String = ""
}

class WorkstationBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val action = intent?.action ?: return
        if (action == Intent.ACTION_BOOT_COMPLETED || action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            runCatching { WorkstationKeepaliveService.start(context) }
        }
    }
}

class WorkstationKeepaliveService : Service() {

    private var scheduler: ScheduledExecutorService? = null
    private var wakeLock: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopPolling()
            releaseWakeLock()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }

        val notif = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIF_ID, notif)
        }
        acquireWakeLock()
        startPolling()
        return START_STICKY
    }

    override fun onDestroy() {
        stopPolling()
        releaseWakeLock()
        super.onDestroy()
    }

    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        runCatching {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "AntigravityWorkstation::Keepalive").apply {
                setReferenceCounted(false)
                acquire(6 * 60 * 60 * 1000L)
            }
        }
    }

    private fun releaseWakeLock() {
        runCatching {
            if (wakeLock?.isHeld == true) wakeLock?.release()
        }
        wakeLock = null
    }

    private fun startPolling() {
        if (scheduler != null) return
        val exec = Executors.newSingleThreadScheduledExecutor()
        scheduler = exec
        exec.scheduleWithFixedDelay({
            probeHealth()
            updateNotification()
        }, 0L, 15L, TimeUnit.SECONDS)
    }

    private fun stopPolling() {
        scheduler?.shutdownNow()
        scheduler = null
    }

    private fun probeHealth() {
        try {
            val conn = (URL("http://127.0.0.1:8796/health").openConnection() as HttpURLConnection).apply {
                connectTimeout = 1500
                readTimeout = 1500
            }
            val code = conn.responseCode
            if (code == 200) {
                val raw = BufferedReader(InputStreamReader(conn.inputStream)).use { it.readText() }
                val json = JSONObject(raw)
                WorkstationBridgeState.bridgeOnline = json.optString("status") == "ok"
                WorkstationBridgeState.desktopOnline = json.optJSONObject("desktop")?.optBoolean("online", false) == true
                WorkstationBridgeState.sessionCount = json.optJSONArray("tmuxSessions")?.length() ?: 0
                WorkstationBridgeState.lastError = ""
            } else {
                WorkstationBridgeState.bridgeOnline = false
                WorkstationBridgeState.lastError = "HTTP $code"
            }
            conn.disconnect()
        } catch (t: Throwable) {
            WorkstationBridgeState.bridgeOnline = false
            WorkstationBridgeState.desktopOnline = false
            WorkstationBridgeState.lastError = t.message ?: "offline"
        }
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Workstation Persistent Link", NotificationManager.IMPORTANCE_LOW)
        )
    }

    private fun buildNotification(): Notification {
        val openTerm = Intent(this, WorkstationActivity::class.java)
            .putExtra(EXTRA_TAB, "terminal")
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val openTermPi = PendingIntent.getActivity(this, 10, openTerm, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        val openDesk = Intent(this, WorkstationActivity::class.java)
            .putExtra(EXTRA_TAB, "desktop")
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val openDeskPi = PendingIntent.getActivity(this, 11, openDesk, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        val stopIntent = Intent(this, WorkstationKeepaliveService::class.java).setAction(ACTION_STOP)
        val stopPi = PendingIntent.getService(this, 12, stopIntent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

        val bridgeStr = if (WorkstationBridgeState.bridgeOnline) "Bridge ON (:8796)" else "Bridge Offline"
        val deskStr = if (WorkstationBridgeState.desktopOnline) "Desktop ON (:8792)" else "Desktop Idle"
        val text = "$bridgeStr • $deskStr • ${WorkstationBridgeState.sessionCount} tmux"

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }
        return builder
            .setSmallIcon(android.R.drawable.ic_menu_compass)
            .setContentTitle("Antigravity Workstation")
            .setContentText(text)
            .setContentIntent(openTermPi)
            .addAction(Notification.Action.Builder(null, "Desktop", openDeskPi).build())
            .addAction(Notification.Action.Builder(null, "Stop", stopPi).build())
            .setOngoing(true)
            .build()
    }

    private fun updateNotification() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_ID, buildNotification())
    }

    companion object {
        const val CHANNEL_ID = "ag_workstation_link"
        const val NOTIF_ID = 8796
        const val ACTION_START = "com.antigravity.workstation.START"
        const val ACTION_STOP = "com.antigravity.workstation.STOP"
        const val EXTRA_TAB = "tab"

        fun start(context: Context) {
            val intent = Intent(context, WorkstationKeepaliveService::class.java).setAction(ACTION_START)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }
    }
}
