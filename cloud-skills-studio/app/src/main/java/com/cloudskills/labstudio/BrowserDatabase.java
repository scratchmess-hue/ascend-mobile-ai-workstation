package com.cloudskills.labstudio;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.util.ArrayList;
import java.util.List;

/**
 * Persistent SQLite store for bookmarks, history, downloads, and lab notes.
 */
public class BrowserDatabase extends SQLiteOpenHelper {

    private static final String DB_NAME = "cloud_skills_studio.db";
    private static final int DB_VERSION = 1;

    public static class BookmarkItem {
        public final long id;
        public final String title;
        public final String url;

        public BookmarkItem(long id, String title, String url) {
            this.id = id;
            this.title = title;
            this.url = url;
        }
    }

    public static class HistoryItem {
        public final long id;
        public final String title;
        public final String url;
        public final long visitedAt;

        public HistoryItem(long id, String title, String url, long visitedAt) {
            this.id = id;
            this.title = title;
            this.url = url;
            this.visitedAt = visitedAt;
        }
    }

    public static class DownloadItem {
        public final long id;
        public final String filename;
        public final String mimeType;
        public final String uriString;
        public final long sizeBytes;
        public final long createdAt;

        public DownloadItem(
                long id,
                String filename,
                String mimeType,
                String uriString,
                long sizeBytes,
                long createdAt) {
            this.id = id;
            this.filename = filename;
            this.mimeType = mimeType;
            this.uriString = uriString;
            this.sizeBytes = sizeBytes;
            this.createdAt = createdAt;
        }
    }

    public static class NoteItem {
        public final long id;
        public final String labTitle;
        public final String body;
        public final long updatedAt;

        public NoteItem(long id, String labTitle, String body, long updatedAt) {
            this.id = id;
            this.labTitle = labTitle;
            this.body = body;
            this.updatedAt = updatedAt;
        }
    }

    public BrowserDatabase(Context context) {
        super(context.getApplicationContext(), DB_NAME, null, DB_VERSION);
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE bookmarks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, url TEXT UNIQUE NOT NULL, created_at INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, url TEXT NOT NULL, visited_at INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE downloads (id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL, mime_type TEXT NOT NULL, uri_str TEXT NOT NULL, size_bytes INTEGER NOT NULL, created_at INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE lab_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, lab_title TEXT UNIQUE NOT NULL, body TEXT NOT NULL, updated_at INTEGER NOT NULL)");

        long now = System.currentTimeMillis();
        seedBookmark(db, "Google Cloud Skills", "https://www.skills.google/", now);
        seedBookmark(db, "Cloud Skills Boost", "https://www.cloudskillsboost.google/", now);
        seedBookmark(db, "Google Cloud Console", "https://console.cloud.google.com/", now);
        seedBookmark(db, "Cloud Shell Terminal", "https://shell.cloud.google.com/", now);
        seedBookmark(db, "Google Cloud Docs", "https://cloud.google.com/docs", now);
    }

    private void seedBookmark(SQLiteDatabase db, String title, String url, long ts) {
        ContentValues cv = new ContentValues();
        cv.put("title", title);
        cv.put("url", url);
        cv.put("created_at", ts);
        db.insertWithOnConflict("bookmarks", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        // Schema v1
    }

    public void addBookmark(String title, String url) {
        if (url == null || url.isEmpty()) return;
        ContentValues cv = new ContentValues();
        cv.put("title", (title == null || title.isEmpty()) ? url : title);
        cv.put("url", url);
        cv.put("created_at", System.currentTimeMillis());
        getWritableDatabase().insertWithOnConflict("bookmarks", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public void deleteBookmark(long id) {
        getWritableDatabase().delete("bookmarks", "id=?", new String[]{String.valueOf(id)});
    }

    public List<BookmarkItem> listBookmarks() {
        List<BookmarkItem> out = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, title, url FROM bookmarks ORDER BY id ASC", null)) {
            while (c.moveToNext()) {
                out.add(new BookmarkItem(c.getLong(0), c.getString(1), c.getString(2)));
            }
        }
        return out;
    }

    public void recordHistory(String title, String url) {
        if (url == null || url.isEmpty() || url.startsWith("about:")) return;
        ContentValues cv = new ContentValues();
        cv.put("title", (title == null || title.isEmpty()) ? url : title);
        cv.put("url", url);
        cv.put("visited_at", System.currentTimeMillis());
        getWritableDatabase().insert("history", null, cv);
        getWritableDatabase().execSQL("DELETE FROM history WHERE id NOT IN (SELECT id FROM history ORDER BY visited_at DESC LIMIT 200)");
    }

    public List<HistoryItem> listHistory() {
        List<HistoryItem> out = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, title, url, visited_at FROM history ORDER BY visited_at DESC LIMIT 100", null)) {
            while (c.moveToNext()) {
                out.add(new HistoryItem(c.getLong(0), c.getString(1), c.getString(2), c.getLong(3)));
            }
        }
        return out;
    }

    public void clearHistory() {
        getWritableDatabase().delete("history", null, null);
    }

    public void recordDownload(String filename, String mimeType, String uriStr, long sizeBytes) {
        ContentValues cv = new ContentValues();
        cv.put("filename", filename);
        cv.put("mime_type", mimeType == null ? "application/octet-stream" : mimeType);
        cv.put("uri_str", uriStr);
        cv.put("size_bytes", sizeBytes);
        cv.put("created_at", System.currentTimeMillis());
        getWritableDatabase().insert("downloads", null, cv);
    }

    public List<DownloadItem> listDownloads() {
        List<DownloadItem> out = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, filename, mime_type, uri_str, size_bytes, created_at FROM downloads ORDER BY created_at DESC LIMIT 100", null)) {
            while (c.moveToNext()) {
                out.add(new DownloadItem(c.getLong(0), c.getString(1), c.getString(2), c.getString(3), c.getLong(4), c.getLong(5)));
            }
        }
        return out;
    }

    public void deleteDownload(long id) {
        getWritableDatabase().delete("downloads", "id=?", new String[]{String.valueOf(id)});
    }

    public void saveNote(String labTitle, String body) {
        ContentValues cv = new ContentValues();
        cv.put("lab_title", (labTitle == null || labTitle.isEmpty()) ? "General Lab Notes" : labTitle);
        cv.put("body", body == null ? "" : body);
        cv.put("updated_at", System.currentTimeMillis());
        getWritableDatabase().insertWithOnConflict("lab_notes", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public NoteItem getNote(String labTitle) {
        String key = (labTitle == null || labTitle.isEmpty()) ? "General Lab Notes" : labTitle;
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, lab_title, body, updated_at FROM lab_notes WHERE lab_title=?", new String[]{key})) {
            if (c.moveToFirst()) {
                return new NoteItem(c.getLong(0), c.getString(1), c.getString(2), c.getLong(3));
            }
        }
        return new NoteItem(0, key, "", 0);
    }

    public List<NoteItem> listNotes() {
        List<NoteItem> out = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, lab_title, body, updated_at FROM lab_notes ORDER BY updated_at DESC", null)) {
            while (c.moveToNext()) {
                out.add(new NoteItem(c.getLong(0), c.getString(1), c.getString(2), c.getLong(3)));
            }
        }
        return out;
    }
}
