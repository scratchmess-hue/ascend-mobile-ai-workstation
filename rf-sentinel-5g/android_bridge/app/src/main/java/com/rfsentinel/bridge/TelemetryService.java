package com.rfsentinel.bridge;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Binder;
import android.os.Build;
import android.os.IBinder;

/**
 * Foreground service keeping live cellular + GNSS telemetry running seamlessly in the background
 * while VSCodroid or the RF Sentinel web dashboard consumes http://127.0.0.1:8799/telemetry.
 */
public class TelemetryService extends Service {
    private static final String CHANNEL_ID = "rf_sentinel_bridge";
    private static final int NOTIF_ID = 8799;
    private final IBinder binder = new LocalBinder();
    private TelemetryCollector collector;
    private LocalHttpServer httpServer;

    public class LocalBinder extends Binder {
        public TelemetryService getService() {
            return TelemetryService.this;
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        collector = new TelemetryCollector(this);
        httpServer = new LocalHttpServer(collector);
        createChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && "STOP".equals(intent.getAction())) {
            stopBridge();
            stopSelf();
            return START_NOT_STICKY;
        }
        startForegroundSafe();
        startBridge();
        return START_STICKY;
    }

    public void startBridge() {
        try {
            if (!httpServer.isRunning()) {
                httpServer.start();
            }
            collector.start();
        } catch (Throwable ignored) {}
    }

    public void stopBridge() {
        try { collector.stop(); } catch (Throwable ignored) {}
        try { httpServer.stop(); } catch (Throwable ignored) {}
    }

    public boolean isBridgeRunning() {
        return httpServer != null && httpServer.isRunning();
    }

    public String getLatestSnapshotJson() {
        return collector != null ? collector.getLatestSnapshotJson() : "{}";
    }

    public String refreshNow() {
        return collector != null ? collector.refreshNow() : "{}";
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID,
                    "RF Sentinel Telemetry Bridge",
                    NotificationManager.IMPORTANCE_LOW
            );
            ch.setDescription("Streams live cellular and GNSS telemetry to localhost:8799");
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm != null) nm.createNotificationChannel(ch);
        }
    }

    private void startForegroundSafe() {
        Intent openIntent = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(
                this, 0, openIntent,
                Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0
        );
        Notification.Builder nb = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        Notification notif = nb
                .setContentTitle("RF Sentinel 5G Bridge Active")
                .setContentText("Streaming hardware telemetry on 127.0.0.1:8799")
                .setSmallIcon(android.R.drawable.stat_sys_data_bluetooth)
                .setContentIntent(pi)
                .setOngoing(true)
                .build();

        if (Build.VERSION.SDK_INT >= 29) {
            boolean hasLoc = collector != null && (collector.hasFineLocation() || collector.hasCoarseLocation());
            int fgsType = hasLoc
                    ? (ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION | ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
                    : ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC;
            try {
                startForeground(NOTIF_ID, notif, fgsType);
                return;
            } catch (Throwable ignored) {}
        }
        try {
            startForeground(NOTIF_ID, notif);
        } catch (Throwable ignored) {}
    }

    @Override
    public IBinder onBind(Intent intent) {
        return binder;
    }

    @Override
    public void onDestroy() {
        stopBridge();
        super.onDestroy();
    }
}
