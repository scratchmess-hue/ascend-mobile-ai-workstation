package com.cloudskills.labstudio;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.Context;
import android.net.Uri;
import android.os.Build;
import android.print.PrintAttributes;
import android.print.PrintDocumentAdapter;
import android.print.PrintManager;
import android.text.TextUtils;
import android.webkit.CookieManager;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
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

/**
 * Shared hardened WebView configuration, PC Desktop viewport injection for Qwiklabs/skills.google,
 * clean Chrome UA profiles, and Print-to-PDF support.
 */
public final class WebViewConfigHelper {

    public static final String DESKTOP_UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    + "(KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36";

    public static final String MOBILE_UA =
            "Mozilla/5.0 (Linux; Android 15; Pixel 9 Pro) AppleWebKit/537.36 "
                    + "(KHTML, like Gecko) Chrome/134.0.6998.166 Mobile Safari/537.36";

    private static final Pattern HEAD_TAG_PATTERN =
            Pattern.compile("<head(\\s[^>]*)?>", Pattern.CASE_INSENSITIVE);
    private static final Pattern VIEWPORT_META_PATTERN =
            Pattern.compile("<meta\\s+[^>]*name\\s*=\\s*[\"']viewport[\"'][^>]*>", Pattern.CASE_INSENSITIVE);

    private WebViewConfigHelper() {}

    @SuppressLint("SetJavaScriptEnabled")
    public static void configure(WebView wv, boolean desktopMode, int textZoom) {
        WebSettings s = wv.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(desktopMode ? DESKTOP_UA : MOBILE_UA);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(desktopMode);
        s.setBuiltInZoomControls(true);
        s.setDisplayZoomControls(false);
        s.setSupportZoom(true);
        s.setTextZoom(Math.max(75, Math.min(200, textZoom)));
        s.setSupportMultipleWindows(true);
        s.setJavaScriptCanOpenWindowsAutomatically(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(true);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        if (Build.VERSION.SDK_INT >= 26) {
            s.setSafeBrowsingEnabled(true);
        }

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(wv, true);
    }

    public static void applySettings(WebView wv, AppSettings settings, boolean reloadNow) {
        if (wv == null || settings == null) return;
        boolean desktopMode = settings.isDesktopUa();
        int widthPx = settings.getDesktopWidthPx();
        WebSettings s = wv.getSettings();
        s.setUserAgentString(desktopMode ? DESKTOP_UA : MOBILE_UA);
        s.setLoadWithOverviewMode(desktopMode);
        s.setTextZoom(settings.getTextZoom());
        wv.evaluateJavascript(
                "window.__skillsBridge && window.__skillsBridge.setDesktopMode(" + desktopMode + "," + widthPx + ")",
                null);
        if (reloadNow) {
            wv.reload();
        }
    }

    private static boolean isQwiklabsOrCloudHost(String host) {
        if (host == null) return false;
        String h = host.toLowerCase(Locale.US);
        return h.endsWith("skills.google")
                || h.endsWith("cloudskillsboost.google")
                || h.endsWith("qwiklabs.com")
                || h.equals("console.cloud.google.com")
                || h.equals("shell.cloud.google.com");
    }

    /**
     * Ensures skills.google / Qwiklabs receives clean PC Desktop Chrome headers and renders with a
     * desktop-width viewport (e.g. 1280px) so the Start Lab sidebar and controls are never hidden.
     */
    public static WebResourceResponse maybeInterceptDesktopHtml(
            WebResourceRequest request,
            boolean desktopMode,
            int desktopWidthPx,
            float screenDensity,
            int screenWidthPx) {
        try {
            if (!desktopMode || desktopWidthPx < 960 || request == null || !request.isForMainFrame()) {
                return null;
            }
            if (!"GET".equalsIgnoreCase(request.getMethod())) return null;
            Uri uri = request.getUrl();
            if (uri == null || !"https".equalsIgnoreCase(uri.getScheme())) return null;
            if (!isQwiklabsOrCloudHost(uri.getHost())) return null;

            String path = uri.getPath() == null ? "" : uri.getPath().toLowerCase(Locale.US);
            if (path.endsWith(".js") || path.endsWith(".mjs") || path.endsWith(".css")
                    || path.endsWith(".json") || path.endsWith(".png") || path.endsWith(".jpg")
                    || path.endsWith(".svg") || path.endsWith(".ico") || path.endsWith(".woff2")) {
                return null;
            }

            String urlStr = uri.toString();
            HttpURLConnection conn = (HttpURLConnection) new URL(urlStr).openConnection();
            conn.setInstanceFollowRedirects(false);
            conn.setConnectTimeout(15000);
            conn.setReadTimeout(25000);
            conn.setRequestMethod("GET");
            conn.setRequestProperty("User-Agent", DESKTOP_UA);
            conn.setRequestProperty("Sec-CH-UA", "\"Chromium\";v=\"134\", \"Google Chrome\";v=\"134\", \"Not:A-Brand\";v=\"24\"");
            conn.setRequestProperty("Sec-CH-UA-Mobile", "?0");
            conn.setRequestProperty("Sec-CH-UA-Platform", "\"Windows\"");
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
                if (kl.equals("content-length") || kl.equals("content-encoding") || kl.equals("transfer-encoding")) {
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
            html = VIEWPORT_META_PATTERN.matcher(html).replaceAll("");
            float screenDp = Math.max(320f, screenWidthPx / Math.max(1f, screenDensity));
            float initScale = Math.max(0.24f, Math.min(1.0f, screenDp / (float) desktopWidthPx));
            String viewportMeta = String.format(
                    Locale.US,
                    "<meta name=\"viewport\" content=\"width=%d, initial-scale=%.3f, minimum-scale=0.2, maximum-scale=4.0, user-scalable=yes\">",
                    desktopWidthPx,
                    initScale);
            Matcher m = HEAD_TAG_PATTERN.matcher(html);
            String injected = m.find()
                    ? html.substring(0, m.end()) + viewportMeta + html.substring(m.end())
                    : viewportMeta + html;

            return new WebResourceResponse(
                    "text/html",
                    "utf-8",
                    200,
                    "OK",
                    outHeaders,
                    new ByteArrayInputStream(injected.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception ignored) {
            return null;
        }
    }

    public static String loadAssetText(Context ctx, String name) {
        try (InputStream is = ctx.getAssets().open(name);
             ByteArrayOutputStream baos = new ByteArrayOutputStream()) {
            byte[] buf = new byte[4096];
            int n;
            while ((n = is.read(buf)) != -1) baos.write(buf, 0, n);
            return baos.toString("UTF-8");
        } catch (Exception e) {
            return "";
        }
    }

    public static void printPageAsPdf(Activity activity, WebView wv, String title) {
        if (wv == null) return;
        try {
            PrintManager pm = (PrintManager) activity.getSystemService(Context.PRINT_SERVICE);
            if (pm == null) {
                Toast.makeText(activity, "Print service unavailable", Toast.LENGTH_SHORT).show();
                return;
            }
            String safeTitle = (title == null || title.trim().isEmpty()) ? "CloudSkills_Page" : title.trim();
            PrintDocumentAdapter adapter = wv.createPrintDocumentAdapter(safeTitle);
            pm.print(safeTitle, adapter, new PrintAttributes.Builder().build());
        } catch (Exception e) {
            Toast.makeText(activity, "Print failed: " + e.getMessage(), Toast.LENGTH_SHORT).show();
        }
    }
}
