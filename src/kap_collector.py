from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from src.models import RawNewsItem, SourceConfig

logger = logging.getLogger(__name__)

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")

KAP_ENDEKSLER_URL = "https://www.kap.org.tr/tr/Endeksler"
KAP_REFERER_URL = "https://www.kap.org.tr/tr/bildirim-sorgu"
BIST30_CACHE_TTL_SECONDS = 24 * 60 * 60

FALLBACK_BIST30: frozenset[str] = frozenset(
    {
        "AKBNK",
        "AEFES",
        "ASELS",
        "ASTOR",
        "BIMAS",
        "EKGYO",
        "ENKAI",
        "EREGL",
        "FROTO",
        "GUBRF",
        "SAHOL",
        "KRDMD",
        "KCHOL",
        "MGROS",
        "PGSUS",
        "PETKM",
        "SASA",
        "TAVHL",
        "TOASO",
        "TRMET",
        "TCELL",
        "TUPRS",
        "TRALT",
        "THYAO",
        "GARAN",
        "ISCTR",
        "SISE",
        "VAKBN",
        "TTKOM",
        "YKBNK",
    }
)

EXCLUDED_TITLE_KEYWORDS: tuple[str, ...] = (
    "devre kesici",
    "volatilite bazlı tedbir",
    "vbts",
    "likidite sağlayıcılık",
    "sorumluluk beyanı",
    "şirket genel bilgi formu",
    "kurumsal yönetim",
    "sürdürülebilirlik",
    "yatırımcı ilişkileri bölümü",
    "komite",
    "imza sirküleri",
    "adres değişikliği",
    "ücret politikası",
    "işlem sırası",
    "bülten adı",
    "pazar değişikliği bildirim",
    "fon portföy",
    "portföy dağılım",
    "ihraç belgesi",
)

CRITICAL_TITLE_KEYWORDS: tuple[str, ...] = (
    "kar payı",
    "kâr payı",
    "temettü",
    "sermaye artırımı",
    "sermaye azaltımı",
    "bedelsiz",
    "bedelli",
    "yeni iş ilişkisi",
    "ihale",
    "yatırım",
    "satın alma",
    "devralma",
    "birleşme",
    "bölünme",
    "pay devri",
    "pay alım",
    "pay satım",
    "halka arz",
    "payların geri alınması",
    "geri alım",
    "borçlanma aracı",
    "eurobond",
    "tahvil",
    "sukuk",
    "finansal rapor",
    "kredi derecelendirme",
    "derecelendirme",
    "geleceğe yönelik değerlendirmeler",
    "beklentiler",
    "ortaklık yapısı",
    "spk",
    "sermaye piyasası kurulu",
    "bddk",
    "tcmb",
)

_bist30_cache: tuple[float, set[str]] | None = None


def _hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _tr_lower(text: str) -> str:
    """Türkçe İ/I harflerini doğru küçülterek güvenli anahtar kelime eşleşmesi sağlar."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def parse_bist30_from_html(html_text: str) -> set[str]:
    """KAP Endeksler HTML sayfasından XU030 (BIST30) hisse kodlarını ayıklar."""
    if not html_text:
        return set()
    unescaped = html_text.replace('\\"', '"')
    match = re.search(r'"code":"XU030","content":(\[.*?\])', unescaped)
    if not match:
        return set()
    try:
        entries = json.loads(match.group(1))
    except json.JSONDecodeError:
        return set()

    codes: set[str] = set()
    for entry in entries:
        if isinstance(entry, dict):
            code = str(entry.get("stockCode") or "").strip().upper()
            if code:
                codes.add(code)
    return codes


async def get_bist30_codes(client: httpx.AsyncClient) -> set[str]:
    """Güncel BIST30 listesini 24 saat önbellekleyerek döner; hata halinde fallback kullanır."""
    global _bist30_cache
    now = time.monotonic()
    if _bist30_cache is not None and (now - _bist30_cache[0]) < BIST30_CACHE_TTL_SECONDS:
        return set(_bist30_cache[1])

    try:
        resp = await client.get(KAP_ENDEKSLER_URL, timeout=12.0)
        resp.raise_for_status()
        parsed = parse_bist30_from_html(resp.text)
        if parsed:
            _bist30_cache = (now, parsed)
            return set(parsed)
    except Exception as exc:
        logger.warning("KAP BIST30 listesi güncellenemedi, yedek liste kullanılıyor: %s", exc)

    return set(FALLBACK_BIST30)


def _extract_stock_codes(basic: dict) -> tuple[str, set[str]]:
    primary = str(basic.get("stockCode") or "").strip().upper()
    codes: set[str] = set()
    if primary:
        codes.add(primary)
    related_raw = basic.get("relatedStocks")
    if isinstance(related_raw, str) and related_raw.strip():
        for token in re.split(r"[\s,;]+", related_raw.strip().upper()):
            if token:
                codes.add(token)
    elif isinstance(related_raw, list):
        for item in related_raw:
            token = str(item or "").strip().upper()
            if token:
                codes.add(token)
    return primary, codes


def classify_kap_disclosure(basic: dict, bist30_codes: set[str]) -> tuple[bool, bool]:
    """Bildirimin takip edilip edilmeyeceğini ve BIST30'a ait olup olmadığını döner."""
    _, all_codes = _extract_stock_codes(basic)
    is_bist30 = any(code in bist30_codes for code in all_codes)

    title = str(basic.get("title") or "").strip()
    if not title:
        return False, is_bist30

    lower_title = _tr_lower(title)
    if any(kw in lower_title for kw in EXCLUDED_TITLE_KEYWORDS):
        return False, is_bist30

    d_class = str(basic.get("disclosureClass") or "").strip().upper()
    matches_critical = any(kw in lower_title for kw in CRITICAL_TITLE_KEYWORDS)

    if is_bist30:
        should_include = (d_class in {"ODA", "FR"}) or matches_critical
        return should_include, True

    should_include = matches_critical and (d_class in {"ODA", "FR", "DG", "DUY"})
    return should_include, False


def parse_kap_datetime(raw: str | None) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=ISTANBUL_TZ)
            return dt.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def parse_kap_disclosures(
    disclosures: list[dict],
    source: SourceConfig,
    bist30_codes: set[str],
) -> list[RawNewsItem]:
    """KAP JSON bildirim listesini filtrelenmiş RawNewsItem listesine dönüştürür."""
    items: list[RawNewsItem] = []

    for entry in disclosures:
        if not isinstance(entry, dict):
            continue
        basic = entry.get("disclosureBasic") or {}
        if not isinstance(basic, dict):
            continue

        disclosure_index = basic.get("disclosureIndex")
        if not disclosure_index:
            continue

        should_include, is_bist30 = classify_kap_disclosure(basic, bist30_codes)
        if not should_include:
            continue

        raw_title = str(basic.get("title") or "").strip()
        company_title = str(basic.get("companyTitle") or "").strip()
        primary_code, _ = _extract_stock_codes(basic)
        d_class = str(basic.get("disclosureClass") or "").strip().upper()
        summary = str(basic.get("summary") or "").strip()

        if primary_code:
            display_title = f"[KAP | {primary_code}] {raw_title}"
            publisher = (
                f"KAP • {primary_code} ({company_title})"
                if company_title
                else f"KAP • {primary_code}"
            )
        else:
            display_title = (
                f"[KAP] {company_title} - {raw_title}"
                if company_title
                else f"[KAP] {raw_title}"
            )
            publisher = f"KAP • {company_title}" if company_title else "KAP"

        source_name = "KAP (BIST30)" if is_bist30 else "KAP (Kritik Bildirimler)"
        url = f"https://www.kap.org.tr/tr/Bildirim/{disclosure_index}"

        # Generic KAP başlıklarında (ör. 'Özel Durum Açıklaması (Genel)') çarpışmayı önlemek için
        uid = _hash_text(f"kap:{disclosure_index}")
        title_hash = _hash_text(f"kap:{disclosure_index}:{primary_code}")

        summary_parts = [
            f"Şirket/Kurum: {company_title}" if company_title else "",
            f"Hisse Kodu: {primary_code}" if primary_code else "",
            f"Bildirim Türü: {d_class}" if d_class else "",
            f"Konu: {raw_title}",
            f"Özet: {summary}" if summary else "",
        ]
        summary_raw = " | ".join(part for part in summary_parts if part)

        items.append(
            RawNewsItem(
                uid=uid,
                title_hash=title_hash,
                title=display_title,
                url=url,
                source_id=source.id,
                source_name=source_name,
                publisher=publisher,
                region=source.region,
                default_category=source.default_category,
                summary_raw=summary_raw,
                published_at=parse_kap_datetime(basic.get("publishDate")),
            )
        )

    return items


async def fetch_kap_disclosures(
    client: httpx.AsyncClient,
    source: SourceConfig,
) -> tuple[list[RawNewsItem], str | None]:
    """KAP canlı bildirim listesini ve BIST30 bileşenlerini çekip filtreler."""
    try:
        bist30_codes = await get_bist30_codes(client)
        now_tr = datetime.now(ISTANBUL_TZ)
        yesterday_tr = now_tr - timedelta(days=1)
        payload = {
            "fromDate": yesterday_tr.strftime("%d.%m.%Y"),
            "toDate": now_tr.strftime("%d.%m.%Y"),
            "memberTypes": ["IGS", "DDK"],
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "Referer": KAP_REFERER_URL,
        }
        resp = await client.post(source.url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return [], "KAP yanıtı liste formatında değil"
        items = parse_kap_disclosures(data, source, bist30_codes)
        return items, None
    except httpx.HTTPStatusError as exc:
        return [], f"HTTP {exc.response.status_code}"
    except Exception as exc:
        return [], str(exc)


def extract_kap_body_text(html_text: str, max_chars: int = 3500) -> str:
    """KAP bildirim detay sayfasındaki RSC HTML payload'undan resmi açıklama metnini çıkarır."""
    if not html_text:
        return ""
    unescaped = (
        html_text.replace("\\u003c", "<")
        .replace("\\u003e", ">")
        .replace("\\u0026", "&")
        .replace('\\"', '"')
        .replace("\\n", "\n")
    )
    matches = re.findall(
        r'<div[^>]*class="[^"]*text-block-value[^"]*"[^>]*>(.*?)</div>',
        unescaped,
        flags=re.DOTALL,
    )
    if not matches:
        return ""

    seen: set[str] = set()
    blocks: list[str] = []
    for raw_block in matches:
        clean = BeautifulSoup(raw_block, "html.parser").get_text(" ", strip=True)
        clean = re.sub(r"\s+", " ", clean).strip()
        if clean and clean not in seen:
            seen.add(clean)
            blocks.append(clean)

    joined = "\n".join(blocks).strip()
    if len(joined) > max_chars:
        return joined[:max_chars].rstrip() + "..."
    return joined
