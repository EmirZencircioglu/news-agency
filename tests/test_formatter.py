from datetime import datetime, timezone

from src.formatter import TELEGRAM_MAX_LEN, format_telegram_html
from src.models import NewsAnalysis, RawNewsItem


def _sample_item() -> RawNewsItem:
    return RawNewsItem(
        uid="uid-123",
        title_hash="hash-123",
        title="BIST 100 & Bankalar <Güncel>",
        url="https://example.com/haber?a=1&b=2",
        source_id="bloomberg_ht",
        source_name="Bloomberg HT",
        publisher="Bloomberg HT",
        region="TR",
        default_category="Bankacılık",
        summary_raw="Özet",
        published_at=datetime(2026, 11, 26, 10, 30, tzinfo=timezone.utc),
    )


def test_formatter_escapes_html_and_builds_deterministic_citation() -> None:
    item = _sample_item()
    analysis = NewsAnalysis(
        is_relevant=True,
        category="Bankacılık",
        importance="Yüksek",
        plain_title="Bankacılık hisselerinde <sert> hareket & hacim artışı",
        summary_bullets=[
            "BDDK yeni kredi sınırlarını <netleştirdi>.",
            "Özel bankalarda gün içi alımlar hızlandı.",
        ],
        why_it_matters="Kredi büyüme sınırı bankaların net faiz marjını etkileyebilir.",
        key_figures=["BIST Banka: +%3,2", "Hacim: 45 milyar TL"],
    )

    msg = format_telegram_html(item, analysis)

    # HTML karakterleri güvenli kaçışlı olmalı
    assert "&lt;sert&gt;" in msg
    assert "&amp; hacim" in msg
    assert "&lt;netleştirdi&gt;" in msg

    # TSİ (+03:00) saat dönüşümü: 10:30 UTC -> 13:30 TSİ
    assert "26.11.2026 13:30 TSİ" in msg
    assert "<b>📚 Kaynakça</b>" in msg
    assert "Bloomberg HT" in msg
    assert '<a href="https://example.com/haber?a=1&amp;b=2">Habere Git</a>' in msg
    assert "<b>Öne Çıkan Rakamlar:</b>" in msg


def test_formatter_respects_telegram_4096_limit() -> None:
    item = _sample_item()
    huge_bullet = "Çok uzun piyasa detayı " * 250
    analysis = NewsAnalysis(
        is_relevant=True,
        category="Ekonomik Piyasalar",
        importance="Orta",
        plain_title="Uzun başlık",
        summary_bullets=[huge_bullet],
        why_it_matters="Piyasayı etkileyebilir.",
        key_figures=[],
    )

    msg = format_telegram_html(item, analysis)
    assert len(msg) <= TELEGRAM_MAX_LEN
    assert "Habere Git" in msg
