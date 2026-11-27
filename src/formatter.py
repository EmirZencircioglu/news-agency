from __future__ import annotations

import html
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from src.models import ArchiveBriefing, NewsAnalysis, RawNewsItem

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

IMPORTANCE_DOTS = {
    "Yüksek": "🔴",
    "Orta": "🟡",
    "Düşük": "⚪",
}


def format_published_time(item: RawNewsItem) -> str:
    if item.published_at is None:
        return "Saat belirtilmemiş"
    local_dt = item.published_at.astimezone(ISTANBUL_TZ)
    return local_dt.strftime("%d.%m.%Y %H:%M TSİ")


def _format_iso_to_tsi(iso_str: str | None) -> str:
    if not iso_str:
        return ""
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.astimezone(ISTANBUL_TZ).strftime("%d.%m %H:%M")
    except ValueError:
        return ""


def build_summary_text(analysis: NewsAnalysis) -> str:
    """Arşiv ve soru-cevap araması için özet maddelerini tek metne dönüştürür."""
    parts = [b.strip() for b in analysis.summary_bullets if b.strip()]
    if analysis.why_it_matters.strip():
        parts.append(f"Etki: {analysis.why_it_matters.strip()}")
    figures = [f.strip() for f in analysis.key_figures if f.strip()]
    if figures:
        parts.append(f"Rakamlar: {', '.join(figures[:5])}")
    return " | ".join(parts)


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


def format_archive_list_html(
    title: str,
    rows: list[dict[str, Any]],
    empty_text: str = "Bu kriterde kayıtlı haber bulunamadı.",
) -> str:
    """Arşiv/kategori/arama sonuçlarını taranabilir Telegram HTML listesi olarak formatlar."""
    if not rows:
        return f"<b>{html.escape(title)}</b>\n\n{html.escape(empty_text)}"

    lines = [f"<b>{html.escape(title)}</b> ({len(rows)} kayıt)", ""]
    for idx, row in enumerate(rows, 1):
        dot = IMPORTANCE_DOTS.get(row.get("importance") or "", "•")
        cat = html.escape(row.get("category") or "Genel")
        headline = html.escape((row.get("plain_title") or row.get("title") or "Başlıksız").strip())
        source = html.escape((row.get("source_name") or "Kaynak").strip())
        time_str = _format_iso_to_tsi(row.get("published_at") or row.get("created_at"))
        url = html.escape(row.get("url") or "", quote=True)

        summary_raw = (row.get("summary_text") or "").strip()
        first_snippet = summary_raw.split("|")[0].strip() if summary_raw else ""
        if len(first_snippet) > 150:
            first_snippet = first_snippet[:147].rstrip() + "..."

        entry_lines = [f"{idx}. {dot} <b>{headline}</b>"]
        if first_snippet:
            entry_lines.append(f"   {html.escape(first_snippet)}")
        meta_parts = [p for p in (cat, source, time_str) if p]
        meta_str = " • ".join(meta_parts)
        if url:
            entry_lines.append(f"   <i>{meta_str}</i> — <a href=\"{url}\">Habere Git</a>")
        else:
            entry_lines.append(f"   <i>{meta_str}</i>")

        candidate = "\n".join(lines + entry_lines + [""])
        if len(candidate) > TELEGRAM_MAX_LEN - 20:
            break
        lines.extend(entry_lines)
        lines.append("")

    return "\n".join(lines).strip()[:TELEGRAM_MAX_LEN]


def format_briefing_html(
    header_title: str,
    briefing: ArchiveBriefing,
    articles: list[dict[str, Any]],
) -> str:
    """Soru-cevap veya günlük özet bültenini deterministik kaynakçayla Telegram HTML yapar."""
    header = f"<b>{html.escape(header_title)}</b>"
    headline = f"<b>{html.escape(briefing.headline.strip())}</b>"
    bullets = "\n".join(
        f"• {html.escape(b.strip())}" for b in briefing.answer_bullets if b.strip()
    )
    bottom_line = f"<b>Kısaca Özet:</b> {html.escape(briefing.bottom_line.strip())}"

    # Geçerli alıntılanan haberleri sırayla deterministik olarak ekle
    selected_indices: list[int] = []
    seen_idx: set[int] = set()
    for raw_idx in briefing.cited_indices:
        if 1 <= raw_idx <= len(articles) and raw_idx not in seen_idx:
            seen_idx.add(raw_idx)
            selected_indices.append(raw_idx)

    citation_lines: list[str] = []
    for idx in selected_indices[:8]:
        row = articles[idx - 1]
        row_title = html.escape((row.get("plain_title") or row.get("title") or "Haber").strip())
        source = html.escape((row.get("source_name") or "").strip())
        time_str = _format_iso_to_tsi(row.get("published_at") or row.get("created_at"))
        url = html.escape(row.get("url") or "", quote=True)
        meta = " • ".join(p for p in (source, time_str) if p)
        if url:
            citation_lines.append(f"[#{idx}] <a href=\"{url}\">{row_title}</a> ({meta})")
        else:
            citation_lines.append(f"[#{idx}] {row_title} ({meta})")

    sections = [header, "", headline]
    if bullets:
        sections.extend(["", bullets])
    if briefing.bottom_line.strip():
        sections.extend(["", bottom_line])
    if citation_lines:
        sections.extend(["", "<b>📚 Kaynakça</b>", *citation_lines])

    message = "\n".join(sections)
    if len(message) <= TELEGRAM_MAX_LEN:
        return message

    # Uzun gelirse önce alıntı sayısını koruyarak maddeleri kısalt
    citation_block = "\n".join(["<b>📚 Kaynakça</b>", *citation_lines[:5]]) if citation_lines else ""
    overhead = len(header) + len(headline) + len(bottom_line) + len(citation_block) + 40
    max_bullets_len = max(200, TELEGRAM_MAX_LEN - overhead)
    trimmed_bullets = (
        bullets[:max_bullets_len].rstrip() + "..." if len(bullets) > max_bullets_len else bullets
    )
    parts = [header, "", headline, "", trimmed_bullets, "", bottom_line]
    if citation_block:
        parts.extend(["", citation_block])
    return "\n".join(parts)[:TELEGRAM_MAX_LEN]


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
