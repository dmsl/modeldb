"""Persistent state between runs.

state.sqlite  (pipeline only): every pull, every check result, per-source counters.
review.sqlite (shared with the site): human decisions on review-queue items. The site
              writes it through the review plugin; the pipeline only reads it.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

STATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS pulls (
  pull_id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_id TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  method TEXT,
  outcome TEXT NOT NULL CHECK (outcome IN ('good','unchanged','held','failed','disabled')),
  snapshot_dir TEXT,               -- relative to the snapshots root
  same_as_pull_id INTEGER REFERENCES pulls(pull_id),
  sha256 TEXT, bytes INTEGER, url TEXT, http_status TEXT, duration_s REAL, attempts INTEGER,
  revision TEXT, upstream_date TEXT, row_count INTEGER, columns_json TEXT,
  error TEXT, requests_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_pulls_src ON pulls(source_id, pull_id);
CREATE TABLE IF NOT EXISTS source_checks (
  check_id INTEGER PRIMARY KEY AUTOINCREMENT,
  pull_id INTEGER NOT NULL REFERENCES pulls(pull_id),
  source_id TEXT NOT NULL,
  checked_at TEXT NOT NULL,
  check_name TEXT NOT NULL,
  level TEXT NOT NULL CHECK (level IN ('pass','warn','fail','info')),
  kind TEXT NOT NULL,
  message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_state (
  source_id TEXT PRIMARY KEY,
  consecutive_failures INTEGER NOT NULL DEFAULT 0,
  last_attempt_at TEXT,
  last_outcome TEXT,
  last_pull_id INTEGER,
  last_good_pull_id INTEGER,
  last_success_at TEXT,
  last_error TEXT,
  accepted_columns_json TEXT
);
"""

REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
  item_key TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  decision TEXT NOT NULL,
  choice TEXT NOT NULL CHECK (choice IN ('approve','reject')),
  payload_json TEXT,
  note TEXT,
  decided_at TEXT NOT NULL,
  decided_via TEXT NOT NULL
);
"""


def connect(path: Path, schema: str) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(schema)
    return con


def open_state(path: Path) -> sqlite3.Connection:
    return connect(path, STATE_SCHEMA)


def open_review(path: Path) -> sqlite3.Connection:
    return connect(path, REVIEW_SCHEMA)


def load_decisions(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    con = open_review(path)
    out = {}
    for r in con.execute("SELECT * FROM decisions"):
        d = dict(r)
        d["payload"] = json.loads(d["payload_json"]) if d.get("payload_json") else None
        out[d["item_key"]] = d
    con.close()
    return out


def record_decision(path: Path, item_key: str, kind: str, choice: str, decision: str,
                    payload: dict | None, note: str | None, decided_at: str, via: str) -> None:
    con = open_review(path)
    con.execute("INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?,?,?,?)",
                (item_key, kind, decision, choice, json.dumps(payload) if payload is not None else None,
                 note, decided_at, via))
    con.commit()
    con.close()


def source_state(con: sqlite3.Connection, source_id: str) -> dict:
    r = con.execute("SELECT * FROM source_state WHERE source_id = ?", (source_id,)).fetchone()
    return dict(r) if r else {"source_id": source_id, "consecutive_failures": 0}


def save_source_state(con: sqlite3.Connection, st: dict) -> None:
    cols = ["source_id", "consecutive_failures", "last_attempt_at", "last_outcome", "last_pull_id",
            "last_good_pull_id", "last_success_at", "last_error", "accepted_columns_json"]
    con.execute(f"INSERT OR REPLACE INTO source_state ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [st.get(c) for c in cols])


def pull(con: sqlite3.Connection, pull_id: int | None) -> dict | None:
    if pull_id is None:
        return None
    r = con.execute("SELECT * FROM pulls WHERE pull_id = ?", (pull_id,)).fetchone()
    return dict(r) if r else None


def last_checks(con: sqlite3.Connection, source_id: str) -> list[dict]:
    r = con.execute("SELECT MAX(pull_id) FROM source_checks WHERE source_id = ?", (source_id,)).fetchone()
    if not r or r[0] is None:
        return []
    return [dict(x) for x in con.execute("SELECT * FROM source_checks WHERE pull_id = ?", (r[0],))]
