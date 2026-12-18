package com.netacad.ciscoupro;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.ClipData;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Message;
import android.text.Editable;
import android.text.TextWatcher;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.JsPromptResult;
import android.webkit.JsResult;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * NetAcad & CiscoU Pro + Gemini Packet Studio.
 * Full-lifecycle mobile platform for netacad.com & u.cisco.com with SSO sign-in,
 * true process-isolated Incognito, inbuilt cursor (LMB/RMB), full downloads,
 * IPv4 subnet calculator, and next-gen Packet Studio (Lines, Angles & Sight).
 */
public class MainActivity extends Activity {

    private static final String NETACAD_URL = "https://www.netacad.com/";
    private static final String CISCOU_URL = "https://u.cisco.com/";
    private static final String PACKET_STUDIO_URL = "file:///android_asset/packet_studio.html";
    private static final int REQ_FILE_CHOOSER = 5101;

    private static final String IOS_REFERENCE =
            "enable / disable\n"
                    + "configure terminal\n"
                    + "hostname R1\n"
                    + "interface g0/0\n"
                    + " ip address 192.168.1.1 255.255.255.0\n"
                    + " no shutdown\n"
                    + "switchport mode access | trunk\n"
                    + "switchport access vlan 10\n"
                    + "ip route 0.0.0.0 0.0.0.0 10.0.0.2\n"
                    + "router ospf 1\n"
                    + " network 10.0.0.0 0.0.0.3 area 0\n"
                    + "show ip interface brief\n"
                    + "show ip route | show vlan brief | show spanning-tree";

    private static class TabSession {
        final WebView webView;
        String title = "NetAcad";
        String url = NETACAD_URL;
        boolean desktopMode = true;
        int desktopWidthPx = 1280;

        TabSession(WebView wv) {
            this.webView = wv;
        }
    }

    private final List<TabSession> tabs = new ArrayList<>();
    private int activeTabIndex = -1;

    private NetAcadDatabase db;
    private AppSettings settings;
    private String bridgeScript = "";
    private FrameLayout webViewHost;
    private ProgressBar progressBar;
    private EditText urlBar;
    private Button tabCountBtn;
    private Button uaModeBtn;
    private HorizontalScrollView quickBarScroll;
    private LinearLayout findBar;
    private EditText findInput;
    private CursorDockController cursorDock;
    private boolean landscapeLocked = false;
    private ValueCallback<Uri[]> filePathCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
        if (Build.VERSION.SDK_INT >= 21) {
            getWindow().setStatusBarColor(Color.parseColor("#0B0D12"));
            getWindow().setNavigationBarColor(Color.parseColor("#0B0D12"));
        }

        db = new NetAcadDatabase(this);
        settings = new AppSettings(this);
        bridgeScript = WebViewConfigHelper.loadAssetText(this, "netacad_bridge.js");

        LinearLayout rootShell = new LinearLayout(this);
        rootShell.setOrientation(LinearLayout.VERTICAL);
        rootShell.setBackgroundColor(Color.parseColor("#0B0D12"));
        rootShell.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets sys = insets.getInsets(
                        WindowInsets.Type.statusBars() | WindowInsets.Type.navigationBars()
                                | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(sys.left, sys.top, sys.right, sys.bottom);
                return WindowInsets.CONSUMED;
            }
            return insets;
        });

        rootShell.addView(buildTopBar());
        rootShell.addView(buildFindBar());

        FrameLayout contentFrame = new FrameLayout(this);
        contentFrame.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1.0f));

        webViewHost = new FrameLayout(this);
        contentFrame.addView(webViewHost, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(View.GONE);
        contentFrame.addView(progressBar, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));

        cursorDock = new CursorDockController(this, this::getActiveWebView);
        cursorDock.attach(contentFrame);
        applyGlobalSettings(false);

        rootShell.addView(contentFrame);
        setContentView(rootShell);

        createNewTab(NETACAD_URL, settings.isDesktopUa(), settings.getDesktopWidthPx());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && intent.getBooleanExtra("open_packet_studio", false)) {
            openOrFocusPacketStudio();
        } else if (intent != null && intent.getDataString() != null && intent.getDataString().startsWith("https://")) {
            createNewTab(intent.getDataString(), settings.isDesktopUa(), settings.getDesktopWidthPx());
        }
    }

    private LinearLayout buildTopBar() {
        LinearLayout container = new LinearLayout(this);
        container.setOrientation(LinearLayout.VERTICAL);
        container.setBackgroundColor(Color.parseColor("#0F172A"));
        container.setPadding(dp(8), dp(6), dp(8), dp(6));

        LinearLayout navRow = new LinearLayout(this);
        navRow.setOrientation(LinearLayout.HORIZONTAL);
        navRow.setGravity(Gravity.CENTER_VERTICAL);

        navRow.addView(makeIconBtn("◀", "#1E293B", () -> {
            WebView wv = getActiveWebView();
            if (wv != null && wv.canGoBack()) wv.goBack();
        }));
        navRow.addView(makeIconBtn("▶", "#1E293B", () -> {
            WebView wv = getActiveWebView();
            if (wv != null && wv.canGoForward()) wv.goForward();
        }));
        navRow.addView(makeIconBtn("↻", "#1E293B", () -> {
            WebView wv = getActiveWebView();
            if (wv != null) wv.reload();
        }));

        urlBar = new EditText(this);
        urlBar.setSingleLine(true);
        urlBar.setImeOptions(EditorInfo.IME_ACTION_GO);
        urlBar.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        urlBar.setTextColor(Color.WHITE);
        urlBar.setHintTextColor(Color.parseColor("#64748B"));
        urlBar.setHint("netacad.com or u.cisco.com");
        urlBar.setPadding(dp(10), dp(5), dp(10), dp(5));
        GradientDrawable ubBg = new GradientDrawable();
        ubBg.setColor(Color.parseColor("#080C14"));
        ubBg.setCornerRadius(dp(10));
        ubBg.setStroke(dp(1), Color.parseColor("#334155"));
        urlBar.setBackground(ubBg);
        urlBar.setOnEditorActionListener((v, actId, ev) -> {
            navigateFromOmnibox(urlBar.getText().toString());
            return true;
        });
        LinearLayout.LayoutParams uLp = new LinearLayout.LayoutParams(0, dp(34), 1.0f);
        uLp.setMargins(dp(4), 0, dp(4), 0);
        navRow.addView(urlBar, uLp);

        tabCountBtn = makeIconBtn("1", "#1E293B", this::showTabsDialog);
        navRow.addView(tabCountBtn);
        navRow.addView(makeIconBtn("Incog", "#6D28D9", () -> launchIncognito(NETACAD_URL, false)));
        navRow.addView(makeIconBtn("⚙", "#1E293B", this::openSettings));
        navRow.addView(makeIconBtn("⋮", "#1E293B", this::showToolsMenu));
        container.addView(navRow);

        quickBarScroll = new HorizontalScrollView(this);
        quickBarScroll.setHorizontalScrollBarEnabled(false);
        LinearLayout quick = new LinearLayout(this);
        quick.setOrientation(LinearLayout.HORIZONTAL);
        quick.setPadding(0, dp(5), 0, 0);

        quick.addView(makeChipBtn("NetAcad", "#1E293B", () -> loadInActiveTab(NETACAD_URL)));
        quick.addView(makeChipBtn("Cisco U.", "#1E293B", () -> loadInActiveTab(CISCOU_URL)));
        quick.addView(makeChipBtn("Packet Studio", "#0284C7", this::openOrFocusPacketStudio));
        quick.addView(makeChipBtn("Mouse", "#1E293B", this::toggleMouseDock));
        uaModeBtn = makeChipBtn(settings.getViewportLabel(), "#1E293B", this::cycleViewportMode);
        quick.addView(uaModeBtn);
        quick.addView(makeChipBtn("Settings", "#1E293B", this::openSettings));
        quick.addView(makeChipBtn("Subnet Calc", "#1E293B", () -> SubnetCalculatorDialog.show(this)));
        quick.addView(makeChipBtn("IOS Ref", "#1E293B", this::showIosReference));
        quick.addView(makeChipBtn("Downloads", "#1E293B", this::showDownloadsDialog));

        quickBarScroll.addView(quick);
        container.addView(quickBarScroll);
        return container;
    }

    private LinearLayout buildFindBar() {
        findBar = new LinearLayout(this);
        findBar.setOrientation(LinearLayout.HORIZONTAL);
        findBar.setGravity(Gravity.CENTER_VERTICAL);
        findBar.setBackgroundColor(Color.parseColor("#1E293B"));
        findBar.setPadding(dp(8), dp(4), dp(8), dp(4));
        findBar.setVisibility(View.GONE);

        findInput = new EditText(this);
        findInput.setHint("Find in page...");
        findInput.setHintTextColor(Color.parseColor("#94A3B8"));
        findInput.setTextColor(Color.WHITE);
        findInput.setSingleLine(true);
        findInput.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        findInput.addTextChangedListener(new TextWatcher() {
            @Override public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            @Override public void onTextChanged(CharSequence s, int start, int before, int count) {
                WebView wv = getActiveWebView();
                if (wv != null) wv.findAllAsync(s.toString());
            }
            @Override public void afterTextChanged(Editable s) {}
        });
        findBar.addView(findInput, new LinearLayout.LayoutParams(0, dp(34), 1.0f));
        findBar.addView(makeIconBtn("▲", "#334155", () -> { WebView wv = getActiveWebView(); if (wv != null) wv.findNext(false); }));
        findBar.addView(makeIconBtn("▼", "#334155", () -> { WebView wv = getActiveWebView(); if (wv != null) wv.findNext(true); }));
        findBar.addView(makeIconBtn("×", "#7F1D1D", () -> {
            WebView wv = getActiveWebView();
            if (wv != null) wv.clearMatches();
            findBar.setVisibility(View.GONE);
        }));
        return findBar;
    }

    private void openOrFocusPacketStudio() {
        for (int i = 0; i < tabs.size(); i++) {
            if (PACKET_STUDIO_URL.equals(tabs.get(i).url)) {
                switchToTab(i);
                return;
            }
        }
        createNewTab(PACKET_STUDIO_URL, false, 0);
    }

    private void navigateFromOmnibox(String raw) {
        String q = raw == null ? "" : raw.trim();
        if (q.isEmpty()) return;
        String target;
        if (q.startsWith("https://") || PACKET_STUDIO_URL.equals(q)) target = q;
        else if (q.startsWith("http://")) target = "https://" + q.substring(7);
        else if (q.contains(".") && !q.contains(" ")) target = "https://" + q;
        else {
            try {
                target = "https://www.google.com/search?q=" + URLEncoder.encode(q, StandardCharsets.UTF_8.name());
            } catch (Exception e) {
                target = NETACAD_URL;
            }
        }
        loadInActiveTab(target);
    }

    private void loadInActiveTab(String url) {
        WebView wv = getActiveWebView();
        if (wv != null) {
            urlBar.setText(url);
            wv.loadUrl(url);
        }
    }

    private TabSession getActiveTab() {
        if (activeTabIndex < 0 || activeTabIndex >= tabs.size()) return null;
        return tabs.get(activeTabIndex);
    }

    private WebView getActiveWebView() {
        TabSession t = getActiveTab();
        return t != null ? t.webView : null;
    }

    private void createNewTab(String url, boolean desktop, int widthPx) {
        WebView wv = new WebView(this);
        wv.setBackgroundColor(Color.parseColor("#080C14"));
        boolean isStudio = PACKET_STUDIO_URL.equals(url);
        WebViewConfigHelper.configure(wv, !isStudio && desktop, isStudio ? 100 : settings.getTextZoom());
        TabSession session = new TabSession(wv);
        session.url = url;
        session.desktopMode = !isStudio && desktop;
        session.desktopWidthPx = isStudio ? 0 : widthPx;
        if (isStudio) session.title = "Gemini Packet Studio";

        wv.addJavascriptInterface(new MainJsBridge(), "AndroidNetAcad");
        wv.setDownloadListener((dlUrl, ua, disp, mime, len) ->
                NetAcadDownloadHelper.downloadHttpUrl(MainActivity.this, db, dlUrl, ua, disp, mime));
        wv.setWebViewClient(new MainWebViewClient(session));
        wv.setWebChromeClient(new MainWebChromeClient(session));

        tabs.add(session);
        webViewHost.addView(wv, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        switchToTab(tabs.size() - 1);
        wv.loadUrl(url);
    }

    private void switchToTab(int idx) {
        if (idx < 0 || idx >= tabs.size()) return;
        activeTabIndex = idx;
        for (int i = 0; i < tabs.size(); i++) tabs.get(i).webView.setVisibility(i == idx ? View.VISIBLE : View.GONE);
        TabSession active = tabs.get(idx);
        urlBar.setText(PACKET_STUDIO_URL.equals(active.url) ? "Gemini Packet Studio (Local Engine)" : active.url);
        tabCountBtn.setText(String.valueOf(tabs.size()));
        uaModeBtn.setText(PACKET_STUDIO_URL.equals(active.url) ? "Studio Fit" : settings.getViewportLabel());
        cursorDock.syncCursorToWebView(active.webView);
    }

    private void closeTab(int idx) {
        if (tabs.size() <= 1) {
            loadInActiveTab(NETACAD_URL);
            return;
        }
        TabSession removed = tabs.remove(idx);
        webViewHost.removeView(removed.webView);
        removed.webView.destroy();
        switchToTab(Math.min(idx, tabs.size() - 1));
    }

    private void cycleViewportMode() {
        String cur = settings.getViewportMode();
        if (AppSettings.VP_DESKTOP_1280.equals(cur)) settings.setViewportMode(AppSettings.VP_DESKTOP_1440);
        else if (AppSettings.VP_DESKTOP_1440.equals(cur)) settings.setViewportMode(AppSettings.VP_MOBILE);
        else settings.setViewportMode(AppSettings.VP_DESKTOP_1280);
        applyGlobalSettings(true);
        Toast.makeText(this, "Browser mode: " + settings.getViewportLabel(), Toast.LENGTH_SHORT).show();
    }

    private void toggleMouseDock() {
        boolean next = !settings.isMouseDockVisible();
        settings.setMouseDockVisible(next);
        cursorDock.setDockVisible(next);
        if (next) cursorDock.toggleExpanded();
    }

    private void openSettings() {
        SettingsDialog.show(this, settings, getActiveWebView(), () -> applyGlobalSettings(true));
    }

    private void applyGlobalSettings(boolean applyToTabs) {
        if (quickBarScroll != null) {
            quickBarScroll.setVisibility(settings.isQuickBarVisible() ? View.VISIBLE : View.GONE);
        }
        if (cursorDock != null) {
            cursorDock.setDockCorner(settings.getMouseDockCorner());
            cursorDock.setDockVisible(settings.isMouseDockVisible());
        }
        String ori = settings.getOrientationMode();
        if (AppSettings.ORIENT_LANDSCAPE.equals(ori)) {
            landscapeLocked = true;
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE);
        } else if (AppSettings.ORIENT_PORTRAIT.equals(ori)) {
            landscapeLocked = false;
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_PORTRAIT);
        } else {
            landscapeLocked = false;
            setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
        }
        if (uaModeBtn != null) uaModeBtn.setText(settings.getViewportLabel());
        if (applyToTabs) {
            for (TabSession t : tabs) {
                if (!PACKET_STUDIO_URL.equals(t.url)) {
                    t.desktopMode = settings.isDesktopUa();
                    t.desktopWidthPx = settings.getDesktopWidthPx();
                }
            }
            TabSession active = getActiveTab();
            if (active != null && !PACKET_STUDIO_URL.equals(active.url)) {
                WebViewConfigHelper.applySettings(active.webView, settings, true);
            }
        }
    }

    private void launchIncognito(String url, boolean fresh) {
        Intent i = new Intent(this, IncognitoLabActivity.class);
        i.putExtra(IncognitoLabActivity.EXTRA_URL, url);
        i.putExtra(IncognitoLabActivity.EXTRA_FRESH, fresh);
        startActivity(i);
    }

    private class MainWebViewClient extends WebViewClient {
        private final TabSession session;
        MainWebViewClient(TabSession s) { this.session = s; }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            if (PACKET_STUDIO_URL.equals(session.url)) return null;
            return WebViewConfigHelper.maybeInterceptDesktopHtml(
                    request, session.desktopMode, session.desktopWidthPx,
                    getResources().getDisplayMetrics().density,
                    getResources().getDisplayMetrics().widthPixels);
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap favicon) {
            super.onPageStarted(view, url, favicon);
            if (url != null) {
                session.url = url;
                if (getActiveWebView() == view) {
                    urlBar.setText(PACKET_STUDIO_URL.equals(url) ? "Gemini Packet Studio (Local Engine)" : url);
                }
            }
            if (!PACKET_STUDIO_URL.equals(url)) injectBridge(view, session.desktopMode, session.desktopWidthPx);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            CookieManager.getInstance().flush();
            if (url != null) {
                session.url = url;
                if (getActiveWebView() == view) {
                    urlBar.setText(PACKET_STUDIO_URL.equals(url) ? "Gemini Packet Studio (Local Engine)" : url);
                }
                db.recordHistory(view.getTitle(), url);
            }
            String title = view.getTitle();
            if (title != null && !title.isEmpty()) session.title = title;
            if (!PACKET_STUDIO_URL.equals(url)) injectBridge(view, session.desktopMode, session.desktopWidthPx);
            cursorDock.syncCursorToWebView(view);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (uri == null) return false;
            String s = uri.getScheme();
            if ("https".equalsIgnoreCase(s) || uri.toString().startsWith("file:///android_asset/")) return false;
            if ("http".equalsIgnoreCase(s)) {
                Toast.makeText(MainActivity.this, "Blocked non-HTTPS link for security", Toast.LENGTH_SHORT).show();
                return true;
            }
            try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); } catch (Exception ignored) {}
            return true;
        }
    }

    private class MainWebChromeClient extends WebChromeClient {
        private final TabSession session;
        MainWebChromeClient(TabSession s) { this.session = s; }

        @Override public void onReceivedTitle(WebView view, String title) {
            if (title != null && !title.isEmpty()) session.title = title;
        }

        @Override public void onProgressChanged(WebView view, int p) {
            if (getActiveWebView() != view) return;
            if (p < 100) { progressBar.setVisibility(View.VISIBLE); progressBar.setProgress(p); }
            else progressBar.setVisibility(View.GONE);
        }

        @Override public void onPermissionRequest(PermissionRequest request) {
            runOnUiThread(() -> request.grant(request.getResources()));
        }

        @Override public boolean onShowFileChooser(WebView wv, ValueCallback<Uri[]> cb, FileChooserParams params) {
            if (filePathCallback != null) filePathCallback.onReceiveValue(null);
            filePathCallback = cb;
            try {
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("*/*");
                i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                startActivityForResult(Intent.createChooser(i, "Select Lab / Topology File"), REQ_FILE_CHOOSER);
                return true;
            } catch (Exception e) {
                filePathCallback = null;
                return false;
            }
        }

        @Override public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
            Dialog popup = new Dialog(MainActivity.this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
            WebView pwv = new WebView(MainActivity.this);
            WebViewConfigHelper.configure(pwv, session.desktopMode, settings.getTextZoom());
            pwv.setWebChromeClient(new WebChromeClient() {
                @Override public void onCloseWindow(WebView w) { popup.dismiss(); w.destroy(); }
            });
            pwv.setWebViewClient(new WebViewClient());
            popup.setContentView(pwv);
            popup.setOnDismissListener(d -> CookieManager.getInstance().flush());
            popup.show();
            ((WebView.WebViewTransport) resultMsg.obj).setWebView(pwv);
            resultMsg.sendToTarget();
            return true;
        }

        @Override public boolean onJsAlert(WebView v, String u, String m, JsResult r) {
            new AlertDialog.Builder(MainActivity.this).setMessage(m).setPositiveButton("OK", (d, w) -> r.confirm()).show();
            return true;
        }

        @Override public boolean onJsConfirm(WebView v, String u, String m, JsResult r) {
            new AlertDialog.Builder(MainActivity.this).setMessage(m)
                    .setPositiveButton("OK", (d, w) -> r.confirm())
                    .setNegativeButton("Cancel", (d, w) -> r.cancel()).show();
            return true;
        }

        @Override public boolean onJsPrompt(WebView v, String u, String m, String def, JsPromptResult r) {
            EditText et = new EditText(MainActivity.this);
            et.setText(def);
            new AlertDialog.Builder(MainActivity.this).setMessage(m).setView(et)
                    .setPositiveButton("OK", (d, w) -> r.confirm(et.getText().toString()))
                    .setNegativeButton("Cancel", (d, w) -> r.cancel()).show();
            return true;
        }
    }

    private class MainJsBridge {
        @JavascriptInterface public void saveBase64Download(String f, String m, String b) {
            NetAcadDownloadHelper.saveBase64(MainActivity.this, db, f, m, b);
        }
        @JavascriptInterface public void downloadUrl(String u, String f) {
            runOnUiThread(() -> {
                TabSession t = getActiveTab();
                String ua = (t != null && t.desktopMode) ? WebViewConfigHelper.DESKTOP_UA : WebViewConfigHelper.MOBILE_UA;
                NetAcadDownloadHelper.downloadHttpUrl(MainActivity.this, db, u, ua, f, null);
            });
        }
        @JavascriptInterface public void openInIncognito(String u) { runOnUiThread(() -> launchIncognito(u, false)); }
        @JavascriptInterface public void openInNewTab(String u) {
            runOnUiThread(() -> { if (u != null && u.startsWith("https://")) createNewTab(u, settings.isDesktopUa(), settings.getDesktopWidthPx()); });
        }
        @JavascriptInterface public void openPacketStudio() { runOnUiThread(MainActivity.this::openOrFocusPacketStudio); }
    }

    private void injectBridge(WebView v, boolean desktopMode, int widthPx) {
        if (!bridgeScript.isEmpty()) {
            v.evaluateJavascript("window.__NETACAD_DESKTOP_MODE__=" + desktopMode + ";window.__NETACAD_DESKTOP_WIDTH__=" + widthPx + ";" + bridgeScript, null);
        }
    }

    private void showTabsDialog() {
        String[] labels = new String[tabs.size() + 3];
        for (int i = 0; i < tabs.size(); i++) labels[i] = (i == activeTabIndex ? "● " : "○ ") + tabs.get(i).title;
        labels[tabs.size()] = "+ New NetAcad Tab";
        labels[tabs.size() + 1] = "+ Open Gemini Packet Studio";
        labels[tabs.size() + 2] = "+ Open Incognito Sandbox";

        new AlertDialog.Builder(this)
                .setTitle("Tabs (" + tabs.size() + ")")
                .setItems(labels, (d, idx) -> {
                    if (idx < tabs.size()) switchToTab(idx);
                    else if (idx == tabs.size()) createNewTab(NETACAD_URL, settings.isDesktopUa(), settings.getDesktopWidthPx());
                    else if (idx == tabs.size() + 1) openOrFocusPacketStudio();
                    else launchIncognito(NETACAD_URL, true);
                })
                .setNeutralButton("Close Tab", (d, w) -> closeTab(activeTabIndex))
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void showToolsMenu() {
        String[] items = {
                "Browser & NetAcad Settings",
                "Toggle Virtual Mouse (LMB/RMB)",
                "Open Gemini Packet Studio",
                "Open Incognito Sandbox",
                "IPv4 Subnet Calculator",
                "Cisco IOS Cheat Sheet",
                "Bookmark Current Page",
                "Bookmarks",
                "History",
                "Downloads Manager",
                "Find in Page",
                "Print / Export PDF",
                "Study Notes",
                "Mini-DevTools & Console",
                landscapeLocked ? "Unlock Orientation" : "Lock Landscape"
        };
        new AlertDialog.Builder(this)
                .setTitle("NetAcad & CiscoU Pro Tools")
                .setItems(items, (d, idx) -> {
                    switch (idx) {
                        case 0: openSettings(); break;
                        case 1: toggleMouseDock(); break;
                        case 2: openOrFocusPacketStudio(); break;
                        case 3: launchIncognito(NETACAD_URL, false); break;
                        case 4: SubnetCalculatorDialog.show(this); break;
                        case 5: showIosReference(); break;
                        case 6:
                            TabSession t = getActiveTab();
                            if (t != null) { db.addBookmark(t.title, t.url); Toast.makeText(this, "Bookmarked!", Toast.LENGTH_SHORT).show(); }
                            break;
                        case 7: showBookmarksDialog(); break;
                        case 8: showHistoryDialog(); break;
                        case 9: showDownloadsDialog(); break;
                        case 10: findBar.setVisibility(View.VISIBLE); findInput.requestFocus(); break;
                        case 11:
                            TabSession cur = getActiveTab();
                            if (cur != null) WebViewConfigHelper.printPageAsPdf(this, cur.webView, cur.title);
                            break;
                        case 12: showNotesDialog(); break;
                        case 13: showDevToolsDialog(); break;
                        case 14:
                            landscapeLocked = !landscapeLocked;
                            settings.setOrientationMode(landscapeLocked ? AppSettings.ORIENT_LANDSCAPE : AppSettings.ORIENT_AUTO);
                            applyGlobalSettings(false);
                            break;
                    }
                })
                .show();
    }

    private void showIosReference() {
        new AlertDialog.Builder(this)
                .setTitle("Cisco IOS Quick Reference")
                .setMessage(IOS_REFERENCE)
                .setPositiveButton("Close", null)
                .show();
    }

    private void showBookmarksDialog() {
        List<NetAcadDatabase.BookmarkItem> list = db.listBookmarks();
        String[] labels = new String[list.size()];
        for (int i = 0; i < list.size(); i++) labels[i] = list.get(i).title + "\n" + list.get(i).url;
        new AlertDialog.Builder(this)
                .setTitle("Bookmarks")
                .setItems(labels, (d, idx) -> loadInActiveTab(list.get(idx).url))
                .setNegativeButton("Close", null)
                .show();
    }

    private void showHistoryDialog() {
        List<NetAcadDatabase.HistoryItem> list = db.listHistory();
        if (list.isEmpty()) { Toast.makeText(this, "History empty", Toast.LENGTH_SHORT).show(); return; }
        String[] labels = new String[list.size()];
        for (int i = 0; i < list.size(); i++) labels[i] = list.get(i).title + "\n" + list.get(i).url;
        new AlertDialog.Builder(this)
                .setTitle("History")
                .setItems(labels, (d, idx) -> loadInActiveTab(list.get(idx).url))
                .setNeutralButton("Clear", (d, w) -> db.clearHistory())
                .setNegativeButton("Close", null)
                .show();
    }

    private void showDownloadsDialog() {
        List<NetAcadDatabase.DownloadItem> list = db.listDownloads();
        if (list.isEmpty()) { Toast.makeText(this, "No downloads yet (Downloads/NetAcadPro)", Toast.LENGTH_LONG).show(); return; }
        String[] labels = new String[list.size()];
        for (int i = 0; i < list.size(); i++) labels[i] = list.get(i).filename + " (" + Math.max(1, list.get(i).sizeBytes / 1024) + " KB)";
        new AlertDialog.Builder(this)
                .setTitle("Downloads (Downloads/NetAcadPro)")
                .setItems(labels, (d, idx) -> {
                    NetAcadDatabase.DownloadItem item = list.get(idx);
                    boolean isGpts = item.filename.endsWith(".json") || item.filename.endsWith(".gpts");
                    String[] opts = isGpts
                            ? new String[]{"Open File", "Share File", "Load in Packet Studio", "Remove"}
                            : new String[]{"Open File", "Share File", "Remove"};
                    new AlertDialog.Builder(this)
                            .setTitle(item.filename)
                            .setItems(opts, (d2, act) -> {
                                if (act == 0) NetAcadDownloadHelper.openDownloadedUri(this, item.uriString, item.mimeType);
                                else if (act == 1) NetAcadDownloadHelper.shareDownloadedUri(this, item.uriString, item.mimeType);
                                else if (isGpts && act == 2) loadDownloadedTopology(item.uriString);
                                else db.deleteDownload(item.id);
                            }).show();
                })
                .setNegativeButton("Close", null)
                .show();
    }

    private void loadDownloadedTopology(String uriStr) {
        try (InputStream is = getContentResolver().openInputStream(Uri.parse(uriStr));
             BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8))) {
            StringBuilder sb = new StringBuilder();
            String line;
            while ((line = br.readLine()) != null) sb.append(line).append('\n');
            openOrFocusPacketStudio();
            String escaped = sb.toString().replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n");
            WebView wv = getActiveWebView();
            if (wv != null) {
                wv.postDelayed(() -> wv.evaluateJavascript("window.__loadPacketJson && window.__loadPacketJson('" + escaped + "')", null), 400);
            }
        } catch (Exception e) {
            Toast.makeText(this, "Failed to load topology: " + e.getMessage(), Toast.LENGTH_SHORT).show();
        }
    }

    private void showNotesDialog() {
        TabSession t = getActiveTab();
        String key = (t != null && t.title != null && !t.title.isEmpty()) ? t.title : "CCNA / NetAcad Notes";
        NetAcadDatabase.NoteItem n = db.getNote(key);
        EditText et = new EditText(this);
        et.setMinLines(6);
        et.setGravity(Gravity.TOP | Gravity.START);
        et.setText(n.body);
        new AlertDialog.Builder(this)
                .setTitle("Study Notes: " + key)
                .setView(et)
                .setPositiveButton("Save", (d, w) -> { db.saveNote(key, et.getText().toString()); Toast.makeText(this, "Saved note", Toast.LENGTH_SHORT).show(); })
                .setNegativeButton("Close", null).show();
    }

    private void showDevToolsDialog() {
        WebView wv = getActiveWebView();
        if (wv == null) return;
        wv.evaluateJavascript("JSON.stringify(window.__netacadBridge ? window.__netacadBridge.getDiagnostics() : {}, null, 2)", json -> {
            String msg = json == null ? "{}" : json.replace("\\n", "\n").replace("\\\"", "\"");
            if (msg.startsWith("\"") && msg.endsWith("\"") && msg.length() >= 2) msg = msg.substring(1, msg.length() - 1);
            EditText jsEval = new EditText(this);
            jsEval.setHint("Run JS expression");
            LinearLayout wrap = new LinearLayout(this);
            wrap.setOrientation(LinearLayout.VERTICAL);
            wrap.setPadding(dp(12), dp(8), dp(12), dp(8));
            TextView tv = new TextView(this);
            tv.setText(msg);
            tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
            wrap.addView(tv);
            wrap.addView(jsEval);
            new AlertDialog.Builder(this)
                    .setTitle("Mini-DevTools & Console")
                    .setView(wrap)
                    .setPositiveButton("Eval JS", (d, w) -> {
                        String c = jsEval.getText().toString().trim();
                        if (!c.isEmpty()) wv.evaluateJavascript(c, r -> Toast.makeText(this, "Result: " + r, Toast.LENGTH_LONG).show());
                    })
                    .setNegativeButton("Close", null).show();
        });
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_FILE_CHOOSER && filePathCallback != null) {
            Uri[] out = null;
            if (resultCode == RESULT_OK && data != null) {
                ClipData clip = data.getClipData();
                if (clip != null && clip.getItemCount() > 0) {
                    out = new Uri[clip.getItemCount()];
                    for (int i = 0; i < clip.getItemCount(); i++) out[i] = clip.getItemAt(i).getUri();
                } else if (data.getData() != null) {
                    out = new Uri[]{data.getData()};
                }
            }
            filePathCallback.onReceiveValue(out);
            filePathCallback = null;
        }
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        WebView wv = getActiveWebView();
        if (keyCode == KeyEvent.KEYCODE_BACK && wv != null && wv.canGoBack()) {
            wv.goBack();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    private Button makeIconBtn(String text, String bgHex, Runnable onClick) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        b.setTextColor(Color.WHITE);
        b.setPadding(dp(8), dp(3), dp(8), dp(3));
        b.setMinimumWidth(0); b.setMinWidth(0);
        b.setMinimumHeight(dp(32)); b.setMinHeight(dp(32));
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(bgHex));
        gd.setCornerRadius(dp(9));
        b.setBackground(gd);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(32));
        lp.setMargins(dp(2), 0, dp(2), 0);
        b.setLayoutParams(lp);
        b.setOnClickListener(v -> onClick.run());
        return b;
    }

    private Button makeChipBtn(String text, String bgHex, Runnable onClick) {
        Button b = makeIconBtn(text, bgHex, onClick);
        if ("#1E293B".equals(bgHex)) b.setTextColor(Color.parseColor("#CBD5E1"));
        return b;
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }
}
