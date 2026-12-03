"""Настройки проекта. Читаем всё из файла .env — секретов в коде нет.

Пример использования:
    from qalqan.config import settings
    print(settings.anthropic_model)
"""
from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

PACKAGE_DIR = Path(__file__).resolve().parent   # .../qalqan/qalqan
PROJECT_ROOT = PACKAGE_DIR.parent               # .../qalqan  (здесь лежит .env)
ENV_FILE = PROJECT_ROOT / ".env"
MIN_SALT_LENGTH = 16
BOT_TOKEN_RE = re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}")  # вид токена от @BotFather: 123456789:AAH...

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
    bait_model: str        # модель, которая играет студента-приманку в симуляции Меча
    llm_timeout: float
    hash_salt: str
    db_path: Path
    demo_mode: bool


def load_settings() -> Settings:
    return Settings(
        bot_token=_str("BOT_TOKEN"),
        anthropic_api_key=_str("ANTHROPIC_API_KEY"),
        anthropic_model=_str("ANTHROPIC_MODEL", "claude-opus-5-5"),
        bait_model=_str("BAIT_MODEL") or _str("ANTHROPIC_MODEL", "claude-opus-5-5"),
        llm_timeout=_float("LLM_TIMEOUT", 15.0),
        hash_salt=_str("HASH_SALT"),
        db_path=_path("DB_PATH", "data/qalqan.db"),
        demo_mode=_bool("DEMO_MODE", False),
    )


settings = load_settings()


# Строка «HASH_SALT=...» в .env (в том числе «HASH_SALT=», «HASH_SALT = ""», «export HASH_SALT=»)
_SALT_LINE = re.compile(rb"(?m)^[ \t]*(?:export[ \t]+)?HASH_SALT[ \t]*=.*?(\r?)$")


def _env_line(name: str) -> re.Pattern[bytes]:
    """Строка «NAME=...» в .env, как у соли; в первой строке файла может стоять BOM (так сохраняет Блокнот)."""
    return re.compile(rb"(?m)^(?P<bom>\xef\xbb\xbf)?[ \t]*(?:export[ \t]+)?" + re.escape(name.encode("ascii"))
                      + rb"[ \t]*=.*?(?P<cr>\r?)$")
SAFE_VALUE = re.compile(r"[\w\-:.@/+=]*")  # токены, ключи, модели, true/false — без пробелов, кавычек и #


def set_env_value(name: str, value: str, env_file: Path | None = None) -> None:
    """Записать NAME=value в .env: заменить строку с этим именем или добавить в конец. Остальное не трогаем.

    Работаем с байтами, как ensure_salt: кодировка, BOM и переводы строк Windows не пострадают.
    """
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
        raise ValueError(f"странное имя настройки: {name!r}")
    if not SAFE_VALUE.fullmatch(value):
        raise ValueError(f"в значении {name} есть пробелы, кавычки или другие лишние символы")
    path = Path(env_file or ENV_FILE)
    raw = path.read_bytes() if path.exists() else b""
    new_line = f"{name}={value}".encode("utf-8")
    line = _env_line(name)
    if line.search(raw):
        raw = line.sub(lambda m: (m["bom"] or b"") + new_line + m["cr"], raw)
    else:
        newline = b"\r\n" if b"\r\n" in raw else b"\n"
        if raw and not raw.endswith(b"\n"):
            raw += newline
        raw += new_line + newline
    path.write_bytes(raw)
    os.environ[name] = value


def ensure_salt(env_file: Path | None = None) -> str:
    """Вернуть соль для хэширования студентов. Если в .env она пустая — создать и записать туда.

    Соль — длинная случайная строка, которую знает только этот компьютер. Хэш = SHA-256(соль + Telegram ID):
    без соли ID можно было бы подобрать перебором (это просто число), с солью — нельзя.
    Создаётся один раз; потом её нельзя менять: у тех же студентов получатся другие хэши.
    Если файла .env нет — возвращает пустую строку (бот тогда откажется запускаться).
    """
    salt = _str("HASH_SALT")
    if salt:
        return salt
    path = Path(env_file or ENV_FILE)
    if not path.exists():
        return ""

    from_file = (dotenv_values(path).get("HASH_SALT") or "").strip()
    if from_file:  # в файле соль есть, просто переменная окружения перекрыла её пустой
        os.environ["HASH_SALT"] = from_file
        return from_file

    salt = secrets.token_hex(32)  # 64 случайных символа 0-9a-f
    new_line = b"HASH_SALT=" + salt.encode("ascii")
    raw = path.read_bytes()  # работаем с байтами: кодировка, BOM и переводы строк Windows не пострадают
    if _SALT_LINE.search(raw):
        raw = _SALT_LINE.sub(lambda m: new_line + m.group(1), raw)
    else:
        newline = b"\r\n" if b"\r\n" in raw else b"\n"
        if raw and not raw.endswith(b"\n"):
            raw += newline
        raw += new_line + newline
    try:
        path.write_bytes(raw)
    except OSError:
        return ""  # не смогли записать (файл только для чтения) — бот попросит вписать соль вручную
    os.environ["HASH_SALT"] = salt
    return salt
