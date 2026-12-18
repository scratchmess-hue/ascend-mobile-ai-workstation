package com.rfsentinel.bridge;

import android.Manifest;
import android.annotation.SuppressLint;
import android.content.Context;
import android.content.pm.PackageManager;
import android.location.GnssStatus;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.telephony.CellIdentityGsm;
import android.telephony.CellIdentityLte;
import android.telephony.CellIdentityNr;
import android.telephony.CellIdentityWcdma;
import android.telephony.CellInfo;
import android.telephony.CellInfoGsm;
import android.telephony.CellInfoLte;
import android.telephony.CellInfoNr;
import android.telephony.CellInfoWcdma;
import android.telephony.CellSignalStrengthGsm;
import android.telephony.CellSignalStrengthLte;
import android.telephony.CellSignalStrengthNr;
import android.telephony.CellSignalStrengthWcdma;
import android.telephony.ServiceState;
import android.telephony.SignalStrength;
import android.telephony.SubscriptionInfo;
import android.telephony.SubscriptionManager;
import android.telephony.TelephonyCallback;
import android.telephony.TelephonyDisplayInfo;
import android.telephony.TelephonyManager;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicLong;

/**
 * Hardware-level cellular (5G NR / LTE / WCDMA / GSM) + GNSS telemetry collector.
 * Strictly guards permissions, handles Android UNAVAILABLE sentinels, and buffers ring history.
 */
public class TelemetryCollector {
    private static final int MAX_HISTORY = 600;
    private final Context ctx;
    private final TelephonyManager tm;
    private final LocationManager lm;
    private final ConnectivityManager cm;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Executor executor = Executors.newSingleThreadExecutor();
    private final ArrayDeque<String> history = new ArrayDeque<>(MAX_HISTORY);
    private final AtomicLong seq = new AtomicLong(0);

    private volatile Location lastLocation = null;
    private volatile String lastGnssJson = "{\"satellites\":[],\"total\":0,\"used_in_fix\":0}";
    private volatile int overrideNetworkType = 0;
    private volatile String latestSnapshotJson = "{\"ok\":false,\"status\":\"initializing\"}";
    private volatile boolean started = false;

    private Object telephonyCallbackRef = null;
    private GnssStatus.Callback gnssCallback = null;

    private final LocationListener locationListener = new LocationListener() {
        @Override
        public void onLocationChanged(Location loc) {
            if (loc != null) {
                lastLocation = loc;
            }
        }
        @Override public void onStatusChanged(String provider, int status, Bundle extras) {}
        @Override public void onProviderEnabled(String provider) {}
        @Override public void onProviderDisabled(String provider) {}
    };

    private final Runnable pollTask = new Runnable() {
        @Override
        public void run() {
            if (!started) return;
            try {
                refreshNow();
            } catch (Throwable ignored) {}
            mainHandler.postDelayed(this, 1000L);
        }
    };

    public TelemetryCollector(Context context) {
        this.ctx = context.getApplicationContext();
        this.tm = (TelephonyManager) ctx.getSystemService(Context.TELEPHONY_SERVICE);
        this.lm = (LocationManager) ctx.getSystemService(Context.LOCATION_SERVICE);
        this.cm = (ConnectivityManager) ctx.getSystemService(Context.CONNECTIVITY_SERVICE);
    }

    public boolean hasFineLocation() {
        return ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    public boolean hasCoarseLocation() {
        return ctx.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    public boolean hasPhoneState() {
        return ctx.checkSelfPermission(Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED;
    }

    @SuppressLint("MissingPermission")
    public synchronized void start() {
        if (started) return;
        started = true;

        if (lm != null && (hasFineLocation() || hasCoarseLocation())) {
            try {
                if (lm.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
                    lm.requestLocationUpdates(LocationManager.GPS_PROVIDER, 1000L, 0.0f, locationListener, Looper.getMainLooper());
                }
            } catch (Throwable ignored) {}
            try {
                if (lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
                    lm.requestLocationUpdates(LocationManager.NETWORK_PROVIDER, 2000L, 0.0f, locationListener, Looper.getMainLooper());
                }
            } catch (Throwable ignored) {}
            try {
                Location gps = lm.getLastKnownLocation(LocationManager.GPS_PROVIDER);
                Location net = lm.getLastKnownLocation(LocationManager.NETWORK_PROVIDER);
                if (gps != null && (net == null || gps.getTime() >= net.getTime())) {
                    lastLocation = gps;
                } else if (net != null) {
                    lastLocation = net;
                }
            } catch (Throwable ignored) {}
            if (Build.VERSION.SDK_INT >= 24 && hasFineLocation()) {
                try {
                    gnssCallback = new GnssStatus.Callback() {
                        @Override
                        public void onSatelliteStatusChanged(GnssStatus status) {
                            lastGnssJson = serializeGnss(status);
                        }
                    };
                    lm.registerGnssStatusCallback(gnssCallback, mainHandler);
                } catch (Throwable ignored) {}
            }
        }

        if (tm != null && Build.VERSION.SDK_INT >= 31 && hasPhoneState()) {
            try {
                TelephonyCallback cb = new BridgeTelephonyCallback();
                tm.registerTelephonyCallback(executor, cb);
                telephonyCallbackRef = cb;
            } catch (Throwable ignored) {}
        }

        refreshNow();
        mainHandler.postDelayed(pollTask, 1000L);
    }

    public synchronized void stop() {
        started = false;
        mainHandler.removeCallbacks(pollTask);
        if (lm != null) {
            try { lm.removeUpdates(locationListener); } catch (Throwable ignored) {}
            if (Build.VERSION.SDK_INT >= 24 && gnssCallback != null) {
                try { lm.unregisterGnssStatusCallback(gnssCallback); } catch (Throwable ignored) {}
            }
        }
        if (tm != null && Build.VERSION.SDK_INT >= 31 && telephonyCallbackRef instanceof TelephonyCallback) {
            try { tm.unregisterTelephonyCallback((TelephonyCallback) telephonyCallbackRef); } catch (Throwable ignored) {}
        }
        telephonyCallbackRef = null;
        gnssCallback = null;
    }

    @SuppressLint("MissingPermission")
    public String refreshNow() {
        if (tm != null && Build.VERSION.SDK_INT >= 29 && hasFineLocation()) {
            try {
                tm.requestCellInfoUpdate(executor, new TelephonyManager.CellInfoCallback() {
                    @Override
                    public void onCellInfo(List<CellInfo> cellInfo) {
                        // Snapshot builder reads live state synchronously on poll tick
                    }
                });
            } catch (Throwable ignored) {}
        }
        String snap = buildSnapshotJson();
        latestSnapshotJson = snap;
        synchronized (history) {
            if (history.size() >= MAX_HISTORY) {
                history.removeFirst();
            }
            history.addLast(snap);
        }
        return snap;
    }

    public String getLatestSnapshotJson() {
        return latestSnapshotJson;
    }

    public String getHistoryJson(int limit) {
        int cap = Math.max(1, Math.min(limit, MAX_HISTORY));
        List<String> items = new ArrayList<>();
        synchronized (history) {
            int skip = Math.max(0, history.size() - cap);
            int idx = 0;
            for (String s : history) {
                if (idx++ >= skip) items.add(s);
            }
        }
        StringBuilder sb = new StringBuilder();
        sb.append("{\"ok\":true,\"count\":").append(items.size()).append(",\"samples\":[");
        for (int i = 0; i < items.size(); i++) {
            if (i > 0) sb.append(',');
            sb.append(items.get(i));
        }
        sb.append("]}");
        return sb.toString();
    }

    @SuppressLint("MissingPermission")
    private String buildSnapshotJson() {
        long nowMs = System.currentTimeMillis();
        long sNo = seq.incrementAndGet();
        StringBuilder sb = new StringBuilder(2048);
        sb.append('{');
        sb.append("\"ok\":true");
        sb.append(",\"source\":\"android_bridge\"");
        sb.append(",\"seq\":").append(sNo);
        sb.append(",\"timestamp_ms\":").append(nowMs);
        sb.append(",\"device\":{");
        sb.append("\"manufacturer\":").append(js(Build.MANUFACTURER));
        sb.append(",\"model\":").append(js(Build.MODEL));
        sb.append(",\"sdk\":").append(Build.VERSION.SDK_INT);
        sb.append('}');

        sb.append(",\"permissions\":{");
        sb.append("\"fine_location\":").append(hasFineLocation());
        sb.append(",\"coarse_location\":").append(hasCoarseLocation());
        sb.append(",\"read_phone_state\":").append(hasPhoneState());
        sb.append('}');

        // Telephony metadata
        sb.append(",\"telephony\":{");
        if (tm != null) {
            sb.append("\"operator_name\":").append(js(safeStr(tm.getNetworkOperatorName())));
            sb.append(",\"operator_numeric\":").append(js(safeStr(tm.getNetworkOperator())));
            sb.append(",\"sim_operator_name\":").append(js(safeStr(tm.getSimOperatorName())));
            sb.append(",\"sim_operator_numeric\":").append(js(safeStr(tm.getSimOperator())));
            int dataType = 0;
            if (hasPhoneState()) {
                try { dataType = tm.getDataNetworkType(); } catch (Throwable ignored) {}
            }
            sb.append(",\"data_network_type\":").append(dataType);
            sb.append(",\"data_network_label\":").append(js(ratLabel(dataType, overrideNetworkType)));
            sb.append(",\"override_network_type\":").append(overrideNetworkType);
            sb.append(",\"override_network_label\":").append(js(overrideLabel(overrideNetworkType)));
            int modems = 1;
            if (Build.VERSION.SDK_INT >= 30) {
                try { modems = tm.getActiveModemCount(); } catch (Throwable ignored) {}
            }
            sb.append(",\"active_modem_count\":").append(modems);

            // ServiceState
            boolean roaming = false;
            int ssState = -1;
            int duplex = -1;
            int channel = -1;
            boolean isNtn = false;
            int[] bws = null;
            if (hasPhoneState() && hasCoarseLocation()) {
                try {
                    ServiceState ss = tm.getServiceState();
                    if (ss != null) {
                        ssState = ss.getState();
                        roaming = ss.getRoaming();
                        if (Build.VERSION.SDK_INT >= 28) {
                            duplex = ss.getDuplexMode();
                            channel = ss.getChannelNumber();
                            bws = ss.getCellBandwidths();
                        }
                        if (Build.VERSION.SDK_INT >= 35) {
                            try { isNtn = ss.isUsingNonTerrestrialNetwork(); } catch (Throwable ignored) {}
                        }
                    }
                } catch (Throwable ignored) {}
            }
            sb.append(",\"service_state\":").append(ssState);
            sb.append(",\"roaming\":").append(roaming);
            sb.append(",\"duplex_mode\":").append(duplex);
            sb.append(",\"channel_number\":").append(channel);
            sb.append(",\"is_ntn\":").append(isNtn);
            sb.append(",\"cell_bandwidths_khz\":").append(intArrayJson(bws));

            // Multi-SIM subscriptions
            sb.append(",\"subscriptions\":[");
            if (hasPhoneState()) {
                try {
                    SubscriptionManager subMgr = SubscriptionManager.from(ctx);
                    List<SubscriptionInfo> subs = subMgr != null ? subMgr.getActiveSubscriptionInfoList() : null;
                    if (subs != null) {
                        for (int i = 0; i < subs.size(); i++) {
                            SubscriptionInfo si = subs.get(i);
                            if (i > 0) sb.append(',');
                            sb.append('{');
                            sb.append("\"sub_id\":").append(si.getSubscriptionId());
                            sb.append(",\"slot\":").append(si.getSimSlotIndex());
                            sb.append(",\"carrier\":").append(js(si.getCarrierName() != null ? si.getCarrierName().toString() : ""));
                            sb.append(",\"display\":").append(js(si.getDisplayName() != null ? si.getDisplayName().toString() : ""));
                            sb.append('}');
                        }
                    }
                } catch (Throwable ignored) {}
            }
            sb.append(']');
        } else {
            sb.append("\"available\":false");
        }
        sb.append('}');

        // Network capabilities
        sb.append(",\"network\":");
        sb.append(serializeNetwork());

        // Location / GNSS
        sb.append(",\"location\":");
        sb.append(serializeLocation(lastLocation));
        sb.append(",\"gnss\":");
        sb.append(lastGnssJson);

        // Cells (serving + neighbors across active SIMs)
        sb.append(",\"cells\":[");
        if (tm != null && hasFineLocation()) {
            List<CellInfo> allCells = new ArrayList<>();
            try {
                List<CellInfo> primary = tm.getAllCellInfo();
                if (primary != null) allCells.addAll(primary);
            } catch (Throwable ignored) {}
            if (hasPhoneState() && Build.VERSION.SDK_INT >= 24) {
                try {
                    SubscriptionManager subMgr = SubscriptionManager.from(ctx);
                    List<SubscriptionInfo> subs = subMgr != null ? subMgr.getActiveSubscriptionInfoList() : null;
                    if (subs != null && subs.size() > 1) {
                        for (SubscriptionInfo si : subs) {
                            try {
                                TelephonyManager subTm = tm.createForSubscriptionId(si.getSubscriptionId());
                                List<CellInfo> subCells = subTm.getAllCellInfo();
                                if (subCells != null) {
                                    for (CellInfo c : subCells) {
                                        if (!allCells.contains(c)) allCells.add(c);
                                    }
                                }
                            } catch (Throwable ignored) {}
                        }
                    }
                } catch (Throwable ignored) {}
            }
            boolean first = true;
            for (CellInfo ci : allCells) {
                String cJson = serializeCellInfo(ci);
                if (cJson != null) {
                    if (!first) sb.append(',');
                    sb.append(cJson);
                    first = false;
                }
            }
        }
        sb.append(']');
        sb.append('}');
        return sb.toString();
    }

    @SuppressLint("MissingPermission")
    private String serializeNetwork() {
        StringBuilder sb = new StringBuilder();
        sb.append('{');
        boolean connected = false;
        boolean hasCellular = false;
        boolean hasWifi = false;
        int downKbps = -1;
        int upKbps = -1;
        if (cm != null) {
            try {
                Network n = cm.getActiveNetwork();
                if (n != null) {
                    NetworkCapabilities nc = cm.getNetworkCapabilities(n);
                    if (nc != null) {
                        connected = nc.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET);
                        hasCellular = nc.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR);
                        hasWifi = nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI);
                        downKbps = nc.getLinkDownstreamBandwidthKbps();
                        upKbps = nc.getLinkUpstreamBandwidthKbps();
                    }
                }
            } catch (Throwable ignored) {}
        }
        sb.append("\"connected\":").append(connected);
        sb.append(",\"cellular\":").append(hasCellular);
        sb.append(",\"wifi\":").append(hasWifi);
        sb.append(",\"downstream_kbps\":").append(downKbps);
        sb.append(",\"upstream_kbps\":").append(upKbps);
        sb.append('}');
        return sb.toString();
    }

    private String serializeLocation(Location loc) {
        if (loc == null) {
            return "{\"available\":false}";
        }
        StringBuilder sb = new StringBuilder();
        sb.append('{');
        sb.append("\"available\":true");
        sb.append(",\"lat\":").append(loc.getLatitude());
        sb.append(",\"lon\":").append(loc.getLongitude());
        sb.append(",\"altitude_m\":").append(loc.hasAltitude() ? loc.getAltitude() : "null");
        sb.append(",\"accuracy_m\":").append(loc.hasAccuracy() ? loc.getAccuracy() : "null");
        sb.append(",\"speed_mps\":").append(loc.hasSpeed() ? loc.getSpeed() : "null");
        sb.append(",\"bearing_deg\":").append(loc.hasBearing() ? loc.getBearing() : "null");
        if (Build.VERSION.SDK_INT >= 26) {
            sb.append(",\"vertical_accuracy_m\":").append(loc.hasVerticalAccuracy() ? loc.getVerticalAccuracyMeters() : "null");
            sb.append(",\"speed_accuracy_mps\":").append(loc.hasSpeedAccuracy() ? loc.getSpeedAccuracyMetersPerSecond() : "null");
        }
        sb.append(",\"provider\":").append(js(safeStr(loc.getProvider())));
        sb.append(",\"fix_time_ms\":").append(loc.getTime());
        sb.append('}');
        return sb.toString();
    }

    private String serializeGnss(GnssStatus status) {
        if (status == null) return "{\"satellites\":[],\"total\":0,\"used_in_fix\":0}";
        int total = status.getSatelliteCount();
        int used = 0;
        StringBuilder sats = new StringBuilder();
        sats.append('[');
        int cap = Math.min(total, 64);
        for (int i = 0; i < cap; i++) {
            boolean u = status.usedInFix(i);
            if (u) used++;
            if (i > 0) sats.append(',');
            sats.append('{');
            sats.append("\"svid\":").append(status.getSvid(i));
            sats.append(",\"constellation\":").append(js(constellationName(status.getConstellationType(i))));
            sats.append(",\"cn0_dbhz\":").append(status.getCn0DbHz(i));
            sats.append(",\"elevation_deg\":").append(status.getElevationDegrees(i));
            sats.append(",\"azimuth_deg\":").append(status.getAzimuthDegrees(i));
            sats.append(",\"used_in_fix\":").append(u);
            if (Build.VERSION.SDK_INT >= 26) {
                float cf = status.getCarrierFrequencyHz(i);
                sats.append(",\"carrier_freq_hz\":").append(cf > 0 ? cf : "null");
            }
            sats.append('}');
        }
        sats.append(']');
        return "{\"total\":" + total + ",\"used_in_fix\":" + used + ",\"satellites\":" + sats + "}";
    }

    private String serializeCellInfo(CellInfo ci) {
        if (ci == null) return null;
        StringBuilder sb = new StringBuilder(512);
        sb.append('{');
        sb.append("\"registered\":").append(ci.isRegistered());
        int conn = Build.VERSION.SDK_INT >= 28 ? ci.getCellConnectionStatus() : (ci.isRegistered() ? 1 : 0);
        sb.append(",\"connection_status\":").append(js(connStatusLabel(conn)));
        sb.append(",\"timestamp_ms\":").append(Build.VERSION.SDK_INT >= 30 ? ci.getTimestampMillis() : (ci.getTimeStamp() / 1_000_000L));

        if (Build.VERSION.SDK_INT >= 29 && ci instanceof CellInfoNr) {
            CellInfoNr nr = (CellInfoNr) ci;
            CellIdentityNr id = (CellIdentityNr) nr.getCellIdentity();
            CellSignalStrengthNr ss = (CellSignalStrengthNr) nr.getCellSignalStrength();
            sb.append(",\"rat\":\"NR\"");
            sb.append(",\"mcc\":").append(js(safeStr(id.getMccString())));
            sb.append(",\"mnc\":").append(js(safeStr(id.getMncString())));
            long nci = id.getNci();
            sb.append(",\"ci\":").append(numOrNull(nci));
            sb.append(",\"pci\":").append(intOrNull(id.getPci()));
            sb.append(",\"tac\":").append(intOrNull(id.getTac()));
            sb.append(",\"arfcn\":").append(intOrNull(id.getNrarfcn()));
            sb.append(",\"bands\":").append(Build.VERSION.SDK_INT >= 30 ? intArrayJson(id.getBands()) : "[]");
            sb.append(",\"dbm\":").append(intOrNull(ss.getDbm()));
            sb.append(",\"rsrp\":").append(intOrNull(ss.getSsRsrp()));
            sb.append(",\"rsrq\":").append(intOrNull(ss.getSsRsrq()));
            sb.append(",\"sinr\":").append(intOrNull(ss.getSsSinr()));
            sb.append(",\"csi_rsrp\":").append(intOrNull(ss.getCsiRsrp()));
            sb.append(",\"csi_rsrq\":").append(intOrNull(ss.getCsiRsrq()));
            sb.append(",\"csi_sinr\":").append(intOrNull(ss.getCsiSinr()));
            if (Build.VERSION.SDK_INT >= 34) {
                try { sb.append(",\"timing_advance_us\":").append(intOrNull(ss.getTimingAdvanceMicros())); } catch (Throwable ignored) {}
            }
            sb.append(",\"asu\":").append(intOrNull(ss.getAsuLevel()));
            sb.append(",\"level\":").append(intOrNull(ss.getLevel()));
        } else if (ci instanceof CellInfoLte) {
            CellInfoLte lte = (CellInfoLte) ci;
            CellIdentityLte id = lte.getCellIdentity();
            CellSignalStrengthLte ss = lte.getCellSignalStrength();
            sb.append(",\"rat\":\"LTE\"");
            String mcc = Build.VERSION.SDK_INT >= 28 ? safeStr(id.getMccString()) : String.valueOf(id.getMcc());
            String mnc = Build.VERSION.SDK_INT >= 28 ? safeStr(id.getMncString()) : String.valueOf(id.getMnc());
            sb.append(",\"mcc\":").append(js(mcc));
            sb.append(",\"mnc\":").append(js(mnc));
            int eci = id.getCi();
            sb.append(",\"ci\":").append(intOrNull(eci));
            if (eci != CellInfo.UNAVAILABLE && eci >= 0) {
                sb.append(",\"enb_id\":").append(eci >> 8);
                sb.append(",\"sector_id\":").append(eci & 0xFF);
            }
            sb.append(",\"pci\":").append(intOrNull(id.getPci()));
            sb.append(",\"tac\":").append(intOrNull(id.getTac()));
            sb.append(",\"arfcn\":").append(intOrNull(id.getEarfcn()));
            if (Build.VERSION.SDK_INT >= 28) {
                sb.append(",\"bandwidth_khz\":").append(intOrNull(id.getBandwidth()));
            }
            if (Build.VERSION.SDK_INT >= 30) {
                sb.append(",\"bands\":").append(intArrayJson(id.getBands()));
            }
            sb.append(",\"dbm\":").append(intOrNull(ss.getDbm()));
            sb.append(",\"rsrp\":").append(intOrNull(ss.getRsrp()));
            sb.append(",\"rsrq\":").append(intOrNull(ss.getRsrq()));
            if (Build.VERSION.SDK_INT >= 29) {
                sb.append(",\"rssi\":").append(intOrNull(ss.getRssi()));
            }
            sb.append(",\"sinr\":").append(intOrNull(ss.getRssnr()));
            sb.append(",\"cqi\":").append(intOrNull(ss.getCqi()));
            sb.append(",\"timing_advance\":").append(intOrNull(ss.getTimingAdvance()));
            sb.append(",\"asu\":").append(intOrNull(ss.getAsuLevel()));
            sb.append(",\"level\":").append(intOrNull(ss.getLevel()));
        } else if (ci instanceof CellInfoWcdma) {
            CellInfoWcdma w = (CellInfoWcdma) ci;
            CellIdentityWcdma id = w.getCellIdentity();
            CellSignalStrengthWcdma ss = w.getCellSignalStrength();
            sb.append(",\"rat\":\"WCDMA\"");
            String mcc = Build.VERSION.SDK_INT >= 28 ? safeStr(id.getMccString()) : String.valueOf(id.getMcc());
            String mnc = Build.VERSION.SDK_INT >= 28 ? safeStr(id.getMncString()) : String.valueOf(id.getMnc());
            sb.append(",\"mcc\":").append(js(mcc));
            sb.append(",\"mnc\":").append(js(mnc));
            sb.append(",\"ci\":").append(intOrNull(id.getCid()));
            sb.append(",\"pci\":").append(intOrNull(id.getPsc()));
            sb.append(",\"tac\":").append(intOrNull(id.getLac()));
            sb.append(",\"arfcn\":").append(intOrNull(id.getUarfcn()));
            sb.append(",\"dbm\":").append(intOrNull(ss.getDbm()));
            sb.append(",\"rsrp\":").append(intOrNull(ss.getDbm()));
            if (Build.VERSION.SDK_INT >= 30) {
                sb.append(",\"ecno\":").append(intOrNull(ss.getEcNo()));
            }
            sb.append(",\"asu\":").append(intOrNull(ss.getAsuLevel()));
            sb.append(",\"level\":").append(intOrNull(ss.getLevel()));
        } else if (ci instanceof CellInfoGsm) {
            CellInfoGsm g = (CellInfoGsm) ci;
            CellIdentityGsm id = g.getCellIdentity();
            CellSignalStrengthGsm ss = g.getCellSignalStrength();
            sb.append(",\"rat\":\"GSM\"");
            String mcc = Build.VERSION.SDK_INT >= 28 ? safeStr(id.getMccString()) : String.valueOf(id.getMcc());
            String mnc = Build.VERSION.SDK_INT >= 28 ? safeStr(id.getMncString()) : String.valueOf(id.getMnc());
            sb.append(",\"mcc\":").append(js(mcc));
            sb.append(",\"mnc\":").append(js(mnc));
            sb.append(",\"ci\":").append(intOrNull(id.getCid()));
            sb.append(",\"pci\":").append(intOrNull(id.getBsic()));
            sb.append(",\"tac\":").append(intOrNull(id.getLac()));
            sb.append(",\"arfcn\":").append(intOrNull(id.getArfcn()));
            sb.append(",\"dbm\":").append(intOrNull(ss.getDbm()));
            sb.append(",\"rssi\":").append(intOrNull(ss.getDbm()));
            sb.append(",\"timing_advance\":").append(intOrNull(ss.getTimingAdvance()));
            sb.append(",\"asu\":").append(intOrNull(ss.getAsuLevel()));
            sb.append(",\"level\":").append(intOrNull(ss.getLevel()));
        } else {
            return null;
        }
        sb.append('}');
        return sb.toString();
    }

    @SuppressLint("NewApi")
    private class BridgeTelephonyCallback extends TelephonyCallback implements
            TelephonyCallback.DisplayInfoListener,
            TelephonyCallback.CellInfoListener,
            TelephonyCallback.SignalStrengthsListener {
        @Override
        public void onDisplayInfoChanged(TelephonyDisplayInfo info) {
            if (info != null) {
                overrideNetworkType = info.getOverrideNetworkType();
            }
        }
        @Override
        public void onCellInfoChanged(List<CellInfo> cellInfo) {
            // Poll loop captures full state safely on main handler
        }
        @Override
        public void onSignalStrengthsChanged(SignalStrength signalStrength) {
            // Captured via getAllCellInfo()
        }
    }

    private static String intOrNull(int v) {
        return (v == CellInfo.UNAVAILABLE || v == Integer.MIN_VALUE) ? "null" : String.valueOf(v);
    }

    private static String numOrNull(long v) {
        return (v == CellInfo.UNAVAILABLE_LONG || v == CellInfo.UNAVAILABLE) ? "null" : String.valueOf(v);
    }

    private static String intArrayJson(int[] arr) {
        if (arr == null || arr.length == 0) return "[]";
        StringBuilder sb = new StringBuilder("[");
        for (int i = 0; i < arr.length; i++) {
            if (i > 0) sb.append(',');
            sb.append(arr[i]);
        }
        sb.append(']');
        return sb.toString();
    }

    private static String safeStr(String s) {
        return s == null ? "" : s;
    }

    private static String js(String s) {
        if (s == null) return "null";
        StringBuilder sb = new StringBuilder(s.length() + 4);
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"' || c == '\\') sb.append('\\').append(c);
            else if (c == '\n') sb.append("\\n");
            else if (c == '\r') sb.append("\\r");
            else if (c == '\t') sb.append("\\t");
            else if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
            else sb.append(c);
        }
        sb.append('"');
        return sb.toString();
    }

    private static String connStatusLabel(int status) {
        if (status == CellInfo.CONNECTION_PRIMARY_SERVING) return "PRIMARY_SERVING";
        if (status == CellInfo.CONNECTION_SECONDARY_SERVING) return "SECONDARY_SERVING";
        if (status == CellInfo.CONNECTION_NONE) return "NEIGHBOR";
        return "UNKNOWN";
    }

    private static String overrideLabel(int o) {
        switch (o) {
            case TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_NSA: return "5G_NSA";
            case TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_NSA_MMWAVE: return "5G_NSA_MMWAVE";
            case TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_ADVANCED: return "5G_ADVANCED";
            case TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_LTE_CA: return "LTE_CA";
            case TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_LTE_ADVANCED_PRO: return "LTE_ADV_PRO";
            default: return "NONE";
        }
    }

    private static String ratLabel(int type, int override) {
        if (override == TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_NSA) return "5G_NSA";
        if (override == TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_NSA_MMWAVE) return "5G_NSA_MMWAVE";
        if (override == TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_NR_ADVANCED) return "5G_NR_ADV";
        if (type == TelephonyManager.NETWORK_TYPE_NR) return "5G_NR_SA";
        if (type == TelephonyManager.NETWORK_TYPE_LTE) return override == TelephonyDisplayInfo.OVERRIDE_NETWORK_TYPE_LTE_CA ? "LTE_CA" : "LTE";
        if (type == TelephonyManager.NETWORK_TYPE_HSPAP || type == TelephonyManager.NETWORK_TYPE_HSPA || type == TelephonyManager.NETWORK_TYPE_UMTS) return "WCDMA";
        if (type == TelephonyManager.NETWORK_TYPE_EDGE || type == TelephonyManager.NETWORK_TYPE_GPRS || type == TelephonyManager.NETWORK_TYPE_GSM) return "GSM";
        if (type == TelephonyManager.NETWORK_TYPE_IWLAN) return "IWLAN";
        return "UNKNOWN(" + type + ")";
    }

    private static String constellationName(int c) {
        switch (c) {
            case GnssStatus.CONSTELLATION_GPS: return "GPS";
            case GnssStatus.CONSTELLATION_GLONASS: return "GLONASS";
            case GnssStatus.CONSTELLATION_GALILEO: return "GALILEO";
            case GnssStatus.CONSTELLATION_BEIDOU: return "BEIDOU";
            case GnssStatus.CONSTELLATION_QZSS: return "QZSS";
            case GnssStatus.CONSTELLATION_SBAS: return "SBAS";
            case GnssStatus.CONSTELLATION_IRNSS: return "NAVIC";
            default: return "OTHER";
        }
    }
}
