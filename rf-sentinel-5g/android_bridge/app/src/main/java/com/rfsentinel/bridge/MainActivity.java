package com.rfsentinel.bridge;

import android.Manifest;
import android.app.Activity;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;

/**
 * Minimalist, high-contrast RF Telemetry Bridge UI.
 * Grants runtime permissions, manages the background HTTP :8799 telemetry server,
 * and shows live hardware CellInfo (5G NR / LTE) + GNSS fix status on-screen.
 */
public class MainActivity extends Activity {
    private static final int REQ_PERMS = 1001;
    private final Handler uiHandler = new Handler(Looper.getMainLooper());
    private TelemetryService service;
    private boolean bound = false;

    private TextView statusBadge;
    private TextView permSummary;
    private TextView liveTelemetryView;
    private Button toggleBtn;

    private final ServiceConnection conn = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            service = ((TelemetryService.LocalBinder) binder).getService();
            bound = true;
            updateUi();
        }
        @Override
        public void onServiceDisconnected(ComponentName name) {
            bound = false;
            service = null;
        }
    };

    private final Runnable uiTick = new Runnable() {
        @Override
        public void run() {
            updateUi();
            uiHandler.postDelayed(this, 1000L);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildLayout();
        requestMissingPermissions();
        startAndBindService();
    }

    @Override
    protected void onResume() {
        super.onResume();
        uiHandler.post(uiTick);
    }

    @Override
    protected void onPause() {
        super.onPause();
        uiHandler.removeCallbacks(uiTick);
    }

    @Override
    protected void onDestroy() {
        if (bound) {
            try { unbindService(conn); } catch (Throwable ignored) {}
            bound = false;
        }
        super.onDestroy();
    }

    private void buildLayout() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#080D14"));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(36, 48, 36, 48);

        TextView title = new TextView(this);
        title.setText("RF SENTINEL 5G // BRIDGE");
        title.setTextColor(Color.parseColor("#38BDF8"));
        title.setTextSize(20f);
        title.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        root.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("Hardware 5G NR / LTE / GNSS Loopback Telemetry Server (127.0.0.1:8799)");
        subtitle.setTextColor(Color.parseColor("#94A3B8"));
        subtitle.setTextSize(12f);
        subtitle.setPadding(0, 6, 0, 24);
        root.addView(subtitle);

        statusBadge = new TextView(this);
        statusBadge.setText("SERVER: INITIALIZING");
        statusBadge.setTextColor(Color.parseColor("#34D399"));
        statusBadge.setBackgroundColor(Color.parseColor("#0F1A2A"));
        statusBadge.setPadding(24, 18, 24, 18);
        statusBadge.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        root.addView(statusBadge);

        permSummary = new TextView(this);
        permSummary.setTextColor(Color.parseColor("#E2E8F0"));
        permSummary.setBackgroundColor(Color.parseColor("#0F172A"));
        permSummary.setPadding(24, 18, 24, 18);
        permSummary.setTypeface(Typeface.MONOSPACE);
        permSummary.setTextSize(12f);
        LinearLayout.LayoutParams lpPerm = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lpPerm.topMargin = 16;
        root.addView(permSummary, lpPerm);

        LinearLayout btnRow = new LinearLayout(this);
        btnRow.setOrientation(LinearLayout.HORIZONTAL);
        btnRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams lpRow = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lpRow.topMargin = 18;

        Button permBtn = styledButton("Grant Permissions", "#2563EB");
        permBtn.setOnClickListener(v -> requestMissingPermissions());
        btnRow.addView(permBtn, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        toggleBtn = styledButton("Start Bridge", "#059669");
        LinearLayout.LayoutParams lpToggle = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lpToggle.leftMargin = 14;
        toggleBtn.setOnClickListener(v -> {
            if (service != null && service.isBridgeRunning()) {
                service.stopBridge();
            } else {
                startAndBindService();
                if (service != null) service.startBridge();
            }
            updateUi();
        });
        btnRow.addView(toggleBtn, lpToggle);

        Button scanBtn = styledButton("Scan Now", "#0EA5E9");
        LinearLayout.LayoutParams lpScan = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lpScan.leftMargin = 14;
        scanBtn.setOnClickListener(v -> {
            if (service != null) service.refreshNow();
            updateUi();
        });
        btnRow.addView(scanBtn, lpScan);
        root.addView(btnRow, lpRow);

        liveTelemetryView = new TextView(this);
        liveTelemetryView.setTextColor(Color.parseColor("#E2E8F0"));
        liveTelemetryView.setBackgroundColor(Color.parseColor("#0B1220"));
        liveTelemetryView.setPadding(24, 24, 24, 24);
        liveTelemetryView.setTypeface(Typeface.MONOSPACE);
        liveTelemetryView.setTextSize(12f);
        liveTelemetryView.setText("Waiting for hardware telemetry...");
        LinearLayout.LayoutParams lpLive = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lpLive.topMargin = 20;
        root.addView(liveTelemetryView, lpLive);

        scroll.addView(root);
        setContentView(scroll);
    }

    private Button styledButton(String label, String hexColor) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setBackgroundColor(Color.parseColor(hexColor));
        b.setPadding(16, 20, 16, 20);
        return b;
    }

    private void startAndBindService() {
        Intent i = new Intent(this, TelemetryService.class);
        if (Build.VERSION.SDK_INT >= 26) {
            try { startForegroundService(i); } catch (Throwable ignored) { startService(i); }
        } else {
            startService(i);
        }
        bindService(i, conn, Context.BIND_AUTO_CREATE);
    }

    private void requestMissingPermissions() {
        List<String> needed = new ArrayList<>();
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.ACCESS_FINE_LOCATION);
        }
        if (checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.ACCESS_COARSE_LOCATION);
        }
        if (checkSelfPermission(Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.READ_PHONE_STATE);
        }
        if (Build.VERSION.SDK_INT >= 33 &&
                checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) {
            needed.add("android.permission.POST_NOTIFICATIONS");
        }
        if (!needed.isEmpty()) {
            requestPermissions(needed.toArray(new String[0]), REQ_PERMS);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (service != null) {
            service.stopBridge();
            startAndBindService();
            service.startBridge();
            service.refreshNow();
        }
        updateUi();
    }

    private void updateUi() {
        boolean fine = checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
        boolean phone = checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED;
        permSummary.setText("PERMISSIONS:\n"
                + "  ACCESS_FINE_LOCATION : " + (fine ? "GRANTED" : "REQUIRED (Tap Grant Permissions)") + "\n"
                + "  READ_PHONE_STATE     : " + (phone ? "GRANTED" : "REQUIRED (Tap Grant Permissions)"));

        boolean active = bound && service != null && service.isBridgeRunning();
        statusBadge.setText(active
                ? "BRIDGE ONLINE -> http://127.0.0.1:8799/telemetry"
                : "BRIDGE STOPPED");
        statusBadge.setTextColor(Color.parseColor(active ? "#34D399" : "#F87171"));
        toggleBtn.setText(active ? "Stop Bridge" : "Start Bridge");

        if (service != null) {
            try {
                String raw = service.getLatestSnapshotJson();
                JSONObject obj = new JSONObject(raw);
                StringBuilder out = new StringBuilder();
                JSONObject tel = obj.optJSONObject("telephony");
                if (tel != null) {
                    out.append("OPERATOR : ").append(tel.optString("operator_name"))
                       .append(" (").append(tel.optString("operator_numeric")).append(")\n");
                    out.append("NETWORK  : ").append(tel.optString("data_network_label"))
                       .append(" | Modems: ").append(tel.optInt("active_modem_count", 1)).append("\n");
                }
                JSONObject loc = obj.optJSONObject("location");
                JSONObject gnss = obj.optJSONObject("gnss");
                if (loc != null && loc.optBoolean("available", false)) {
                    out.append(String.format("GNSS FIX : %.6f, %.6f (+/- %.1fm) [%s]\n",
                            loc.optDouble("lat"), loc.optDouble("lon"),
                            loc.optDouble("accuracy_m", 0), loc.optString("provider")));
                } else {
                    out.append("GNSS FIX : Acquiring GPS/Network fix...\n");
                }
                if (gnss != null) {
                    out.append("SATS     : ").append(gnss.optInt("used_in_fix", 0))
                       .append(" used / ").append(gnss.optInt("total", 0)).append(" visible\n");
                }
                JSONArray cells = obj.optJSONArray("cells");
                int nCells = cells != null ? cells.length() : 0;
                out.append("\nVISIBLE CELLS (").append(nCells).append("):\n");
                if (cells != null) {
                    for (int i = 0; i < Math.min(nCells, 10); i++) {
                        JSONObject c = cells.getJSONObject(i);
                        out.append(String.format(" [%s] %-5s PCI=%-4s CI=%-10s ARFCN=%-7s RSRP=%s dBm\n",
                                c.optBoolean("registered") ? "*" : " ",
                                c.optString("rat"),
                                c.opt("pci"),
                                c.opt("ci"),
                                c.opt("arfcn"),
                                c.opt("rsrp")));
                    }
                }
                liveTelemetryView.setText(out.toString());
            } catch (Throwable t) {
                liveTelemetryView.setText("Telemetry parse note: " + t.getMessage());
            }
        }
    }
}
