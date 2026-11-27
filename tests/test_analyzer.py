from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.analyzer import NewsAnalyzer, meets_importance_threshold
from src.models import ArchiveBriefing, NewsAnalysis, RawNewsItem


def test_importance_threshold() -> None:
    assert meets_importance_threshold("Yüksek", "Orta") is True
    assert meets_importance_threshold("Orta", "Orta") is True
    assert meets_importance_threshold("Düşük", "Orta") is False
    assert meets_importance_threshold("Düşük", "Düşük") is True
    assert meets_importance_threshold("Orta", "Yüksek") is False


@pytest.mark.asyncio
async def test_news_analyzer_parses_structured_gemini_response() -> None:
    expected = NewsAnalysis(
        is_relevant=True,
        category="Sermaye Piyasaları",
        importance="Yüksek",
        plain_title="SPK iki şirketin halka arzını onayladı",
        summary_bullets=[
            "SPK haftalık bülteninde iki yeni halka arza onay verdi.",
            "Talep toplama tarihleri aracı kurumlarca ilan edilecek.",
        ],
        why_it_matters="Borsa İstanbul'a yeni halka arz girişleri yatırımcı ilgisini artırabilir.",
        key_figures=[],
    )

    mock_response = SimpleNamespace(parsed=expected)
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_response

    with patch("src.analyzer.genai.Client", return_value=mock_client):
        analyzer = NewsAnalyzer(api_key="dummy-key", model="gemini-2.5-flash")
        item = RawNewsItem(
            uid="u1",
            title_hash="h1",
            title="SPK Bülteni yayımlandı",
            url="https://example.com/spk",
            source_id="gnews_spk",
            source_name="TR Sermaye Piyasaları",
            publisher="Anadolu Ajansı",
            region="TR",
            default_category="Sermaye Piyasaları",
            summary_raw="SPK haftalık bülteninde iki halka arza onay verdi.",
        )

        result = await analyzer.analyze(item)

    assert result.is_relevant is True
    assert result.category == "Sermaye Piyasaları"
    assert result.plain_title == "SPK iki şirketin halka arzını onayladı"
    mock_client.models.generate_content.assert_called_once()


@pytest.mark.asyncio
async def test_news_analyzer_falls_back_on_429_quota_error() -> None:
    expected = NewsAnalysis(
        is_relevant=True,
        category="Bankacılık",
        importance="Orta",
        plain_title="Yedek model üzerinden analiz tamamlandı",
        summary_bullets=["Ana model kotası dolduğunda yedek modele geçildi."],
        why_it_matters="Kesintisiz haber akışı sürer.",
        key_figures=[],
    )

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        RuntimeError("429 RESOURCE_EXHAUSTED"),
        SimpleNamespace(parsed=expected),
    ]

    with patch("src.analyzer.genai.Client", return_value=mock_client):
        analyzer = NewsAnalyzer(
            api_key="dummy-key",
            model="gemini-3.8-flash",
            fallback_models=("gemini-3.5-flash-lite",),
        )
        item = RawNewsItem(
            uid="u2",
            title_hash="h2",
            title="Test",
            url="https://example.com/test",
            source_id="src",
            source_name="Test",
            publisher="Test",
            region="TR",
            default_category="Bankacılık",
            summary_raw="Özet",
        )
        result = await analyzer.analyze(item)

    assert result.plain_title == "Yedek model üzerinden analiz tamamlandı"
    assert mock_client.models.generate_content.call_count == 2
    first_call_model = mock_client.models.generate_content.call_args_list[0].kwargs["model"]
    second_call_model = mock_client.models.generate_content.call_args_list[1].kwargs["model"]
    assert first_call_model == "gemini-3.8-flash"
    assert second_call_model == "gemini-3.5-flash-lite"


@pytest.mark.asyncio
async def test_news_analyzer_answer_question_and_digest() -> None:
    briefing = ArchiveBriefing(
        headline="Bankacılık ve KAP Özeti",
        answer_bullets=["GARAN kâr payı kararını KAP'ta duyurdu [#1]."],
        bottom_line="Bankacılık tarafında temettü gündemi öne çıktı.",
        cited_indices=[1],
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(parsed=briefing)

    articles = [
        {
            "plain_title": "GARAN temettü kararını açıkladı",
            "category": "Bankacılık",
            "importance": "Yüksek",
            "source_name": "KAP • GARAN",
            "summary_text": "Hisse başı temettü teklifi duyuruldu.",
            "created_at": "2026-11-27T19:00:00+00:00",
            "url": "https://www.kap.org.tr/tr/Bildirim/1703999",
        }
    ]

    with patch("src.analyzer.genai.Client", return_value=mock_client):
        analyzer = NewsAnalyzer(api_key="dummy-key", model="gemini-3.5-flash-lite")
        qa_res = await analyzer.answer_question("GARAN ne açıkladı?", articles)
        dig_res = await analyzer.build_digest(articles, "Son 12 Saat")

    assert qa_res.headline == "Bankacılık ve KAP Özeti"
    assert qa_res.cited_indices == [1]
    assert dig_res.bottom_line == "Bankacılık tarafında temettü gündemi öne çıktı."
    assert mock_client.models.generate_content.call_count == 2
