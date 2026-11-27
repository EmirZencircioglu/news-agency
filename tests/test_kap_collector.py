from src.kap_collector import (
    FALLBACK_BIST30,
    classify_kap_disclosure,
    extract_kap_body_text,
    parse_bist30_from_html,
    parse_kap_disclosures,
)
from src.models import SourceConfig


def test_parse_bist30_from_html() -> None:
    sample_html = (
        r'{"code":"XU050","content":[]},'
        r'{"code":"XU030","content":[{\"stockCode\":\"THYAO\",\"title\":\"THY\"},'
        r'{\"stockCode\":\"GARAN\",\"title\":\"GARANTİ\"}]}'
    )
    codes = parse_bist30_from_html(sample_html)
    assert codes == {"THYAO", "GARAN"}


def test_classify_kap_disclosure_filters_bist30_and_critical_topics() -> None:
    bist30 = set(FALLBACK_BIST30)

    # BIST30 ODA bildirimi -> dahil
    ok, is_b30 = classify_kap_disclosure(
        {"stockCode": "TTKOM", "disclosureClass": "ODA", "title": "Özel Durum Açıklaması (Genel)"},
        bist30,
    )
    assert ok is True
    assert is_b30 is True

    # BIST30 ama gürültülü devre kesici -> hariç
    ok, is_b30 = classify_kap_disclosure(
        {"stockCode": "THYAO", "disclosureClass": "DUY", "title": "Devre Kesici Uygulaması"},
        bist30,
    )
    assert ok is False
    assert is_b30 is True

    # BIST30 dışı kritik konu (Kar Payı / Yeni İş İlişkisi) -> dahil
    ok, is_b30 = classify_kap_disclosure(
        {"stockCode": "ABCD", "disclosureClass": "ODA", "title": "Kar Payı Dağıtım İşlemlerine İlişkin Bildirim"},
        bist30,
    )
    assert ok is True
    assert is_b30 is False

    ok, is_b30 = classify_kap_disclosure(
        {"stockCode": "XYZ", "disclosureClass": "ODA", "title": "Yeni İş İlişkisi"},
        bist30,
    )
    assert ok is True
    assert is_b30 is False

    # BIST30 dışı genel/rutin açıklama -> hariç
    ok, is_b30 = classify_kap_disclosure(
        {"stockCode": "XYZ", "disclosureClass": "ODA", "title": "Özel Durum Açıklaması (Genel)"},
        bist30,
    )
    assert ok is False
    assert is_b30 is False

    ok, is_b30 = classify_kap_disclosure(
        {"stockCode": "XYZ", "disclosureClass": "DG", "title": "Şirket Genel Bilgi Formu"},
        bist30,
    )
    assert ok is False
    assert is_b30 is False


def test_parse_kap_disclosures_distinct_hashes_for_same_generic_title() -> None:
    src = SourceConfig(
        id="kap_critical",
        name="KAP (BIST30 & Kritik Bildirimler)",
        region="TR",
        default_category="Sermaye Piyasaları",
        type="kap",
        url="https://www.kap.org.tr/tr/api/disclosure/list/main",
    )
    raw = [
        {
            "disclosureBasic": {
                "title": "Özel Durum Açıklaması (Genel)",
                "companyTitle": "HACI ÖMER SABANCI HOLDİNG A.Ş.",
                "stockCode": "SAHOL",
                "disclosureClass": "ODA",
                "publishDate": "27.11.2026 20:01:52",
                "disclosureIndex": 1703453,
                "summary": "Özet 1",
            }
        },
        {
            "disclosureBasic": {
                "title": "Özel Durum Açıklaması (Genel)",
                "companyTitle": "HACI ÖMER SABANCI HOLDİNG A.Ş.",
                "stockCode": "SAHOL",
                "disclosureClass": "ODA",
                "publishDate": "27.11.2026 20:01:33",
                "disclosureIndex": 1703451,
                "summary": "Özet 2",
            }
        },
    ]

    items = parse_kap_disclosures(raw, src, set(FALLBACK_BIST30))
    assert len(items) == 2
    assert items[0].uid != items[1].uid
    assert items[0].title_hash != items[1].title_hash
    assert items[0].url == "https://www.kap.org.tr/tr/Bildirim/1703453"
    assert items[0].source_name == "KAP (BIST30)"
    assert items[0].published_at is not None


def test_extract_kap_body_text() -> None:
    rsc_html = (
        'prefix \\u003cdiv class=\\"text-block-value\\"\\u003e'
        "Şirketimiz 5.000.000 ABD Doları nominal değerinde Eurobond satın almıştır."
        "\\u003c/div\\u003e suffix"
    )
    body = extract_kap_body_text(rsc_html)
    assert "5.000.000 ABD Doları" in body
