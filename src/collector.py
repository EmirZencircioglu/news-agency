from __future__ import annotations

import asyncio
import calendar
import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import feedparser
import httpx
from bs4 import BeautifulSoup

from src.kap_collector import extract_kap_body_text, fetch_kap_disclosures
from src.models import RawNewsItem, SourceConfig

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}

TRACKING_PARAMS_PREFIXES = ("utm_", "fbclid", "gclid", "mc_", "yclid", "_ga")
TRACKING_PARAMS_EXACT = {"ref", "source", "oc", "guccounter", "guce_referrer", "guce_referrer_sig"}


def canonicalize_url(url: str) -> str:
    """URL'deki takip parametrelerini temizleyip standart hale getirir."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith(TRACKING_PARAMS_PREFIXES)
        and k.lower() not in TRACKING_PARAMS_EXACT
    ]
    query = urlencode(sorted(filtered_query))
    return urlunparse((scheme, netloc, path, "", query, ""))


def normalize_title(title: str) -> str:
    """Tekilleştirme için başlığı normalize eder (Google News kaynak ekini temizler)."""
    text = (title or "").strip()
    # Google News başlıkları genelde "Haber Başlığı - Kaynak Adı" formatındadır
    if " - " in text:
        parts = text.rsplit(" - ", 1)
        if len(parts[1]) <= 60:
            text = parts[0]
    text = text.lower()
    text = re.sub(r"[^\w\sçğıöşü]", " ", text, flags=re.UNICODE)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def _parse_entry_datetime(entry: dict) -> datetime | None:
    struct_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if struct_time is None:
        return None
    try:
        ts = calendar.timegm(struct_time)
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    except Exception:
        return None


def _extract_publisher(entry: dict, source: SourceConfig) -> tuple[str, str]:
    """Başlık ve gerçek yayıncı bilgisini ayıklar."""
    raw_title = strip_html(entry.get("title", ""))
    publisher = source.name

    source_tag = entry.get("source")
    if isinstance(source_tag, dict) and source_tag.get("title"):
        publisher = str(source_tag["title"]).strip()
    elif source.type == "google_news_rss" and " - " in raw_title:
        head, tail = raw_title.rsplit(" - ", 1)
        if tail.strip() and len(tail.strip()) <= 60:
            publisher = tail.strip()
            raw_title = head.strip()
            return raw_title, publisher

    if source.type == "google_news_rss" and raw_title.endswith(f" - {publisher}"):
        raw_title = raw_title[: -len(f" - {publisher}")].strip()

    return raw_title, publisher


def parse_feed_content(content: bytes | str, source: SourceConfig) -> list[RawNewsItem]:
    """Ham RSS/Atom içeriğini RawNewsItem listesine dönüştürür."""
    parsed = feedparser.parse(content)
    items: list[RawNewsItem] = []

    for entry in parsed.entries:
        link = str(entry.get("link") or "").strip()
        if not link:
            continue

        title, publisher = _extract_publisher(entry, source)
        if not title:
            continue

        canonical = canonicalize_url(link)
        uid = hash_text(canonical or link)
        t_hash = hash_text(normalize_title(title) or title.lower())

        summary_html = (
            entry.get("summary")
            or entry.get("description")
            or (entry.get("content", [{}])[0].get("value") if entry.get("content") else "")
            or ""
        )
        summary_clean = strip_html(str(summary_html))
        if len(summary_clean) > 1800:
            summary_clean = summary_clean[:1800].rstrip() + "..."

        published_at = _parse_entry_datetime(entry)

        items.append(
            RawNewsItem(
                uid=uid,
                title_hash=t_hash,
                title=title,
                url=link,
                source_id=source.id,
                source_name=source.name,
                publisher=publisher,
                region=source.region,
                default_category=source.default_category,
                summary_raw=summary_clean,
                published_at=published_at,
            )
        )

    return items


async def fetch_source(
    client: httpx.AsyncClient,
    source: SourceConfig,
) -> tuple[list[RawNewsItem], str | None]:
    """Tek bir kaynağı indirir ve ayrıştırır."""
    if source.type == "kap":
        return await fetch_kap_disclosures(client, source)

    try:
        resp = await client.get(source.url)
        resp.raise_for_status()
        items = parse_feed_content(resp.content, source)
        return items, None
    except httpx.HTTPStatusError as exc:
        return [], f"HTTP {exc.response.status_code}"
    except Exception as exc:
        return [], str(exc)


async def fetch_all_sources(
    sources: list[SourceConfig],
    max_age_hours: int = 12,
    timeout_seconds: float = 12.0,
) -> tuple[list[RawNewsItem], dict[str, str]]:
    """Tüm etkin kaynakları paralel tarar, yaş filtresi ve batch tekilleştirme uygular."""
    semaphore = asyncio.Semaphore(8)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    errors: dict[str, str] = {}
    collected: list[RawNewsItem] = []

    async with httpx.AsyncClient(
        headers=DEFAULT_HEADERS,
        timeout=httpx.Timeout(timeout_seconds),
        follow_redirects=True,
    ) as client:

        async def _worker(src: SourceConfig) -> tuple[SourceConfig, list[RawNewsItem], str | None]:
            async with semaphore:
                items, err = await fetch_source(client, src)
                return src, items, err

        results = await asyncio.gather(*[_worker(s) for s in sources])

    seen_uids: set[str] = set()
    seen_titles: set[str] = set()

    for src, items, err in results:
        if err:
            errors[src.id] = err
            logger.warning("Kaynak okunamadı (%s): %s", src.name, err)
            continue

        for item in items:
            if item.published_at is not None and item.published_at < cutoff:
                continue
            if item.uid in seen_uids or item.title_hash in seen_titles:
                continue
            seen_uids.add(item.uid)
            seen_titles.add(item.title_hash)
            collected.append(item)

    # Tarihi olmayanlar en başa, tarihli haberler eskiden yeniye (en yeni en sona) sıralanır
    collected.sort(
        key=lambda x: (
            x.published_at is not None,
            x.published_at or datetime.min.replace(tzinfo=timezone.utc),
        )
    )
    return collected, errors


async def enrich_article_body(
    client: httpx.AsyncClient,
    item: RawNewsItem,
    max_chars: int = 3500,
) -> RawNewsItem:
    """Google News dışındaki haberlerin gövde metnini hafifçe zenginleştirir."""
    host = urlparse(item.url).netloc.lower()
    if "news.google.com" in host:
        return item

    if "kap.org.tr" in host:
        try:
            resp = await client.get(item.url, timeout=8.0)
            resp.raise_for_status()
            kap_text = extract_kap_body_text(resp.text, max_chars=max_chars)
            if kap_text:
                combined = f"{item.summary_raw}\n\nResmi Bildirim Metni:\n{kap_text}".strip()
                item.body_text = combined[:max_chars].strip()
        except Exception as exc:
            logger.debug("KAP bildirim metni alınamadı (%s): %s", item.url, exc)
        return item

    try:
        resp = await client.get(item.url, timeout=6.0)
        resp.raise_for_status()
        content_type = resp.headers.get("content-type", "").lower()
        if "html" not in content_type and "xml" not in content_type:
            return item

        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "aside", "noscript"]):
            tag.decompose()

        paragraphs = [
            re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
            for p in soup.find_all("p")
        ]
        meaningful = [p for p in paragraphs if len(p) >= 40]
        joined = "\n".join(meaningful)
        if len(joined) > len(item.summary_raw) + 80:
            item.body_text = joined[:max_chars].strip()
    except Exception as exc:
        logger.debug("Haber gövdesi zenginleştirilemedi (%s): %s", item.url, exc)

    return item
