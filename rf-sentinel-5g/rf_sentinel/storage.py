"""Crash-proof SQLite WAL persistence for RF Sentinel 5G drive-test missions."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import TelemetryFrame, TowerEstimate


class TelemetryStore:
    def __init__(self, db_path: str | Path = "rf_sentinel.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp_ms INTEGER NOT NULL,
                    source TEXT NOT NULL,
                    hardware_verified INTEGER NOT NULL,
                    rat TEXT,
                    operator_name TEXT,
                    mcc TEXT,
                    mnc TEXT,
                    ci INTEGER,
                    pci INTEGER,
                    arfcn INTEGER,
                    band TEXT,
                    rsrp_dbm REAL,
                    rsrq_db REAL,
                    sinr_db REAL,
                    ta_distance_m REAL,
                    lat REAL,
                    lon REAL,
                    accuracy_m REAL,
                    speed_mps REAL,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(timestamp_ms);

                CREATE TABLE IF NOT EXISTS towers (
                    tower_key TEXT PRIMARY KEY,
                    rat TEXT NOT NULL,
                    mcc TEXT,
                    mnc TEXT,
                    ci INTEGER,
                    node_id INTEGER,
                    sector_id INTEGER,
                    pci INTEGER,
                    tac INTEGER,
                    band TEXT,
                    dl_freq_mhz REAL,
                    est_lat REAL,
                    est_lon REAL,
                    uncertainty_m REAL,
                    method TEXT,
                    sample_count INTEGER,
                    max_rsrp_dbm REAL,
                    mean_rsrp_dbm REAL,
                    last_rsrp_dbm REAL,
                    active INTEGER,
                    last_seen_ms INTEGER
                );

                CREATE TABLE IF NOT EXISTS handovers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp_ms INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    from_key TEXT,
                    to_key TEXT,
                    from_pci INTEGER,
                    to_pci INTEGER,
                    from_rat TEXT,
                    to_rat TEXT,
                    from_rsrp_dbm REAL,
                    to_rsrp_dbm REAL,
                    lat REAL,
                    lon REAL,
                    details TEXT
                );
                """
            )

    def save_frame(self, frame: TelemetryFrame) -> None:
        srv = frame.serving_cell
        loc = frame.location
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO samples (
                    timestamp_ms, source, hardware_verified, rat, operator_name, mcc, mnc,
                    ci, pci, arfcn, band, rsrp_dbm, rsrq_db, sinr_db, ta_distance_m,
                    lat, lon, accuracy_m, speed_mps, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    frame.timestamp_ms,
                    frame.source,
                    1 if frame.hardware_verified else 0,
                    srv.rat if srv else frame.rat_label,
                    frame.operator_name,
                    frame.mcc,
                    frame.mnc,
                    srv.ci if srv else None,
                    srv.pci if srv else None,
                    srv.arfcn if srv else None,
                    srv.band if srv else "",
                    srv.rsrp_dbm if srv else None,
                    srv.rsrq_db if srv else None,
                    srv.sinr_db if srv else None,
                    srv.ta_distance_m if srv else None,
                    loc.lat,
                    loc.lon,
                    loc.accuracy_m,
                    loc.speed_mps,
                    json.dumps(frame.to_dict(), separators=(",", ":")),
                ),
            )

    def upsert_tower(self, t: TowerEstimate) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO towers (
                    tower_key, rat, mcc, mnc, ci, node_id, sector_id, pci, tac, band, dl_freq_mhz,
                    est_lat, est_lon, uncertainty_m, method, sample_count,
                    max_rsrp_dbm, mean_rsrp_dbm, last_rsrp_dbm, active, last_seen_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tower_key) DO UPDATE SET
                    est_lat=excluded.est_lat,
                    est_lon=excluded.est_lon,
                    uncertainty_m=excluded.uncertainty_m,
                    method=excluded.method,
                    sample_count=excluded.sample_count,
                    max_rsrp_dbm=excluded.max_rsrp_dbm,
                    mean_rsrp_dbm=excluded.mean_rsrp_dbm,
                    last_rsrp_dbm=excluded.last_rsrp_dbm,
                    active=excluded.active,
                    last_seen_ms=excluded.last_seen_ms
                """,
                (
                    t.tower_key, t.rat, t.mcc, t.mnc, t.ci, t.node_id, t.sector_id,
                    t.pci, t.tac, t.band, t.dl_freq_mhz,
                    t.est_lat, t.est_lon, t.uncertainty_m, t.method, t.sample_count,
                    t.max_rsrp_dbm, t.mean_rsrp_dbm, t.last_rsrp_dbm, 1 if t.active else 0, t.last_seen_ms,
                ),
            )

    def save_handover(self, ev: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO handovers (
                    timestamp_ms, event_type, from_key, to_key, from_pci, to_pci,
                    from_rat, to_rat, from_rsrp_dbm, to_rsrp_dbm, lat, lon, details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ev["timestamp_ms"], ev["event_type"], ev.get("from_key"), ev.get("to_key"),
                    ev.get("from_pci"), ev.get("to_pci"), ev.get("from_rat"), ev.get("to_rat"),
                    ev.get("from_rsrp_dbm"), ev.get("to_rsrp_dbm"), ev.get("lat"), ev.get("lon"), ev.get("details"),
                ),
            )

    def stats(self) -> dict[str, int]:
        with self._connect() as conn:
            s = conn.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
            t = conn.execute("SELECT COUNT(*) FROM towers").fetchone()[0]
            h = conn.execute("SELECT COUNT(*) FROM handovers").fetchone()[0]
            return {"samples": int(s), "towers": int(t), "handovers": int(h)}

    def recent_samples(self, limit: int = 200) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, timestamp_ms, source, hardware_verified, rat, operator_name, ci, pci, band, rsrp_dbm, rsrq_db, sinr_db, lat, lon, speed_mps FROM samples ORDER BY id DESC LIMIT ?",
                (max(1, min(limit, 5000)),),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]
