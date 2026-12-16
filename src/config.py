from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

from src.models import SourceConfig

BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "evet", "on"}


def _parse_int(value: str | None, default: int, minimum: int = 1) -> int:
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
        return max(minimum, parsed)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Uygulama çalışma ayarları."""

    gemini_api_key: str
    gemini_model: str
    gemini_fallback_models: tuple[str, ...]
    telegram_bot_token: str
    telegram_chat_id: str
    poll_interval_seconds: int
    max_article_age_hours: int
    max_articles_per_cycle: int
    initial_notify_count: int
    min_importance: str
    push_mode: str
    digest_times: tuple[str, ...]
    fetch_article_body: bool
    db_path: Path
    database_url: str
    health_port: int
    render_external_url: str
    sources_path: Path
    log_level: str

    def require_gemini(self) -> None:
        if not self.gemini_api_key:
            raise ValueError(
                "GEMINI_API_KEY ayarlı değil. Lütfen .env dosyasına Google AI Studio API anahtarınızı ekleyin."
            )

    def require_telegram(self) -> None:
        if not self.telegram_bot_token:
            raise ValueError(
                "TELEGRAM_BOT_TOKEN ayarlı değil. Lütfen @BotFather'dan aldığınız token'ı .env dosyasına ekleyin."
            )
        if not self.telegram_chat_id:
            raise ValueError(
                "TELEGRAM_CHAT_ID ayarlı değil. Lütfen sohbet ID'nizi .env dosyasına ekleyin."
            )


def load_settings(env_path: Path | None = None) -> Settings:
    """Ortam değişkenlerini (.env dahil) yükleyip Settings döner."""
    target_env = env_path or (BASE_DIR / ".env")
    if target_env.exists():
        load_dotenv(dotenv_path=target_env, override=False)
    else:
        load_dotenv(override=False)

    raw_db_path = Path(os.getenv("DB_PATH", "data/news_agent.db"))
    db_path = raw_db_path if raw_db_path.is_absolute() else (BASE_DIR / raw_db_path)

    raw_sources_path = Path(os.getenv("SOURCES_PATH", "config/sources.yaml"))
    sources_path = (
        raw_sources_path if raw_sources_path.is_absolute() else (BASE_DIR / raw_sources_path)
    )

    min_imp = os.getenv("MIN_IMPORTANCE", "Orta").strip()
    if min_imp not in {"Düşük", "Orta", "Yüksek"}:
        min_imp = "Orta"

    push_mode = os.getenv("PUSH_MODE", "silent").strip().lower()
    if push_mode not in {"critical", "all", "silent"}:
        push_mode = "silent"

    raw_digest = os.getenv("DIGEST_TIMES", "09:00,18:30")
    digest_times = tuple(
        part.strip()
        for part in raw_digest.split(",")
        if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", part.strip())
    )

    default_fallbacks = "gemini-3.1-flash-lite,gemini-3.7-flash,gemini-3.6-flash,gemini-3.5-flash,gemini-3.8-flash"
    raw_fallbacks = os.getenv("GEMINI_FALLBACK_MODELS", default_fallbacks)
    fallback_models = tuple(
        part.strip() for part in raw_fallbacks.split(",") if part.strip()
    )

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
        or "gemini-3.5-flash-lite",
        gemini_fallback_models=fallback_models,
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
        poll_interval_seconds=_parse_int(os.getenv("POLL_INTERVAL_SECONDS"), 180, minimum=15),
        max_article_age_hours=_parse_int(os.getenv("MAX_ARTICLE_AGE_HOURS"), 12, minimum=1),
        max_articles_per_cycle=_parse_int(os.getenv("MAX_ARTICLES_PER_CYCLE"), 10, minimum=1),
        initial_notify_count=_parse_int(os.getenv("INITIAL_NOTIFY_COUNT"), 3, minimum=0),
        min_importance=min_imp,
        push_mode=push_mode,
        digest_times=digest_times,
        fetch_article_body=_parse_bool(os.getenv("FETCH_ARTICLE_BODY"), True),
        db_path=db_path,
        database_url=os.getenv("DATABASE_URL", "").strip(),
        health_port=_parse_int(os.getenv("PORT"), 0, minimum=0),
        render_external_url=(
            os.getenv("SELF_PING_URL") or os.getenv("RENDER_EXTERNAL_URL") or ""
        ).strip(),
        sources_path=sources_path,
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
    )


def load_sources(path: Path, include_disabled: bool = False) -> list[SourceConfig]:
    """YAML dosyasından haber kaynaklarını yükler."""
    if not path.exists():
        raise FileNotFoundError(f"Kaynak yapılandırma dosyası bulunamadı: {path}")

    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}

    raw_sources = data.get("sources", [])
    sources: list[SourceConfig] = []
    for entry in raw_sources:
        enabled = bool(entry.get("enabled", True))
        if not include_disabled and not enabled:
            continue
        sources.append(
            SourceConfig(
                id=str(entry["id"]),
                name=str(entry["name"]),
                region=str(entry.get("region", "TR")),
                default_category=str(entry.get("default_category", "Ekonomik Piyasalar")),
                url=str(entry["url"]),
                type=str(entry.get("type", "rss")),
                enabled=enabled,
            )
        )
    return sources
