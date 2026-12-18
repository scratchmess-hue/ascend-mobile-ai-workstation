package com.netacad.ciscoupro;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

/**
 * Settings screen for NetAcad & CiscoU Pro.
 */
public final class SettingsDialog {

    private SettingsDialog() {}

    public static void show(Activity activity, AppSettings settings, WebView activeWebView, Runnable onApply) {
        ScrollView scroll = new ScrollView(activity);
        scroll.setBackgroundColor(Color.parseColor("#0F172A"));
        LinearLayout root = new LinearLayout(activity);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(activity, 14);
        root.setPadding(pad, pad, pad, pad);

        addTitle(activity, root, "Browser & Cisco U / NetAcad PC Mode");
        String[][] vpModes = {
                {AppSettings.VP_DESKTOP_1280, "PC Desktop 1280px (Recommended for Labs)"},
                {AppSettings.VP_DESKTOP_1440, "PC Wide 1440px"},
                {AppSettings.VP_TABLET_1024, "Tablet 1024px"},
                {AppSettings.VP_MOBILE, "Mobile Native"}
        };
        String curVp = settings.getViewportMode();
        for (String[] pair : vpModes) {
            Button b = makeOptionButton(activity, pair[1], pair[0].equals(curVp));
            b.setOnClickListener(v -> {
                settings.setViewportMode(pair[0]);
                onApply.run();
                Toast.makeText(activity, "Mode: " + settings.getViewportLabel(), Toast.LENGTH_SHORT).show();
            });
            root.addView(b);
        }

        addTitle(activity, root, "Text Scale");
        LinearLayout zoomRow = new LinearLayout(activity);
        zoomRow.setOrientation(LinearLayout.HORIZONTAL);
        int curZoom = settings.getTextZoom();
        for (int z : new int[]{90, 100, 110, 125, 140}) {
            Button zb = makeChip(activity, z + "%", z == curZoom);
            zb.setOnClickListener(v -> { settings.setTextZoom(z); onApply.run(); });
            zoomRow.addView(zb);
        }
        root.addView(zoomRow);

        addTitle(activity, root, "Mobile UI & Virtual Mouse");
        Switch mouseSw = makeSwitch(activity, "Show Floating Mouse (LMB/RMB)", settings.isMouseDockVisible());
        mouseSw.setOnCheckedChangeListener((b, c) -> { settings.setMouseDockVisible(c); onApply.run(); });
        root.addView(mouseSw);

        LinearLayout cornerRow = new LinearLayout(activity);
        cornerRow.setOrientation(LinearLayout.HORIZONTAL);
        String curCorner = settings.getMouseDockCorner();
        for (String[] c : new String[][]{{"bottom_right", "Bot-Right"}, {"bottom_left", "Bot-Left"}, {"top_right", "Top-Right"}}) {
            Button cb = makeChip(activity, c[1], c[0].equals(curCorner));
            cb.setOnClickListener(v -> { settings.setMouseDockCorner(c[0]); settings.setMouseDockVisible(true); onApply.run(); });
            cornerRow.addView(cb);
        }
        root.addView(cornerRow);

        Switch quickSw = makeSwitch(activity, "Show Quick Nav Bar", settings.isQuickBarVisible());
        quickSw.setOnCheckedChangeListener((b, c) -> { settings.setQuickBarVisible(c); onApply.run(); });
        root.addView(quickSw);

        addTitle(activity, root, "Screen Orientation");
        LinearLayout oriRow = new LinearLayout(activity);
        oriRow.setOrientation(LinearLayout.HORIZONTAL);
        String curOri = settings.getOrientationMode();
        for (String[] o : new String[][]{{AppSettings.ORIENT_AUTO, "Auto"}, {AppSettings.ORIENT_LANDSCAPE, "Landscape"}, {AppSettings.ORIENT_PORTRAIT, "Portrait"}}) {
            Button ob = makeChip(activity, o[1], o[0].equals(curOri));
            ob.setOnClickListener(v -> { settings.setOrientationMode(o[0]); onApply.run(); });
            oriRow.addView(ob);
        }
        root.addView(oriRow);

        addTitle(activity, root, "Cache & Cookies");
        LinearLayout privRow = new LinearLayout(activity);
        privRow.setOrientation(LinearLayout.HORIZONTAL);
        Button clrCache = makeChip(activity, "Clear Cache", false);
        clrCache.setOnClickListener(v -> { if (activeWebView != null) activeWebView.clearCache(true); Toast.makeText(activity, "Cache cleared", Toast.LENGTH_SHORT).show(); });
        Button clrCook = makeChip(activity, "Reset Cookies", false);
        clrCook.setOnClickListener(v -> {
            CookieManager.getInstance().removeAllCookies(null);
            CookieManager.getInstance().flush();
            WebStorage.getInstance().deleteAllData();
            if (activeWebView != null) activeWebView.reload();
        });
        privRow.addView(clrCache);
        privRow.addView(clrCook);
        root.addView(privRow);

        scroll.addView(root);
        new AlertDialog.Builder(activity)
                .setTitle("NetAcad & CiscoU Settings")
                .setView(scroll)
                .setPositiveButton("Done", (d, w) -> onApply.run())
                .show();
    }

    private static void addTitle(Activity a, LinearLayout p, String t) {
        TextView tv = new TextView(a);
        tv.setText(t);
        tv.setTextColor(Color.parseColor("#22D3EE"));
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        tv.setPadding(0, dp(a, 10), 0, dp(a, 5));
        p.addView(tv);
    }

    private static Switch makeSwitch(Activity a, String label, boolean checked) {
        Switch sw = new Switch(a);
        sw.setText(label);
        sw.setChecked(checked);
        sw.setTextColor(Color.parseColor("#F8FAFC"));
        sw.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        sw.setPadding(0, dp(a, 6), 0, dp(a, 6));
        return sw;
    }

    private static Button makeOptionButton(Activity a, String text, boolean active) {
        Button b = makeChip(a, text, active);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(a, 5);
        b.setLayoutParams(lp);
        b.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        return b;
    }

    private static Button makeChip(Activity a, String text, boolean active) {
        Button b = new Button(a);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        b.setPadding(dp(a, 10), dp(a, 6), dp(a, 10), dp(a, 6));
        b.setMinimumWidth(0); b.setMinWidth(0);
        b.setMinimumHeight(dp(a, 34)); b.setMinHeight(dp(a, 34));
        GradientDrawable gd = new GradientDrawable();
        gd.setCornerRadius(dp(a, 9));
        if (active) { gd.setColor(Color.parseColor("#0284C7")); b.setTextColor(Color.WHITE); }
        else { gd.setColor(Color.parseColor("#1E293B")); gd.setStroke(dp(a, 1), Color.parseColor("#334155")); b.setTextColor(Color.parseColor("#CBD5E1")); }
        b.setBackground(gd);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, 0, dp(a, 5), 0);
        b.setLayoutParams(lp);
        return b;
    }

    private static int dp(Activity a, int v) { return Math.round(v * a.getResources().getDisplayMetrics().density); }
}
