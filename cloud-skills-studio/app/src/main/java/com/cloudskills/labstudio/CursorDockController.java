package com.cloudskills.labstudio;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.inputmethod.InputMethodManager;
import android.webkit.WebView;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.function.Supplier;

/**
 * Shared Inbuilt Virtual Cursor + Trackpad + LMB/RMB/Drag/Scroll/Modifier floating dock
 * used by both Normal tabs and the isolated Incognito Lab Window.
 */
public class CursorDockController {

    private final Activity activity;
    private final Supplier<WebView> activeWebViewSupplier;

    private LinearLayout dockContainer;
    private LinearLayout expandedPanel;
    private Button toggleBtn;
    private Button cursorModeBtn;
    private Button dragLockBtn;
    private Button ctrlBtn;
    private Button shiftBtn;

    private boolean expanded = false;
    private boolean cursorVisible = false;
    private boolean dragLocked = false;
    private boolean ctrlOn = false;
    private boolean shiftOn = false;

    public CursorDockController(Activity activity, Supplier<WebView> activeWebViewSupplier) {
        this.activity = activity;
        this.activeWebViewSupplier = activeWebViewSupplier;
    }

    @SuppressLint("ClickableViewAccessibility")
    public void attach(FrameLayout root) {
        dockContainer = new LinearLayout(activity);
        dockContainer.setOrientation(LinearLayout.VERTICAL);
        dockContainer.setPadding(dp(6), dp(6), dp(6), dp(6));

        GradientDrawable dockBg = new GradientDrawable();
        dockBg.setColor(Color.parseColor("#EC0F172A"));
        dockBg.setCornerRadius(dp(16));
        dockBg.setStroke(dp(1), Color.parseColor("#334155"));
        dockContainer.setBackground(dockBg);

        LinearLayout headerRow = new LinearLayout(activity);
        headerRow.setOrientation(LinearLayout.HORIZONTAL);
        headerRow.setGravity(Gravity.CENTER_VERTICAL);

        toggleBtn = makeChip("Mouse", false);
        final float[] dragStart = new float[4];
        final boolean[] dragging = new boolean[1];
        toggleBtn.setOnTouchListener((v, ev) -> {
            switch (ev.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    dragStart[0] = ev.getRawX();
                    dragStart[1] = ev.getRawY();
                    dragStart[2] = dockContainer.getTranslationX();
                    dragStart[3] = dockContainer.getTranslationY();
                    dragging[0] = false;
                    return false;
                case MotionEvent.ACTION_MOVE:
                    float dx = ev.getRawX() - dragStart[0];
                    float dy = ev.getRawY() - dragStart[1];
                    if (Math.hypot(dx, dy) > dp(8)) {
                        dragging[0] = true;
                        dockContainer.setTranslationX(dragStart[2] + dx);
                        dockContainer.setTranslationY(dragStart[3] + dy);
                    }
                    return dragging[0];
                case MotionEvent.ACTION_UP:
                    return dragging[0];
            }
            return false;
        });
        toggleBtn.setOnClickListener(v -> toggleExpanded());
        headerRow.addView(toggleBtn);

        Button quickLmb = makeActionBtn("L-Click", "#0284C7", () -> eval("window.__skillsCursor && window.__skillsCursor.leftClick()"));
        Button quickRmb = makeActionBtn("R-Click", "#7C3AED", () -> eval("window.__skillsCursor && window.__skillsCursor.rightClick()"));
        headerRow.addView(quickLmb);
        headerRow.addView(quickRmb);

        dockContainer.addView(headerRow);

        expandedPanel = new LinearLayout(activity);
        expandedPanel.setOrientation(LinearLayout.VERTICAL);
        expandedPanel.setVisibility(View.GONE);
        LinearLayout.LayoutParams epLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        epLp.topMargin = dp(6);
        expandedPanel.setLayoutParams(epLp);

        // Trackpad zone
        TextView trackpad = new TextView(activity);
        trackpad.setText("TRACKPAD  •  Drag to move cursor  •  Tap = L-Click");
        trackpad.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f);
        trackpad.setTextColor(Color.parseColor("#94A3B8"));
        trackpad.setGravity(Gravity.CENTER);
        trackpad.setPadding(dp(10), dp(14), dp(10), dp(14));
        GradientDrawable tpBg = new GradientDrawable();
        tpBg.setColor(Color.parseColor("#1E293B"));
        tpBg.setCornerRadius(dp(12));
        tpBg.setStroke(dp(1), Color.parseColor("#38BDF8"));
        trackpad.setBackground(tpBg);

        final float[] lastPt = new float[2];
        final float[] downPt = new float[2];
        final boolean[] moved = new boolean[1];
        trackpad.setOnTouchListener((v, ev) -> {
            switch (ev.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    if (!cursorVisible) setCursorVisible(true);
                    lastPt[0] = ev.getX();
                    lastPt[1] = ev.getY();
                    downPt[0] = ev.getX();
                    downPt[1] = ev.getY();
                    moved[0] = false;
                    return true;
                case MotionEvent.ACTION_MOVE:
                    float dx = (ev.getX() - lastPt[0]) * 1.45f / getDensity();
                    float dy = (ev.getY() - lastPt[1]) * 1.45f / getDensity();
                    lastPt[0] = ev.getX();
                    lastPt[1] = ev.getY();
                    if (Math.hypot(ev.getX() - downPt[0], ev.getY() - downPt[1]) > dp(4)) {
                        moved[0] = true;
                    }
                    eval("window.__skillsCursor && window.__skillsCursor.moveBy(" + dx + "," + dy + ")");
                    return true;
                case MotionEvent.ACTION_UP:
                    if (!moved[0]) {
                        eval("window.__skillsCursor && window.__skillsCursor.leftClick()");
                    }
                    return true;
            }
            return false;
        });
        LinearLayout.LayoutParams tpLp = new LinearLayout.LayoutParams(dp(276), dp(74));
        tpLp.bottomMargin = dp(6);
        expandedPanel.addView(trackpad, tpLp);

        // Mouse & Keyboard action rows
        HorizontalScrollView scroll = new HorizontalScrollView(activity);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout row = new LinearLayout(activity);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        cursorModeBtn = makeChip("Cursor", false);
        cursorModeBtn.setOnClickListener(v -> setCursorVisible(!cursorVisible));
        row.addView(cursorModeBtn);

        Button dblBtn = makeChip("Dbl", false);
        dblBtn.setOnClickListener(v -> eval("window.__skillsCursor && window.__skillsCursor.doubleClick()"));
        row.addView(dblBtn);

        dragLockBtn = makeChip("Drag", false);
        dragLockBtn.setOnClickListener(v -> {
            dragLocked = !dragLocked;
            styleChip(dragLockBtn, dragLocked, "#D97706");
            eval("window.__skillsCursor && window.__skillsCursor.toggleDragLock()");
        });
        row.addView(dragLockBtn);

        Button scrollUp = makeChip("▲", false);
        scrollUp.setOnClickListener(v -> eval("window.__skillsCursor && window.__skillsCursor.scrollBy(0,-240)"));
        row.addView(scrollUp);

        Button scrollDn = makeChip("▼", false);
        scrollDn.setOnClickListener(v -> eval("window.__skillsCursor && window.__skillsCursor.scrollBy(0,240)"));
        row.addView(scrollDn);

        ctrlBtn = makeChip("Ctrl", false);
        ctrlBtn.setOnClickListener(v -> {
            ctrlOn = !ctrlOn;
            styleChip(ctrlBtn, ctrlOn, "#2563EB");
            eval("window.__skillsCursor && window.__skillsCursor.setMod('ctrlKey'," + ctrlOn + ")");
        });
        row.addView(ctrlBtn);

        shiftBtn = makeChip("Shift", false);
        shiftBtn.setOnClickListener(v -> {
            shiftOn = !shiftOn;
            styleChip(shiftBtn, shiftOn, "#2563EB");
            eval("window.__skillsCursor && window.__skillsCursor.setMod('shiftKey'," + shiftOn + ")");
        });
        row.addView(shiftBtn);

        Button escBtn = makeChip("Esc", false);
        escBtn.setOnClickListener(v -> eval("window.__skillsCursor && window.__skillsCursor.sendKey('Escape','Escape',27)"));
        row.addView(escBtn);

        Button tabBtn = makeChip("Tab", false);
        tabBtn.setOnClickListener(v -> eval("window.__skillsCursor && window.__skillsCursor.sendKey('Tab','Tab',9)"));
        row.addView(tabBtn);

        Button kbdBtn = makeChip("Kbd", false);
        kbdBtn.setOnClickListener(v -> {
            WebView wv = activeWebViewSupplier.get();
            if (wv != null) wv.requestFocus();
            InputMethodManager imm = (InputMethodManager) activity.getSystemService(Context.INPUT_METHOD_SERVICE);
            if (imm != null) imm.toggleSoftInput(InputMethodManager.SHOW_FORCED, 0);
        });
        row.addView(kbdBtn);

        scroll.addView(row);
        expandedPanel.addView(scroll);
        dockContainer.addView(expandedPanel);

        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.gravity = Gravity.BOTTOM | Gravity.END;
        params.setMargins(dp(10), dp(10), dp(10), dp(14));
        dockContainer.setVisibility(View.GONE);
        root.addView(dockContainer, params);
    }

    public void toggleExpanded() {
        expanded = !expanded;
        expandedPanel.setVisibility(expanded ? View.VISIBLE : View.GONE);
        toggleBtn.setText(expanded ? "× Pad" : "Mouse");
        styleChip(toggleBtn, expanded, "#0284C7");
        if (expanded && !cursorVisible) {
            setCursorVisible(true);
        }
    }

    public void setDockVisible(boolean visible) {
        if (dockContainer != null) {
            dockContainer.setVisibility(visible ? View.VISIBLE : View.GONE);
            if (!visible) {
                setCursorVisible(false);
                if (expanded) toggleExpanded();
            }
        }
    }

    public boolean isDockVisible() {
        return dockContainer != null && dockContainer.getVisibility() == View.VISIBLE;
    }

    public void setDockCorner(String corner) {
        if (dockContainer == null) return;
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) dockContainer.getLayoutParams();
        if ("top_right".equals(corner)) {
            lp.gravity = Gravity.TOP | Gravity.END;
            lp.setMargins(dp(10), dp(52), dp(10), dp(12));
        } else if ("bottom_left".equals(corner)) {
            lp.gravity = Gravity.BOTTOM | Gravity.START;
            lp.setMargins(dp(10), dp(10), dp(10), dp(14));
        } else {
            lp.gravity = Gravity.BOTTOM | Gravity.END;
            lp.setMargins(dp(10), dp(10), dp(10), dp(14));
        }
        dockContainer.setTranslationX(0f);
        dockContainer.setTranslationY(0f);
        dockContainer.setLayoutParams(lp);
    }

    public void setCursorVisible(boolean visible) {
        cursorVisible = visible;
        if (cursorModeBtn != null) styleChip(cursorModeBtn, cursorVisible, "#0284C7");
        eval("window.__skillsCursor && window.__skillsCursor.setVisible(" + visible + ")");
    }

    public void syncCursorToWebView(WebView wv) {
        if (wv != null) {
            wv.evaluateJavascript("window.__skillsCursor && window.__skillsCursor.setVisible(" + cursorVisible + ")", null);
        }
    }

    private void eval(String js) {
        WebView wv = activeWebViewSupplier.get();
        if (wv != null) wv.evaluateJavascript(js, null);
    }

    private Button makeActionBtn(String label, String colorHex, Runnable action) {
        Button b = makeChip(label, true);
        styleChip(b, true, colorHex);
        b.setOnClickListener(v -> {
            if (!cursorVisible) setCursorVisible(true);
            action.run();
        });
        return b;
    }

    private Button makeChip(String text, boolean active) {
        Button b = new Button(activity);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        b.setPadding(dp(9), dp(3), dp(9), dp(3));
        b.setMinimumWidth(0);
        b.setMinWidth(0);
        b.setMinimumHeight(dp(28));
        b.setMinHeight(dp(28));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(28));
        lp.setMargins(dp(3), 0, dp(3), 0);
        b.setLayoutParams(lp);
        styleChip(b, active, "#0284C7");
        return b;
    }

    private void styleChip(Button b, boolean active, String activeHex) {
        GradientDrawable gd = new GradientDrawable();
        gd.setCornerRadius(dp(10));
        if (active) {
            gd.setColor(Color.parseColor(activeHex));
            b.setTextColor(Color.WHITE);
        } else {
            gd.setColor(Color.parseColor("#1E293B"));
            gd.setStroke(dp(1), Color.parseColor("#334155"));
            b.setTextColor(Color.parseColor("#CBD5E1"));
        }
        b.setBackground(gd);
    }

    private float getDensity() {
        return activity.getResources().getDisplayMetrics().density;
    }

    private int dp(int v) {
        return Math.round(v * getDensity());
    }
}
