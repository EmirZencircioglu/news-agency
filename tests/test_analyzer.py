from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.analyzer import NewsAnalyzer, meets_importance_threshold
from src.models import NewsAnalysis, RawNewsItem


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
