package com.cloudskills.labstudio;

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
 * Mobile-ready Settings dialog for Cloud Skills Lab Studio:
 * PC Desktop Viewport modes, Text Zoom, Mouse Dock, Quick Bar, Orientation, Cache/Cookies.
 */
public final class SettingsDialog {

    private SettingsDialog() {}

    public static void show(
            Activity activity,
            AppSettings settings,
            WebView activeWebView,
            Runnable onApply) {
        ScrollView scroll = new ScrollView(activity);
        scroll.setBackgroundColor(Color.parseColor("#0F172A"));

        LinearLayout root = new LinearLayout(activity);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(activity, 14);
        root.setPadding(pad, pad, pad, pad);

        // 1. Browser Viewport / PC Mode
        addSectionTitle(activity, root, "Browser & Qwiklabs PC Mode");
        String[][] vpModes = {
                {AppSettings.VP_DESKTOP_1280, "PC Desktop 1280px (Recommended for Labs)"},
                {AppSettings.VP_DESKTOP_1440, "PC Wide 1440px (Side-by-Side Panels)"},
                {AppSettings.VP_TABLET_1024, "Tablet 1024px"},
                {AppSettings.VP_MOBILE, "Mobile Native (Compact)"}
        };
        LinearLayout vpGroup = new LinearLayout(activity);
        vpGroup.setOrientation(LinearLayout.VERTICAL);
        String curVp = settings.getViewportMode();
        for (String[] pair : vpModes) {
            Button b = makeOptionButton(activity, pair[1], pair[0].equals(curVp));
            b.setOnClickListener(v -> {
                settings.setViewportMode(pair[0]);
                onApply.run();
                Toast.makeText(activity, "Switched to " + settings.getViewportLabel() + " (reloading)", Toast.LENGTH_SHORT).show();
            });
            vpGroup.addView(b);
        }
        root.addView(vpGroup);

        // 2. Text / Readability Zoom
        addSectionTitle(activity, root, "Text Scale (PC Page Readability)");
        LinearLayout zoomRow = new LinearLayout(activity);
        zoomRow.setOrientation(LinearLayout.HORIZONTAL);
        int curZoom = settings.getTextZoom();
        for (int z : new int[]{90, 100, 110, 125, 140}) {
            Button zb = makeChipButton(activity, z + "%", z == curZoom);
            zb.setOnClickListener(v -> {
                settings.setTextZoom(z);
                onApply.run();
                Toast.makeText(activity, "Text zoom: " + z + "%", Toast.LENGTH_SHORT).show();
            });
            zoomRow.addView(zb);
        }
        root.addView(zoomRow);

        // 3. UI & Controls
        addSectionTitle(activity, root, "Mobile UI & Virtual Mouse");

        Switch mouseSwitch = makeSwitchRow(activity, "Show Floating Mouse (LMB/RMB)", settings.isMouseDockVisible());
        mouseSwitch.setOnCheckedChangeListener((btn, checked) -> {
            settings.setMouseDockVisible(checked);
            onApply.run();
        });
        root.addView(mouseSwitch);

        LinearLayout cornerRow = new LinearLayout(activity);
        cornerRow.setOrientation(LinearLayout.HORIZONTAL);
        cornerRow.setPadding(0, dp(activity, 4), 0, dp(activity, 6));
        String curCorner = settings.getMouseDockCorner();
        for (String[] c : new String[][]{
                {"bottom_right", "Mouse: Bot-Right"},
                {"bottom_left", "Bot-Left"},
                {"top_right", "Top-Right"}
        }) {
            Button cb = makeChipButton(activity, c[1], c[0].equals(curCorner));
            cb.setOnClickListener(v -> {
                settings.setMouseDockCorner(c[0]);
                settings.setMouseDockVisible(true);
                onApply.run();
            });
            cornerRow.addView(cb);
        }
        root.addView(cornerRow);

        Switch quickSwitch = makeSwitchRow(activity, "Show Quick Lab Bar (skills/Console/Shell)", settings.isQuickBarVisible());
        quickSwitch.setOnCheckedChangeListener((btn, checked) -> {
            settings.setQuickBarVisible(checked);
            onApply.run();
        });
        root.addView(quickSwitch);

        Switch wipeSwitch = makeSwitchRow(activity, "Auto-Wipe Incognito on Fresh Lab", settings.isAutoWipeIncognito());
        wipeSwitch.setOnCheckedChangeListener((btn, checked) -> settings.setAutoWipeIncognito(checked));
        root.addView(wipeSwitch);

        // 4. Screen Orientation
        addSectionTitle(activity, root, "Screen Orientation");
        LinearLayout oriRow = new LinearLayout(activity);
        oriRow.setOrientation(LinearLayout.HORIZONTAL);
        String curOri = settings.getOrientationMode();
        for (String[] o : new String[][]{
                {AppSettings.ORIENT_AUTO, "Auto"},
                {AppSettings.ORIENT_LANDSCAPE, "Landscape"},
                {AppSettings.ORIENT_PORTRAIT, "Portrait"}
        }) {
            Button ob = makeChipButton(activity, o[1], o[0].equals(curOri));
            ob.setOnClickListener(v -> {
                settings.setOrientationMode(o[0]);
                onApply.run();
            });
            oriRow.addView(ob);
        }
        root.addView(oriRow);

        // 5. Privacy & Storage Actions
        addSectionTitle(activity, root, "Browser Storage & Cache");
        LinearLayout privRow = new LinearLayout(activity);
        privRow.setOrientation(LinearLayout.HORIZONTAL);
        Button clearCacheBtn = makeChipButton(activity, "Clear Cache", false);
        clearCacheBtn.setOnClickListener(v -> {
            if (activeWebView != null) activeWebView.clearCache(true);
            Toast.makeText(activity, "Browser cache cleared", Toast.LENGTH_SHORT).show();
        });
        Button clearAllBtn = makeChipButton(activity, "Reset Cookies & Storage", false);
        clearAllBtn.setOnClickListener(v -> new AlertDialog.Builder(activity)
                .setTitle("Clear Site Cookies & Storage?")
                .setMessage("This signs you out of websites in the normal profile.")
                .setPositiveButton("Clear", (d, w) -> {
                    CookieManager.getInstance().removeAllCookies(null);
                    CookieManager.getInstance().flush();
                    WebStorage.getInstance().deleteAllData();
                    if (activeWebView != null) activeWebView.reload();
                })
                .setNegativeButton("Cancel", null)
                .show());
        privRow.addView(clearCacheBtn);
        privRow.addView(clearAllBtn);
        root.addView(privRow);

        scroll.addView(root);

        new AlertDialog.Builder(activity)
                .setTitle("Browser & Qwiklabs Settings")
                .setView(scroll)
                .setPositiveButton("Done", (d, w) -> onApply.run())
                .show();
    }

    private static void addSectionTitle(Activity a, LinearLayout parent, String title) {
        TextView tv = new TextView(a);
        tv.setText(title);
        tv.setTextColor(Color.parseColor("#38BDF8"));
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        tv.setPadding(0, dp(a, 10), 0, dp(a, 5));
        parent.addView(tv);
    }

    private static Switch makeSwitchRow(Activity a, String label, boolean checked) {
        Switch sw = new Switch(a);
        sw.setText(label);
        sw.setChecked(checked);
        sw.setTextColor(Color.parseColor("#F8FAFC"));
        sw.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        sw.setPadding(0, dp(a, 6), 0, dp(a, 6));
        return sw;
    }

    private static Button makeOptionButton(Activity a, String text, boolean active) {
        Button b = makeChipButton(a, text, active);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(a, 5);
        b.setLayoutParams(lp);
        b.setGravity(Gravity.START | Gravity.CENTER_VERTICAL);
        return b;
    }

    private static Button makeChipButton(Activity a, String text, boolean active) {
        Button b = new Button(a);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        b.setPadding(dp(a, 10), dp(a, 6), dp(a, 10), dp(a, 6));
        b.setMinimumWidth(0);
        b.setMinWidth(0);
        b.setMinimumHeight(dp(a, 34));
        b.setMinHeight(dp(a, 34));
        GradientDrawable gd = new GradientDrawable();
        gd.setCornerRadius(dp(a, 9));
        if (active) {
            gd.setColor(Color.parseColor("#0284C7"));
            b.setTextColor(Color.WHITE);
        } else {
            gd.setColor(Color.parseColor("#1E293B"));
            gd.setStroke(dp(a, 1), Color.parseColor("#334155"));
            b.setTextColor(Color.parseColor("#CBD5E1"));
        }
        b.setBackground(gd);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, 0, dp(a, 5), 0);
        b.setLayoutParams(lp);
        return b;
    }

    private static int dp(Activity a, int v) {
        return Math.round(v * a.getResources().getDisplayMetrics().density);
    }
}
