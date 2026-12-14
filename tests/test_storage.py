from pathlib import Path
from unittest.mock import MagicMock, patch

from src.storage import NewsStorage, parse_postgres_url


def test_storage_cold_start_and_dedup(tmp_path: Path) -> None:
    db_file = tmp_path / "test.db"
    store = NewsStorage(db_file)
    try:
        assert store.is_empty() is True
        assert store.has_seen("uid-1", "thash-1") is False

        store.record_article(
            uid="uid-1",
            title_hash="thash-1",
            url="https://example.com/haber-1",
            title="Merkez Bankası faiz kararı",
            source_name="Bloomberg HT",
            category="Ekonomik Piyasalar",
            importance="Yüksek",
            plain_title="TCMB faizi sabit tuttu",
            formatted_message="<b>Mesaj</b>",
            status="sent",
        )

        assert store.is_empty() is False
        assert store.has_seen("uid-1", "other-hash") is True
        assert store.has_seen("other-uid", "thash-1") is True
        assert store.has_seen("other-uid", "other-hash") is False

        recent = store.get_recent_sent(limit=5)
        assert len(recent) == 1
        assert recent[0]["plain_title"] == "TCMB faizi sabit tuttu"

        stats = store.get_stats()
        assert stats["sent"] == 1
        assert stats["total"] == 1
    finally:
        store.close()


def test_storage_pause_and_state(tmp_path: Path) -> None:
    store = NewsStorage(tmp_path / "state.db")
    try:
        assert store.is_paused() is False
        store.set_paused(True)
        assert store.is_paused() is True
        store.set_paused(False)
        assert store.is_paused() is False

        store.set_state("last_update_id", "42")
        assert store.get_state("last_update_id") == "42"
        assert store.get_state("missing", "default") == "default"
    finally:
        store.close()


def test_storage_archive_search_and_push_mode(tmp_path: Path) -> None:
    store = NewsStorage(tmp_path / "archive.db")
    try:
        assert store.get_push_mode() == "silent"
        store.set_push_mode("critical")
        assert store.get_push_mode() == "critical"

        store.record_article(
            uid="kap-1",
            title_hash="th-1",
            url="https://www.kap.org.tr/tr/Bildirim/1703999",
            title="[KAP | GARAN] Kâr Payı Dağıtımı",
            source_name="KAP • GARAN (GARANTİ BANKASI)",
            category="Bankacılık",
            importance="Yüksek",
            plain_title="GARAN temettü kararını açıkladı",
            summary_text="Garanti Bankası hisse başı kâr payı teklifini duyurdu.",
            status="archived",
        )
        store.record_article(
            uid="eco-1",
            title_hash="th-2",
            url="https://example.com/enflasyon",
            title="Enflasyon beklentisi",
            source_name="Bloomberg HT",
            category="Ekonomik Piyasalar",
            importance="Orta",
            plain_title="Piyasa katılımcıları enflasyon anketi yayımlandı",
            summary_text="Yıl sonu TÜFE beklentisi güncellendi.",
            status="sent",
        )

        stats = store.get_stats()
        assert stats["archived"] == 1
        assert stats["sent"] == 1
        assert stats["total"] == 2

        kap_rows = store.get_recent_archive(limit=5, kap_only=True)
        assert len(kap_rows) == 1
        assert kap_rows[0]["uid"] == "kap-1"

        bank_rows = store.get_recent_archive(limit=5, category="Bankacılık", importance="Yüksek")
        assert len(bank_rows) == 1
        assert bank_rows[0]["uid"] == "kap-1"

        hits = store.search_archive("GARAN temettü", limit=5)
        assert len(hits) >= 1
        assert hits[0]["uid"] == "kap-1"

        # Türkçe İ/I duyarlı arama
        tr_hits = store.search_archive("ENFLASYON İSTATİSTİK", limit=5)
        assert len(tr_hits) == 1
        assert tr_hits[0]["uid"] == "eco-1"
    finally:
        store.close()


def test_parse_postgres_url_and_mocked_postgres_backend(tmp_path: Path) -> None:
    params = parse_postgres_url(
        "postgresql://user%40db:p%40ss@ep-cool-host.aws.neon.tech:5432/neondb?sslmode=require"
    )
    assert params["user"] == "user@db"
    assert params["password"] == "p@ss"
    assert params["host"] == "ep-cool-host.aws.neon.tech"
    assert params["port"] == 5432
    assert params["database"] == "neondb"
    assert params["ssl_context"] is True

    local_params = parse_postgres_url("postgres://pg:secret@localhost:5432/localdb")
    assert "ssl_context" not in local_params

    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = ("silent",)
    mock_cursor.description = [("value",)]
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    with patch("pg8000.dbapi.connect", return_value=mock_conn):
        store = NewsStorage(
            tmp_path / "unused.db",
            database_url="postgresql://u:p@db.example.com:5432/app",
        )
        assert store.backend_name == "postgres"
        assert store.get_push_mode() == "silent"
        # SQL placeholder '?' PostgreSQL '%s' olarak dönüştürülmüş olmalı
        last_sql = mock_cursor.execute.call_args_list[-1].args[0]
        assert "%s" in last_sql and "?" not in last_sql
        store.close()
