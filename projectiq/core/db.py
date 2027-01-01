"""SQLite persistence: projects, analysis reports, assets, hardware profiles, settings."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from .paths import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    app TEXT NOT NULL,
    added_at REAL NOT NULL,
    last_opened REAL,
    last_health INTEGER
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'analysis',
    health INTEGER,
    issues_critical INTEGER DEFAULT 0,
    issues_warning INTEGER DEFAULT 0,
    issues_info INTEGER DEFAULT 0,
    hardware_id INTEGER,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS library_roots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    added_at REAL NOT NULL,
    last_scan REAL
);
CREATE TABLE IF NOT EXISTS assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    root_id INTEGER REFERENCES library_roots(id) ON DELETE CASCADE,
    path TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    ext TEXT NOT NULL,
    category TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    quick_hash TEXT,
    width INTEGER,
    height INTEGER,
    thumb TEXT,
    favourite INTEGER DEFAULT 0,
    tags TEXT DEFAULT '',
    meta TEXT DEFAULT '',
    last_accessed REAL
);
CREATE INDEX IF NOT EXISTS idx_assets_cat ON assets(category);
CREATE INDEX IF NOT EXISTS idx_assets_hash ON assets(quick_hash);
CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS collection_assets (
    collection_id INTEGER REFERENCES collections(id) ON DELETE CASCADE,
    asset_id INTEGER REFERENCES assets(id) ON DELETE CASCADE,
    PRIMARY KEY (collection_id, asset_id)
);
CREATE TABLE IF NOT EXISTS hardware_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    name TEXT,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    title TEXT NOT NULL,
    project_id INTEGER,
    messages TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS work_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app TEXT NOT NULL,
    name TEXT NOT NULL,
    path TEXT,
    project_key TEXT NOT NULL,
    started_at REAL NOT NULL,
    last_seen REAL NOT NULL,
    ended_at REAL,
    active_seconds REAL DEFAULT 0,
    saves INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_ws_key ON work_sessions(project_key);
CREATE TABLE IF NOT EXISTS work_tasks (
    session_id INTEGER NOT NULL,
    app TEXT NOT NULL,
    project_key TEXT NOT NULL,
    task TEXT NOT NULL,
    seconds REAL DEFAULT 0,
    day TEXT NOT NULL,
    PRIMARY KEY (session_id, task, day)
);
CREATE INDEX IF NOT EXISTS idx_wt_key ON work_tasks(project_key);
CREATE INDEX IF NOT EXISTS idx_ws_seen ON work_sessions(last_seen);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at REAL NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    app TEXT,
    project_key TEXT,
    path TEXT,
    action TEXT,
    level TEXT,
    read INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS node_items (
    id INTEGER PRIMARY KEY,
    app TEXT NOT NULL,              -- blender | fusion
    kind TEXT NOT NULL,             -- GeometryNodeTree, ShaderNodeTree, CompositorNodeTree, Material, fusion
    name TEXT NOT NULL,
    file TEXT NOT NULL,
    source TEXT,
    nodes INTEGER DEFAULT 0,
    summary TEXT,
    tags TEXT DEFAULT '',
    uses INTEGER DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS optimisations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    source_path TEXT NOT NULL,
    output_path TEXT NOT NULL,
    before_report INTEGER,
    after_report INTEGER,
    changes TEXT NOT NULL
);
"""


MIGRATIONS = (
    "ALTER TABLE node_items ADD COLUMN block TEXT",            # the datablock's own name inside a Blender item
    "ALTER TABLE node_items ADD COLUMN ai_note TEXT",          # what the AI saw the item's output do
)


class Database:
    """Thread-safe thin wrapper; one connection guarded by a lock."""

    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "projectiq.db")
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        for sql in MIGRATIONS:                   # columns added after the first release (no-op once present)
            try:
                self.conn.execute(sql)
            except sqlite3.OperationalError:
                pass
        self.conn.commit()

    # ---- generic helpers -------------------------------------------------
    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self.conn.execute(sql, tuple(params))
            self.conn.commit()
            return cur

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._lock:
            self.conn.executemany(sql, rows)
            self.conn.commit()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, tuple(params)).fetchall()

    def one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self.conn.execute(sql, tuple(params)).fetchone()

    # ---- settings --------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return row["value"]

    def set_setting(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    # ---- projects --------------------------------------------------------
    def upsert_project(self, path: str, app: str) -> int:
        name = Path(path).stem
        now = time.time()
        row = self.one("SELECT id FROM projects WHERE path=?", (path,))
        if row:
            self.execute("UPDATE projects SET last_opened=? WHERE id=?", (now, row["id"]))
            return int(row["id"])
        cur = self.execute(
            "INSERT INTO projects(path, name, app, added_at, last_opened) VALUES(?,?,?,?,?)",
            (path, name, app, now, now),
        )
        return int(cur.lastrowid)

    def recent_projects(self, limit: int = 8) -> list[sqlite3.Row]:
        return self.query(
            "SELECT * FROM projects ORDER BY COALESCE(last_opened, added_at) DESC LIMIT ?", (limit,)
        )

    def remove_project(self, project_id: int) -> None:
        row = self.one("SELECT path FROM projects WHERE id=?", (project_id,))
        self.execute("DELETE FROM projects WHERE id=?", (project_id,))
        if row:
            from . import deep
            deep.remove(row["path"])

    # ---- reports ---------------------------------------------------------
    def save_report(self, project_id: int, report: dict, kind: str = "analysis",
                    hardware_id: int | None = None) -> int:
        counts = report.get("counts", {})
        cur = self.execute(
            "INSERT INTO reports(project_id, created_at, kind, health, issues_critical, "
            "issues_warning, issues_info, hardware_id, data) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                project_id, time.time(), kind, report.get("health"),
                counts.get("critical", 0), counts.get("warning", 0), counts.get("info", 0),
                hardware_id, json.dumps(report),
            ),
        )
        if kind == "analysis":
            self.execute("UPDATE projects SET last_health=? WHERE id=?", (report.get("health"), project_id))
        return int(cur.lastrowid)

    def reports(self, project_id: int | None = None, limit: int = 200) -> list[sqlite3.Row]:
        if project_id is None:
            return self.query(
                "SELECT r.*, p.name AS project_name, p.app AS app, p.path AS project_path "
                "FROM reports r JOIN projects p ON p.id=r.project_id WHERE r.kind='analysis' "
                "ORDER BY r.created_at DESC LIMIT ?", (limit,))
        return self.query(
            "SELECT r.*, p.name AS project_name, p.app AS app, p.path AS project_path "
            "FROM reports r JOIN projects p ON p.id=r.project_id WHERE r.project_id=? AND r.kind='analysis' "
            "ORDER BY r.created_at DESC LIMIT ?", (project_id, limit))

    def report_data(self, report_id: int) -> dict | None:
        row = self.one("SELECT data FROM reports WHERE id=?", (report_id,))
        return json.loads(row["data"]) if row else None

    def latest_report(self, project_id: int) -> tuple[int, dict] | None:
        row = self.one(
            "SELECT id, data FROM reports WHERE project_id=? AND kind='analysis' "
            "ORDER BY created_at DESC LIMIT 1", (project_id,))
        return (int(row["id"]), json.loads(row["data"])) if row else None

    # ---- hardware --------------------------------------------------------
    def save_hardware(self, profile: dict, name: str = "This PC") -> int:
        last = self.one("SELECT id, data FROM hardware_profiles ORDER BY created_at DESC LIMIT 1")
        if last and json.loads(last["data"]).get("fingerprint") == profile.get("fingerprint"):
            return int(last["id"])
        cur = self.execute(
            "INSERT INTO hardware_profiles(created_at, name, data) VALUES(?,?,?)",
            (time.time(), name, json.dumps(profile)),
        )
        return int(cur.lastrowid)

    def hardware_profiles(self) -> list[sqlite3.Row]:
        return self.query("SELECT * FROM hardware_profiles ORDER BY created_at DESC")

    # ---- optimisations ---------------------------------------------------
    def save_optimisation(self, project_id: int, src: str, out: str, before: int | None,
                          after: int | None, changes: list) -> int:
        cur = self.execute(
            "INSERT INTO optimisations(project_id, created_at, source_path, output_path, "
            "before_report, after_report, changes) VALUES(?,?,?,?,?,?,?)",
            (project_id, time.time(), src, out, before, after, json.dumps(changes)),
        )
        return int(cur.lastrowid)

    def optimisations(self, limit: int = 100) -> list[sqlite3.Row]:
        return self.query(
            "SELECT o.*, p.name AS project_name, p.app AS app FROM optimisations o "
            "JOIN projects p ON p.id=o.project_id ORDER BY o.created_at DESC LIMIT ?", (limit,))


_db: Database | None = None


def get_db() -> Database:
    global _db
    if _db is None:
        _db = Database()
    return _db
