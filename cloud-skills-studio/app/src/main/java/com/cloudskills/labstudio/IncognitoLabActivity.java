package com.cloudskills.labstudio;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.Message;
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
import android.webkit.WebStorage;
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

/**
 * True process-isolated Incognito Lab Sandbox (:incognito process).
 * Uses WebView.setDataDirectorySuffix("incognito") so temporary Qwiklabs/Skills Boost
 * student Google accounts never collide with the user's personal Google session.
 */
public class IncognitoLabActivity extends Activity {

    public static final String EXTRA_URL = "url";
    public static final String EXTRA_USERNAME = "username";
    public static final String EXTRA_PASSWORD = "password";
    public static final String EXTRA_PROJECT_ID = "project_id";
    public static final String EXTRA_LAB_TITLE = "lab_title";
    public static final String EXTRA_FRESH = "fresh_session";

    private static final int REQ_FILE_CHOOSER = 5201;

    private WebView webView;
    private ProgressBar progressBar;
    private EditText urlBox;
    private LinearLayout credHud;
    private TextView credSummaryText;
    private TextView timerBadge;
    private Button desktopBtn;
    private CursorDockController cursorDock;
    private BrowserDatabase db;
    private AppSettings settings;

    private String bridgeScript = "";
    private String labUsername = "";
    private String labPassword = "";
    private String labProjectId = "";
    private String labTitle = "Incognito Lab Sandbox";
    private boolean desktopMode = true;
    private int desktopWidthPx = 1280;
    private boolean credHudVisible = true;
    private long sessionStartMs = System.currentTimeMillis();
    private ValueCallback<Uri[]> filePathCallback;

    private final Handler timerHandler = new Handler(Looper.getMainLooper());
    private final Runnable timerTick = new Runnable() {
        @Override
        public void run() {
            if (timerBadge != null) {
                long sec = Math.max(0, (System.currentTimeMillis() - sessionStartMs) / 1000);
                long m = sec / 60;
                long s = sec % 60;
                timerBadge.setText(String.format("%02d:%02d", m, s));
            }
            timerHandler.postDelayed(this, 1000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 28) {
            try {
                WebView.setDataDirectorySuffix("incognito");
            } catch (Exception ignored) {}
        }

        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
        if (Build.VERSION.SDK_INT >= 21) {
            getWindow().setStatusBarColor(Color.parseColor("#1E1035"));
            getWindow().setNavigationBarColor(Color.parseColor("#0B0D12"));
        }

        db = new BrowserDatabase(this);
        settings = new AppSettings(this);
        desktopMode = settings.isDesktopUa();
        desktopWidthPx = settings.getDesktopWidthPx();
        bridgeScript = WebViewConfigHelper.loadAssetText(this, "skills_bridge.js");

        LinearLayout rootShell = new LinearLayout(this);
        rootShell.setOrientation(LinearLayout.VERTICAL);
        rootShell.setBackgroundColor(Color.parseColor("#0B0D12"));
        rootShell.setOnApplyWindowInsetsListener((v, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets sys = insets.getInsets(
                        WindowInsets.Type.statusBars()
                                | WindowInsets.Type.navigationBars()
                                | WindowInsets.Type.displayCutout()
                                | WindowInsets.Type.ime());
                v.setPadding(sys.left, sys.top, sys.right, sys.bottom);
                return WindowInsets.CONSUMED;
            }
            return insets;
        });

        rootShell.addView(buildIncognitoToolbar());
        rootShell.addView(buildCredentialHud());

        FrameLayout contentArea = new FrameLayout(this);
        LinearLayout.LayoutParams caLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1.0f);
        contentArea.setLayoutParams(caLp);

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#0B0D12"));
        WebViewConfigHelper.configure(webView, desktopMode, settings.getTextZoom());
        webView.addJavascriptInterface(new IncognitoJsBridge(), "AndroidSkills");
        webView.setDownloadListener((url, ua, disp, mime, len) ->
                DownloadHelper.downloadHttpUrl(IncognitoLabActivity.this, db, url, ua, disp, mime));
        webView.setWebViewClient(new IncognitoWebViewClient());
        webView.setWebChromeClient(new IncognitoWebChromeClient());
        contentArea.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(View.GONE);
        contentArea.addView(progressBar, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));

        cursorDock = new CursorDockController(this, () -> webView);
        cursorDock.attach(contentArea);

        rootShell.addView(contentArea);
        setContentView(rootShell);

        applyIntent(getIntent());
        timerHandler.post(timerTick);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        applyIntent(intent);
    }

    private void applyIntent(Intent intent) {
        if (intent == null) return;
        boolean fresh = intent.getBooleanExtra(EXTRA_FRESH, false);
        if (fresh) {
            wipeIncognitoStorage(false);
            sessionStartMs = System.currentTimeMillis();
        }
        String u = intent.getStringExtra(EXTRA_USERNAME);
        String p = intent.getStringExtra(EXTRA_PASSWORD);
        String proj = intent.getStringExtra(EXTRA_PROJECT_ID);
        String title = intent.getStringExtra(EXTRA_LAB_TITLE);
        if (u != null && !u.isEmpty()) labUsername = u;
        if (p != null && !p.isEmpty()) labPassword = p;
        if (proj != null && !proj.isEmpty()) labProjectId = proj;
        if (title != null && !title.isEmpty()) labTitle = title;

        refreshCredHud();

        String targetUrl = intent.getStringExtra(EXTRA_URL);
        if (targetUrl == null || targetUrl.isEmpty()) {
            targetUrl = "https://console.cloud.google.com/";
        }
        if (targetUrl.startsWith("https://")) {
            urlBox.setText(targetUrl);
            webView.loadUrl(targetUrl);
        }
    }

    private LinearLayout buildIncognitoToolbar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.VERTICAL);
        bar.setBackgroundColor(Color.parseColor("#1E1035"));
        bar.setPadding(dp(8), dp(6), dp(8), dp(6));

        LinearLayout topRow = new LinearLayout(this);
        topRow.setOrientation(LinearLayout.HORIZONTAL);
        topRow.setGravity(Gravity.CENTER_VERTICAL);

        TextView badge = new TextView(this);
        badge.setText("INCOGNITO");
        badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10);
        badge.setTextColor(Color.parseColor("#E9D5FF"));
        badge.setPadding(dp(7), dp(3), dp(7), dp(3));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#6D28D9"));
        bg.setCornerRadius(dp(8));
        badge.setBackground(bg);
        topRow.addView(badge);

        urlBox = new EditText(this);
        urlBox.setSingleLine(true);
        urlBox.setImeOptions(EditorInfo.IME_ACTION_GO);
        urlBox.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        urlBox.setTextColor(Color.WHITE);
        urlBox.setHintTextColor(Color.parseColor("#94A3B8"));
        urlBox.setHint("https://console.cloud.google.com");
        urlBox.setPadding(dp(10), dp(5), dp(10), dp(5));
        GradientDrawable ubBg = new GradientDrawable();
        ubBg.setColor(Color.parseColor("#0F172A"));
        ubBg.setCornerRadius(dp(10));
        ubBg.setStroke(dp(1), Color.parseColor("#4C1D95"));
        urlBox.setBackground(ubBg);
        urlBox.setOnEditorActionListener((v, actionId, event) -> {
            String raw = urlBox.getText().toString().trim();
            if (!raw.startsWith("https://") && !raw.startsWith("http://")) {
                raw = "https://" + raw;
            }
            if (raw.startsWith("https://")) {
                webView.loadUrl(raw);
            } else {
                Toast.makeText(this, "HTTPS URLs only in Incognito Sandbox", Toast.LENGTH_SHORT).show();
            }
            return true;
        });
        LinearLayout.LayoutParams uLp = new LinearLayout.LayoutParams(0, dp(34), 1.0f);
        uLp.setMargins(dp(6), 0, dp(6), 0);
        topRow.addView(urlBox, uLp);

        timerBadge = new TextView(this);
        timerBadge.setText("00:00");
        timerBadge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        timerBadge.setTextColor(Color.parseColor("#C4B5FD"));
        timerBadge.setPadding(dp(6), 0, dp(4), 0);
        topRow.addView(timerBadge);

        bar.addView(topRow);

        HorizontalScrollView actScroll = new HorizontalScrollView(this);
        actScroll.setHorizontalScrollBarEnabled(false);
        LinearLayout actRow = new LinearLayout(this);
        actRow.setOrientation(LinearLayout.HORIZONTAL);
        actRow.setPadding(0, dp(6), 0, 0);

        actRow.addView(makeBarBtn("◀", "#2E1065", () -> { if (webView.canGoBack()) webView.goBack(); }));
        actRow.addView(makeBarBtn("↻", "#2E1065", () -> webView.reload()));
        actRow.addView(makeBarBtn("Lab Guide", "#0284C7", () -> {
            Intent back = new Intent(this, MainActivity.class);
            back.addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
            startActivity(back);
        }));
        actRow.addView(makeBarBtn("Creds", "#4C1D95", () -> {
            credHudVisible = !credHudVisible;
            credHud.setVisibility(credHudVisible ? View.VISIBLE : View.GONE);
        }));
        desktopBtn = makeBarBtn(desktopMode ? "PC 1280" : "Mobile", "#0F766E", () -> {
            desktopMode = !desktopMode;
            desktopWidthPx = desktopMode ? 1280 : 0;
            desktopBtn.setText(desktopMode ? "PC 1280" : "Mobile");
            webView.getSettings().setUserAgentString(desktopMode ? WebViewConfigHelper.DESKTOP_UA : WebViewConfigHelper.MOBILE_UA);
            webView.getSettings().setLoadWithOverviewMode(desktopMode);
            webView.evaluateJavascript("window.__skillsBridge && window.__skillsBridge.setDesktopMode(" + desktopMode + "," + desktopWidthPx + ")", null);
            webView.reload();
        });
        actRow.addView(desktopBtn);
        actRow.addView(makeBarBtn("Mouse", "#334155", () -> {
            boolean next = !cursorDock.isDockVisible();
            cursorDock.setDockVisible(next);
            if (next) cursorDock.toggleExpanded();
        }));
        actRow.addView(makeBarBtn("PDF", "#2E1065", () -> WebViewConfigHelper.printPageAsPdf(this, webView, labTitle)));
        actRow.addView(makeBarBtn("Burn & Wipe", "#991B1B", () -> confirmBurnSession()));

        actScroll.addView(actRow);
        bar.addView(actScroll);
        return bar;
    }

    private LinearLayout buildCredentialHud() {
        credHud = new LinearLayout(this);
        credHud.setOrientation(LinearLayout.VERTICAL);
        credHud.setBackgroundColor(Color.parseColor("#141B2D"));
        credHud.setPadding(dp(10), dp(6), dp(10), dp(6));

        credSummaryText = new TextView(this);
        credSummaryText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        credSummaryText.setTextColor(Color.parseColor("#E2E8F0"));
        credHud.addView(credSummaryText);

        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout chips = new LinearLayout(this);
        chips.setOrientation(LinearLayout.HORIZONTAL);
        chips.setPadding(0, dp(4), 0, 0);

        chips.addView(makeBarBtn("Copy Email", "#1E293B", () -> copyToClip("Lab Email", labUsername)));
        chips.addView(makeBarBtn("Copy Password", "#1E293B", () -> copyToClip("Lab Password", labPassword)));
        chips.addView(makeBarBtn("Copy Project", "#1E293B", () -> copyToClip("GCP Project ID", labProjectId)));
        chips.addView(makeBarBtn("Auto-Fill Sign-In", "#2563EB", this::autoFillGoogleSignIn));

        scroll.addView(chips);
        credHud.addView(scroll);
        refreshCredHud();
        return credHud;
    }

    private void refreshCredHud() {
        boolean hasAny = !labUsername.isEmpty() || !labPassword.isEmpty() || !labProjectId.isEmpty();
        if (!hasAny) {
            credSummaryText.setText("Isolated Incognito Sandbox ready. Start a lab in skills.google to auto-load credentials here.");
        } else {
            credSummaryText.setText(
                    "Lab: " + labTitle
                            + (labUsername.isEmpty() ? "" : "\nUser: " + labUsername)
                            + (labProjectId.isEmpty() ? "" : "  |  Project: " + labProjectId)
            );
        }
    }

    private void autoFillGoogleSignIn() {
        if (labUsername.isEmpty() && labPassword.isEmpty()) {
            Toast.makeText(this, "No lab credentials loaded yet", Toast.LENGTH_SHORT).show();
            return;
        }
        String u = labUsername.replace("\\", "\\\\").replace("'", "\\'");
        String p = labPassword.replace("\\", "\\\\").replace("'", "\\'");
        webView.evaluateJavascript(
                "window.__skillsBridge && window.__skillsBridge.fillGoogleLogin('" + u + "','" + p + "')",
                res -> Toast.makeText(this, "Auto-fill: " + res, Toast.LENGTH_SHORT).show()
        );
    }

    private void copyToClip(String label, String val) {
        if (val == null || val.isEmpty()) {
            Toast.makeText(this, label + " not set", Toast.LENGTH_SHORT).show();
            return;
        }
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm != null) {
            cm.setPrimaryClip(ClipData.newPlainText(label, val));
            Toast.makeText(this, "Copied " + label, Toast.LENGTH_SHORT).show();
        }
    }

    private void confirmBurnSession() {
        new AlertDialog.Builder(this)
                .setTitle("Burn Incognito Lab Session?")
                .setMessage("Clears all Incognito cookies, Google lab sign-in, cache, and storage in the isolated sandbox.")
                .setPositiveButton("Burn & Exit", (d, w) -> {
                    wipeIncognitoStorage(true);
                    finishAndRemoveTask();
                })
                .setNeutralButton("Burn & Reload", (d, w) -> {
                    wipeIncognitoStorage(true);
                    sessionStartMs = System.currentTimeMillis();
                    webView.loadUrl("https://console.cloud.google.com/");
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void wipeIncognitoStorage(boolean showToast) {
        try {
            CookieManager.getInstance().removeAllCookies(null);
            CookieManager.getInstance().flush();
            WebStorage.getInstance().deleteAllData();
            if (webView != null) {
                webView.clearCache(true);
                webView.clearHistory();
                webView.clearFormData();
            }
            if (showToast) {
                Toast.makeText(this, "Incognito session wiped clean", Toast.LENGTH_SHORT).show();
            }
        } catch (Exception ignored) {}
    }

    private class IncognitoWebViewClient extends WebViewClient {
        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            return WebViewConfigHelper.maybeInterceptDesktopHtml(
                    request,
                    desktopMode,
                    desktopWidthPx,
                    getResources().getDisplayMetrics().density,
                    getResources().getDisplayMetrics().widthPixels);
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap favicon) {
            super.onPageStarted(view, url, favicon);
            if (url != null) urlBox.setText(url);
            injectBridge(view);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            if (url != null) urlBox.setText(url);
            injectBridge(view);
            cursorDock.syncCursorToWebView(view);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (uri == null) return false;
            String s = uri.getScheme();
            if ("https".equalsIgnoreCase(s)) return false;
            if ("http".equalsIgnoreCase(s)) {
                Toast.makeText(IncognitoLabActivity.this, "Blocked insecure HTTP in Incognito", Toast.LENGTH_SHORT).show();
                return true;
            }
            return true;
        }
    }

    private class IncognitoWebChromeClient extends WebChromeClient {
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
        public boolean onShowFileChooser(WebView wv, ValueCallback<Uri[]> cb, FileChooserParams params) {
            if (filePathCallback != null) filePathCallback.onReceiveValue(null);
            filePathCallback = cb;
            try {
                Intent i = new Intent(Intent.ACTION_GET_CONTENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                i.setType("*/*");
                startActivityForResult(Intent.createChooser(i, "Select File"), REQ_FILE_CHOOSER);
                return true;
            } catch (Exception e) {
                filePathCallback = null;
                return false;
            }
        }

        @Override
        public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
            Dialog popup = new Dialog(IncognitoLabActivity.this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
            WebView pwv = new WebView(IncognitoLabActivity.this);
            WebViewConfigHelper.configure(pwv, desktopMode, settings.getTextZoom());
            pwv.setWebChromeClient(new WebChromeClient() {
                @Override
                public void onCloseWindow(WebView window) {
                    popup.dismiss();
                    window.destroy();
                }
            });
            pwv.setWebViewClient(new WebViewClient());
            popup.setContentView(pwv);
            popup.show();
            WebView.WebViewTransport tr = (WebView.WebViewTransport) resultMsg.obj;
            tr.setWebView(pwv);
            resultMsg.sendToTarget();
            return true;
        }

        @Override
        public boolean onJsAlert(WebView v, String url, String msg, JsResult res) {
            new AlertDialog.Builder(IncognitoLabActivity.this).setMessage(msg)
                    .setPositiveButton("OK", (d, w) -> res.confirm()).show();
            return true;
        }

        @Override
        public boolean onJsConfirm(WebView v, String url, String msg, JsResult res) {
            new AlertDialog.Builder(IncognitoLabActivity.this).setMessage(msg)
                    .setPositiveButton("OK", (d, w) -> res.confirm())
                    .setNegativeButton("Cancel", (d, w) -> res.cancel()).show();
            return true;
        }

        @Override
        public boolean onJsPrompt(WebView v, String url, String msg, String def, JsPromptResult res) {
            EditText et = new EditText(IncognitoLabActivity.this);
            et.setText(def);
            new AlertDialog.Builder(IncognitoLabActivity.this).setMessage(msg).setView(et)
                    .setPositiveButton("OK", (d, w) -> res.confirm(et.getText().toString()))
                    .setNegativeButton("Cancel", (d, w) -> res.cancel()).show();
            return true;
        }
    }

    private class IncognitoJsBridge {
        @JavascriptInterface
        public void saveBase64Download(String filename, String mimeType, String base64Data) {
            DownloadHelper.saveBase64(IncognitoLabActivity.this, db, filename, mimeType, base64Data);
        }

        @JavascriptInterface
        public void downloadUrl(String url, String filename) {
            runOnUiThread(() -> DownloadHelper.downloadHttpUrl(
                    IncognitoLabActivity.this, db, url,
                    desktopMode ? WebViewConfigHelper.DESKTOP_UA : WebViewConfigHelper.MOBILE_UA,
                    filename, null));
        }

        @JavascriptInterface
        public void openInIncognito(String url) {
            runOnUiThread(() -> { if (url != null && url.startsWith("https://")) webView.loadUrl(url); });
        }

        @JavascriptInterface
        public void openInNewTab(String url) {
            runOnUiThread(() -> { if (url != null && url.startsWith("https://")) webView.loadUrl(url); });
        }

        @JavascriptInterface
        public void showToast(String msg) {
            runOnUiThread(() -> Toast.makeText(IncognitoLabActivity.this, msg, Toast.LENGTH_SHORT).show());
        }

        @JavascriptInterface
        public void onLabCredentialsDetected(String json) {}
    }

    private void injectBridge(WebView v) {
        if (!bridgeScript.isEmpty()) {
            v.evaluateJavascript(
                    "window.__SKILLS_DESKTOP_MODE__=" + desktopMode
                            + ";window.__SKILLS_DESKTOP_WIDTH__=" + desktopWidthPx + ";"
                            + bridgeScript,
                    null);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_FILE_CHOOSER && filePathCallback != null) {
            Uri[] out = (resultCode == RESULT_OK && data != null && data.getData() != null)
                    ? new Uri[]{data.getData()} : null;
            filePathCallback.onReceiveValue(out);
            filePathCallback = null;
        }
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK && webView != null && webView.canGoBack()) {
            webView.goBack();
            return true;
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    protected void onDestroy() {
        timerHandler.removeCallbacks(timerTick);
        super.onDestroy();
    }

    private Button makeBarBtn(String label, String bgHex, Runnable onClick) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        b.setTextColor(Color.WHITE);
        b.setPadding(dp(10), dp(3), dp(10), dp(3));
        b.setMinimumWidth(0);
        b.setMinWidth(0);
        b.setMinimumHeight(dp(28));
        b.setMinHeight(dp(28));
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(bgHex));
        gd.setCornerRadius(dp(9));
        b.setBackground(gd);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(28));
        lp.setMargins(0, 0, dp(5), 0);
        b.setLayoutParams(lp);
        b.setOnClickListener(v -> onClick.run());
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
