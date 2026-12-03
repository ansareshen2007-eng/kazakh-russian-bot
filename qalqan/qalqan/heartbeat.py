"""«Пульс» бота: бот раз в несколько секунд проверяет связь с Telegram и отмечается в файле,
а панель Меча показывает «🤖 бот на связи» — видно заранее, сработает ли пересылка на сцене.

В файле только время, имя бота и включён ли ИИ. Данных студентов здесь нет.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from qalqan.config import settings

BEAT_SECONDS = 10                 # как часто бот отмечается
STALE = timedelta(seconds=35)     # дольше нет отметки — бот не на связи (нет интернета или окно бота закрыто)
GONE = timedelta(minutes=10)      # совсем старая отметка — считаем, что бот не запущен


def path() -> Path:
    return settings.db_path.parent / "bot_heartbeat.json"


def beat(username: str, ai: bool, *, file: Path | None = None, now: datetime | None = None) -> None:
    """Отметиться: бот жив и Telegram отвечает."""
    file = Path(file or path())
    file.parent.mkdir(parents=True, exist_ok=True)
    data = {"at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "username": username, "ai": ai}
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, file)  # целиком и сразу: панель никогда не прочитает половину файла


def clear(file: Path | None = None) -> None:
    """Бот остановлен (Ctrl+C) — панель сразу покажет «не запущен»."""
    Path(file or path()).unlink(missing_ok=True)


def _ago(seconds: int) -> str:
    return f"{seconds} сек" if seconds < 120 else f"{seconds // 60} мин"


@dataclass(frozen=True)
class BotStatus:
    state: str                 # "online" — на связи, "lost" — пропал недавно, "off" — не запущен
    seconds: int | None = None
    username: str = ""
    ai: bool = False

    @property
    def label(self) -> str:
        if self.state == "online":
            return "🤖 бот на связи · " + ("ИИ включён" if self.ai else "ИИ выключен, отвечают правила")
        if self.state == "lost":
            return f"🟠 бот не на связи {_ago(self.seconds or 0)} — проверь интернет и окно бота"
        return "⚪ бот не запущен (python -m qalqan.bot)"


def status(*, file: Path | None = None, now: datetime | None = None) -> BotStatus:
    try:
        data = json.loads(Path(file or path()).read_text(encoding="utf-8"))
        at = datetime.fromisoformat(data["at"])
    except (OSError, ValueError, KeyError, TypeError):
        return BotStatus("off")
    age = (now or datetime.now(timezone.utc)) - at
    if age > GONE:
        return BotStatus("off")
    state = "online" if age <= STALE else "lost"
    return BotStatus(state, max(0, int(age.total_seconds())), str(data.get("username", "")), bool(data.get("ai")))
