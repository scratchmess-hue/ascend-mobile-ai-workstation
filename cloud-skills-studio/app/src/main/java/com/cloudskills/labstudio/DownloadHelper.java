package com.cloudskills.labstudio;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import android.webkit.CookieManager;
import android.webkit.MimeTypeMap;
import android.webkit.URLUtil;
import android.widget.Toast;

import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Full-lifecycle file download helper supporting HTTP(S), cookies, blob:, and data: URIs
 * using scoped MediaStore.Downloads on Android 10+ (Play Store compliant).
 */
public final class DownloadHelper {

    private static final ExecutorService IO_POOL = Executors.newFixedThreadPool(2);
    private static final String SUBFOLDER = "CloudSkillsLab";

    private DownloadHelper() {}

    public static void downloadHttpUrl(
            Activity activity,
            BrowserDatabase db,
            String url,
            String userAgent,
            String contentDisposition,
            String mimeType) {
        if (url == null || url.isEmpty()) return;
        if (url.startsWith("blob:") || url.startsWith("data:")) {
            Toast.makeText(activity, "Preparing browser download...", Toast.LENGTH_SHORT).show();
            return;
        }
        String guessedName = URLUtil.guessFileName(url, contentDisposition, mimeType);
        Toast.makeText(activity, "Downloading " + guessedName + "...", Toast.LENGTH_SHORT).show();

        IO_POOL.execute(() -> {
            HttpURLConnection conn = null;
            try {
                String currentUrl = url;
                for (int hop = 0; hop < 5; hop++) {
                    conn = (HttpURLConnection) new URL(currentUrl).openConnection();
                    conn.setInstanceFollowRedirects(false);
                    conn.setConnectTimeout(20000);
                    conn.setReadTimeout(45000);
                    if (userAgent != null && !userAgent.isEmpty()) {
                        conn.setRequestProperty("User-Agent", userAgent);
                    }
                    String cookie = CookieManager.getInstance().getCookie(currentUrl);
                    if (cookie != null && !cookie.isEmpty()) {
                        conn.setRequestProperty("Cookie", cookie);
                    }
                    int code = conn.getResponseCode();
                    if (code >= 300 && code < 400) {
                        String loc = conn.getHeaderField("Location");
                        conn.disconnect();
                        if (loc == null || loc.isEmpty()) break;
                        currentUrl = new URL(new URL(currentUrl), loc).toString();
                        continue;
                    }
                    break;
                }
                if (conn == null) throw new IllegalStateException("Connection failed");
                String finalMime = mimeType;
                if (finalMime == null || finalMime.isEmpty() || "application/octet-stream".equals(finalMime)) {
                    String ct = conn.getContentType();
                    if (ct != null && !ct.isEmpty()) {
                        finalMime = ct.split(";")[0].trim();
                    }
                }
                String disp = conn.getHeaderField("Content-Disposition");
                String finalName = URLUtil.guessFileName(currentUrl, disp != null ? disp : contentDisposition, finalMime);
                try (InputStream is = conn.getInputStream()) {
                    SaveResult res = writeToDownloads(activity, finalName, finalMime, is);
                    if (db != null) {
                        db.recordDownload(finalName, res.mimeType, res.uri.toString(), res.bytesWritten);
                    }
                    activity.runOnUiThread(() ->
                            Toast.makeText(activity, "Saved to Downloads/" + SUBFOLDER + "/" + finalName, Toast.LENGTH_LONG).show());
                }
            } catch (Exception e) {
                activity.runOnUiThread(() ->
                        Toast.makeText(activity, "Download failed: " + e.getMessage(), Toast.LENGTH_LONG).show());
            } finally {
                if (conn != null) conn.disconnect();
            }
        });
    }

    public static void saveBase64(
            Activity activity,
            BrowserDatabase db,
            String filename,
            String mimeType,
            String base64Payload) {
        IO_POOL.execute(() -> {
            try {
                byte[] raw = Base64.decode(base64Payload, Base64.DEFAULT);
                String safeName = sanitizeFilename(filename, mimeType);
                SaveResult res = writeToDownloads(activity, safeName, mimeType, new ByteArrayInputStream(raw));
                if (db != null) {
                    db.recordDownload(safeName, res.mimeType, res.uri.toString(), res.bytesWritten);
                }
                activity.runOnUiThread(() ->
                        Toast.makeText(activity, "Downloaded " + safeName, Toast.LENGTH_LONG).show());
            } catch (Exception e) {
                activity.runOnUiThread(() ->
                        Toast.makeText(activity, "Blob save failed: " + e.getMessage(), Toast.LENGTH_LONG).show());
            }
        });
    }

    private static String sanitizeFilename(String filename, String mimeType) {
        String name = (filename == null || filename.trim().isEmpty()) ? "lab_download" : filename.trim();
        name = name.replaceAll("[\\\\/:*?\"<>|]", "_");
        if (!name.contains(".") && mimeType != null) {
            String ext = MimeTypeMap.getSingleton().getExtensionFromMimeType(mimeType);
            if (ext != null && !ext.isEmpty()) {
                name = name + "." + ext;
            }
        }
        return name;
    }

    private static class SaveResult {
        final Uri uri;
        final String mimeType;
        final long bytesWritten;

        SaveResult(Uri uri, String mimeType, long bytesWritten) {
            this.uri = uri;
            this.mimeType = mimeType;
            this.bytesWritten = bytesWritten;
        }
    }

    private static SaveResult writeToDownloads(
            Activity activity, String filename, String mimeType, InputStream in) throws Exception {
        String effectiveMime = (mimeType == null || mimeType.isEmpty()) ? "application/octet-stream" : mimeType;
        if (Build.VERSION.SDK_INT >= 29) {
            ContentResolver cr = activity.getContentResolver();
            ContentValues cv = new ContentValues();
            cv.put(MediaStore.Downloads.DISPLAY_NAME, filename);
            cv.put(MediaStore.Downloads.MIME_TYPE, effectiveMime);
            cv.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + SUBFOLDER);
            cv.put(MediaStore.Downloads.IS_PENDING, 1);
            Uri uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
            if (uri == null) throw new IllegalStateException("MediaStore insert returned null");
            long total = 0;
            try (OutputStream out = cr.openOutputStream(uri)) {
                if (out == null) throw new IllegalStateException("Failed to open output stream");
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) != -1) {
                    out.write(buf, 0, n);
                    total += n;
                }
            }
            ContentValues done = new ContentValues();
            done.put(MediaStore.Downloads.IS_PENDING, 0);
            cr.update(uri, done, null, null);
            return new SaveResult(uri, effectiveMime, total);
        } else {
            File dir = new File(activity.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), SUBFOLDER);
            if (!dir.exists()) dir.mkdirs();
            File target = new File(dir, filename);
            long total = 0;
            try (FileOutputStream fos = new FileOutputStream(target)) {
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) != -1) {
                    fos.write(buf, 0, n);
                    total += n;
                }
            }
            return new SaveResult(Uri.fromFile(target), effectiveMime, total);
        }
    }

    public static void openDownloadedUri(Activity activity, String uriStr, String mimeType) {
        try {
            Uri uri = Uri.parse(uriStr);
            Intent intent = new Intent(Intent.ACTION_VIEW);
            intent.setDataAndType(uri, (mimeType == null || mimeType.isEmpty()) ? "*/*" : mimeType);
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            activity.startActivity(Intent.createChooser(intent, "Open Downloaded File"));
        } catch (Exception e) {
            Toast.makeText(activity, "No app available to open this file", Toast.LENGTH_SHORT).show();
        }
    }

    public static void shareDownloadedUri(Activity activity, String uriStr, String mimeType) {
        try {
            Uri uri = Uri.parse(uriStr);
            Intent intent = new Intent(Intent.ACTION_SEND);
            intent.setType((mimeType == null || mimeType.isEmpty()) ? "*/*" : mimeType);
            intent.putExtra(Intent.EXTRA_STREAM, uri);
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            activity.startActivity(Intent.createChooser(intent, "Share Downloaded File"));
        } catch (Exception e) {
            Toast.makeText(activity, "Cannot share file: " + e.getMessage(), Toast.LENGTH_SHORT).show();
        }
    }
}
