import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';

export function getDefaultDbPath() {
  const home = process.env.HOME || os.homedir() || '/tmp';
  return process.env.ANTIGRAVITY_HUB_DB || path.join(home, '.gemini', 'antigravity', 'mobile_hub.db');
}

export class MobileHubStore {
  constructor(dbPath = getDefaultDbPath()) {
    this.dbPath = dbPath;
    fs.mkdirSync(path.dirname(dbPath), { recursive: true });
    this.db = new DatabaseSync(dbPath);
    this.db.exec(`
      PRAGMA journal_mode = WAL;
      PRAGMA busy_timeout = 5000;
      PRAGMA synchronous = NORMAL;

      CREATE TABLE IF NOT EXISTS memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key TEXT UNIQUE NOT NULL,
        value TEXT NOT NULL,
        tags TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL
      );

      CREATE TABLE IF NOT EXISTS bridge_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        direction TEXT NOT NULL,
        source TEXT NOT NULL,
        sender TEXT NOT NULL,
        content TEXT NOT NULL,
        metadata TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'unread',
        conversation_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );

      CREATE INDEX IF NOT EXISTS idx_bridge_messages_status
        ON bridge_messages(direction, status, id DESC);

      CREATE TABLE IF NOT EXISTS bridge_kv (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
      );
    `);
  }

  close() {
    this.db.close();
  }

  // ---- Persistent Memories ----

  saveMemory(key, value, tags = []) {
    const cleanKey = String(key || '').trim();
    if (!cleanKey) {
      throw new Error('Memory key is required');
    }
    const tagStr = Array.isArray(tags)
      ? tags.map((t) => String(t).trim()).filter(Boolean).join(',')
      : String(tags || '').trim();
    const now = new Date().toISOString();
    const stmt = this.db.prepare(`
      INSERT INTO memories (key, value, tags, updated_at)
      VALUES (?, ?, ?, ?)
      ON CONFLICT(key) DO UPDATE SET
        value = excluded.value,
        tags = excluded.tags,
        updated_at = excluded.updated_at
    `);
    stmt.run(cleanKey, String(value ?? ''), tagStr, now);
    return this.getMemory(cleanKey);
  }

  getMemory(key) {
    const row = this.db
      .prepare('SELECT id, key, value, tags, updated_at FROM memories WHERE key = ?')
      .get(String(key || '').trim());
    return row ? this.#formatMemory(row) : null;
  }

  searchMemories(query = '', tag = '', limit = 50) {
    const safeLimit = Math.max(1, Math.min(200, Number(limit) || 50));
    const q = String(query || '').trim().toLowerCase();
    const t = String(tag || '').trim().toLowerCase();

    const rows = this.db
      .prepare('SELECT id, key, value, tags, updated_at FROM memories ORDER BY updated_at DESC LIMIT 500')
      .all();

    return rows
      .filter((r) => {
        if (q) {
          const hay = `${r.key}\n${r.value}\n${r.tags}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        if (t) {
          const tagList = String(r.tags || '')
            .split(',')
            .map((x) => x.trim().toLowerCase())
            .filter(Boolean);
          if (!tagList.includes(t)) return false;
        }
        return true;
      })
      .slice(0, safeLimit)
      .map((r) => this.#formatMemory(r));
  }

  deleteMemory(key) {
    const res = this.db.prepare('DELETE FROM memories WHERE key = ?').run(String(key || '').trim());
    return Number(res.changes || 0) > 0;
  }

  #formatMemory(row) {
    return {
      id: row.id,
      key: row.key,
      value: row.value,
      tags: row.tags ? row.tags.split(',').filter(Boolean) : [],
      updatedAt: row.updated_at,
    };
  }

  // ---- Two-Way Gemini Phone Bridge Messages ----

  addBridgeMessage({
    direction,
    source = 'gemini-app',
    sender = 'user',
    content,
    metadata = {},
    status = 'unread',
    conversationId = null,
  }) {
    const dir = direction === 'outbound' ? 'outbound' : 'inbound';
    const text = String(content || '').trim();
    if (!text) {
      throw new Error('Message content must not be empty');
    }
    const now = new Date().toISOString();
    const metaJson = typeof metadata === 'string' ? metadata : JSON.stringify(metadata || {});
    const info = this.db
      .prepare(
        `INSERT INTO bridge_messages
          (direction, source, sender, content, metadata, status, conversation_id, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`
      )
      .run(dir, String(source), String(sender), text, metaJson, String(status), conversationId, now, now);
    return this.getBridgeMessage(Number(info.lastInsertRowid));
  }

  getBridgeMessage(id) {
    const row = this.db
      .prepare(
        `SELECT id, direction, source, sender, content, metadata, status, conversation_id, created_at, updated_at
         FROM bridge_messages WHERE id = ?`
      )
      .get(Number(id));
    return row ? this.#formatBridgeMessage(row) : null;
  }

  listBridgeMessages({ direction = 'all', status = 'all', limit = 40, sinceId = 0 } = {}) {
    const safeLimit = Math.max(1, Math.min(200, Number(limit) || 40));
    const clauses = [];
    const params = [];
    if (direction === 'inbound' || direction === 'outbound') {
      clauses.push('direction = ?');
      params.push(direction);
    }
    if (status && status !== 'all') {
      clauses.push('status = ?');
      params.push(status);
    }
    if (Number(sinceId) > 0) {
      clauses.push('id > ?');
      params.push(Number(sinceId));
    }
    const where = clauses.length ? `WHERE ${clauses.join(' AND ')}` : '';
    const rows = this.db
      .prepare(
        `SELECT id, direction, source, sender, content, metadata, status, conversation_id, created_at, updated_at
         FROM bridge_messages ${where} ORDER BY id DESC LIMIT ?`
      )
      .all(...params, safeLimit);
    return rows.reverse().map((r) => this.#formatBridgeMessage(r));
  }

  markBridgeMessagesStatus(ids, status = 'read') {
    if (!Array.isArray(ids) || ids.length === 0) return 0;
    const now = new Date().toISOString();
    const stmt = this.db.prepare('UPDATE bridge_messages SET status = ?, updated_at = ? WHERE id = ?');
    let count = 0;
    for (const id of ids) {
      const res = stmt.run(String(status), now, Number(id));
      count += Number(res.changes || 0);
    }
    return count;
  }

  getBridgeCounts() {
    const row = this.db
      .prepare(
        `SELECT
           COUNT(*) AS total,
           SUM(CASE WHEN direction = 'inbound' AND status = 'unread' THEN 1 ELSE 0 END) AS unread_inbound,
           SUM(CASE WHEN direction = 'outbound' AND status = 'pending' THEN 1 ELSE 0 END) AS pending_outbound
         FROM bridge_messages`
      )
      .get();
    return {
      total: Number(row?.total || 0),
      unreadInbound: Number(row?.unread_inbound || 0),
      pendingOutbound: Number(row?.pending_outbound || 0),
    };
  }

  setKV(key, value) {
    const now = new Date().toISOString();
    this.db
      .prepare(
        `INSERT INTO bridge_kv (key, value, updated_at) VALUES (?, ?, ?)
         ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at`
      )
      .run(String(key), typeof value === 'string' ? value : JSON.stringify(value), now);
  }

  getKV(key, fallback = null) {
    const row = this.db.prepare('SELECT value FROM bridge_kv WHERE key = ?').get(String(key));
    if (!row) return fallback;
    try {
      return JSON.parse(row.value);
    } catch {
      return row.value;
    }
  }

  #formatBridgeMessage(row) {
    let meta = {};
    try {
      meta = JSON.parse(row.metadata || '{}');
    } catch {
      meta = {};
    }
    return {
      id: row.id,
      direction: row.direction,
      source: row.source,
      sender: row.sender,
      content: row.content,
      metadata: meta,
      status: row.status,
      conversationId: row.conversation_id || null,
      createdAt: row.created_at,
      updatedAt: row.updated_at,
    };
  }
}
