from pathlib import Path

from src.storage import NewsStorage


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
