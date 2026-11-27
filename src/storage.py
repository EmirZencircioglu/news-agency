from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TURKISH_STOPWORDS = frozenset(
    {
        "ve",
        "ile",
        "ne",
        "oldu",
        "var",
        "mı",
        "mi",
        "mu",
        "mü",
        "bugün",
        "dün",
        "son",
        "hakkında",
        "ilgili",
        "için",
        "bir",
        "bu",
        "şu",
        "da",
        "de",
        "nasıl",
        "neden",
        "nedir",
        "neler",
        "özet",
        "özetle",
        "bana",
        "haber",
        "haberler",
        "haberleri",
        "piyasa",
        "piyasalar",
        "piyasalarda",
    }
)


def _tr_lower(text: str) -> str:
    return (text or "").replace("İ", "i").replace("I", "ı").lower()


def _tokenize_tr(text: str) -> list[str]:
    cleaned = re.sub(r"[^\w\sçğıöşü]", " ", _tr_lower(text), flags=re.UNICODE)
    tokens = [tok for tok in cleaned.split() if len(tok) >= 2 and tok not in TURKISH_STOPWORDS]
    return tokens


class NewsStorage:
    """Tekilleştirme, arşivleme, geçmiş kayıtlar ve bot durumu için SQLite deposu."""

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
                    summary_text TEXT NOT NULL DEFAULT '',
                    region TEXT NOT NULL DEFAULT 'TR',
                    published_at TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            for alter_sql in (
                "ALTER TABLE articles ADD COLUMN summary_text TEXT NOT NULL DEFAULT ''",
                "ALTER TABLE articles ADD COLUMN region TEXT NOT NULL DEFAULT 'TR'",
                "ALTER TABLE articles ADD COLUMN published_at TEXT NOT NULL DEFAULT ''",
            ):
                try:
                    self._conn.execute(alter_sql)
                except sqlite3.OperationalError:
                    pass

            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_articles_title_hash ON articles(title_hash);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_articles_created_at ON articles(created_at);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_articles_status_created ON articles(status, created_at);"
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
        summary_text: str = "",
        region: str = "TR",
        published_at: str = "",
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO articles (
                    uid, title_hash, url, title, source_name,
                    category, importance, plain_title, formatted_message,
                    summary_text, region, published_at,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(uid) DO UPDATE SET
                    status = excluded.status,
                    category = excluded.category,
                    importance = excluded.importance,
                    plain_title = excluded.plain_title,
                    formatted_message = excluded.formatted_message,
                    summary_text = excluded.summary_text,
                    region = excluded.region,
                    published_at = excluded.published_at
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
                    summary_text,
                    region,
                    published_at,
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

    def get_recent_archive(
        self,
        *,
        limit: int = 10,
        hours: int | None = None,
        category: str | None = None,
        kap_only: bool = False,
        importance: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["status IN ('sent', 'archived')"]
        params: list[Any] = []

        if hours is not None:
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
            clauses.append("created_at >= ?")
            params.append(cutoff)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if importance:
            clauses.append("importance = ?")
            params.append(importance)
        if kap_only:
            clauses.append("(source_name LIKE 'KAP%' OR url LIKE '%kap.org.tr%')")

        where_sql = " AND ".join(clauses)
        params.append(limit)

        rows = self._conn.execute(
            f"""
            SELECT uid, url, title, source_name, category, importance,
                   plain_title, summary_text, region, published_at, status, created_at
            FROM articles
            WHERE {where_sql}
            ORDER BY created_at DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def get_digest_articles(self, *, hours: int = 14, limit: int = 35) -> list[dict[str, Any]]:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        rows = self._conn.execute(
            """
            SELECT uid, url, title, source_name, category, importance,
                   plain_title, summary_text, region, published_at, status, created_at
            FROM articles
            WHERE status IN ('sent', 'archived') AND created_at >= ?
            ORDER BY
                CASE importance WHEN 'Yüksek' THEN 1 WHEN 'Orta' THEN 2 ELSE 3 END,
                created_at DESC
            LIMIT ?
            """,
            (cutoff, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def search_archive(
        self,
        query: str,
        *,
        limit: int = 10,
        hours: int = 72,
    ) -> list[dict[str, Any]]:
        tokens = _tokenize_tr(query)
        if not tokens:
            cleaned = _tr_lower(re.sub(r"[^\w\sçğıöşü]", " ", query, flags=re.UNICODE)).strip()
            tokens = [t for t in cleaned.split() if len(t) >= 2]
        if not tokens:
            return []

        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        rows = self._conn.execute(
            """
            SELECT uid, url, title, source_name, category, importance,
                   plain_title, summary_text, region, published_at, status, created_at
            FROM articles
            WHERE status IN ('sent', 'archived') AND created_at >= ?
            ORDER BY created_at DESC
            LIMIT 300
            """,
            (cutoff,),
        ).fetchall()

        scored: list[tuple[int, str, dict[str, Any]]] = []
        for raw in rows:
            row = dict(raw)
            title_hay = _tr_lower(f"{row.get('plain_title') or ''} {row.get('title') or ''}")
            meta_hay = _tr_lower(f"{row.get('source_name') or ''} {row.get('category') or ''}")
            body_hay = _tr_lower(row.get("summary_text") or "")

            score = 0
            for tok in tokens:
                if tok in title_hay:
                    score += 4
                if tok in meta_hay:
                    score += 2
                if tok in body_hay:
                    score += 2

            if score > 0:
                if row.get("importance") == "Yüksek":
                    score += 1
                scored.append((score, row.get("created_at") or "", row))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in scored[:limit]]

    def get_stats(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM articles GROUP BY status"
        ).fetchall()
        counts = {
            "sent": 0,
            "archived": 0,
            "filtered": 0,
            "seen_seed": 0,
            "failed": 0,
        }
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

    def get_push_mode(self, default: str = "silent") -> str:
        val = self.get_state("push_mode", default).strip().lower()
        return val if val in {"critical", "all", "silent"} else default

    def set_push_mode(self, mode: str) -> None:
        normalized = mode.strip().lower()
        if normalized not in {"critical", "all", "silent"}:
            raise ValueError(f"Geçersiz bildirim modu: {mode}")
        self.set_state("push_mode", normalized)
