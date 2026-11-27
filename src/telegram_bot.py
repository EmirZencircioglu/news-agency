from __future__ import annotations

import asyncio
import html
import logging
from typing import TYPE_CHECKING, Any

import httpx

from src.formatter import format_archive_list_html, format_briefing_html
from src.models import SourceConfig
from src.storage import NewsStorage

if TYPE_CHECKING:
    from src.analyzer import NewsAnalyzer

logger = logging.getLogger(__name__)

PUSH_MODE_LABELS = {
    "critical": "🔴 Sadece Kritik (Yüksek önem anlık, Orta arşivlenir)",
    "all": "🟡 Orta + Kritik (İkisi de anlık gönderilir)",
    "silent": "🔕 Sadece Arşiv (Anlık bildirim yok)",
}

BOT_COMMANDS = [
    {"command": "menu", "description": "Hızlı erişim menüsü ve butonlar"},
    {"command": "ozet", "description": "Son 12 saatin genel piyasa özeti"},
    {"command": "kap", "description": "Son KAP (BIST30 & Kritik) bildirimleri"},
    {"command": "ara", "description": "Arşivde konu/hisse ara (ör. /ara THYAO)"},
    {"command": "kategori", "description": "Kategoriye göre haberleri gör"},
    {"command": "mod", "description": "Anlık bildirim modunu değiştir"},
    {"command": "son", "description": "Arşivlenen son haberler"},
    {"command": "durum", "description": "Ajan durumu ve istatistikler"},
    {"command": "kaynaklar", "description": "Takip edilen aktif kaynaklar"},
    {"command": "duraklat", "description": "Bildirimleri geçici duraklat"},
    {"command": "devam", "description": "Bildirimleri yeniden başlat"},
]


class TelegramClient:
    """Telegram Bot API ile mesaj gönderme, butonlu menü ve komut yönetimi."""

    def __init__(self, bot_token: str) -> None:
        self.bot_token = bot_token
        self.base_url = f"https://api.telegram.org/bot{bot_token}"
        self._send_lock = asyncio.Lock()

    async def _post(
        self,
        client: httpx.AsyncClient,
        method: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        resp = await client.post(f"{self.base_url}/{method}", json=payload)
        if resp.status_code == 429:
            data = resp.json()
            retry_after = int(data.get("parameters", {}).get("retry_after", 3))
            logger.warning("Telegram hız limiti (429), %s sn bekleniyor...", retry_after)
            await asyncio.sleep(retry_after + 0.5)
            resp = await client.post(f"{self.base_url}/{method}", json=payload)

        resp.raise_for_status()
        body = resp.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API hatası ({method}): {body}")
        return body

    async def send_message(
        self,
        chat_id: str,
        html_text: str,
        *,
        disable_web_page_preview: bool = True,
        reply_markup: dict[str, Any] | None = None,
        max_retries: int = 2,
    ) -> None:
        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": html_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup

        async with self._send_lock:
            async with httpx.AsyncClient(timeout=15.0) as client:
                for attempt in range(max_retries + 1):
                    try:
                        await self._post(client, "sendMessage", payload)
                        await asyncio.sleep(1.1)
                        return
                    except Exception as exc:
                        if attempt >= max_retries:
                            raise
                        logger.warning(
                            "Telegram mesajı gönderilemedi, yeniden deneniyor (%d/%d): %s",
                            attempt + 1,
                            max_retries,
                            exc,
                        )
                        await asyncio.sleep(2.0 * (attempt + 1))

    async def send_chat_action(self, chat_id: str, action: str = "typing") -> None:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                await client.post(
                    f"{self.base_url}/sendChatAction",
                    json={"chat_id": chat_id, "action": action},
                )
        except Exception:
            pass

    async def answer_callback_query(self, callback_query_id: str, text: str = "") -> None:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                await client.post(
                    f"{self.base_url}/answerCallbackQuery",
                    json={"callback_query_id": callback_query_id, "text": text},
                )
        except Exception:
            pass

    async def set_my_commands(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{self.base_url}/setMyCommands",
                    json={"commands": BOT_COMMANDS},
                )
                resp.raise_for_status()
                logger.info("Telegram bot komut menüsü güncellendi.")
        except Exception as exc:
            logger.warning("setMyCommands çağrısı başarısız: %s", exc)

    async def get_updates(
        self,
        client: httpx.AsyncClient,
        offset: int | None = None,
        timeout: int = 25,
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message", "callback_query"],
        }
        if offset is not None:
            payload["offset"] = offset
        resp = await client.post(
            f"{self.base_url}/getUpdates",
            json=payload,
            timeout=timeout + 10.0,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("ok"):
            return []
        return data.get("result", [])


def main_menu_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "📋 Günlük Özet (12s)", "callback_data": "act:ozet:12"},
                {"text": "📊 KAP Bildirimleri", "callback_data": "act:kap"},
            ],
            [
                {"text": "📈 Ekonomi", "callback_data": "cat:Ekonomik Piyasalar"},
                {"text": "🏦 Bankacılık", "callback_data": "cat:Bankacılık"},
            ],
            [
                {"text": "📊 Sermaye Piy.", "callback_data": "cat:Sermaye Piyasaları"},
                {"text": "📉 Teknik Bülten", "callback_data": "cat:Teknik Bülten"},
            ],
            [
                {"text": "💼 Hazine & Portföy", "callback_data": "cat:Finans, Hazine & Portföy"},
                {"text": "🔴 Sadece Kritik", "callback_data": "act:kritik"},
            ],
            [
                {"text": "⚙️ Bildirim Modu", "callback_data": "act:mod"},
                {"text": "📊 Durum", "callback_data": "act:durum"},
            ],
        ]
    }


def category_keyboard() -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [
                {"text": "📈 Ekonomik Piyasalar", "callback_data": "cat:Ekonomik Piyasalar"},
                {"text": "🏦 Bankacılık", "callback_data": "cat:Bankacılık"},
            ],
            [
                {"text": "📊 Sermaye Piyasaları", "callback_data": "cat:Sermaye Piyasaları"},
                {"text": "📉 Teknik Bülten", "callback_data": "cat:Teknik Bülten"},
            ],
            [
                {"text": "💼 Finans, Hazine & Portföy", "callback_data": "cat:Finans, Hazine & Portföy"},
            ],
        ]
    }


def push_mode_keyboard(current_mode: str) -> dict[str, Any]:
    def _label(mode_key: str, text: str) -> str:
        return f"✅ {text}" if current_mode == mode_key else text

    return {
        "inline_keyboard": [
            [{"text": _label("silent", "🔕 Sadece Arşiv (Sessiz)"), "callback_data": "mode:silent"}],
            [{"text": _label("critical", "🔴 Sadece Kritik (Yüksek)"), "callback_data": "mode:critical"}],
            [{"text": _label("all", "🟡 Orta + Kritik"), "callback_data": "mode:all"}],
        ]
    }


def _build_help_text() -> str:
    return (
        "<b>🤖 Finans & Ekonomi Haber Asistanı</b>\n\n"
        "Bot arka planda tüm kaynakları tarayıp arşivler. "
        "İhtiyacın olan habere aşağıdaki butonlarla veya doğrudan soru yazarak ulaşabilirsin:\n\n"
        "<b>💬 Doğrudan Soru Sor:</b>\n"
        "<i>Örn: \"Bugün bankacılıkta ne oldu?\", \"THYAO KAP bildirimleri nedir?\", \"Faiz haberlerini özetle\"</i>\n\n"
        "<b>⚡ Hızlı Komutlar:</b>\n"
        "• /menu — Tıklanabilir hızlı erişim menüsü\n"
        "• /ozet — Son 12 saatin genel piyasa özeti\n"
        "• /kap — Son BIST30 ve kritik KAP bildirimleri\n"
        "• /ara &lt;kelime&gt; — Arşivde arama (ör. <code>/ara GARAN</code>)\n"
        "• /kategori — Kategori seçerek haberleri gör\n"
        "• /mod — Anlık bildirim seviyesini değiştir\n"
        "• /son — Arşive eklenen son haberler\n"
        "• /durum — Ajan durumu ve istatistikler\n"
        "• /kaynaklar — Takip edilen kaynaklar\n"
        "• /duraklat • /devam — Akışı durdur / başlat"
    )


async def _send_digest_reply(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    analyzer: NewsAnalyzer | None,
    chat_id: str,
    hours: int,
) -> None:
    await tg.send_chat_action(chat_id, "typing")
    articles = storage.get_digest_articles(hours=hours, limit=35)
    window_label = f"Son {hours} Saat"
    if not articles and hours < 24:
        articles = storage.get_digest_articles(hours=24, limit=35)
        window_label = "Son 24 Saat"

    if not articles:
        await tg.send_message(
            chat_id,
            "Arşivde bu aralık için henüz özetlenmiş haber bulunmuyor. İlk tarama döngüsünden sonra tekrar deneyin.",
        )
        return

    if analyzer is not None:
        try:
            briefing = await analyzer.build_digest(articles, window_label)
            msg = format_briefing_html(f"📋 Piyasa & KAP Özeti ({window_label})", briefing, articles)
            await tg.send_message(chat_id, msg, reply_markup=main_menu_keyboard())
            return
        except Exception as exc:
            logger.warning("Özet bülteni Gemini ile üretilemedi, liste dönülüyor: %s", exc)

    msg = format_archive_list_html(f"📋 Son Gelişmeler ({window_label})", articles[:10])
    await tg.send_message(chat_id, msg, reply_markup=main_menu_keyboard())


async def _send_status_reply(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    sources: list[SourceConfig],
    chat_id: str,
    default_push_mode: str,
    digest_times: tuple[str, ...],
) -> None:
    stats = storage.get_stats()
    paused = storage.is_paused()
    push_mode = storage.get_push_mode(default=default_push_mode)
    last_poll = storage.get_state("last_poll_at", "Henüz yapılmadı")
    status_label = "⏸️ Duraklatıldı" if paused else "🟢 Aktif"
    mode_label = PUSH_MODE_LABELS.get(push_mode, push_mode)
    digest_str = ", ".join(digest_times) + " TSİ" if digest_times else "Kapalı"

    msg = (
        f"<b>📊 Ajan Durumu:</b> {status_label}\n"
        f"• <b>Bildirim Modu:</b> {html.escape(mode_label)}\n"
        f"• <b>Toplu Bülten Saatleri:</b> {html.escape(digest_str)}\n"
        f"• <b>Aktif Kaynak Sayısı:</b> {len(sources)}\n"
        f"• <b>Son Tarama:</b> {html.escape(last_poll)}\n"
        f"• <b>Anlık Gönderilen:</b> {stats['sent']}\n"
        f"• <b>Sessiz Arşivlenen:</b> {stats['archived']}\n"
        f"• <b>Elenen / Önemsiz:</b> {stats['filtered']}\n"
        f"• <b>Toplam Kayıt:</b> {stats['total']}"
    )
    await tg.send_message(chat_id, msg)


async def handle_free_text_question(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    analyzer: NewsAnalyzer | None,
    configured_chat_id: str,
    incoming_chat_id: str,
    text: str,
) -> None:
    if configured_chat_id and incoming_chat_id != configured_chat_id:
        logger.warning("Yetkisiz sohbetten mesaj yoksayıldı: %s", incoming_chat_id)
        return
    if not configured_chat_id:
        return

    query = text.strip()
    if not query:
        return

    await tg.send_chat_action(configured_chat_id, "typing")
    candidates = storage.search_archive(query, limit=12, hours=72)
    if len(candidates) < 2:
        fallback_recent = storage.get_digest_articles(hours=24, limit=15)
        seen_uids = {row["uid"] for row in candidates}
        for row in fallback_recent:
            if row["uid"] not in seen_uids:
                candidates.append(row)
                seen_uids.add(row["uid"])
            if len(candidates) >= 15:
                break

    if not candidates:
        await tg.send_message(
            configured_chat_id,
            "Arşivde henüz kayıtlı haber bulunmuyor. Kısa süre sonra tekrar sorabilirsin.",
        )
        return

    if analyzer is not None:
        try:
            briefing = await analyzer.answer_question(query, candidates)
            msg = format_briefing_html("🤖 Haber Asistanı Yanıtı", briefing, candidates)
            await tg.send_message(configured_chat_id, msg)
            return
        except Exception as exc:
            logger.warning("Soru-cevap Gemini hatası, arama listesi dönülüyor: %s", exc)

    msg = format_archive_list_html(f"🔎 '{query}' için Arşiv Sonuçları", candidates[:8])
    await tg.send_message(configured_chat_id, msg)


async def handle_callback(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    sources: list[SourceConfig],
    analyzer: NewsAnalyzer | None,
    configured_chat_id: str,
    incoming_chat_id: str,
    callback_query_id: str,
    data: str,
    default_push_mode: str = "silent",
    digest_times: tuple[str, ...] = ("09:00", "18:30"),
) -> None:
    if configured_chat_id and incoming_chat_id != configured_chat_id:
        await tg.answer_callback_query(callback_query_id, "Yetkisiz sohbet.")
        return

    await tg.answer_callback_query(callback_query_id)

    if data.startswith("act:ozet:"):
        try:
            hours = int(data.split(":")[2])
        except ValueError:
            hours = 12
        await _send_digest_reply(
            tg=tg,
            storage=storage,
            analyzer=analyzer,
            chat_id=configured_chat_id,
            hours=hours,
        )
    elif data == "act:kap":
        rows = storage.get_recent_archive(limit=10, hours=48, kap_only=True)
        msg = format_archive_list_html(
            "📊 Son KAP Bildirimleri (BIST30 & Kritik)",
            rows,
            empty_text="Son 48 saatte arşivlenmiş kritik KAP bildirimi yok.",
        )
        await tg.send_message(configured_chat_id, msg)
    elif data == "act:kritik":
        rows = storage.get_recent_archive(limit=10, hours=48, importance="Yüksek")
        msg = format_archive_list_html(
            "🔴 Son Yüksek Önemli Haberler",
            rows,
            empty_text="Son 48 saatte yüksek önemli haber kaydı yok.",
        )
        await tg.send_message(configured_chat_id, msg)
    elif data == "act:mod":
        current = storage.get_push_mode(default=default_push_mode)
        await tg.send_message(
            configured_chat_id,
            f"<b>⚙️ Anlık Bildirim Modu</b>\nŞu anki mod: {html.escape(PUSH_MODE_LABELS.get(current, current))}",
            reply_markup=push_mode_keyboard(current),
        )
    elif data == "act:durum":
        await _send_status_reply(
            tg=tg,
            storage=storage,
            sources=sources,
            chat_id=configured_chat_id,
            default_push_mode=default_push_mode,
            digest_times=digest_times,
        )
    elif data.startswith("cat:"):
        category = data[4:]
        rows = storage.get_recent_archive(limit=8, hours=48, category=category)
        msg = format_archive_list_html(
            f"📂 {category} (Son 48s)",
            rows,
            empty_text=f"Son 48 saatte '{category}' kategorisinde kayıt yok.",
        )
        await tg.send_message(configured_chat_id, msg)
    elif data.startswith("mode:"):
        new_mode = data[5:]
        if new_mode in PUSH_MODE_LABELS:
            storage.set_push_mode(new_mode)
            await tg.send_message(
                configured_chat_id,
                f"✅ Bildirim modu güncellendi:\n{html.escape(PUSH_MODE_LABELS[new_mode])}",
                reply_markup=push_mode_keyboard(new_mode),
            )


async def handle_command(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    sources: list[SourceConfig],
    configured_chat_id: str,
    incoming_chat_id: str,
    text: str,
    analyzer: NewsAnalyzer | None = None,
    default_push_mode: str = "silent",
    digest_times: tuple[str, ...] = ("09:00", "18:30"),
) -> None:
    parts = text.strip().split(maxsplit=1)
    cmd = parts[0].split("@")[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    # Güvenlik: CHAT_ID ayarlıysa sadece yetkili sohbet komut verebilir
    if configured_chat_id and incoming_chat_id != configured_chat_id:
        logger.warning("Yetkisiz sohbetten komut yoksayıldı: %s", incoming_chat_id)
        return

    # İlk kurulum kolaylığı: CHAT_ID henüz boşsa /start komutu sohbet ID'sini söyler
    if not configured_chat_id:
        if cmd == "/start":
            await tg.send_message(
                incoming_chat_id,
                (
                    f"Merhaba! Bu sohbetin ID'si: <code>{html.escape(incoming_chat_id)}</code>\n\n"
                    "Bu değeri <code>.env</code> dosyanızdaki <code>TELEGRAM_CHAT_ID</code> "
                    "alanına yapıştırıp ajanı yeniden başlatın."
                ),
            )
        return

    if cmd in {"/start", "/menu", "/yardim", "/help"}:
        await tg.send_message(
            configured_chat_id,
            _build_help_text(),
            reply_markup=main_menu_keyboard(),
        )
    elif cmd == "/ozet":
        hours = 12
        if arg.isdigit():
            hours = max(1, min(72, int(arg)))
        await _send_digest_reply(
            tg=tg,
            storage=storage,
            analyzer=analyzer,
            chat_id=configured_chat_id,
            hours=hours,
        )
    elif cmd == "/kap":
        rows = storage.get_recent_archive(limit=10, hours=48, kap_only=True)
        msg = format_archive_list_html(
            "📊 Son KAP Bildirimleri (BIST30 & Kritik)",
            rows,
            empty_text="Son 48 saatte arşivlenmiş kritik KAP bildirimi yok.",
        )
        await tg.send_message(configured_chat_id, msg)
    elif cmd == "/ara":
        if not arg:
            await tg.send_message(
                configured_chat_id,
                "Arşivde arama yapmak için bir kelime veya hisse kodu yazın.\n"
                "Örnek: <code>/ara THYAO</code> veya <code>/ara faiz</code>",
            )
            return
        rows = storage.search_archive(arg, limit=8, hours=72)
        msg = format_archive_list_html(
            f"🔎 '{arg}' Arama Sonuçları (Son 72s)",
            rows,
            empty_text=f"'{arg}' için son 72 saatte eşleşen kayıt bulunamadı.",
        )
        await tg.send_message(configured_chat_id, msg)
    elif cmd == "/kategori":
        await tg.send_message(
            configured_chat_id,
            "<b>📂 Kategori Seçin</b>\nGörmek istediğiniz alana dokunun:",
            reply_markup=category_keyboard(),
        )
    elif cmd == "/mod":
        current = storage.get_push_mode(default=default_push_mode)
        await tg.send_message(
            configured_chat_id,
            f"<b>⚙️ Anlık Bildirim Modu</b>\nŞu anki mod: {html.escape(PUSH_MODE_LABELS.get(current, current))}",
            reply_markup=push_mode_keyboard(current),
        )
    elif cmd == "/durum":
        await _send_status_reply(
            tg=tg,
            storage=storage,
            sources=sources,
            chat_id=configured_chat_id,
            default_push_mode=default_push_mode,
            digest_times=digest_times,
        )
    elif cmd == "/son":
        rows = storage.get_recent_archive(limit=8)
        msg = format_archive_list_html(
            "🗞️ Arşivdeki Son Haberler",
            rows,
            empty_text="Henüz arşivlenmiş bir haber kaydı yok.",
        )
        await tg.send_message(configured_chat_id, msg)
    elif cmd == "/kaynaklar":
        tr_list = [f"• {html.escape(s.name)}" for s in sources if s.region.upper() == "TR"]
        gl_list = [f"• {html.escape(s.name)}" for s in sources if s.region.upper() != "TR"]
        msg = (
            f"<b>📡 Aktif Kaynaklar ({len(sources)})</b>\n\n"
            f"<b>🇹🇷 Türkiye ({len(tr_list)})</b>\n" + "\n".join(tr_list) + "\n\n"
            f"<b>🌍 Global ({len(gl_list)})</b>\n" + "\n".join(gl_list)
        )
        await tg.send_message(configured_chat_id, msg[:4096])
    elif cmd == "/duraklat":
        storage.set_paused(True)
        await tg.send_message(
            configured_chat_id,
            "⏸️ Haber bildirimleri duraklatıldı. Tekrar açmak için /devam yazabilirsiniz.",
        )
    elif cmd == "/devam":
        storage.set_paused(False)
        await tg.send_message(
            configured_chat_id,
            "🟢 Haber bildirimleri yeniden başlatıldı.",
        )


async def poll_commands_loop(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    sources: list[SourceConfig],
    configured_chat_id: str,
    stop_event: asyncio.Event,
    analyzer: NewsAnalyzer | None = None,
    default_push_mode: str = "silent",
    digest_times: tuple[str, ...] = ("09:00", "18:30"),
) -> None:
    """Telegram komutlarını, buton tıklamalarını ve serbest soruları long-polling ile dinler."""
    await tg.set_my_commands()
    saved_offset = storage.get_state("last_update_id", "")
    offset: int | None = int(saved_offset) if saved_offset.isdigit() else None

    async with httpx.AsyncClient() as client:
        while not stop_event.is_set():
            try:
                updates = await tg.get_updates(client, offset=offset, timeout=25)
                for upd in updates:
                    update_id = int(upd["update_id"])
                    offset = update_id + 1
                    storage.set_state("last_update_id", str(offset))

                    cb = upd.get("callback_query")
                    if isinstance(cb, dict):
                        cb_id = str(cb.get("id") or "")
                        cb_data = str(cb.get("data") or "")
                        cb_chat_id = str((cb.get("message") or {}).get("chat", {}).get("id", ""))
                        if cb_id and cb_chat_id and cb_data:
                            await handle_callback(
                                tg=tg,
                                storage=storage,
                                sources=sources,
                                analyzer=analyzer,
                                configured_chat_id=configured_chat_id,
                                incoming_chat_id=cb_chat_id,
                                callback_query_id=cb_id,
                                data=cb_data,
                                default_push_mode=default_push_mode,
                                digest_times=digest_times,
                            )
                        continue

                    message = upd.get("message") or {}
                    text = (message.get("text") or "").strip()
                    if not text:
                        continue

                    chat_id = str(message.get("chat", {}).get("id", ""))
                    if not chat_id:
                        continue

                    if text.startswith("/"):
                        await handle_command(
                            tg=tg,
                            storage=storage,
                            sources=sources,
                            configured_chat_id=configured_chat_id,
                            incoming_chat_id=chat_id,
                            text=text,
                            analyzer=analyzer,
                            default_push_mode=default_push_mode,
                            digest_times=digest_times,
                        )
                    else:
                        await handle_free_text_question(
                            tg=tg,
                            storage=storage,
                            analyzer=analyzer,
                            configured_chat_id=configured_chat_id,
                            incoming_chat_id=chat_id,
                            text=text,
                        )
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("Telegram komut dinleme hatası: %s", exc)
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
