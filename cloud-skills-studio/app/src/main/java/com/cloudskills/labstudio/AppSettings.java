package com.cloudskills.labstudio;

import android.content.Context;
import android.content.SharedPreferences;

/**
 * Persistent browser & lab settings for Cloud Skills Lab Studio.
 */
public class AppSettings {

    private static final String PREFS = "cloud_skills_prefs";

    public static final String VP_DESKTOP_1280 = "desktop_1280";
    public static final String VP_DESKTOP_1440 = "desktop_1440";
    public static final String VP_TABLET_1024 = "tablet_1024";
    public static final String VP_MOBILE = "mobile";

    public static final String ORIENT_AUTO = "auto";
    public static final String ORIENT_LANDSCAPE = "landscape";
    public static final String ORIENT_PORTRAIT = "portrait";

    private final SharedPreferences sp;

    public AppSettings(Context ctx) {
        this.sp = ctx.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public String getViewportMode() {
        return sp.getString("viewport_mode", VP_DESKTOP_1280);
    }

    public void setViewportMode(String mode) {
        sp.edit().putString("viewport_mode", mode).apply();
    }

    public boolean isDesktopUa() {
        return !VP_MOBILE.equals(getViewportMode());
    }

    public int getDesktopWidthPx() {
        String m = getViewportMode();
        if (VP_DESKTOP_1440.equals(m)) return 1440;
        if (VP_TABLET_1024.equals(m)) return 1024;
        if (VP_MOBILE.equals(m)) return 0;
        return 1280;
    }

    public int getTextZoom() {
        return sp.getInt("text_zoom", 110);
    }

    public void setTextZoom(int zoom) {
        sp.edit().putInt("text_zoom", Math.max(75, Math.min(200, zoom))).apply();
    }

    public boolean isMouseDockVisible() {
        return sp.getBoolean("mouse_dock_visible", false);
    }

    public void setMouseDockVisible(boolean visible) {
        sp.edit().putBoolean("mouse_dock_visible", visible).apply();
    }

    public String getMouseDockCorner() {
        return sp.getString("mouse_dock_corner", "bottom_right");
    }

    public void setMouseDockCorner(String corner) {
        sp.edit().putString("mouse_dock_corner", corner).apply();
    }

    public boolean isQuickBarVisible() {
        return sp.getBoolean("quick_bar_visible", true);
    }

    public void setQuickBarVisible(boolean visible) {
        sp.edit().putBoolean("quick_bar_visible", visible).apply();
    }

    public boolean isAutoWipeIncognito() {
        return sp.getBoolean("auto_wipe_incognito", true);
    }

    public void setAutoWipeIncognito(boolean val) {
        sp.edit().putBoolean("auto_wipe_incognito", val).apply();
    }

    public String getOrientationMode() {
        return sp.getString("orientation_mode", ORIENT_AUTO);
    }

    public void setOrientationMode(String mode) {
        sp.edit().putString("orientation_mode", mode).apply();
    }

    public String getViewportLabel() {
        String m = getViewportMode();
        if (VP_DESKTOP_1440.equals(m)) return "PC 1440px";
        if (VP_TABLET_1024.equals(m)) return "Tab 1024px";
        if (VP_MOBILE.equals(m)) return "Mobile";
        return "PC 1280px";
    }
}
