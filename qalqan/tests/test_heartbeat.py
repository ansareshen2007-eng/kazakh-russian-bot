"""«Пульс» бота для панели Меча: видно, на связи ли бот, — без данных студентов."""
import asyncio
import dataclasses
import json
from datetime import datetime, timedelta, timezone

import pytest

from qalqan import heartbeat
from qalqan.bot import main as bot_main
from qalqan.config import settings

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def beat_file(tmp_path, monkeypatch):
    monkeypatch.setattr(heartbeat, "settings", dataclasses.replace(settings, db_path=tmp_path / "data" / "q.db"))
    return tmp_path / "data" / "bot_heartbeat.json"


def test_beat_and_status(beat_file):
    assert heartbeat.status().state == "off"  # файла нет — бот не запущен
    heartbeat.beat("qalqan_shield_bot", True, now=NOW)
    assert json.loads(beat_file.read_text(encoding="utf-8")) == {
        "at": NOW.isoformat(), "username": "qalqan_shield_bot", "ai": True}  # только это, без данных студентов
    assert not list(beat_file.parent.glob("*.tmp"))

    online = heartbeat.status(now=NOW + timedelta(seconds=5))
    assert (online.state, online.seconds, online.ai) == ("online", 5, True)
    assert online.label == "🤖 бот на связи · ИИ включён"

    lost = heartbeat.status(now=NOW + timedelta(seconds=50))
    assert lost.state == "lost" and lost.label.startswith("🟠 бот не на связи 50 сек")
    assert heartbeat.status(now=NOW + timedelta(minutes=5)).label.startswith("🟠 бот не на связи 5 мин")
    assert heartbeat.status(now=NOW + timedelta(hours=2)).state == "off"  # старая отметка — бот давно не работает

    heartbeat.clear()
    assert heartbeat.status().state == "off" and "python -m qalqan.bot" in heartbeat.status().label
    heartbeat.clear()  # повторно — без ошибки


def test_rules_only_label(beat_file):
    heartbeat.beat("bot", False)
    assert heartbeat.status().label == "🤖 бот на связи · ИИ выключен, отвечают правила"


def test_broken_file_means_off(beat_file):
    beat_file.parent.mkdir(parents=True)
    beat_file.write_text("{oops", encoding="utf-8")
    assert heartbeat.status().state == "off"


class FakeBot:
    def __init__(self, error=None):
        self.error, self.calls = error, 0

    async def get_me(self):
        self.calls += 1
        if self.error:
            raise self.error
        return object()


def test_bot_beats_only_when_telegram_answers(beat_file):
    assert asyncio.run(bot_main.beat_once(FakeBot(), "qalqan_shield_bot", False)) is True
    assert heartbeat.status().state == "online"

    heartbeat.clear()
    offline = FakeBot(error=OSError("no internet"))
    assert asyncio.run(bot_main.beat_once(offline, "qalqan_shield_bot", False)) is False
    assert offline.calls == 1 and heartbeat.status().state == "off"
