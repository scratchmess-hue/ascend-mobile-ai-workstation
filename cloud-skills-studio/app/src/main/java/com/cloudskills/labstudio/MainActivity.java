package com.cloudskills.labstudio;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.Dialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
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

import org.json.JSONObject;

import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/**
 * Cloud Skills Lab Studio — Full-lifecycle mobile browser & lab companion for skills.google.
 * Features multi-tab browsing, true process-isolated Incognito Lab Sandbox, inbuilt virtual
 * mouse cursor with LMB/RMB, OAuth sign-in, full HTTP+blob downloads, CLI snippets, & DevTools.
 */
public class MainActivity extends Activity {

    private static final String HOME_URL = "https://www.skills.google/";
    private static final int REQ_FILE_CHOOSER = 4101;

    private static final String[][] CLOUD_SNIPPETS = {
            {"gcloud auth & project", "gcloud auth list && gcloud config get-value project"},
            {"gcloud set project", "gcloud config set project PROJECT_ID"},
            {"Enable Cloud APIs", "gcloud services enable compute.googleapis.com run.googleapis.com container.googleapis.com"},
            {"GKE get-credentials", "gcloud container clusters get-credentials CLUSTER_NAME --zone=us-central1-a"},
            {"Cloud Run deploy", "gcloud run deploy SERVICE_NAME --source . --region=us-central1 --allow-unauthenticated"},
            {"gsutil bucket copy", "gsutil -m cp -r gs://SOURCE_BUCKET/* ./"},
            {"Terraform init & apply", "terraform init && terraform plan && terraform apply -auto-approve"},
            {"kubectl pods & svcs", "kubectl get pods -A && kubectl get svc"}
    };

    private static class TabSession {
        final WebView webView;
        String title = "Cloud Skills";
        String url = HOME_URL;
        boolean desktopMode = true;
        int desktopWidthPx = 1280;

        TabSession(WebView wv) {
            this.webView = wv;
        }
    }

    private final List<TabSession> tabs = new ArrayList<>();
    private int activeTabIndex = -1;

    private BrowserDatabase db;
    private AppSettings settings;
    private String bridgeScript = "";
    private FrameLayout webViewHost;
    private ProgressBar progressBar;
    private EditText urlBar;
    private Button tabCountBtn;
    private Button uaModeBtn;
    private HorizontalScrollView quickBarScroll;
    private LinearLayout labBanner;
    private TextView labBannerText;
    private Button labStartBtn;
    private Button labIncogBtn;
    private LinearLayout findBar;
    private EditText findInput;
    private CursorDockController cursorDock;

    private String detectedUser = "";
    private String detectedPass = "";
    private String detectedProj = "";
    private String detectedConsoleUrl = "https://console.cloud.google.com/";
    private String detectedLabTitle = "Skills Lab";
    private boolean detectedHasStart = false;
    private boolean detectedRunning = false;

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

        db = new BrowserDatabase(this);
        settings = new AppSettings(this);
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

        rootShell.addView(buildTopBrowserBar());
        rootShell.addView(buildFindBar());
        rootShell.addView(buildLabReadyBanner());

        FrameLayout contentFrame = new FrameLayout(this);
        contentFrame.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1.0f));

        webViewHost = new FrameLayout(this);
        contentFrame.addView(webViewHost, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setVisibility(View.GONE);
        contentFrame.addView(progressBar, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(3)));

        cursorDock = new CursorDockController(this, this::getActiveWebView);
        cursorDock.attach(contentFrame);
        applyGlobalSettings(false);

        rootShell.addView(contentFrame);
        setContentView(rootShell);

        String startUrl = HOME_URL;
        if (getIntent() != null && getIntent().getDataString() != null
                && getIntent().getDataString().startsWith("https://")) {
            startUrl = getIntent().getDataString();
        }
        createNewTab(startUrl, settings.isDesktopUa(), settings.getDesktopWidthPx());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && intent.getDataString() != null
                && intent.getDataString().startsWith("https://")) {
            createNewTab(intent.getDataString(), settings.isDesktopUa(), settings.getDesktopWidthPx());
        }
    }

    private LinearLayout buildTopBrowserBar() {
        LinearLayout container = new LinearLayout(this);
        container.setOrientation(LinearLayout.VERTICAL);
        container.setBackgroundColor(Color.parseColor("#111827"));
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
        urlBar.setHint("Search or enter skills.google URL");
        urlBar.setPadding(dp(10), dp(5), dp(10), dp(5));
        GradientDrawable ubBg = new GradientDrawable();
        ubBg.setColor(Color.parseColor("#0B0D12"));
        ubBg.setCornerRadius(dp(10));
        ubBg.setStroke(dp(1), Color.parseColor("#334155"));
        urlBar.setBackground(ubBg);
        urlBar.setOnEditorActionListener((v, actionId, event) -> {
            navigateFromOmnibox(urlBar.getText().toString());
            return true;
        });
        LinearLayout.LayoutParams uLp = new LinearLayout.LayoutParams(0, dp(34), 1.0f);
        uLp.setMargins(dp(4), 0, dp(4), 0);
        navRow.addView(urlBar, uLp);

        tabCountBtn = makeIconBtn("1", "#1E293B", this::showTabsDialog);
        navRow.addView(tabCountBtn);
        navRow.addView(makeIconBtn("Incog", "#6D28D9", () -> launchIncognitoLab(detectedConsoleUrl, false)));
        navRow.addView(makeIconBtn("⚙", "#1E293B", this::openSettings));
        navRow.addView(makeIconBtn("⋮", "#1E293B", this::showToolsMenu));

        container.addView(navRow);

        quickBarScroll = new HorizontalScrollView(this);
        quickBarScroll.setHorizontalScrollBarEnabled(false);
        LinearLayout quickRow = new LinearLayout(this);
        quickRow.setOrientation(LinearLayout.HORIZONTAL);
        quickRow.setPadding(0, dp(5), 0, 0);

        quickRow.addView(makeChipBtn("skills.google", () -> loadInActiveTab(HOME_URL)));
        quickRow.addView(makeChipBtn("Console", () -> loadInActiveTab("https://console.cloud.google.com/")));
        quickRow.addView(makeChipBtn("Cloud Shell", () -> loadInActiveTab("https://shell.cloud.google.com/")));
        quickRow.addView(makeChipBtn("Mouse", this::toggleMouseDock));
        uaModeBtn = makeChipBtn(settings.getViewportLabel(), this::cycleViewportMode);
        quickRow.addView(uaModeBtn);
        quickRow.addView(makeChipBtn("Settings", this::openSettings));
        quickRow.addView(makeChipBtn("CLI Snippets", this::showSnippetsDialog));
        quickRow.addView(makeChipBtn("Notes", this::showLabNoteDialog));
        quickRow.addView(makeChipBtn("Downloads", this::showDownloadsDialog));

        quickBarScroll.addView(quickRow);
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
        findBar.addView(makeIconBtn("▲", "#334155", () -> {
            WebView wv = getActiveWebView();
            if (wv != null) wv.findNext(false);
        }));
        findBar.addView(makeIconBtn("▼", "#334155", () -> {
            WebView wv = getActiveWebView();
            if (wv != null) wv.findNext(true);
        }));
        findBar.addView(makeIconBtn("×", "#7F1D1D", () -> {
            WebView wv = getActiveWebView();
            if (wv != null) wv.clearMatches();
            findBar.setVisibility(View.GONE);
        }));
        return findBar;
    }

    private LinearLayout buildLabReadyBanner() {
        labBanner = new LinearLayout(this);
        labBanner.setOrientation(LinearLayout.HORIZONTAL);
        labBanner.setGravity(Gravity.CENTER_VERTICAL);
        labBanner.setBackgroundColor(Color.parseColor("#1E1B4B"));
        labBanner.setPadding(dp(10), dp(6), dp(10), dp(6));
        labBanner.setVisibility(View.GONE);

        labBannerText = new TextView(this);
        labBannerText.setTextColor(Color.parseColor("#E0E7FF"));
        labBannerText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f);
        labBanner.addView(labBannerText, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.0f));

        labStartBtn = makeIconBtn("▶ Start Lab", "#059669", () -> {
            WebView wv = getActiveWebView();
            if (wv != null) {
                wv.evaluateJavascript("window.__skillsBridge && window.__skillsBridge.clickStartLab()", res -> {
                    if (!"true".equals(res)) {
                        Toast.makeText(this, "Scroll left sidebar or tap Start Lab on page", Toast.LENGTH_SHORT).show();
                    }
                });
            }
        });
        labStartBtn.setVisibility(View.GONE);
        labBanner.addView(labStartBtn);

        labIncogBtn = makeIconBtn("Incognito Lab", "#7C3AED", () -> launchIncognitoLab(detectedConsoleUrl, settings.isAutoWipeIncognito()));
        labBanner.addView(labIncogBtn);
        labBanner.addView(makeIconBtn("×", "#312E81", () -> labBanner.setVisibility(View.GONE)));
        return labBanner;
    }

    private void navigateFromOmnibox(String raw) {
        String q = raw == null ? "" : raw.trim();
        if (q.isEmpty()) return;
        String target;
        if (q.startsWith("https://")) {
            target = q;
        } else if (q.startsWith("http://")) {
            target = "https://" + q.substring(7);
        } else if (q.contains(".") && !q.contains(" ")) {
            target = "https://" + q;
        } else {
            try {
                target = "https://www.google.com/search?q=" + URLEncoder.encode(q, StandardCharsets.UTF_8.name());
            } catch (Exception e) {
                target = HOME_URL;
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
        wv.setBackgroundColor(Color.parseColor("#0B0D12"));
        WebViewConfigHelper.configure(wv, desktop, settings.getTextZoom());
        TabSession session = new TabSession(wv);
        session.url = url;
        session.desktopMode = desktop;
        session.desktopWidthPx = widthPx;

        wv.addJavascriptInterface(new MainJsBridge(), "AndroidSkills");
        wv.setDownloadListener((dlUrl, ua, disp, mime, len) ->
                DownloadHelper.downloadHttpUrl(MainActivity.this, db, dlUrl, ua, disp, mime));
        wv.setWebViewClient(new MainWebViewClient(session));
        wv.setWebChromeClient(new MainWebChromeClient(session));

        tabs.add(session);
        webViewHost.addView(wv, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        switchToTab(tabs.size() - 1);
        wv.loadUrl(url);
    }

    private void switchToTab(int idx) {
        if (idx < 0 || idx >= tabs.size()) return;
        activeTabIndex = idx;
        for (int i = 0; i < tabs.size(); i++) {
            tabs.get(i).webView.setVisibility(i == idx ? View.VISIBLE : View.GONE);
        }
        TabSession active = tabs.get(idx);
        urlBar.setText(active.url);
        tabCountBtn.setText(String.valueOf(tabs.size()));
        uaModeBtn.setText(settings.getViewportLabel());
        cursorDock.syncCursorToWebView(active.webView);
    }

    private void closeTab(int idx) {
        if (tabs.size() <= 1) {
            loadInActiveTab(HOME_URL);
            return;
        }
        TabSession removed = tabs.remove(idx);
        webViewHost.removeView(removed.webView);
        removed.webView.destroy();
        int nextIdx = Math.min(idx, tabs.size() - 1);
        switchToTab(nextIdx);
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
        if (uaModeBtn != null) {
            uaModeBtn.setText(settings.getViewportLabel());
        }
        if (applyToTabs) {
            for (TabSession t : tabs) {
                t.desktopMode = settings.isDesktopUa();
                t.desktopWidthPx = settings.getDesktopWidthPx();
            }
            WebView active = getActiveWebView();
            if (active != null) {
                WebViewConfigHelper.applySettings(active, settings, true);
            }
        }
    }

    private void launchIncognitoLab(String url, boolean freshSession) {
        Intent i = new Intent(this, IncognitoLabActivity.class);
        i.putExtra(IncognitoLabActivity.EXTRA_URL, (url != null && url.startsWith("https://")) ? url : "https://console.cloud.google.com/");
        i.putExtra(IncognitoLabActivity.EXTRA_USERNAME, detectedUser);
        i.putExtra(IncognitoLabActivity.EXTRA_PASSWORD, detectedPass);
        i.putExtra(IncognitoLabActivity.EXTRA_PROJECT_ID, detectedProj);
        i.putExtra(IncognitoLabActivity.EXTRA_LAB_TITLE, detectedLabTitle);
        i.putExtra(IncognitoLabActivity.EXTRA_FRESH, freshSession);
        startActivity(i);
    }

    private class MainWebViewClient extends WebViewClient {
        private final TabSession session;

        MainWebViewClient(TabSession session) {
            this.session = session;
        }

        @Override
        public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            return WebViewConfigHelper.maybeInterceptDesktopHtml(
                    request,
                    session.desktopMode,
                    session.desktopWidthPx,
                    getResources().getDisplayMetrics().density,
                    getResources().getDisplayMetrics().widthPixels);
        }

        @Override
        public void onPageStarted(WebView view, String url, Bitmap favicon) {
            super.onPageStarted(view, url, favicon);
            if (url != null) {
                session.url = url;
                if (getActiveWebView() == view) urlBar.setText(url);
            }
            injectBridge(view, session.desktopMode, session.desktopWidthPx);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            super.onPageFinished(view, url);
            CookieManager.getInstance().flush();
            if (url != null) {
                session.url = url;
                if (getActiveWebView() == view) urlBar.setText(url);
                db.recordHistory(view.getTitle(), url);
            }
            String title = view.getTitle();
            if (title != null && !title.isEmpty()) session.title = title;
            injectBridge(view, session.desktopMode, session.desktopWidthPx);
            cursorDock.syncCursorToWebView(view);
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (uri == null) return false;
            String scheme = uri.getScheme();
            if ("https".equalsIgnoreCase(scheme)) return false;
            if ("http".equalsIgnoreCase(scheme)) {
                Toast.makeText(MainActivity.this, "Blocked non-HTTPS link for security", Toast.LENGTH_SHORT).show();
                return true;
            }
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, uri));
            } catch (Exception ignored) {}
            return true;
        }
    }

    private class MainWebChromeClient extends WebChromeClient {
        private final TabSession session;

        MainWebChromeClient(TabSession session) {
            this.session = session;
        }

        @Override
        public void onReceivedTitle(WebView view, String title) {
            if (title != null && !title.isEmpty()) session.title = title;
        }

        @Override
        public void onProgressChanged(WebView view, int newProgress) {
            if (getActiveWebView() != view) return;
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
                i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                startActivityForResult(Intent.createChooser(i, "Upload File"), REQ_FILE_CHOOSER);
                return true;
            } catch (Exception e) {
                filePathCallback = null;
                return false;
            }
        }

        @Override
        public boolean onCreateWindow(WebView view, boolean isDialog, boolean isUserGesture, Message resultMsg) {
            Dialog popup = new Dialog(MainActivity.this, android.R.style.Theme_Black_NoTitleBar_Fullscreen);
            WebView pwv = new WebView(MainActivity.this);
            WebViewConfigHelper.configure(pwv, session.desktopMode, settings.getTextZoom());
            pwv.setWebChromeClient(new WebChromeClient() {
                @Override
                public void onCloseWindow(WebView window) {
                    popup.dismiss();
                    window.destroy();
                }
            });
            pwv.setWebViewClient(new WebViewClient());
            popup.setContentView(pwv);
            popup.setOnDismissListener(d -> CookieManager.getInstance().flush());
            popup.show();
            WebView.WebViewTransport tr = (WebView.WebViewTransport) resultMsg.obj;
            tr.setWebView(pwv);
            resultMsg.sendToTarget();
            return true;
        }

        @Override
        public boolean onJsAlert(WebView v, String url, String msg, JsResult res) {
            new AlertDialog.Builder(MainActivity.this).setMessage(msg)
                    .setPositiveButton("OK", (d, w) -> res.confirm()).show();
            return true;
        }

        @Override
        public boolean onJsConfirm(WebView v, String url, String msg, JsResult res) {
            new AlertDialog.Builder(MainActivity.this).setMessage(msg)
                    .setPositiveButton("OK", (d, w) -> res.confirm())
                    .setNegativeButton("Cancel", (d, w) -> res.cancel()).show();
            return true;
        }

        @Override
        public boolean onJsPrompt(WebView v, String url, String msg, String def, JsPromptResult res) {
            EditText et = new EditText(MainActivity.this);
            et.setText(def);
            new AlertDialog.Builder(MainActivity.this).setMessage(msg).setView(et)
                    .setPositiveButton("OK", (d, w) -> res.confirm(et.getText().toString()))
                    .setNegativeButton("Cancel", (d, w) -> res.cancel()).show();
            return true;
        }
    }

    private class MainJsBridge {
        @JavascriptInterface
        public void saveBase64Download(String filename, String mimeType, String base64Data) {
            DownloadHelper.saveBase64(MainActivity.this, db, filename, mimeType, base64Data);
        }

        @JavascriptInterface
        public void downloadUrl(String url, String filename) {
            runOnUiThread(() -> {
                TabSession t = getActiveTab();
                String ua = (t != null && t.desktopMode) ? WebViewConfigHelper.DESKTOP_UA : WebViewConfigHelper.MOBILE_UA;
                DownloadHelper.downloadHttpUrl(MainActivity.this, db, url, ua, filename, null);
            });
        }

        @JavascriptInterface
        public void openInIncognito(String url) {
            runOnUiThread(() -> launchIncognitoLab(url, false));
        }

        @JavascriptInterface
        public void openInNewTab(String url) {
            runOnUiThread(() -> {
                if (url != null && url.startsWith("https://")) {
                    TabSession t = getActiveTab();
                    createNewTab(url, t != null ? t.desktopMode : settings.isDesktopUa(),
                            t != null ? t.desktopWidthPx : settings.getDesktopWidthPx());
                }
            });
        }

        @JavascriptInterface
        public void showToast(String msg) {
            runOnUiThread(() -> Toast.makeText(MainActivity.this, msg, Toast.LENGTH_SHORT).show());
        }

        @JavascriptInterface
        public void onLabCredentialsDetected(String json) {
            runOnUiThread(() -> {
                try {
                    JSONObject obj = new JSONObject(json);
                    detectedUser = obj.optString("username", "");
                    detectedPass = obj.optString("password", "");
                    detectedProj = obj.optString("projectId", "");
                    detectedConsoleUrl = obj.optString("consoleUrl", "https://console.cloud.google.com/");
                    detectedLabTitle = obj.optString("labTitle", "Skills Lab");
                    detectedHasStart = obj.optBoolean("hasStartLab", false);
                    detectedRunning = obj.optBoolean("labRunning", false);
                    String timer = obj.optString("timerText", "");

                    if (detectedRunning) {
                        labStartBtn.setVisibility(View.GONE);
                        labIncogBtn.setVisibility(View.VISIBLE);
                        labBannerText.setText(
                                (timer.isEmpty() ? "Lab Active: " : "⏱ " + timer + "  ")
                                        + (detectedUser.isEmpty() ? detectedProj : detectedUser));
                        labBanner.setVisibility(View.VISIBLE);
                    } else if (detectedHasStart) {
                        labStartBtn.setVisibility(View.VISIBLE);
                        labIncogBtn.setVisibility(View.VISIBLE);
                        labBannerText.setText("Qwiklabs ready — tap Start Lab");
                        labBanner.setVisibility(View.VISIBLE);
                    } else {
                        labBanner.setVisibility(View.GONE);
                    }
                } catch (Exception ignored) {}
            });
        }
    }

    private void injectBridge(WebView v, boolean desktopMode, int widthPx) {
        if (!bridgeScript.isEmpty()) {
            v.evaluateJavascript(
                    "window.__SKILLS_DESKTOP_MODE__=" + desktopMode
                            + ";window.__SKILLS_DESKTOP_WIDTH__=" + widthPx + ";"
                            + bridgeScript,
                    null);
        }
    }

    private void showTabsDialog() {
        String[] labels = new String[tabs.size() + 2];
        for (int i = 0; i < tabs.size(); i++) {
            TabSession t = tabs.get(i);
            labels[i] = (i == activeTabIndex ? "● " : "○ ") + t.title;
        }
        labels[tabs.size()] = "+ New Normal Tab";
        labels[tabs.size() + 1] = "+ New Incognito Lab Window";

        new AlertDialog.Builder(this)
                .setTitle("Tabs (" + tabs.size() + ")")
                .setItems(labels, (d, idx) -> {
                    if (idx < tabs.size()) {
                        switchToTab(idx);
                    } else if (idx == tabs.size()) {
                        createNewTab(HOME_URL, settings.isDesktopUa(), settings.getDesktopWidthPx());
                    } else {
                        launchIncognitoLab("https://console.cloud.google.com/", settings.isAutoWipeIncognito());
                    }
                })
                .setNeutralButton("Close Active Tab", (d, w) -> closeTab(activeTabIndex))
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void showToolsMenu() {
        String[] items = {
                "Browser & Qwiklabs Settings",
                "Toggle Virtual Mouse (LMB/RMB)",
                "Open Incognito Lab Window",
                "Bookmark Current Page",
                "Bookmarks",
                "History",
                "Downloads Manager",
                "Find in Page",
                "Print / Export PDF",
                "Lab Notes",
                "Cloud CLI Snippets",
                "Mini-DevTools & Console",
                landscapeLocked ? "Unlock Orientation" : "Lock Landscape"
        };
        new AlertDialog.Builder(this)
                .setTitle("Cloud Skills Studio Tools")
                .setItems(items, (d, idx) -> {
                    switch (idx) {
                        case 0: openSettings(); break;
                        case 1: toggleMouseDock(); break;
                        case 2: launchIncognitoLab(detectedConsoleUrl, false); break;
                        case 3:
                            TabSession t = getActiveTab();
                            if (t != null) {
                                db.addBookmark(t.title, t.url);
                                Toast.makeText(this, "Bookmarked!", Toast.LENGTH_SHORT).show();
                            }
                            break;
                        case 4: showBookmarksDialog(); break;
                        case 5: showHistoryDialog(); break;
                        case 6: showDownloadsDialog(); break;
                        case 7:
                            findBar.setVisibility(View.VISIBLE);
                            findInput.requestFocus();
                            break;
                        case 8:
                            TabSession cur = getActiveTab();
                            if (cur != null) WebViewConfigHelper.printPageAsPdf(this, cur.webView, cur.title);
                            break;
                        case 9: showLabNoteDialog(); break;
                        case 10: showSnippetsDialog(); break;
                        case 11: showDevToolsDialog(); break;
                        case 12:
                            landscapeLocked = !landscapeLocked;
                            settings.setOrientationMode(landscapeLocked ? AppSettings.ORIENT_LANDSCAPE : AppSettings.ORIENT_AUTO);
                            applyGlobalSettings(false);
                            break;
                    }
                })
                .show();
    }

    private void showBookmarksDialog() {
        List<BrowserDatabase.BookmarkItem> list = db.listBookmarks();
        String[] labels = new String[list.size()];
        for (int i = 0; i < list.size(); i++) {
            labels[i] = list.get(i).title + "\n" + list.get(i).url;
        }
        new AlertDialog.Builder(this)
                .setTitle("Bookmarks")
                .setItems(labels, (d, idx) -> loadInActiveTab(list.get(idx).url))
                .setNegativeButton("Close", null)
                .show();
    }

    private void showHistoryDialog() {
        List<BrowserDatabase.HistoryItem> list = db.listHistory();
        if (list.isEmpty()) {
            Toast.makeText(this, "History is empty", Toast.LENGTH_SHORT).show();
            return;
        }
        String[] labels = new String[list.size()];
        for (int i = 0; i < list.size(); i++) {
            labels[i] = list.get(i).title + "\n" + list.get(i).url;
        }
        new AlertDialog.Builder(this)
                .setTitle("Recent History")
                .setItems(labels, (d, idx) -> loadInActiveTab(list.get(idx).url))
                .setNeutralButton("Clear History", (d, w) -> {
                    db.clearHistory();
                    Toast.makeText(this, "History cleared", Toast.LENGTH_SHORT).show();
                })
                .setNegativeButton("Close", null)
                .show();
    }

    private void showDownloadsDialog() {
        List<BrowserDatabase.DownloadItem> list = db.listDownloads();
        if (list.isEmpty()) {
            Toast.makeText(this, "No downloads yet (saved to Downloads/CloudSkillsLab)", Toast.LENGTH_LONG).show();
            return;
        }
        String[] labels = new String[list.size()];
        for (int i = 0; i < list.size(); i++) {
            BrowserDatabase.DownloadItem item = list.get(i);
            labels[i] = item.filename + " (" + Math.max(1, item.sizeBytes / 1024) + " KB)";
        }
        new AlertDialog.Builder(this)
                .setTitle("Downloads (Downloads/CloudSkillsLab)")
                .setItems(labels, (d, idx) -> {
                    BrowserDatabase.DownloadItem item = list.get(idx);
                    new AlertDialog.Builder(this)
                            .setTitle(item.filename)
                            .setItems(new String[]{"Open File", "Share File", "Remove Entry"}, (d2, act) -> {
                                if (act == 0) DownloadHelper.openDownloadedUri(this, item.uriString, item.mimeType);
                                else if (act == 1) DownloadHelper.shareDownloadedUri(this, item.uriString, item.mimeType);
                                else db.deleteDownload(item.id);
                            })
                            .show();
                })
                .setNegativeButton("Close", null)
                .show();
    }

    private void showSnippetsDialog() {
        String[] names = new String[CLOUD_SNIPPETS.length];
        for (int i = 0; i < CLOUD_SNIPPETS.length; i++) {
            names[i] = CLOUD_SNIPPETS[i][0] + "\n" + CLOUD_SNIPPETS[i][1];
        }
        new AlertDialog.Builder(this)
                .setTitle("Cloud Shell / Lab CLI Snippets (Tap to Copy)")
                .setItems(names, (d, idx) -> {
                    ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                    if (cm != null) {
                        cm.setPrimaryClip(ClipData.newPlainText(CLOUD_SNIPPETS[idx][0], CLOUD_SNIPPETS[idx][1]));
                        Toast.makeText(this, "Copied: " + CLOUD_SNIPPETS[idx][0], Toast.LENGTH_SHORT).show();
                    }
                })
                .setNegativeButton("Close", null)
                .show();
    }

    private void showLabNoteDialog() {
        TabSession t = getActiveTab();
        String key = (t != null && t.title != null && !t.title.isEmpty()) ? t.title : "General Lab Notes";
        BrowserDatabase.NoteItem existing = db.getNote(key);
        EditText editor = new EditText(this);
        editor.setMinLines(6);
        editor.setGravity(Gravity.TOP | Gravity.START);
        editor.setText(existing.body);
        editor.setHint("Write commands, project IDs, or lab notes for: " + key);
        new AlertDialog.Builder(this)
                .setTitle("Lab Notes: " + key)
                .setView(editor)
                .setPositiveButton("Save", (d, w) -> {
                    db.saveNote(key, editor.getText().toString());
                    Toast.makeText(this, "Saved lab note", Toast.LENGTH_SHORT).show();
                })
                .setNegativeButton("Close", null)
                .show();
    }

    private void showDevToolsDialog() {
        WebView wv = getActiveWebView();
        if (wv == null) return;
        wv.evaluateJavascript(
                "JSON.stringify(window.__skillsBridge ? window.__skillsBridge.getDiagnostics() : {}, null, 2)",
                json -> {
                    String msg = json == null ? "{}" : json.replace("\\n", "\n").replace("\\\"", "\"");
                    if (msg.startsWith("\"") && msg.endsWith("\"") && msg.length() >= 2) {
                        msg = msg.substring(1, msg.length() - 1);
                    }
                    EditText jsEval = new EditText(this);
                    jsEval.setHint("Run JS in page (e.g. document.title)");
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
                                String code = jsEval.getText().toString().trim();
                                if (!code.isEmpty()) {
                                    wv.evaluateJavascript(code, res ->
                                            Toast.makeText(this, "Result: " + res, Toast.LENGTH_LONG).show());
                                }
                            })
                            .setNegativeButton("Close", null)
                            .show();
                });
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
                    for (int i = 0; i < clip.getItemCount(); i++) results[i] = clip.getItemAt(i).getUri();
                } else if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                }
            }
            filePathCallback.onReceiveValue(results);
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
        b.setMinimumWidth(0);
        b.setMinWidth(0);
        b.setMinimumHeight(dp(32));
        b.setMinHeight(dp(32));
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(Color.parseColor(bgHex));
        gd.setCornerRadius(dp(9));
        b.setBackground(gd);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, dp(32));
        lp.setMargins(dp(2), 0, dp(2), 0);
        b.setLayoutParams(lp);
        b.setOnClickListener(v -> onClick.run());
        return b;
    }

    private Button makeChipBtn(String text, Runnable onClick) {
        Button b = makeIconBtn(text, "#1E293B", onClick);
        b.setTextColor(Color.parseColor("#CBD5E1"));
        return b;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }
}
