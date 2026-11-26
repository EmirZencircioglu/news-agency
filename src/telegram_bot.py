from __future__ import annotations

import asyncio
import html
import logging
from typing import Any

import httpx

from src.models import SourceConfig
from src.storage import NewsStorage

logger = logging.getLogger(__name__)


class TelegramClient:
    """Telegram Bot API ile mesaj gönderme ve temel kontrol komutları."""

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
        max_retries: int = 2,
    ) -> None:
        payload = {
            "chat_id": chat_id,
            "text": html_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": disable_web_page_preview,
        }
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

    async def get_updates(
        self,
        client: httpx.AsyncClient,
        offset: int | None = None,
        timeout: int = 25,
    ) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": ["message"],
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


def _build_help_text() -> str:
    return (
        "<b>🤖 Finans & Ekonomi Haber Ajanı</b>\n\n"
        "Kullanılabilir komutlar:\n"
        "• /durum — Bot durumu, son tarama ve istatistikler\n"
        "• /son — Gönderilen son 5 haber\n"
        "• /kaynaklar — Takip edilen aktif haber kaynakları\n"
        "• /duraklat — Anlık bildirimleri geçici duraklat\n"
        "• /devam — Bildirimleri yeniden başlat\n"
        "• /yardim — Bu yardım mesajı"
    )


async def handle_command(
    *,
    tg: TelegramClient,
    storage: NewsStorage,
    sources: list[SourceConfig],
    configured_chat_id: str,
    incoming_chat_id: str,
    text: str,
) -> None:
    cmd = text.strip().split()[0].split("@")[0].lower()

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

    if cmd in {"/start", "/yardim", "/help"}:
        await tg.send_message(configured_chat_id, _build_help_text())
    elif cmd == "/durum":
        stats = storage.get_stats()
        paused = storage.is_paused()
        last_poll = storage.get_state("last_poll_at", "Henüz yapılmadı")
        status_label = "⏸️ Duraklatıldı" if paused else "🟢 Aktif"
        msg = (
            f"<b>📊 Ajan Durumu:</b> {status_label}\n"
            f"• <b>Aktif Kaynak Sayısı:</b> {len(sources)}\n"
            f"• <b>Son Tarama:</b> {html.escape(last_poll)}\n"
            f"• <b>Gönderilen Haber:</b> {stats['sent']}\n"
            f"• <b>Elenen / Önemsiz:</b> {stats['filtered']}\n"
            f"• <b>Toplam Kayıt:</b> {stats['total']}"
        )
        await tg.send_message(configured_chat_id, msg)
    elif cmd == "/son":
        recent = storage.get_recent_sent(limit=5)
        if not recent:
            await tg.send_message(configured_chat_id, "Henüz gönderilmiş bir haber kaydı yok.")
            return
        lines = ["<b>🗞️ Son Gönderilen Haberler</b>", ""]
        for idx, row in enumerate(recent, 1):
            title = html.escape(row.get("plain_title") or row.get("title") or "Başlıksız")
            source = html.escape(row.get("source_name") or "")
            url = html.escape(row.get("url") or "", quote=True)
            lines.append(f"{idx}. <a href=\"{url}\">{title}</a> ({source})")
        await tg.send_message(configured_chat_id, "\n".join(lines))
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
) -> None:
    """Telegram komutlarını arka planda long-polling ile dinler."""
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

                    message = upd.get("message") or {}
                    text = (message.get("text") or "").strip()
                    if not text.startswith("/"):
                        continue

                    chat_id = str(message.get("chat", {}).get("id", ""))
                    if chat_id:
                        await handle_command(
                            tg=tg,
                            storage=storage,
                            sources=sources,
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
