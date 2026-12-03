"""Записать настройку в .env прямо из Терминала — без текстового редактора.

    python -m qalqan.setenv DEMO_MODE true
    printf '%s' "$TOKEN" | python -m qalqan.setenv BOT_TOKEN -    # «-» — значение из stdin, в истории команд его не будет

Соль (HASH_SALT) так менять нельзя: у тех же студентов получились бы другие хэши.
Секреты (BOT_TOKEN, ANTHROPIC_API_KEY) на экран не печатаются — только «задан».
"""
from __future__ import annotations

import argparse
import shutil
import sys

from qalqan.config import BOT_TOKEN_RE, ENV_FILE, PROJECT_ROOT, set_env_value

ALLOWED = ("BOT_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "BAIT_MODEL", "LLM_TIMEOUT", "DB_PATH", "DEMO_MODE")
SECRET = {"BOT_TOKEN", "ANTHROPIC_API_KEY"}
YES = {"1", "true", "yes", "on", "да"}
NO = {"0", "false", "no", "off", "нет", ""}


def check(name: str, value: str) -> str:
    """Проверить и привести значение к виду, который понимает config.py. Ошибка — ValueError с понятным текстом."""
    if name == "BOT_TOKEN" and value and not BOT_TOKEN_RE.fullmatch(value):
        raise ValueError("это не похоже на токен бота (нужен вид 123456789:AAH...) — скопируй его у @BotFather ещё раз")
    if name == "ANTHROPIC_API_KEY" and value and not value.startswith("sk-ant-"):
        raise ValueError("ключ Anthropic начинается с sk-ant- — скопируй его ещё раз")
    if name == "DEMO_MODE":
        if value.lower() not in YES | NO:
            raise ValueError("DEMO_MODE бывает только true или false")
        return "true" if value.lower() in YES else "false"
    return value


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="QALQAN: записать настройку в .env")
    parser.add_argument("name", help="имя настройки, например DEMO_MODE")
    parser.add_argument("value", help="значение; «-» — прочитать его из stdin (для токенов и ключей)")
    args = parser.parse_args(argv)

    name = args.name.upper()
    if name not in ALLOWED:
        print(f"❌ {name} так менять нельзя. Можно: {', '.join(ALLOWED)}.")
        return 1
    raw = sys.stdin.read() if args.value == "-" else args.value
    try:
        value = check(name, raw.strip())
        if not ENV_FILE.exists() and (PROJECT_ROOT / ".env.example").exists():
            shutil.copyfile(PROJECT_ROOT / ".env.example", ENV_FILE)
        set_env_value(name, value)
    except (ValueError, OSError) as e:
        print(f"❌ {name}: {e}")
        return 1
    shown = ("задан" if value else "пусто") if name in SECRET else (value or "пусто")
    print(f"✅ {name}: {shown}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
