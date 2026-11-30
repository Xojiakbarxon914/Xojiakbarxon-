"""SQLite: foydalanuvchilar, quvvat (kredit) balansi, tranzaksiyalar va montajlar tarixi."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT,
    balance INTEGER NOT NULL DEFAULT 0,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    template TEXT NOT NULL,
    status TEXT NOT NULL,
    credits INTEGER NOT NULL DEFAULT 0,
    duration REAL,
    usd REAL,
    error TEXT,
    created REAL NOT NULL,
    finished REAL
);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.Lock()

    def ensure_user(self, user_id: int, name: str, welcome_credits: int = 0) -> bool:
        """Yangi foydalanuvchi bo'lsa yaratadi va True qaytaradi."""
        with self.lock:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO users (id, name, balance, created) VALUES (?, ?, 0, ?)",
                (user_id, name, time.time()),
            )
            created = cur.rowcount == 1
        if created and welcome_credits > 0:
            self.add(user_id, welcome_credits, "sovg'a: birinchi kirish")
        return created

    def balance(self, user_id: int) -> int:
        row = self.conn.execute("SELECT balance FROM users WHERE id = ?", (user_id,)).fetchone()
        return int(row[0]) if row else 0

    def add(self, user_id: int, delta: int, reason: str) -> int:
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                self.conn.execute("INSERT OR IGNORE INTO users (id, name, balance, created) VALUES (?, '', 0, ?)",
                                  (user_id, time.time()))
                self.conn.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (delta, user_id))
                self.conn.execute("INSERT INTO transactions (user_id, delta, reason, created) VALUES (?, ?, ?, ?)",
                                  (user_id, delta, reason, time.time()))
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
        return self.balance(user_id)

    def charge(self, user_id: int, amount: int, reason: str) -> bool:
        """Balans yetarli bo'lsa yechadi (atomar). Yetmasa False."""
        if amount <= 0:
            return True
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self.conn.execute(
                    "UPDATE users SET balance = balance - ? WHERE id = ? AND balance >= ?",
                    (amount, user_id, amount),
                )
                if cur.rowcount != 1:
                    self.conn.execute("ROLLBACK")
                    return False
                self.conn.execute("INSERT INTO transactions (user_id, delta, reason, created) VALUES (?, ?, ?, ?)",
                                  (user_id, -amount, reason, time.time()))
                self.conn.execute("COMMIT")
                return True
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def job_started(self, job_id: str, user_id: int, template: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO jobs (id, user_id, template, status, created) VALUES (?, ?, ?, 'new', ?)",
                (job_id, user_id, template, time.time()),
            )

    def job_update(self, job_id: str, **fields) -> None:
        if not fields:
            return
        if fields.get("status") in {"done", "failed", "cancelled"}:
            fields["finished"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))

    def stats(self) -> dict[str, float]:
        c = self.conn
        return {
            "users": c.execute("SELECT COUNT(*) FROM users").fetchone()[0],
            "done": c.execute("SELECT COUNT(*) FROM jobs WHERE status = 'done'").fetchone()[0],
            "failed": c.execute("SELECT COUNT(*) FROM jobs WHERE status = 'failed'").fetchone()[0],
            "usd": c.execute("SELECT COALESCE(SUM(usd), 0) FROM jobs").fetchone()[0],
            "credits_spent": -c.execute(
                "SELECT COALESCE(SUM(delta), 0) FROM transactions WHERE delta < 0").fetchone()[0],
        }
