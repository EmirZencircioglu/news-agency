from src.collector import canonicalize_url, normalize_title, parse_feed_content
from src.models import SourceConfig


def test_canonicalize_url_strips_utm_and_trailing_slash() -> None:
    u1 = "https://www.Example.com/ekonomi/haber-1/?utm_source=x&utm_medium=y&id=55"
    u2 = "https://www.example.com/ekonomi/haber-1?id=55"
    assert canonicalize_url(u1) == canonicalize_url(u2)
    assert canonicalize_url(u1) == "https://www.example.com/ekonomi/haber-1?id=55"


def test_normalize_title_removes_google_news_publisher_suffix() -> None:
    t1 = "TCMB faiz kararını açıkladı - Bloomberg HT"
    t2 = "TCMB faiz kararını açıkladı!"
    assert normalize_title(t1) == normalize_title(t2)


def test_parse_feed_content_google_news_extracts_publisher() -> None:
    xml_data = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Google News</title>
        <item>
          <title>BDDK'dan yeni kredi adımı - Ekonomim</title>
          <link>https://news.google.com/rss/articles/abc123?oc=5</link>
          <pubDate>Thu, 26 Nov 2026 11:00:00 GMT</pubDate>
          <description>&lt;p&gt;Bankacılık sektöründe yeni düzenleme açıklandı.&lt;/p&gt;</description>
          <source url="https://www.ekonomim.com">Ekonomim</source>
        </item>
      </channel>
    </rss>
    """
    src = SourceConfig(
        id="gnews_tr_banking",
        name="TR Bankacılık & TCMB (Google News)",
        region="TR",
        default_category="Bankacılık",
        type="google_news_rss",
        url="https://news.google.com/rss/search?q=BDDK",
    )

    items = parse_feed_content(xml_data, src)
    assert len(items) == 1
    item = items[0]
    assert item.title == "BDDK'dan yeni kredi adımı"
    assert item.publisher == "Ekonomim"
    assert item.summary_raw == "Bankacılık sektöründe yeni düzenleme açıklandı."
    assert item.published_at is not None
    assert item.published_at.hour == 11


def test_parse_feed_handles_missing_date_without_crashing() -> None:
    xml_data = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Test</title>
        <item>
          <title>Tarihsiz bülten</title>
          <link>https://example.com/bulten</link>
        </item>
      </channel>
    </rss>
    """
    src = SourceConfig(
        id="test_src",
        name="Test Kaynak",
        region="TR",
        default_category="Teknik Bülten",
        url="https://example.com/rss",
    )
    items = parse_feed_content(xml_data, src)
    assert len(items) == 1
    assert items[0].published_at is None
