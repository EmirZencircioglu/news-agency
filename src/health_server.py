from __future__ import annotations

import asyncio
import json
import logging

import httpx

from src.storage import NewsStorage

logger = logging.getLogger(__name__)


async def start_health_server(
    *,
    port: int,
    storage: NewsStorage,
    default_push_mode: str,
    host: str = "0.0.0.0",
) -> asyncio.AbstractServer:
    """Render/Koyeb Free Web Service sağlık kontrolleri ve uptime pingleri için hafif HTTP sunucu."""

    async def _handle_client(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            raw_request = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        except Exception:
            try:
                raw_request = await asyncio.wait_for(reader.read(1024), timeout=1.0)
            except Exception:
                raw_request = b""

        try:
            first_line = raw_request.split(b"\r\n", 1)[0].decode("latin-1", errors="ignore")
            parts = first_line.split()
            method = parts[0].upper() if len(parts) >= 1 else "GET"
            raw_path = parts[1] if len(parts) >= 2 else "/"
            path = raw_path.split("?", 1)[0]

            if method in {"GET", "HEAD"} and path in {"/", "/health"}:
                payload = {
                    "status": "ok",
                    "service": "news-agency",
                    "backend": storage.backend_name,
                    "paused": storage.is_paused(),
                    "push_mode": storage.get_push_mode(default=default_push_mode),
                    "last_poll_at": storage.get_state("last_poll_at", ""),
                }
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                headers = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
                writer.write(headers)
                if method == "GET":
                    writer.write(body)
            else:
                body = b'{"status":"not_found"}'
                headers = (
                    "HTTP/1.1 404 Not Found\r\n"
                    "Content-Type: application/json; charset=utf-8\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("ascii")
                writer.write(headers)
                if method != "HEAD":
                    writer.write(body)

            await writer.drain()
        except Exception as exc:
            logger.debug("Health HTTP yanıt hatası: %s", exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    server = await asyncio.start_server(_handle_client, host=host, port=port)
    bound_port = server.sockets[0].getsockname()[1] if server.sockets else port
    logger.info("HTTP sağlık sunucusu başlatıldı: http://%s:%d/health", host, bound_port)
    return server


async def self_ping_loop(
    *,
    external_url: str,
    stop_event: asyncio.Event,
    interval_seconds: int = 600,
    initial_delay_seconds: int = 300,
) -> None:
    """Render dış adresine (/health) düzenli ping atarak 15 dk uyku modunu engeller."""
    base = external_url.strip().rstrip("/")
    if not base:
        return
    target = f"{base}/health" if not base.endswith("/health") else base
    logger.info("Self-ping etkinleştirildi (%d sn aralıkla): %s", interval_seconds, target)

    delay = float(initial_delay_seconds)
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            break
        except asyncio.TimeoutError:
            pass

        delay = float(interval_seconds)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(target)
                logger.debug("Self-ping yanıtı (%s): HTTP %d", target, resp.status_code)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.debug("Self-ping hatası (%s): %s", target, exc)
