package com.antigravity.sparkmobile;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.ClipData;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ActivityInfo;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Message;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Display;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.InputMethodManager;
import android.webkit.ConsoleMessage;
import android.webkit.CookieManager;
import android.webkit.JsPromptResult;
import android.webkit.JsResult;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.GridLayout;
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.Toast;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class MainActivity extends Activity {

    private static final String DEFAULT_SPARK_URL =
            "https://spark.unity.com/editor/?orgId=18968562974933";

    private static final String DESKTOP_UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    + "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36";

    private static final int REQ_FILE_CHOOSER = 4101;
    private static final Pattern HEAD_TAG_PATTERN =
            Pattern.compile("<head(\\s[^>]*)?>", Pattern.CASE_INSENSITIVE);

    private static final String[][] VIBE_PROMPTS = {
            {"3D Platformer Starter", "Create a fun 3D platformer game with a third-person character, jump physics, moving platforms, collectible coins, score HUD, and win/restart flow."},
            {"Mobile Touch Controls", "Add responsive on-screen mobile touch controls (virtual joystick on the bottom-left and jump/action button on the bottom-right) that work smoothly on phone screens."},
            {"3D Endless Runner", "Build a fast-paced 3D endless runner with lane switching, obstacles, ramps, speed scaling, score counter, and game-over restart screen."},
            {"Juice: VFX + Audio", "Add stylized lighting, particle effects on interactions, camera shake, and crisp sound effects for actions, pickups, and collisions."},
            {"Mobile Performance Pass", "Optimize textures, mesh sizes, lighting, and asset budget so this game runs at smooth 60 FPS and stays well within mobile browser memory limits."},
            {"Title & Restart Loop", "Add a clean title screen, pause button, score/timer HUD, and instant restart button for a complete playable game loop."}
    };

    private WebView webView;
    private ProgressBar progressBar;
    private LinearLayout dockContainer;
    private LinearLayout dockRows;
    private FrameLayout padOverlay;
    private Button togglePillBtn;

    private String bridgeScript = "";
    private String activeMode = "touch";
    private String activeViewMode = "split";
    private boolean altOn = false;
    private boolean shiftOn = false;
    private boolean ctrlOn = false;
    private boolean landscapeLocked = false;
    private boolean dockExpanded = false;
    private boolean desktopScaleWide = false;
    private boolean padVisible = false;
    private double dprCap = 1.0; // 1.0 (Fast 60fps) | 1.25 (Balanced) | 1.5 (Sharp) | 0.0 (Native)

    private final Map<String, Button> modeButtons = new HashMap<>();
    private final Map<String, Button> viewButtons = new HashMap<>();
    private Button altBtn;
    private Button shiftBtn;
    private Button ctrlBtn;
    private Button orientBtn;
    private Button scaleBtn;
    private Button padBtn;
    private Button perfBtn;

    private ValueCallback<Uri[]> filePathCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().addFlags(
                WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                        | WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
        if (Build.VERSION.SDK_INT >= 24) {
            try {
                getWindow().setSustainedPerformanceMode(true);
            } catch (Exception ignored) {}
        }
        enableHighestRefreshRate();
        if (Build.VERSION.SDK_INT >= 21) {
            getWindow().setStatusBarColor(Color.parseColor("#0B0D12"));
            getWindow().setNavigationBarColor(Color.parseColor("#0B0D12"));
        }

        bridgeScript = loadAssetText("spark_bridge.js");

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#0B0D12"));
        root.setFitsSystemWindows(false);
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets sys = insets.getInsets(
                        WindowInsets.Type.statusBars()
                                | WindowInsets.Type.navigationBars()
                                | WindowInsets.Type.displayCutout()
                                | WindowInsets.Type.ime());
                v.setPadding(sys.left, sys.top, sys.right, sys.bottom);
                return WindowInsets.CONSUMED;
            } else {
                v.setPadding(
                        insets.getSystemWindowInsetLeft(),
                        insets.getSystemWindowInsetTop(),
                        insets.getSystemWindowInsetRight(),
                        insets.getSystemWindowInsetBottom());
                return insets.consumeSystemWindowInsets();
            }
        });

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#0B0D12"));
        webView.setLayerType(View.LAYER_TYPE_NONE, null);
        webView.setOverScrollMode(View.OVER_SCROLL_NEVER);
        webView.setHorizontalScrollBarEnabled(false);
        webView.setVerticalScrollBarEnabled(false);
        if (Build.VERSION.SDK_INT >= 26) {
            webView.setRendererPriorityPolicy(WebView.RENDERER_PRIORITY_IMPORTANT, false);
        }
        configureWebView(webView);
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(View.GONE);
        FrameLayout.LayoutParams pbParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3));
        pbParams.gravity = Gravity.TOP;
        root.addView(progressBar, pbParams);

        buildPlaytestPad(root);
        buildFloatingDock(root);
        setContentView(root);

        String startUrl = resolveStartUrl(getIntent());
        webView.loadUrl(startUrl);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && intent.getDataString() != null) {
            String u = intent.getDataString();
            if (u.startsWith("https://")) {
                webView.loadUrl(u);
            }
        }
    }

    private void enableHighestRefreshRate() {
        if (Build.VERSION.SDK_INT < 23) return;
        try {
            Display display = Build.VERSION.SDK_INT >= 30
                    ? getDisplay()
                    : getWindowManager().getDefaultDisplay();
            if (display == null) return;
            Display.Mode current = display.getMode();
            Display.Mode best = current;
            for (Display.Mode m : display.getSupportedModes()) {
                if (m.getPhysicalWidth() == current.getPhysicalWidth()
                        && m.getPhysicalHeight() == current.getPhysicalHeight()
                        && m.getRefreshRate() > best.getRefreshRate()) {
                    best = m;
                }
            }
            if (best != null && best.getModeId() != current.getModeId()) {
                WindowManager.LayoutParams lp = getWindow().getAttributes();
                lp.preferredDisplayModeId = best.getModeId();
                getWindow().setAttributes(lp);
            }
        } catch (Exception ignored) {}
    }

    private String resolveStartUrl(Intent intent) {
        if (intent != null) {
            String extra = intent.getStringExtra("url");
            if (extra != null && extra.startsWith("https://")) return extra;
            if (intent.getDataString() != null && intent.getDataString().startsWith("https://")) {
                return intent.getDataString();
            }
        }
        return DEFAULT_SPARK_URL;
    }

    private String loadAssetText(String name) {
        try (InputStream is = getAssets().open(name);
             ByteArrayOutputStream baos = new ByteArrayOutputStream()) {
            byte[] buf = new byte[4096];
            int n;
            while ((n = is.read(buf)) != -1) baos.write(buf, 0, n);
            return baos.toString("UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void configureWebView(WebView wv) {
        WebSettings s = wv.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(DESKTOP_UA);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(desktopScaleWide);
        s.setBuiltInZoomControls(true);
        s.setDisplayZoomControls(false);
        s.setSupportZoom(true);
        s.setSupportMultipleWindows(true);
        s.setJavaScriptCanOpenWindowsAutomatically(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        if (Build.VERSION.SDK_INT >= 23) {
            s.setOffscreenPreRaster(true);
        }
        if (Build.VERSION.SDK_INT >= 26) {
            s.setSafeBrowsingEnabled(false);
        }

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(wv, true);

        wv.setWebViewClient(new SparkWebViewClient());
        wv.setWebChromeClient(new SparkWebChromeClient());
    }

    private class SparkWebViewClient extends WebViewClient {
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            try {
                if (request == null || !request.isForMainFrame()) return null;
                if (!"GET".equalsIgnoreCase(request.getMethod())) return null;
                Uri uri = request.getUrl();
                if (uri == null || !"https".equalsIgnoreCase(uri.getScheme())) return null;
                String host = uri.getHost();
                if (host == null || !host.equalsIgnoreCase("spark.unity.com")) return null;
                String path = uri.getPath() == null ? "" : uri.getPath().toLowerCase(Locale.US);
                if (path.endsWith(".js") || path.endsWith(".mjs") || path.endsWith(".css")
                        || path.endsWith(".wasm") || path.endsWith(".br") || path.endsWith(".data")
                        || path.endsWith(".json") || path.endsWith(".png") || path.endsWith(".jpg")
                        || path.endsWith(".svg") || path.endsWith(".ico") || path.endsWith(".woff2")) {
                    return null;
                }

                String urlStr = uri.toString();
                HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
                conn.setInstanceFollowRedirects(false);
                conn.setConnectTimeout(15000);
                conn.setReadTimeout(20000);
                conn.setRequestMethod("GET");
                conn.setRequestProperty("User-Agent", DESKTOP_UA);
                conn.setRequestProperty("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8");
                conn.setRequestProperty("Accept-Encoding", "identity");
                String cookie = CookieManager.getInstance().getCookie(urlStr);
                if (cookie != null && !cookie.isEmpty()) {
                    conn.setRequestProperty("Cookie", cookie);
                }

                int code = conn.getResponseCode();
                if (code != 200) {
                    conn.disconnect();
                    return null;
                }
                String contentType = conn.getContentType();
                if (contentType == null || !contentType.toLowerCase(Locale.US).contains("text/html")) {
                    conn.disconnect();
                    return null;
                }

                Map<String, List<String>> rawHeaders = conn.getHeaderFields();
                Map<String, String> outHeaders = new HashMap<>();
                for (Map.Entry<String, List<String>> e : rawHeaders.entrySet()) {
                    String k = e.getKey();
                    if (k == null) continue;
                    String kl = k.toLowerCase(Locale.US);
                    if (kl.equals("set-cookie")) {
                        for (String sc : e.getValue()) {
                            CookieManager.getInstance().setCookie(urlStr, sc);
                        }
                        continue;
                    }
                    if (kl.equals("content-length") || kl.equals("content-encoding")
                            || kl.equals("transfer-encoding")) {
                        continue;
                    }
                    if (!e.getValue().isEmpty()) {
                        outHeaders.put(k, TextUtils.join(", ", e.getValue()));
                    }
                }

                byte[] htmlBytes;
                try (InputStream is = conn.getInputStream();
                     ByteArrayOutputStream baos = new ByteArrayOutputStream()) {
                    byte[] buf = new byte[8192];
                    int n;
                    while ((n = is.read(buf)) != -1) baos.write(buf, 0, n);
                    htmlBytes = baos.toByteArray();
                } finally {
                    conn.disconnect();
                }

                String html = new String(htmlBytes, StandardCharsets.UTF_8);
                String injected = injectBridgeIntoHead(html);
                byte[] outBytes = injected.getBytes(StandardCharsets.UTF_8);
                return new WebResourceResponse(
                        "text/html",
                        "utf-8",
                        200,
                        "OK",
                        outHeaders,
                        new ByteArrayInputStream(outBytes));
            } catch (Exception ignored) {
                return null;
            }
        }

        @Override
        public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
            super.onPageStarted(view, url, favicon);
            injectRuntimeBoot(view);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            CookieManager.getInstance().flush();
            injectRuntimeBoot(view);
            evalBridge("window.__sparkMobile && window.__sparkMobile.setViewMode('" + activeViewMode + "')");
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (uri == null) return false;
            String scheme = uri.getScheme();
            if ("http".equalsIgnoreCase(scheme) || "https".equalsIgnoreCase(scheme)) {
                return false;
            }
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, uri));
            } catch (Exception ignored) {}
            return true;
        }
    }

    private void injectRuntimeBoot(WebView view) {
        if (!bridgeScript.isEmpty()) {
            String boot = "window.__SPARK_DESKTOP_WIDE__=" + desktopScaleWide
                    + ";window.__SPARK_VIEW_MODE__='" + activeViewMode + "'"
                    + ";window.__SPARK_DPR_CAP__=" + dprCap + ";"
                    + bridgeScript;
            view.evaluateJavascript(boot, null);
        }
    }

    private String injectBridgeIntoHead(String html) {
        String viewportMeta = desktopScaleWide
                ? "<meta name=\"viewport\" content=\"width=1280, initial-scale=0.35, minimum-scale=0.2, maximum-scale=3.0, user-scalable=yes\">"
                : "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover\">";
        String flagsScript = "<script>window.__SPARK_DESKTOP_WIDE__=" + desktopScaleWide
                + ";window.__SPARK_VIEW_MODE__='" + activeViewMode + "'"
                + ";window.__SPARK_DPR_CAP__=" + dprCap + ";</script>";
        String tag = viewportMeta + flagsScript + "<script>" + bridgeScript + "</script>";
        Matcher m = HEAD_TAG_PATTERN.matcher(html);
        if (m.find()) {
            int pos = m.end();
            return html.substring(0, pos) + tag + html.substring(pos);
        }
        return tag + html;
    }

    private class SparkWebChromeClient extends WebChromeClient {
        @Override
        public void onProgressChanged(WebView view, int newProgress) {
            if (newProgress < 100) {
                progressBar.setVisibility(View.VISIBLE);
                progressBar.setProgress(newProgress);
            } else {
                progressBar.setVisibility(View.GONE);
            }
        }

        @Override
        public void onPermissionRequest(PermissionRequest request) {
            runOnUiThread(() -> request.grant(request.getResources()));
        }

        @Override
        public boolean onShowFileChooser(
                WebView webView,
                ValueCallback<Uri[]> filePathCallback,
                FileChooserParams fileChooserParams) {
            if (MainActivity.this.filePathCallback != null) {
                MainActivity.this.filePathCallback.onReceiveValue(null);
            }
            MainActivity.this.filePathCallback = filePathCallback;
            try {
                Intent intent = new Intent(Intent.ACTION_GET_CONTENT);
                intent.addCategory(Intent.CATEGORY_OPENABLE);
                intent.setType("*/*");
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                startActivityForResult(Intent.createChooser(intent, "Import Asset to Unity Spark"), REQ_FILE_CHOOSER);
                return true;
            } catch (Exception e) {
                MainActivity.this.filePathCallback = null;
                return false;
            }
        }

        @Override
        public boolean onCreateWindow(
                WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
            Dialog popupDialog = new Dialog(MainActivity.this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
            WebView popupWebView = new WebView(MainActivity.this);
            popupWebView.setLayerType(View.LAYER_TYPE_NONE, null);
            configureWebView(popupWebView);
            popupWebView.setWebChromeClient(new WebChromeClient() {
                @Override
                public void onCloseWindow(WebView window) {
                    popupDialog.dismiss();
                    window.destroy();
                }
            });
            popupWebView.setWebViewClient(new WebViewClient() {
                @Override
                public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest req) {
                    Uri u = req.getUrl();
                    if (u != null && "spark.unity.com".equalsIgnoreCase(u.getHost())) {
                        popupDialog.dismiss();
                        MainActivity.this.webView.loadUrl(u.toString());
                        return true;
                    }
                    return false;
                }
            });
            popupDialog.setContentView(popupWebView);
            popupDialog.setOnDismissListener(d -> CookieManager.getInstance().flush());
            popupDialog.show();

            WebView.WebViewTransport transport = (WebView.WebViewTransport) resultMsg.obj;
            transport.setWebView(popupWebView);
            resultMsg.sendToTarget();
            return true;
        }

        @Override
        public boolean onJsAlert(WebView view, String url, String message, JsResult result) {
            new AlertDialog.Builder(MainActivity.this)
                    .setMessage(message)
                    .setPositiveButton("OK", (d, w) -> result.confirm())
                    .setOnCancelListener(d -> result.cancel())
                    .show();
            return true;
        }

        @Override
        public boolean onJsConfirm(WebView view, String url, String message, JsResult result) {
            new AlertDialog.Builder(MainActivity.this)
                    .setMessage(message)
                    .setPositiveButton("OK", (d, w) -> result.confirm())
                    .setNegativeButton("Cancel", (d, w) -> result.cancel())
                    .setOnCancelListener(d -> result.cancel())
                    .show();
            return true;
        }

        @Override
        public boolean onJsPrompt(WebView view, String url, String message, String defaultValue, JsPromptResult result) {
            final EditText input = new EditText(MainActivity.this);
            input.setText(defaultValue);
            new AlertDialog.Builder(MainActivity.this)
                    .setMessage(message)
                    .setView(input)
                    .setPositiveButton("OK", (d, w) -> result.confirm(input.getText().toString()))
                    .setNegativeButton("Cancel", (d, w) -> result.cancel())
                    .show();
            return true;
        }

        @Override
        public boolean onConsoleMessage(ConsoleMessage consoleMessage) {
            return super.onConsoleMessage(consoleMessage);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_FILE_CHOOSER && filePathCallback != null) {
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                ClipData clip = data.getClipData();
                if (clip != null && clip.getItemCount() > 0) {
                    results = new Uri[clip.getItemCount()];
                    for (int i = 0; i < clip.getItemCount(); i++) {
                        results[i] = clip.getItemAt(i).getUri();
                    }
                } else if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                }
            }
            filePathCallback.onReceiveValue(results);
            filePathCallback = null;
        }
    }

    @SuppressLint("ClickableViewAccessibility")
    private void buildPlaytestPad(FrameLayout root) {
        padOverlay = new FrameLayout(this);
        padOverlay.setVisibility(View.GONE);

        // Left: Compact WASD D-Pad
        GridLayout dpad = new GridLayout(this);
        dpad.setRowCount(3);
        dpad.setColumnCount(3);
        addPadKey(dpad, 0, 1, "W", "w", "KeyW", 87);
        addPadKey(dpad, 1, 0, "A", "a", "KeyA", 65);
        addPadKey(dpad, 1, 2, "D", "d", "KeyD", 68);
        addPadKey(dpad, 2, 1, "S", "s", "KeyS", 83);
        FrameLayout.LayoutParams dpadParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        dpadParams.gravity = Gravity.BOTTOM | Gravity.START;
        dpadParams.setMargins(dp(12), dp(10), dp(10), dp(58));
        padOverlay.addView(dpad, dpadParams);

        // Right: Jump (Space) + Action (E)
        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        Button eBtn = makePadHoldButton("E", "e", "KeyE", 69, dp(46), dp(46));
        Button spBtn = makePadHoldButton("JUMP", " ", "Space", 32, dp(68), dp(46));
        LinearLayout.LayoutParams spLp = new LinearLayout.LayoutParams(dp(68), dp(46));
        spLp.leftMargin = dp(8);
        spBtn.setLayoutParams(spLp);
        actions.addView(eBtn);
        actions.addView(spBtn);
        FrameLayout.LayoutParams actParams = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        actParams.gravity = Gravity.BOTTOM | Gravity.END;
        actParams.setMargins(dp(10), dp(10), dp(12), dp(58));
        padOverlay.addView(actions, actParams);

        root.addView(padOverlay, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
    }

    private void addPadKey(GridLayout grid, int r, int c, String label, String key, String code, int keyCode) {
        Button b = makePadHoldButton(label, key, code, keyCode, dp(42), dp(42));
        GridLayout.LayoutParams lp = new GridLayout.LayoutParams(
                GridLayout.spec(r), GridLayout.spec(c));
        lp.width = dp(42);
        lp.height = dp(42);
        lp.setMargins(dp(2), dp(2), dp(2), dp(2));
        b.setLayoutParams(lp);
        grid.addView(b);
    }

    @SuppressLint("ClickableViewAccessibility")
    private Button makePadHoldButton(String label, String key, String code, int keyCode, int w, int h) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        b.setTextColor(Color.WHITE);
        b.setPadding(0, 0, 0, 0);
        b.setMinimumWidth(w);
        b.setMinimumHeight(h);
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor("#991E293B"));
        gd.setCornerRadius(dp(12));
        gd.setStroke(dp(1), Color.parseColor("#64748B"));
        b.setBackground(gd);

        b.setOnTouchListener((v, ev) -> {
            int act = ev.getActionMasked();
            if (act == MotionEvent.ACTION_DOWN) {
                gd.setColor(Color.parseColor("#CC2563EB"));
                evalBridge("window.__sparkMobile && window.__sparkMobile.keyEvent('keydown','" + key + "','" + code + "'," + keyCode + ")");
                return true;
            } else if (act == MotionEvent.ACTION_UP || act == MotionEvent.ACTION_CANCEL) {
                gd.setColor(Color.parseColor("#991E293B"));
                evalBridge("window.__sparkMobile && window.__sparkMobile.keyEvent('keyup','" + key + "','" + code + "'," + keyCode + ")");
                return true;
            }
            return false;
        });
        return b;
    }

    @SuppressLint("ClickableViewAccessibility")
    private void buildFloatingDock(FrameLayout root) {
        dockContainer = new LinearLayout(this);
        dockContainer.setOrientation(LinearLayout.HORIZONTAL);
        dockContainer.setGravity(Gravity.CENTER_VERTICAL);
        dockContainer.setPadding(dp(4), dp(4), dp(4), dp(4));

        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#E6141824"));
        bg.setCornerRadius(dp(18));
        bg.setStroke(dp(1), Color.parseColor("#334155"));
        dockContainer.setBackground(bg);

        togglePillBtn = makeChip("Spark", true);
        final float[] dragStart = new float[4];
        final boolean[] dragging = new boolean[1];
        togglePillBtn.setOnTouchListener((v, ev) -> {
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
                    if (dragging[0]) return true;
                    return false;
            }
            return false;
        });
        togglePillBtn.setOnClickListener(v -> {
            dockExpanded = !dockExpanded;
            dockRows.setVisibility(dockExpanded ? View.VISIBLE : View.GONE);
            togglePillBtn.setText(dockExpanded ? "×" : "Spark");
        });
        dockContainer.addView(togglePillBtn);

        dockRows = new LinearLayout(this);
        dockRows.setOrientation(LinearLayout.VERTICAL);
        dockRows.setVisibility(View.GONE);

        // Row 1: Lifecycle & Layout Switcher
        HorizontalScrollView row1Scroll = new HorizontalScrollView(this);
        row1Scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout row1 = new LinearLayout(this);
        row1.setOrientation(LinearLayout.HORIZONTAL);
        row1.setGravity(Gravity.CENTER_VERTICAL);

        for (String[] vm : new String[][]{
                {"split", "Split"},
                {"chat", "Chat"},
                {"scene", "3D Scene"},
                {"tools", "Tools"}
        }) {
            Button b = makeChip(vm[1], vm[0].equals(activeViewMode));
            b.setOnClickListener(v -> setViewMode(vm[0]));
            viewButtons.put(vm[0], b);
            row1.addView(b);
        }

        Button promptsBtn = makeChip("Prompts", false);
        promptsBtn.setOnClickListener(v -> showPromptTemplates());
        row1.addView(promptsBtn);

        padBtn = makeChip("Pad", false);
        padBtn.setOnClickListener(v -> {
            padVisible = !padVisible;
            padOverlay.setVisibility(padVisible ? View.VISIBLE : View.GONE);
            styleChip(padBtn, padVisible);
        });
        row1.addView(padBtn);

        perfBtn = makeChip("1.0x FPS", true);
        perfBtn.setOnClickListener(v -> cyclePerfCap());
        row1.addView(perfBtn);

        orientBtn = makeChip("Land", false);
        orientBtn.setOnClickListener(v -> {
            landscapeLocked = !landscapeLocked;
            setRequestedOrientation(landscapeLocked
                    ? ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
                    : ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
            styleChip(orientBtn, landscapeLocked);
        });
        row1.addView(orientBtn);

        scaleBtn = makeChip("Mobile", !desktopScaleWide);
        scaleBtn.setOnClickListener(v -> {
            desktopScaleWide = !desktopScaleWide;
            scaleBtn.setText(desktopScaleWide ? "1280px" : "Mobile");
            styleChip(scaleBtn, !desktopScaleWide);
            webView.getSettings().setLoadWithOverviewMode(desktopScaleWide);
            webView.reload();
        });
        row1.addView(scaleBtn);

        Button homeBtn = makeChip("Home", false);
        homeBtn.setOnClickListener(v -> webView.loadUrl(DEFAULT_SPARK_URL));
        row1.addView(homeBtn);

        Button reloadBtn = makeChip("Reload", false);
        reloadBtn.setOnClickListener(v -> webView.reload());
        row1.addView(reloadBtn);

        row1Scroll.addView(row1);
        dockRows.addView(row1Scroll);

        // Row 2: 3D Viewport Controls, Modifiers & Diagnostics
        HorizontalScrollView row2Scroll = new HorizontalScrollView(this);
        row2Scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout.LayoutParams r2p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        r2p.topMargin = dp(4);
        row2Scroll.setLayoutParams(r2p);

        LinearLayout row2 = new LinearLayout(this);
        row2.setOrientation(LinearLayout.HORIZONTAL);
        row2.setGravity(Gravity.CENTER_VERTICAL);

        for (String[] m : new String[][]{
                {"touch", "Touch"},
                {"lmb", "LMB"},
                {"orbit", "Orbit"},
                {"pan", "Pan"}
        }) {
            Button b = makeChip(m[1], m[0].equals(activeMode));
            b.setOnClickListener(v -> setInputMode(m[0]));
            modeButtons.put(m[0], b);
            row2.addView(b);
        }

        altBtn = makeChip("Alt", false);
        altBtn.setOnClickListener(v -> {
            altOn = !altOn;
            styleChip(altBtn, altOn);
            evalBridge("window.__sparkMobile && window.__sparkMobile.setMod('altKey'," + altOn + ")");
        });
        row2.addView(altBtn);

        shiftBtn = makeChip("Shift", false);
        shiftBtn.setOnClickListener(v -> {
            shiftOn = !shiftOn;
            styleChip(shiftBtn, shiftOn);
            evalBridge("window.__sparkMobile && window.__sparkMobile.setMod('shiftKey'," + shiftOn + ")");
        });
        row2.addView(shiftBtn);

        ctrlBtn = makeChip("Ctrl", false);
        ctrlBtn.setOnClickListener(v -> {
            ctrlOn = !ctrlOn;
            styleChip(ctrlBtn, ctrlOn);
            evalBridge("window.__sparkMobile && window.__sparkMobile.setMod('ctrlKey'," + ctrlOn + ")");
        });
        row2.addView(ctrlBtn);

        Button fBtn = makeChip("F", false);
        fBtn.setOnClickListener(v -> evalBridge("window.__sparkMobile && window.__sparkMobile.sendKey('f','KeyF',70)"));
        row2.addView(fBtn);

        Button escBtn = makeChip("Esc", false);
        escBtn.setOnClickListener(v -> evalBridge("window.__sparkMobile && window.__sparkMobile.sendKey('Escape','Escape',27)"));
        row2.addView(escBtn);

        Button kbdBtn = makeChip("Kbd", false);
        kbdBtn.setOnClickListener(v -> {
            webView.requestFocus();
            InputMethodManager imm = (InputMethodManager) getSystemService(Context.INPUT_METHOD_SERVICE);
            if (imm != null) imm.toggleSoftInput(InputMethodManager.SHOW_FORCED, 0);
        });
        row2.addView(kbdBtn);

        Button diagBtn = makeChip("GPU", false);
        diagBtn.setOnClickListener(v -> showDiagnostics());
        row2.addView(diagBtn);

        Button urlBtn = makeChip("URL", false);
        urlBtn.setOnClickListener(v -> promptUrl());
        row2.addView(urlBtn);

        row2Scroll.addView(row2);
        dockRows.addView(row2Scroll);

        dockContainer.addView(dockRows);

        FrameLayout.LayoutParams params = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT);
        params.gravity = Gravity.BOTTOM | Gravity.START;
        params.setMargins(dp(10), dp(10), dp(10), dp(12));
        root.addView(dockContainer, params);
    }

    private void cyclePerfCap() {
        if (dprCap == 1.0) {
            dprCap = 1.25;
            perfBtn.setText("1.25x Bal");
            styleChip(perfBtn, true);
        } else if (dprCap == 1.25) {
            dprCap = 1.5;
            perfBtn.setText("1.5x HD");
            styleChip(perfBtn, true);
        } else if (dprCap == 1.5) {
            dprCap = 0.0;
            perfBtn.setText("Native");
            styleChip(perfBtn, false);
        } else {
            dprCap = 1.0;
            perfBtn.setText("1.0x FPS");
            styleChip(perfBtn, true);
        }
        evalBridge("window.__sparkMobile && window.__sparkMobile.setDprCap(" + dprCap + ")");
        Toast.makeText(this, "Render scale: " + perfBtn.getText(), Toast.LENGTH_SHORT).show();
    }

    private void showPromptTemplates() {
        String[] labels = new String[VIBE_PROMPTS.length];
        for (int i = 0; i < VIBE_PROMPTS.length; i++) {
            labels[i] = VIBE_PROMPTS[i][0];
        }
        new AlertDialog.Builder(this)
                .setTitle("Vibe-Code Game Prompts")
                .setItems(labels, (d, idx) -> {
                    String promptText = VIBE_PROMPTS[idx][1]
                            .replace("\\", "\\\\")
                            .replace("'", "\\'");
                    if ("scene".equals(activeViewMode) || "tools".equals(activeViewMode)) {
                        setViewMode("split");
                    }
                    webView.evaluateJavascript(
                            "window.__sparkMobile && window.__sparkMobile.insertPrompt('" + promptText + "')",
                            res -> {
                                if (!"true".equals(res)) {
                                    Toast.makeText(this, "Open a project chat first", Toast.LENGTH_SHORT).show();
                                }
                            });
                })
                .setNegativeButton("Close", null)
                .show();
    }

    private void setViewMode(String viewMode) {
        activeViewMode = viewMode;
        for (Map.Entry<String, Button> e : viewButtons.entrySet()) {
            styleChip(e.getValue(), e.getKey().equals(viewMode));
        }
        evalBridge("window.__sparkMobile && window.__sparkMobile.setViewMode('" + viewMode + "')");
    }

    private void setInputMode(String mode) {
        activeMode = mode;
        for (Map.Entry<String, Button> e : modeButtons.entrySet()) {
            styleChip(e.getValue(), e.getKey().equals(mode));
        }
        evalBridge("window.__sparkMobile && window.__sparkMobile.setMode('" + mode + "')");
    }

    private void evalBridge(String js) {
        if (webView != null) {
            webView.evaluateJavascript(js, null);
        }
    }

    private void showDiagnostics() {
        if (webView != null) {
            webView.evaluateJavascript(
                    "(function(){ window.__sparkLastDiag = null; if(window.__sparkMobile){ window.__sparkMobile.diagnostics().then(d => { window.__sparkLastDiag = JSON.stringify(d, null, 2); }); } })()",
                    null);
            webView.postDelayed(() -> webView.evaluateJavascript(
                    "window.__sparkLastDiag || 'Pending...'",
                    json -> {
                        String clean = json == null ? "" : json.replace("\\n", "\n").replace("\\\"", "\"");
                        if (clean.startsWith("\"") && clean.endsWith("\"") && clean.length() >= 2) {
                            clean = clean.substring(1, clean.length() - 1);
                        }
                        new AlertDialog.Builder(MainActivity.this)
                                .setTitle("Spark Mobile GPU & Layout Diagnostics")
                                .setMessage(clean)
                                .setPositiveButton("Close", null)
                                .show();
                    }), 350);
        }
    }

    private void promptUrl() {
        EditText input = new EditText(this);
        input.setText(webView.getUrl() != null ? webView.getUrl() : DEFAULT_SPARK_URL);
        input.setSingleLine(true);
        new AlertDialog.Builder(this)
                .setTitle("Open Unity Spark URL")
                .setView(input)
                .setPositiveButton("Go", (d, w) -> {
                    String u = input.getText().toString().trim();
                    if (u.startsWith("https://")) {
                        webView.loadUrl(u);
                    } else {
                        Toast.makeText(this, "Enter an https:// URL", Toast.LENGTH_SHORT).show();
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private Button makeChip(String text, boolean active) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        b.setPadding(dp(10), dp(4), dp(10), dp(4));
        b.setMinimumWidth(0);
        b.setMinWidth(0);
        b.setMinimumHeight(dp(28));
        b.setMinHeight(dp(28));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(28));
        lp.setMargins(dp(3), 0, dp(3), 0);
        b.setLayoutParams(lp);
        styleChip(b, active);
        return b;
    }

    private void styleChip(Button b, boolean active) {
        GradientDrawable gd = new GradientDrawable();
        gd.setCornerRadius(dp(12));
        if (active) {
            gd.setColor(Color.parseColor("#2563EB"));
            b.setTextColor(Color.WHITE);
        } else {
            gd.setColor(Color.parseColor("#1E2433"));
            gd.setStroke(dp(1), Color.parseColor("#334155"));
            b.setTextColor(Color.parseColor("#CBD5E1"));
        }
        b.setBackground(gd);
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK && webView != null && webView.canGoBack()) {
            webView.goBack();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }
}
