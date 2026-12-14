from pathlib import Path

import httpx
import pytest

from src.health_server import start_health_server
from src.storage import NewsStorage


@pytest.mark.asyncio
async def test_health_server_get_head_and_404(tmp_path: Path) -> None:
    store = NewsStorage(tmp_path / "health.db")
    store.set_state("last_poll_at", "14.12.2026 23:30:00 TSİ")
    server = await start_health_server(
        port=0,
        storage=store,
        default_push_mode="silent",
        host="127.0.0.1",
    )
    port = server.sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    try:
        async with httpx.AsyncClient() as client:
            r_health = await client.get(f"{base_url}/health")
            assert r_health.status_code == 200
            data = r_health.json()
            assert data["status"] == "ok"
            assert data["service"] == "news-agency"
            assert data["backend"] == "sqlite"
            assert data["push_mode"] == "silent"
            assert data["last_poll_at"] == "14.12.2026 23:30:00 TSİ"

            r_head = await client.head(f"{base_url}/health")
            assert r_head.status_code == 200
            assert r_head.content == b""

            r_root = await client.get(f"{base_url}/")
            assert r_root.status_code == 200

            r_404 = await client.get(f"{base_url}/not-found")
            assert r_404.status_code == 404
    finally:
        server.close()
        await server.wait_closed()
        store.close()
