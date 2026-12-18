package com.netacad.ciscoupro;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import java.util.ArrayList;
import java.util.List;

/**
 * Persistent SQLite store for NetAcad & Cisco U bookmarks, history, downloads, and study notes.
 */
public class NetAcadDatabase extends SQLiteOpenHelper {

    private static final String DB_NAME = "netacad_ciscou_pro.db";
    private static final int DB_VERSION = 1;

    public static class BookmarkItem {
        public final long id;
        public final String title;
        public final String url;
        public BookmarkItem(long id, String title, String url) {
            this.id = id; this.title = title; this.url = url;
        }
    }

    public static class HistoryItem {
        public final long id;
        public final String title;
        public final String url;
        public final long visitedAt;
        public HistoryItem(long id, String title, String url, long visitedAt) {
            this.id = id; this.title = title; this.url = url; this.visitedAt = visitedAt;
        }
    }

    public static class DownloadItem {
        public final long id;
        public final String filename;
        public final String mimeType;
        public final String uriString;
        public final long sizeBytes;
        public DownloadItem(long id, String filename, String mimeType, String uriString, long sizeBytes) {
            this.id = id; this.filename = filename; this.mimeType = mimeType;
            this.uriString = uriString; this.sizeBytes = sizeBytes;
        }
    }

    public static class NoteItem {
        public final long id;
        public final String topic;
        public final String body;
        public NoteItem(long id, String topic, String body) {
            this.id = id; this.topic = topic; this.body = body;
        }
    }

    public NetAcadDatabase(Context context) {
        super(context.getApplicationContext(), DB_NAME, null, DB_VERSION);
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE bookmarks (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, url TEXT UNIQUE NOT NULL, created_at INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, url TEXT NOT NULL, visited_at INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE downloads (id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL, mime_type TEXT NOT NULL, uri_str TEXT NOT NULL, size_bytes INTEGER NOT NULL, created_at INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE study_notes (id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT UNIQUE NOT NULL, body TEXT NOT NULL, updated_at INTEGER NOT NULL)");

        long now = System.currentTimeMillis();
        seedBookmark(db, "Cisco Networking Academy", "https://www.netacad.com/", now);
        seedBookmark(db, "Cisco U. Learning", "https://u.cisco.com/", now);
        seedBookmark(db, "Skills for All", "https://skillsforall.com/", now);
        seedBookmark(db, "Cisco Learning Network", "https://learningnetwork.cisco.com/", now);
        seedBookmark(db, "Cisco DevNet", "https://developer.cisco.com/", now);
    }

    private void seedBookmark(SQLiteDatabase db, String title, String url, long ts) {
        ContentValues cv = new ContentValues();
        cv.put("title", title);
        cv.put("url", url);
        cv.put("created_at", ts);
        db.insertWithOnConflict("bookmarks", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {}

    public void addBookmark(String title, String url) {
        if (url == null || url.isEmpty()) return;
        ContentValues cv = new ContentValues();
        cv.put("title", (title == null || title.isEmpty()) ? url : title);
        cv.put("url", url);
        cv.put("created_at", System.currentTimeMillis());
        getWritableDatabase().insertWithOnConflict("bookmarks", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public List<BookmarkItem> listBookmarks() {
        List<BookmarkItem> out = new ArrayList<>();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, title, url FROM bookmarks ORDER BY id ASC", null)) {
            while (c.moveToNext()) out.add(new BookmarkItem(c.getLong(0), c.getString(1), c.getString(2)));
        }
        return out;
    }

    public void recordHistory(String title, String url) {
        if (url == null || url.isEmpty() || url.startsWith("file:") || url.startsWith("about:")) return;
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
            while (c.moveToNext()) out.add(new HistoryItem(c.getLong(0), c.getString(1), c.getString(2), c.getLong(3)));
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
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, filename, mime_type, uri_str, size_bytes FROM downloads ORDER BY created_at DESC LIMIT 100", null)) {
            while (c.moveToNext()) out.add(new DownloadItem(c.getLong(0), c.getString(1), c.getString(2), c.getString(3), c.getLong(4)));
        }
        return out;
    }

    public void deleteDownload(long id) {
        getWritableDatabase().delete("downloads", "id=?", new String[]{String.valueOf(id)});
    }

    public void saveNote(String topic, String body) {
        ContentValues cv = new ContentValues();
        cv.put("topic", (topic == null || topic.isEmpty()) ? "CCNA / NetAcad Notes" : topic);
        cv.put("body", body == null ? "" : body);
        cv.put("updated_at", System.currentTimeMillis());
        getWritableDatabase().insertWithOnConflict("study_notes", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public NoteItem getNote(String topic) {
        String key = (topic == null || topic.isEmpty()) ? "CCNA / NetAcad Notes" : topic;
        try (Cursor c = getReadableDatabase().rawQuery("SELECT id, topic, body FROM study_notes WHERE topic=?", new String[]{key})) {
            if (c.moveToFirst()) return new NoteItem(c.getLong(0), c.getString(1), c.getString(2));
        }
        return new NoteItem(0, key, "");
    }
}
