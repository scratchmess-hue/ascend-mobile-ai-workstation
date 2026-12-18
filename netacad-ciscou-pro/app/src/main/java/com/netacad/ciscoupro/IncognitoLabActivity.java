package com.netacad.ciscoupro;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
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
 * Isolated Incognito Sandbox (:incognito process) for NetAcad / Cisco U secondary accounts,
 * exam sandboxes, and clean SSO testing.
 */
public class IncognitoLabActivity extends Activity {

    public static final String EXTRA_URL = "url";
    public static final String EXTRA_FRESH = "fresh";
    private static final int REQ_FILE_CHOOSER = 6201;

    private WebView webView;
    private ProgressBar progressBar;
    private EditText urlBox;
    private Button desktopBtn;
    private CursorDockController cursorDock;
    private NetAcadDatabase db;
    private AppSettings settings;
    private String bridgeScript = "";
    private boolean desktopMode = true;
    private int desktopWidthPx = 1280;
    private ValueCallback<Uri[]> filePathCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (Build.VERSION.SDK_INT >= 28) {
            try { WebView.setDataDirectorySuffix("incognito"); } catch (Exception ignored) {}
        }

        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED);
        if (Build.VERSION.SDK_INT >= 21) {
            getWindow().setStatusBarColor(Color.parseColor("#1E1035"));
            getWindow().setNavigationBarColor(Color.parseColor("#0B0D12"));
        }

        db = new NetAcadDatabase(this);
        settings = new AppSettings(this);
        desktopMode = settings.isDesktopUa();
        desktopWidthPx = settings.getDesktopWidthPx();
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

        rootShell.addView(buildToolbar());

        FrameLayout contentArea = new FrameLayout(this);
        contentArea.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1.0f));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#0B0D12"));
        WebViewConfigHelper.configure(webView, desktopMode, settings.getTextZoom());
        webView.addJavascriptInterface(new IncognitoJsBridge(), "AndroidNetAcad");
        webView.setDownloadListener((url, ua, disp, mime, len) ->
                NetAcadDownloadHelper.downloadHttpUrl(this, db, url, ua, disp, mime));
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return WebViewConfigHelper.maybeInterceptDesktopHtml(
                        request, desktopMode, desktopWidthPx,
                        getResources().getDisplayMetrics().density,
                        getResources().getDisplayMetrics().widthPixels);
            }
            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                if (url != null) urlBox.setText(url);
                injectBridge(view);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (url != null) urlBox.setText(url);
                injectBridge(view);
                cursorDock.syncCursorToWebView(view);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri == null) return false;
                if ("https".equalsIgnoreCase(uri.getScheme())) return false;
                Toast.makeText(IncognitoLabActivity.this, "HTTPS-only in Incognito", Toast.LENGTH_SHORT).show();
                return true;
            }
        });
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (newProgress < 100) { progressBar.setVisibility(View.VISIBLE); progressBar.setProgress(newProgress); }
                else progressBar.setVisibility(View.GONE);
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
                    @Override public void onCloseWindow(WebView w) { popup.dismiss(); w.destroy(); }
                });
                pwv.setWebViewClient(new WebViewClient());
                popup.setContentView(pwv);
                popup.show();
                ((WebView.WebViewTransport) resultMsg.obj).setWebView(pwv);
                resultMsg.sendToTarget();
                return true;
            }
        });
        contentArea.addView(webView, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(View.GONE);
        contentArea.addView(progressBar, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));

        cursorDock = new CursorDockController(this, () -> webView);
        cursorDock.attach(contentArea);

        rootShell.addView(contentArea);
        setContentView(rootShell);

        applyIntent(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        applyIntent(intent);
    }

    private void applyIntent(Intent intent) {
        if (intent != null && intent.getBooleanExtra(EXTRA_FRESH, false)) {
            wipeStorage();
        }
        String u = intent != null ? intent.getStringExtra(EXTRA_URL) : null;
        if (u == null || !u.startsWith("https://")) u = "https://www.netacad.com/";
        urlBox.setText(u);
        webView.loadUrl(u);
    }

    private LinearLayout buildToolbar() {
        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.VERTICAL);
        bar.setBackgroundColor(Color.parseColor("#1E1035"));
        bar.setPadding(dp(8), dp(6), dp(8), dp(6));

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);

        TextView badge = new TextView(this);
        badge.setText("INCOGNITO");
        badge.setTextSize(TypedValue.COMPLEX_UNIT_SP, 10);
        badge.setTextColor(Color.parseColor("#E9D5FF"));
        badge.setPadding(dp(7), dp(3), dp(7), dp(3));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.parseColor("#6D28D9"));
        bg.setCornerRadius(dp(8));
        badge.setBackground(bg);
        top.addView(badge);

        urlBox = new EditText(this);
        urlBox.setSingleLine(true);
        urlBox.setImeOptions(EditorInfo.IME_ACTION_GO);
        urlBox.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f);
        urlBox.setTextColor(Color.WHITE);
        urlBox.setPadding(dp(10), dp(5), dp(10), dp(5));
        GradientDrawable ubBg = new GradientDrawable();
        ubBg.setColor(Color.parseColor("#0F172A"));
        ubBg.setCornerRadius(dp(10));
        ubBg.setStroke(dp(1), Color.parseColor("#4C1D95"));
        urlBox.setBackground(ubBg);
        urlBox.setOnEditorActionListener((v, actId, ev) -> {
            String raw = urlBox.getText().toString().trim();
            if (!raw.startsWith("https://") && !raw.startsWith("http://")) raw = "https://" + raw;
            if (raw.startsWith("https://")) webView.loadUrl(raw);
            return true;
        });
        LinearLayout.LayoutParams uLp = new LinearLayout.LayoutParams(0, dp(34), 1.0f);
        uLp.setMargins(dp(6), 0, dp(6), 0);
        top.addView(urlBox, uLp);
        bar.addView(top);

        HorizontalScrollView scroll = new HorizontalScrollView(this);
        scroll.setHorizontalScrollBarEnabled(false);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setPadding(0, dp(6), 0, 0);

        row.addView(makeBtn("◀", "#2E1065", () -> { if (webView.canGoBack()) webView.goBack(); }));
        row.addView(makeBtn("↻", "#2E1065", () -> webView.reload()));
        row.addView(makeBtn("NetAcad", "#0284C7", () -> webView.loadUrl("https://www.netacad.com/")));
        row.addView(makeBtn("Cisco U", "#0284C7", () -> webView.loadUrl("https://u.cisco.com/")));
        desktopBtn = makeBtn(desktopMode ? "PC 1280" : "Mobile", "#0F766E", () -> {
            desktopMode = !desktopMode;
            desktopWidthPx = desktopMode ? 1280 : 0;
            desktopBtn.setText(desktopMode ? "PC 1280" : "Mobile");
            webView.getSettings().setUserAgentString(desktopMode ? WebViewConfigHelper.DESKTOP_UA : WebViewConfigHelper.MOBILE_UA);
            webView.getSettings().setLoadWithOverviewMode(desktopMode);
            webView.evaluateJavascript("window.__netacadBridge && window.__netacadBridge.setDesktopMode(" + desktopMode + "," + desktopWidthPx + ")", null);
            webView.reload();
        });
        row.addView(desktopBtn);
        row.addView(makeBtn("Mouse", "#334155", () -> {
            boolean next = !cursorDock.isDockVisible();
            cursorDock.setDockVisible(next);
            if (next) cursorDock.toggleExpanded();
        }));
        row.addView(makeBtn("Main App", "#334155", () -> {
            Intent i = new Intent(this, MainActivity.class);
            i.addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
            startActivity(i);
        }));
        row.addView(makeBtn("Burn & Exit", "#991B1B", () -> {
            wipeStorage();
            finishAndRemoveTask();
        }));

        scroll.addView(row);
        bar.addView(scroll);
        return bar;
    }

    private void wipeStorage() {
        try {
            CookieManager.getInstance().removeAllCookies(null);
            CookieManager.getInstance().flush();
            WebStorage.getInstance().deleteAllData();
            if (webView != null) { webView.clearCache(true); webView.clearHistory(); webView.clearFormData(); }
        } catch (Exception ignored) {}
    }

    private class IncognitoJsBridge {
        @JavascriptInterface public void saveBase64Download(String f, String m, String b) { NetAcadDownloadHelper.saveBase64(IncognitoLabActivity.this, db, f, m, b); }
        @JavascriptInterface public void downloadUrl(String u, String f) {
            runOnUiThread(() -> NetAcadDownloadHelper.downloadHttpUrl(IncognitoLabActivity.this, db, u, desktopMode ? WebViewConfigHelper.DESKTOP_UA : WebViewConfigHelper.MOBILE_UA, f, null));
        }
        @JavascriptInterface public void openInIncognito(String u) { runOnUiThread(() -> { if (u != null && u.startsWith("https://")) webView.loadUrl(u); }); }
        @JavascriptInterface public void openInNewTab(String u) { runOnUiThread(() -> { if (u != null && u.startsWith("https://")) webView.loadUrl(u); }); }
        @JavascriptInterface public void openPacketStudio() {
            runOnUiThread(() -> {
                Intent i = new Intent(IncognitoLabActivity.this, MainActivity.class);
                i.putExtra("open_packet_studio", true);
                i.addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT);
                startActivity(i);
            });
        }
    }

    private void injectBridge(WebView v) {
        if (!bridgeScript.isEmpty()) v.evaluateJavascript("window.__NETACAD_DESKTOP_MODE__=" + desktopMode + ";window.__NETACAD_DESKTOP_WIDTH__=" + desktopWidthPx + ";" + bridgeScript, null);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_FILE_CHOOSER && filePathCallback != null) {
            Uri[] out = (resultCode == RESULT_OK && data != null && data.getData() != null) ? new Uri[]{data.getData()} : null;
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

    private Button makeBtn(String label, String hex, Runnable onClick) {
        Button b = new Button(this);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        b.setTextColor(Color.WHITE);
        b.setPadding(dp(10), dp(3), dp(10), dp(3));
        b.setMinimumWidth(0); b.setMinWidth(0);
        b.setMinimumHeight(dp(28)); b.setMinHeight(dp(28));
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(hex));
        gd.setCornerRadius(dp(9));
        b.setBackground(gd);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(28));
        lp.setMargins(0, 0, dp(5), 0);
        b.setLayoutParams(lp);
        b.setOnClickListener(v -> onClick.run());
        return b;
    }

    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }
}
