from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from src.analyzer import NewsAnalyzer, meets_importance_threshold
from src.collector import DEFAULT_HEADERS, enrich_article_body, fetch_all_sources
from src.config import Settings, load_settings, load_sources
from src.formatter import (
    build_summary_text,
    format_archive_list_html,
    format_briefing_html,
    format_dry_run_preview,
    format_telegram_html,
)
from src.models import RawNewsItem, SourceConfig
from src.health_server import self_ping_loop, start_health_server
from src.storage import NewsStorage
from src.telegram_bot import TelegramClient, main_menu_keyboard, poll_commands_loop

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")
logger = logging.getLogger(__name__)


def _configure_console_encoding() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


async def check_sources_command(sources: list[SourceConfig]) -> int:
    """Tüm kaynakların erişilebilirliğini ve güncel öğe sayısını test eder."""
    from src.collector import fetch_source

    print(f"\nToplam {len(sources)} etkin kaynak kontrol ediliyor...\n")
    ok_count = 0
    async with httpx.AsyncClient(
        headers=DEFAULT_HEADERS,
        timeout=httpx.Timeout(12.0),
        follow_redirects=True,
    ) as client:
        results = await asyncio.gather(*[fetch_source(client, s) for s in sources])

    for src, (items, err) in zip(sources, results):
        if err:
            print(f"[HATA] {src.region:6} | {src.name:36} | {err}")
        elif not items:
            print(f"[BOŞ ] {src.region:6} | {src.name:36} | 0 öğe döndü")
        else:
            ok_count += 1
            sample = items[0].title[:55]
            print(f"[ OK ] {src.region:6} | {src.name:36} | {len(items):3} haber | Örn: {sample}")

    print(f"\nSonuç: {ok_count}/{len(sources)} kaynak aktif ve veri döndürüyor.\n")
    return 0 if ok_count == len(sources) else 1


async def run_poll_cycle(
    *,
    settings: Settings,
    sources: list[SourceConfig],
    storage: NewsStorage,
    analyzer: NewsAnalyzer | None,
    tg: TelegramClient | None,
    dry_run: bool,
    seed_only: bool,
    limit_override: int | None,
) -> None:
    if not dry_run and not seed_only and storage.is_paused():
        logger.info("Bot duraklatılmış durumda (/devam bekleniyor). Tarama atlandı.")
        return

    is_cold_start = storage.is_empty()
    items, errors = await fetch_all_sources(
        sources,
        max_age_hours=settings.max_article_age_hours,
    )
    now_str = datetime.now(ISTANBUL_TZ).strftime("%d.%m.%Y %H:%M:%S TSİ")
    storage.set_state("last_poll_at", now_str)

    unseen: list[RawNewsItem] = [
        item for item in items if not storage.has_seen(item.uid, item.title_hash)
    ]

    logger.info(
        "Tarama tamamlandı: %d toplam güncel öğe, %d yeni görülmemiş haber, %d kaynak hatası.",
        len(items),
        len(unseen),
        len(errors),
    )

    if not unseen:
        return

    if seed_only:
        for item in unseen:
            storage.record_article(
                uid=item.uid,
                title_hash=item.title_hash,
                url=item.url,
                title=item.title,
                source_name=item.publisher,
                status="seen_seed",
            )
        logger.info("%d mevcut haber 'seen_seed' olarak işaretlendi (bildirim atılmadı).", len(unseen))
        return

    # İlk çalıştırmada spam'i önle: eskileri işaretle, sadece en yeni N tanesini işle
    if is_cold_start and limit_override is None:
        keep_count = settings.initial_notify_count
        if len(unseen) > keep_count:
            backlog = unseen[:-keep_count] if keep_count > 0 else unseen
            unseen = unseen[-keep_count:] if keep_count > 0 else []
            for old_item in backlog:
                storage.record_article(
                    uid=old_item.uid,
                    title_hash=old_item.title_hash,
                    url=old_item.url,
                    title=old_item.title,
                    source_name=old_item.publisher,
                    status="seen_seed",
                )
            logger.info(
                "İlk kurulum koruması: %d eski haber görüldü işaretlendi, en yeni %d haber işlenecek.",
                len(backlog),
                len(unseen),
            )

    cycle_limit = limit_override if limit_override is not None else settings.max_articles_per_cycle
    to_process = unseen[-cycle_limit:] if cycle_limit > 0 else []

    async with httpx.AsyncClient(headers=DEFAULT_HEADERS, follow_redirects=True) as body_client:
        for item in to_process:
            if settings.fetch_article_body:
                item = await enrich_article_body(body_client, item)

            if analyzer is None:
                # GEMINI_API_KEY olmayan dry-run önizlemesi
                print("\n" + "=" * 72)
                print(format_dry_run_preview(item, analysis=None))
                print("=" * 72)
                continue

            try:
                analysis = await analyzer.analyze(item)
            except Exception as exc:
                logger.error("Gemini özetleme hatası (%s): %s", item.title, exc)
                if not dry_run:
                    storage.record_article(
                        uid=item.uid,
                        title_hash=item.title_hash,
                        url=item.url,
                        title=item.title,
                        source_name=item.publisher,
                        status="failed",
                    )
                continue

            if not analysis.is_relevant or not meets_importance_threshold(
                analysis.importance, settings.min_importance
            ):
                logger.info(
                    "Haber elendi (ilgili=%s, önem=%s): %s",
                    analysis.is_relevant,
                    analysis.importance,
                    item.title,
                )
                if not dry_run:
                    storage.record_article(
                        uid=item.uid,
                        title_hash=item.title_hash,
                        url=item.url,
                        title=item.title,
                        source_name=item.publisher,
                        category=analysis.category,
                        importance=analysis.importance,
                        plain_title=analysis.plain_title,
                        status="filtered",
                    )
                continue

            html_message = format_telegram_html(item, analysis)

            if dry_run:
                print("\n" + "=" * 72)
                print(format_dry_run_preview(item, analysis))
                print("-" * 72)
                print(html_message)
                print("=" * 72)
                continue

            assert tg is not None
            push_mode = storage.get_push_mode(default=settings.push_mode)
            should_push = (push_mode == "all") or (
                push_mode == "critical" and analysis.importance == "Yüksek"
            )
            summary_text = build_summary_text(analysis)
            published_iso = item.published_at.isoformat() if item.published_at else ""

            if not should_push:
                storage.record_article(
                    uid=item.uid,
                    title_hash=item.title_hash,
                    url=item.url,
                    title=item.title,
                    source_name=item.publisher,
                    category=analysis.category,
                    importance=analysis.importance,
                    plain_title=analysis.plain_title,
                    formatted_message=html_message,
                    summary_text=summary_text,
                    region=item.region,
                    published_at=published_iso,
                    status="archived",
                )
                logger.info(
                    "Arşive eklendi [%s | %s]: %s",
                    analysis.category,
                    analysis.importance,
                    analysis.plain_title,
                )
                continue

            try:
                await tg.send_message(settings.telegram_chat_id, html_message)
                storage.record_article(
                    uid=item.uid,
                    title_hash=item.title_hash,
                    url=item.url,
                    title=item.title,
                    source_name=item.publisher,
                    category=analysis.category,
                    importance=analysis.importance,
                    plain_title=analysis.plain_title,
                    formatted_message=html_message,
                    summary_text=summary_text,
                    region=item.region,
                    published_at=published_iso,
                    status="sent",
                )
                logger.info("Telegram'a gönderildi: [%s] %s", analysis.category, analysis.plain_title)
            except Exception as exc:
                logger.error("Telegram gönderim hatası (%s): %s", item.title, exc)
                storage.record_article(
                    uid=item.uid,
                    title_hash=item.title_hash,
                    url=item.url,
                    title=item.title,
                    source_name=item.publisher,
                    category=analysis.category,
                    importance=analysis.importance,
                    plain_title=analysis.plain_title,
                    summary_text=summary_text,
                    region=item.region,
                    published_at=published_iso,
                    status="failed",
                )


async def digest_scheduler_loop(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    analyzer: NewsAnalyzer,
    settings: Settings,
    stop_event: asyncio.Event,
) -> None:
    """Belirlenen TSİ saatlerinde (ör. 09:00, 18:30) otomatik toplu özet bülteni gönderir."""
    if not settings.digest_times:
        return

    while not stop_event.is_set():
        try:
            now_tr = datetime.now(ISTANBUL_TZ)
            slot_time = now_tr.strftime("%H:%M")
            date_key = now_tr.strftime("%Y-%m-%d")

            if slot_time in settings.digest_times and not storage.is_paused():
                state_key = f"digest_sent:{date_key}:{slot_time}"
                if storage.get_state(state_key) != "1":
                    storage.set_state(state_key, "1")
                    is_morning = now_tr.hour < 12
                    window_hours = 14 if is_morning else 10
                    window_label = (
                        f"Sabah Bülteni ({slot_time} TSİ)"
                        if is_morning
                        else f"Akşam Bülteni ({slot_time} TSİ)"
                    )
                    articles = storage.get_digest_articles(hours=window_hours, limit=35)
                    if articles:
                        try:
                            briefing = await analyzer.build_digest(articles, window_label)
                            msg = format_briefing_html(
                                f"🗞️ {window_label}", briefing, articles
                            )
                        except Exception as exc:
                            logger.warning("Zamanlanmış bülten Gemini hatası: %s", exc)
                            msg = format_archive_list_html(
                                f"🗞️ {window_label}", articles[:10]
                            )
                        await tg.send_message(
                            settings.telegram_chat_id,
                            msg,
                            reply_markup=main_menu_keyboard(),
                        )
                        logger.info("Zamanlanmış toplu özet gönderildi: %s", window_label)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("Toplu özet zamanlayıcı hatası: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            pass


async def async_main(args: argparse.Namespace) -> int:
    settings = load_settings()
    _configure_logging(settings.log_level)
    sources = load_sources(settings.sources_path)

    if args.check_sources:
        return await check_sources_command(sources)

    storage = NewsStorage(settings.db_path, database_url=settings.database_url)
    health_server: asyncio.AbstractServer | None = None
    try:
        analyzer: NewsAnalyzer | None = None
        tg: TelegramClient | None = None

        if not args.seed:
            if args.dry_run:
                if settings.gemini_api_key:
                    analyzer = NewsAnalyzer(
                        settings.gemini_api_key,
                        settings.gemini_model,
                        fallback_models=settings.gemini_fallback_models,
                    )
                else:
                    logger.warning(
                        "GEMINI_API_KEY ayarlı değil; --dry-run ham haber önizleme modunda çalışıyor."
                    )
            elif args.once:
                settings.require_gemini()
                settings.require_telegram()
                analyzer = NewsAnalyzer(
                        settings.gemini_api_key,
                        settings.gemini_model,
                        fallback_models=settings.gemini_fallback_models,
                    )
                tg = TelegramClient(settings.telegram_bot_token)
            else:
                if settings.gemini_api_key:
                    analyzer = NewsAnalyzer(
                        settings.gemini_api_key,
                        settings.gemini_model,
                        fallback_models=settings.gemini_fallback_models,
                    )
                if settings.telegram_bot_token:
                    tg = TelegramClient(settings.telegram_bot_token)

        if args.seed or args.once:
            await run_poll_cycle(
                settings=settings,
                sources=sources,
                storage=storage,
                analyzer=analyzer,
                tg=tg,
                dry_run=args.dry_run,
                seed_only=args.seed,
                limit_override=args.limit,
            )
            return 0

        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                # Windows event loop add_signal_handler desteklemez; KeyboardInterrupt yakalanır
                pass

        if settings.health_port > 0:
            health_server = await start_health_server(
                port=settings.health_port,
                storage=storage,
                default_push_mode=settings.push_mode,
            )

        cmd_task: asyncio.Task | None = None
        if not args.dry_run and tg is not None:
            cmd_task = asyncio.create_task(
                poll_commands_loop(
                    tg=tg,
                    storage=storage,
                    sources=sources,
                    configured_chat_id=settings.telegram_chat_id,
                    stop_event=stop_event,
                    analyzer=analyzer,
                    default_push_mode=settings.push_mode,
                    digest_times=settings.digest_times,
                )
            )

        missing_vars: list[str] = []
        if not args.dry_run:
            if not settings.gemini_api_key:
                missing_vars.append("GEMINI_API_KEY")
            if not settings.telegram_bot_token:
                missing_vars.append("TELEGRAM_BOT_TOKEN")
            if not settings.telegram_chat_id:
                missing_vars.append("TELEGRAM_CHAT_ID")

        if missing_vars:
            logger.warning(
                "Eksik ortam değişkenleri tespit edildi (%s). "
                "Konteyner çökme döngüsüne girmemesi için bekleme moduna geçildi. "
                "Değişkenleri eklediğinizde servis otomatik yeniden başlayacaktır.",
                ", ".join(missing_vars),
            )
            if settings.telegram_bot_token and not settings.telegram_chat_id:
                logger.info(
                    "İpucu: Telegram botunuza /start yazarak sohbet ID'nizi öğrenebilir "
                    "ve TELEGRAM_CHAT_ID olarak ekleyebilirsiniz."
                )
            try:
                await stop_event.wait()
            finally:
                stop_event.set()
                if cmd_task is not None:
                    cmd_task.cancel()
                    try:
                        await cmd_task
                    except asyncio.CancelledError:
                        pass
            return 0

        active_mode = storage.get_push_mode(default=settings.push_mode)
        logger.info(
            "Finans & Ekonomi Haber Ajanı başlatıldı (%d kaynak, tarama: %d sn, bildirim modu: %s, bülten: %s).",
            len(sources),
            settings.poll_interval_seconds,
            active_mode,
            ",".join(settings.digest_times) or "kapalı",
        )

        digest_task: asyncio.Task | None = None
        if not args.dry_run and tg is not None and analyzer is not None and settings.digest_times:
            digest_task = asyncio.create_task(
                digest_scheduler_loop(
                    tg=tg,
                    storage=storage,
                    analyzer=analyzer,
                    settings=settings,
                    stop_event=stop_event,
                )
            )

        ping_task: asyncio.Task | None = None
        if not args.dry_run and settings.render_external_url:
            ping_task = asyncio.create_task(
                self_ping_loop(
                    external_url=settings.render_external_url,
                    stop_event=stop_event,
                    interval_seconds=600,
                    initial_delay_seconds=300,
                )
            )

        try:
            while not stop_event.is_set():
                await run_poll_cycle(
                    settings=settings,
                    sources=sources,
                    storage=storage,
                    analyzer=analyzer,
                    tg=tg,
                    dry_run=args.dry_run,
                    seed_only=False,
                    limit_override=args.limit,
                )
                try:
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=float(settings.poll_interval_seconds),
                    )
                except asyncio.TimeoutError:
                    pass
        finally:
            stop_event.set()
            for task in (cmd_task, digest_task, ping_task):
                if task is not None:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

        return 0
    finally:
        if health_server is not None:
            health_server.close()
            try:
                await health_server.wait_closed()
            except Exception:
                pass
        storage.close()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Türkiye & Global Finans, Ekonomi ve Bankacılık Telegram Haber Ajanı"
    )
    parser.add_argument(
        "--check-sources",
        action="store_true",
        help="config/sources.yaml içindeki tüm kaynakları test edip durum raporu basar.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Telegram'a mesaj göndermeden özetleri terminale yazar.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Yalnızca tek tarama döngüsü çalıştırıp çıkar.",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        help="Mevcut haberleri bildirim atmadan veritabanına görüldü olarak kaydeder.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Bu döngüde işlenecek maksimum yeni haber sayısı.",
    )
    return parser


def main() -> int:
    _configure_console_encoding()
    parser = build_arg_parser()
    args = parser.parse_args()
    try:
        return asyncio.run(async_main(args))
    except KeyboardInterrupt:
        print("\nAjan kullanıcı tarafından durduruldu.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
