from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class NewsStorage:
    """Tekilleştirme, geçmiş kayıtlar ve bot durumu için SQLite deposu."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS articles (
                    uid TEXT PRIMARY KEY,
                    title_hash TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT,
                    source_name TEXT,
                    category TEXT,
                    importance TEXT,
                    plain_title TEXT,
                    formatted_message TEXT,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_articles_title_hash ON articles(title_hash);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_articles_created_at ON articles(created_at);"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        self._conn.close()

    def is_empty(self) -> bool:
        row = self._conn.execute("SELECT 1 FROM articles LIMIT 1").fetchone()
        return row is None

    def has_seen(self, uid: str, title_hash: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM articles WHERE uid = ? OR title_hash = ? LIMIT 1",
            (uid, title_hash),
        ).fetchone()
        return row is not None

    def record_article(
        self,
        *,
        uid: str,
        title_hash: str,
        url: str,
        title: str,
        source_name: str,
        status: str,
        category: str = "",
        importance: str = "",
        plain_title: str = "",
        formatted_message: str = "",
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO articles (
                    uid, title_hash, url, title, source_name,
                    category, importance, plain_title, formatted_message,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uid) DO UPDATE SET
                    status = excluded.status,
                    category = excluded.category,
                    importance = excluded.importance,
                    plain_title = excluded.plain_title,
                    formatted_message = excluded.formatted_message
                """,
                (
                    uid,
                    title_hash,
                    url,
                    title,
                    source_name,
                    category,
                    importance,
                    plain_title,
                    formatted_message,
                    status,
                    now_iso,
                ),
            )

    def get_recent_sent(self, limit: int = 5) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT uid, url, title, source_name, category, importance, plain_title, created_at
            FROM articles
            WHERE status = 'sent'
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM articles GROUP BY status"
        ).fetchall()
        counts = {"sent": 0, "filtered": 0, "seen_seed": 0, "failed": 0}
        for row in rows:
            counts[row["status"]] = int(row["cnt"])
        counts["total"] = sum(counts.values())
        return counts

    def get_state(self, key: str, default: str = "") -> str:
        row = self._conn.execute(
            "SELECT value FROM bot_state WHERE key = ?",
            (key,),
        ).fetchone()
        return row["value"] if row else default

    def set_state(self, key: str, value: str) -> None:
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO bot_state (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def is_paused(self) -> bool:
        return self.get_state("paused", "0") == "1"

    def set_paused(self, paused: bool) -> None:
        self.set_state("paused", "1" if paused else "0")
