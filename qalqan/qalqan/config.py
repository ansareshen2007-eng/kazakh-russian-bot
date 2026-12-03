"""Настройки проекта. Читаем всё из файла .env — секретов в коде нет.

Пример использования:
    from qalqan.config import settings
    print(settings.anthropic_model)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PACKAGE_DIR = Path(__file__).resolve().parent   # .../qalqan/qalqan
PROJECT_ROOT = PACKAGE_DIR.parent               # .../qalqan  (здесь лежит .env)
ENV_FILE = PROJECT_ROOT / ".env"

load_dotenv(ENV_FILE)


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _bool(name: str, default: bool = False) -> bool:
    raw = _str(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on", "да"}


def _float(name: str, default: float) -> float:
    try:
        return float(_str(name) or default)
    except ValueError:
        return default


def _path(name: str, default: str) -> Path:
    p = Path(_str(name) or default)
    return p if p.is_absolute() else PROJECT_ROOT / p


@dataclass(frozen=True)
class Settings:
    bot_token: str
    anthropic_api_key: str
    anthropic_model: str
    llm_timeout: float
    hash_salt: str
    db_path: Path
    demo_mode: bool


def load_settings() -> Settings:
    return Settings(
        bot_token=_str("BOT_TOKEN"),
        anthropic_api_key=_str("ANTHROPIC_API_KEY"),
        anthropic_model=_str("ANTHROPIC_MODEL", "claude-opus-5-5"),
        llm_timeout=_float("LLM_TIMEOUT", 15.0),
        hash_salt=_str("HASH_SALT"),
        db_path=_path("DB_PATH", "data/qalqan.db"),
        demo_mode=_bool("DEMO_MODE", False),
    )


settings = load_settings()
