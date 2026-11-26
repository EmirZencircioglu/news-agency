from __future__ import annotations

import html
from zoneinfo import ZoneInfo

from src.models import NewsAnalysis, RawNewsItem

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")
TELEGRAM_MAX_LEN = 4096

CATEGORY_ICONS = {
    "Ekonomik Piyasalar": "📈",
    "Bankacılık": "🏦",
    "Sermaye Piyasaları": "📊",
    "Teknik Bülten": "📉",
    "Finans, Hazine & Portföy": "💼",
}

IMPORTANCE_BADGES = {
    "Yüksek": "🔴 Yüksek Önem",
    "Orta": "🟡 Orta Önem",
    "Düşük": "⚪ Düşük Önem",
}


def format_published_time(item: RawNewsItem) -> str:
    if item.published_at is None:
        return "Saat belirtilmemiş"
    local_dt = item.published_at.astimezone(ISTANBUL_TZ)
    return local_dt.strftime("%d.%m.%Y %H:%M TSİ")


def format_telegram_html(item: RawNewsItem, analysis: NewsAnalysis) -> str:
    """Özet ve deterministik kaynakçayı Telegram HTML formatına dönüştürür."""
    icon = CATEGORY_ICONS.get(analysis.category, "📰")
    region_badge = "🇹🇷 TR" if item.region.upper() == "TR" else "🌍 Global"
    imp_badge = IMPORTANCE_BADGES.get(analysis.importance, "🟡 Orta Önem")

    header = (
        f"{icon} <b>{html.escape(analysis.category)}</b> • "
        f"{region_badge} • {imp_badge}"
    )
    title_line = f"<b>{html.escape(analysis.plain_title.strip())}</b>"

    bullets = "\n".join(
        f"• {html.escape(b.strip())}" for b in analysis.summary_bullets if b.strip()
    )
    impact_line = f"<b>Kısaca Etki:</b> {html.escape(analysis.why_it_matters.strip())}"

    sections = [header, "", title_line]
    if bullets:
        sections.extend(["", bullets])
    sections.extend(["", impact_line])

    cleaned_figures = [f.strip() for f in analysis.key_figures if f.strip()]
    if cleaned_figures:
        figures_text = " | ".join(html.escape(f) for f in cleaned_figures[:5])
        sections.append(f"<b>Öne Çıkan Rakamlar:</b> {figures_text}")

    # Kaynakça tamamen ham haber verisinden deterministik oluşturulur (halüsinasyon riski sıfır)
    publisher_text = html.escape(item.publisher or item.source_name)
    if item.source_name and item.publisher and item.publisher != item.source_name:
        source_display = f"{publisher_text} ({html.escape(item.source_name)})"
    else:
        source_display = publisher_text

    published_str = html.escape(format_published_time(item))
    safe_url = html.escape(item.url, quote=True)

    citation_block = (
        f"<b>📚 Kaynakça</b>\n"
        f"• <b>Kaynak:</b> {source_display}\n"
        f"• <b>Zaman:</b> {published_str}\n"
        f"• <b>Bağlantı:</b> <a href=\"{safe_url}\">Habere Git</a>"
    )
    sections.extend(["", citation_block])

    message = "\n".join(sections)
    if len(message) <= TELEGRAM_MAX_LEN:
        return message

    # 4096 sınırını aşarsa özet maddelerini güvenli şekilde kısaltarak kaynakçayı koru
    overflow = len(message) - TELEGRAM_MAX_LEN + 20
    trimmed_bullets = bullets[: max(0, len(bullets) - overflow)].rstrip() + "..."
    fallback_parts = [header, "", title_line, "", trimmed_bullets, "", impact_line, "", citation_block]
    result = "\n".join(fallback_parts)
    return result[:TELEGRAM_MAX_LEN]


def format_dry_run_preview(item: RawNewsItem, analysis: NewsAnalysis | None = None) -> str:
    """Konsol kuru çalışma çıktısı için okunaklı düz metin formatlar."""
    time_str = format_published_time(item)
    if analysis is None:
        raw_preview = (item.body_text or item.summary_raw or "").strip()
        return (
            f"[{item.region} | {item.default_category}] {item.title}\n"
            f"  Özet (Ham): {raw_preview[:240] or '(Boş)'}\n"
            f"  Kaynakça: {item.publisher} | {time_str} | {item.url}"
        )

    bullets = "\n".join(f"  - {b}" for b in analysis.summary_bullets)
    figures = f"\n  Rakamlar: {', '.join(analysis.key_figures)}" if analysis.key_figures else ""
    return (
        f"[{analysis.category} | {item.region} | {analysis.importance}] {analysis.plain_title}\n"
        f"{bullets}\n"
        f"  Kısaca Etki: {analysis.why_it_matters}{figures}\n"
        f"  Kaynakça: {item.publisher} ({item.source_name}) | {time_str} | {item.url}"
    )
