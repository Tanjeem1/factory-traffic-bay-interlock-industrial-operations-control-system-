"""SQLite persistence: junction state snapshot + immutable audit log + processed event ids.

State, audit rows and processed event ids are written in ONE transaction, so after a crash
either all of them are present or none are. Optimistic locking (`version`) guards the row.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS junctions (
    junction_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    state_json  TEXT NOT NULL,
    version     INTEGER NOT NULL DEFAULT 0,
    updated_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    junction_id  TEXT NOT NULL,
    ts           REAL NOT NULL,
    event_type   TEXT NOT NULL,
    direction    TEXT,
    mode         TEXT NOT NULL,
    actor        TEXT NOT NULL,
    details_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_junction ON audit_log (junction_id, id);
CREATE TABLE IF NOT EXISTS processed_events (
    junction_id TEXT NOT NULL,
    event_id    TEXT NOT NULL,
    ts          REAL NOT NULL,
    PRIMARY KEY (junction_id, event_id)
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""


class JunctionExists(Exception):
    pass


class ConcurrentModification(Exception):
    pass


class Repository:
    def __init__(self, path: str):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- junctions
    def insert_junction(self, junction_id: str, name: str, state_json: str, now: float) -> None:
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO junctions (junction_id, name, state_json, version, updated_at) VALUES (?,?,?,0,?)",
                    (junction_id, name, state_json, now),
                )
            except sqlite3.IntegrityError as exc:
                raise JunctionExists(junction_id) from exc

    def load_junctions(self) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT junction_id, name, state_json, version FROM junctions ORDER BY junction_id"
            ).fetchall()
        return [dict(r) for r in rows]

    def load_event_ids(self, junction_id: str, limit: int = 100000) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT event_id FROM processed_events WHERE junction_id=? ORDER BY ts DESC LIMIT ?",
                (junction_id, limit),
            ).fetchall()
        return [r["event_id"] for r in rows]

    def save(self, junction_id: str, state_json: str, audit_rows: list, event_rows: list,
             expected_version: int, now: float) -> int:
        """Atomic write of state + audit + processed events. Raises ConcurrentModification on version skew."""
        with self._lock:
            c = self._conn
            c.execute("BEGIN IMMEDIATE")
            try:
                cur = c.execute(
                    "UPDATE junctions SET state_json=?, version=version+1, updated_at=? "
                    "WHERE junction_id=? AND version=?",
                    (state_json, now, junction_id, expected_version),
                )
                if cur.rowcount != 1:
                    raise ConcurrentModification(junction_id)
                c.executemany(
                    "INSERT INTO audit_log (junction_id, ts, event_type, direction, mode, actor, details_json) "
                    "VALUES (?,?,?,?,?,?,?)",
                    audit_rows,
                )
                c.executemany(
                    "INSERT OR IGNORE INTO processed_events (junction_id, event_id, ts) VALUES (?,?,?)",
                    event_rows,
                )
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
        return expected_version + 1

    # ---- audit
    def history(self, junction_id: str, event_type: Optional[str] = None, direction: Optional[str] = None,
                mode: Optional[str] = None, limit: int = 200, before_id: Optional[int] = None) -> list:
        sql = "SELECT * FROM audit_log WHERE junction_id=?"
        args: list = [junction_id]
        for col, val in (("event_type", event_type), ("direction", direction), ("mode", mode)):
            if val:
                sql += f" AND {col}=?"
                args.append(val)
        if before_id:
            sql += " AND id<?"
            args.append(before_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d.pop("details_json"))
            out.append(d)
        return out
