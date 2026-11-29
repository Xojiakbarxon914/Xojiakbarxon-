"""SQLite: topilgan roliklar, tahlillar bazasi, ssenariylar, postlar, tungi ishlar."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS reels (
    id TEXT PRIMARY KEY,
    author TEXT NOT NULL,
    permalink TEXT NOT NULL,
    caption TEXT,
    likes INTEGER,
    comments INTEGER,
    engagement REAL,
    author_median REAL,
    outlier_ratio REAL,
    posted_at TEXT,
    discovered_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',   -- new | analyzed | failed
    error TEXT
);
CREATE TABLE IF NOT EXISTS analyses (
    reel_id TEXT PRIMARY KEY REFERENCES reels(id),
    transcript TEXT,
    analysis_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scripts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    script_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    script_id INTEGER REFERENCES scripts(id),
    video_path TEXT NOT NULL,
    ig_media_id TEXT,
    status TEXT NOT NULL,                 -- rendered | published | failed
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    report_json TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    # --- reels -------------------------------------------------------------
    def upsert_reel(self, r: dict[str, Any]) -> bool:
        """True qaytaradi, agar rolik yangi bo'lsa."""
        exists = self.conn.execute("SELECT 1 FROM reels WHERE id=?", (r["id"],)).fetchone()
        if exists:
            self.conn.execute(
                "UPDATE reels SET likes=?, comments=?, engagement=?, author_median=?, outlier_ratio=? WHERE id=?",
                (r["likes"], r["comments"], r["engagement"], r["author_median"], r["outlier_ratio"], r["id"]),
            )
        else:
            self.conn.execute(
                "INSERT INTO reels (id, author, permalink, caption, likes, comments, engagement,"
                " author_median, outlier_ratio, posted_at, discovered_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    r["id"], r["author"], r["permalink"], r.get("caption"), r["likes"], r["comments"],
                    r["engagement"], r["author_median"], r["outlier_ratio"], r.get("posted_at"), now(),
                ),
            )
        self.conn.commit()
        return not exists

    def pending_outliers(self, min_ratio: float, limit: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM reels WHERE status='new' AND outlier_ratio>=? ORDER BY outlier_ratio DESC LIMIT ?",
            (min_ratio, limit),
        ).fetchall()

    def set_reel_status(self, reel_id: str, status: str, error: str | None = None) -> None:
        self.conn.execute("UPDATE reels SET status=?, error=? WHERE id=?", (status, error, reel_id))
        self.conn.commit()

    # --- analyses ----------------------------------------------------------
    def save_analysis(self, reel_id: str, transcript: str, analysis: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO analyses (reel_id, transcript, analysis_json, created_at) VALUES (?,?,?,?)",
            (reel_id, transcript, json.dumps(analysis, ensure_ascii=False), now()),
        )
        self.conn.commit()

    def top_analyses(self, limit: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT a.reel_id, a.analysis_json, r.author, r.outlier_ratio FROM analyses a"
            " JOIN reels r ON r.id=a.reel_id ORDER BY r.outlier_ratio DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {"reel_id": r["reel_id"], "author": r["author"], "outlier_ratio": r["outlier_ratio"],
             **json.loads(r["analysis_json"])}
            for r in rows
        ]

    def count(self, table: str) -> int:
        assert table in {"reels", "analyses", "scripts", "posts", "runs"}
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    # --- scripts / posts / runs -------------------------------------------
    def save_script(self, topic: str, script: dict[str, Any]) -> int:
        cur = self.conn.execute(
            "INSERT INTO scripts (topic, script_json, created_at) VALUES (?,?,?)",
            (topic, json.dumps(script, ensure_ascii=False), now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def get_script(self, script_id: int) -> dict[str, Any]:
        row = self.conn.execute("SELECT script_json FROM scripts WHERE id=?", (script_id,)).fetchone()
        if not row:
            raise KeyError(f"script {script_id} topilmadi")
        return json.loads(row["script_json"])

    def recent_topics(self, limit: int = 30) -> list[str]:
        rows = self.conn.execute("SELECT topic FROM scripts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [r["topic"] for r in rows]

    def all_topics(self) -> list[str]:
        return [r["topic"] for r in self.conn.execute("SELECT topic FROM scripts").fetchall()]

    def save_post(self, script_id: int, video_path: str, status: str, ig_media_id: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO posts (script_id, video_path, ig_media_id, status, created_at) VALUES (?,?,?,?,?)",
            (script_id, video_path, ig_media_id, status, now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def start_run(self) -> int:
        cur = self.conn.execute("INSERT INTO runs (started_at) VALUES (?)", (now(),))
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, report: dict[str, Any]) -> None:
        self.conn.execute(
            "UPDATE runs SET finished_at=?, report_json=? WHERE id=?",
            (now(), json.dumps(report, ensure_ascii=False), run_id),
        )
        self.conn.commit()
