from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from src.models import ArchiveBriefing, SourceConfig
from src.storage import NewsStorage
from src.telegram_bot import handle_callback, handle_command, handle_free_text_question


def _sample_sources() -> list[SourceConfig]:
    return [
        SourceConfig(
            id="kap_critical",
            name="KAP (BIST30 & Kritik Bildirimler)",
            region="TR",
            default_category="Sermaye Piyasaları",
            type="kap",
            url="https://www.kap.org.tr/tr/api/disclosure/list/main",
        )
    ]


def _seed_sample_archive(store: NewsStorage) -> None:
    store.record_article(
        uid="kap-1",
        title_hash="th-1",
        url="https://www.kap.org.tr/tr/Bildirim/1703500",
        title="[KAP | THYAO] Yeni İş İlişkisi",
        source_name="KAP • THYAO (TÜRK HAVA YOLLARI)",
        category="Sermaye Piyasaları",
        importance="Yüksek",
        plain_title="THYAO yeni filo anlaşması imzaladı",
        summary_text="Türk Hava Yolları yeni uçak alımı anlaşmasını duyurdu.",
        status="sent",
    )
    store.record_article(
        uid="news-2",
        title_hash="th-2",
        url="https://example.com/banka",
        title="BDDK kredi adımı",
        source_name="Bloomberg HT",
        category="Bankacılık",
        importance="Orta",
        plain_title="BDDK ticari kredi sınırını güncelledi",
        summary_text="Bankaların KOBİ kredilerinde büyüme sınırı esnetildi.",
        status="archived",
    )


@pytest.mark.asyncio
async def test_commands_menu_mod_ara_kap(tmp_path: Path) -> None:
    store = NewsStorage(tmp_path / "bot.db")
    _seed_sample_archive(store)
    tg = AsyncMock()
    sources = _sample_sources()

    try:
        await handle_command(
            tg=tg,
            storage=store,
            sources=sources,
            configured_chat_id="100",
            incoming_chat_id="100",
            text="/menu",
        )
        assert "inline_keyboard" in tg.send_message.call_args.kwargs["reply_markup"]

        await handle_command(
            tg=tg,
            storage=store,
            sources=sources,
            configured_chat_id="100",
            incoming_chat_id="100",
            text="/kap",
        )
        kap_msg = tg.send_message.call_args.args[1]
        assert "THYAO yeni filo anlaşması imzaladı" in kap_msg

        await handle_command(
            tg=tg,
            storage=store,
            sources=sources,
            configured_chat_id="100",
            incoming_chat_id="100",
            text="/ara kredi",
        )
        ara_msg = tg.send_message.call_args.args[1]
        assert "BDDK ticari kredi sınırını güncelledi" in ara_msg

        # Yetkisiz sohbet yoksayılmalı
        prev_calls = tg.send_message.call_count
        await handle_command(
            tg=tg,
            storage=store,
            sources=sources,
            configured_chat_id="100",
            incoming_chat_id="999",
            text="/kap",
        )
        assert tg.send_message.call_count == prev_calls
    finally:
        store.close()


@pytest.mark.asyncio
async def test_callback_mode_switch_and_free_text_qa(tmp_path: Path) -> None:
    store = NewsStorage(tmp_path / "qa.db")
    _seed_sample_archive(store)
    tg = AsyncMock()
    sources = _sample_sources()

    analyzer = AsyncMock()
    analyzer.answer_question.return_value = ArchiveBriefing(
        headline="THYAO ve Bankacılık Özeti",
        answer_bullets=["THYAO yeni filo anlaşmasını KAP'ta duyurdu [#1]."],
        bottom_line="Havacılık ve bankacılık tarafında pozitif haber akışı öne çıktı.",
        cited_indices=[1],
    )

    try:
        await handle_callback(
            tg=tg,
            storage=store,
            sources=sources,
            analyzer=analyzer,
            configured_chat_id="100",
            incoming_chat_id="100",
            callback_query_id="cb-1",
            data="mode:silent",
        )
        assert store.get_push_mode() == "silent"
        tg.answer_callback_query.assert_awaited_once_with("cb-1")

        await handle_free_text_question(
            tg=tg,
            storage=store,
            analyzer=analyzer,
            configured_chat_id="100",
            incoming_chat_id="100",
            text="THYAO ile ilgili bugün ne oldu?",
        )
        tg.send_chat_action.assert_awaited_with("100", "typing")
        analyzer.answer_question.assert_awaited_once()
        reply_html = tg.send_message.call_args.args[1]
        assert "THYAO ve Bankacılık Özeti" in reply_html
        assert "https://www.kap.org.tr/tr/Bildirim/1703500" in reply_html
    finally:
        store.close()
