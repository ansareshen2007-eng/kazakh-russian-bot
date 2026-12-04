"""Этап 5: новый сигнал из бота «прилипает» к нужной сети, панель сообщает об этом сама."""
from datetime import datetime, timedelta, timezone

import pytest

from qalqan.analyzer import analyze
from qalqan.db import Database
from qalqan.demo import load
from qalqan.sword import live
from qalqan.sword.graph import build_snapshot

DATA = load.load_dataset()
STUDENT = "b" * 64  # хэш «студента»; в тестах это просто строка
FORWARD_NET1 = "Срочно! Карту в аренду, 15 000 тг в день. Пиши @demo_rabota_kz_1"


def forward(db: Database, text: str, minutes_ago: float = 0) -> int:
    """То же, что делает бот, когда студент пересылает объявление."""
    created = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat() if minutes_ago else None
    return db.save_signal(text, analyze(text, use_llm=False), user_hash=STUDENT, created_at=created)


@pytest.fixture
def db(tmp_path):
    base = Database(tmp_path / "q.db")
    load.load_into(base, DATA)
    return base


def snap_of(db):
    return build_snapshot(db.all_signals())


def test_forwarded_ad_sticks_to_its_network(db):
    seen = live.last_id(snap_of(db))
    new_id = forward(db, FORWARD_NET1)
    [arrival] = live.arrivals(snap_of(db), seen)
    assert arrival.signal["id"] == new_id and arrival.cluster.number == 1 and not arrival.new_cluster
    assert arrival.message == ("Новый сигнал из бота прилип к сети №1 — теперь в ней 17 объявлений. "
                               "Ответ бота — по правилам, без ИИ.")
    assert live.focus([arrival]) == 1


@pytest.mark.parametrize("engine, said", [("llm", "Ответ бота — от ИИ."), ("demo", "Ответ бота — заготовка для показа.")])
def test_toast_says_who_answered_the_student(db, engine, said):
    """На сцене автор видит, можно ли сказать «это ответил ИИ»: ИИ, заготовка или правила."""
    seen = live.last_id(snap_of(db))
    result = analyze(FORWARD_NET1, use_llm=False).model_copy(update={"engine": engine})
    db.save_signal(FORWARD_NET1, result, user_hash=STUDENT)
    [arrival] = live.arrivals(snap_of(db), seen)
    assert arrival.message.endswith("теперь в ней 17 объявлений. " + said)


def test_single_then_new_network(db):
    seen = live.last_id(snap_of(db))
    forward(db, "Подработка: нужна только твоя карта, 20 000 тг за перевод. Пиши @demo_new_net_99")
    [single] = live.arrivals(snap_of(db), seen)
    assert single.cluster is None and "Общих контактов" in single.message
    assert live.focus([single]) is None

    seen = live.last_id(snap_of(db))
    forward(db, "Картаң керек, күніне 25 000 тг. Жаз @demo_new_net_99")
    [joined] = live.arrivals(snap_of(db), seen)
    assert joined.new_cluster and joined.cluster.number == 5  # следующий номер, старые сети не тронуты
    assert joined.message.startswith("Новый сигнал из бота связал объявления в новую сеть №5: 2 объявления. ")
    assert [c.number for c in snap_of(db).clusters] == [1, 2, 3, 4, 5]


def test_demo_reload_is_not_news(db):
    seen = live.last_id(snap_of(db))
    load.load_into(db, DATA)  # демо-объявления получили новые id, но это не сигналы от студентов
    assert live.arrivals(snap_of(db), seen) == []


def test_several_signals_in_order(db):
    seen = live.last_id(snap_of(db))
    ids = [forward(db, FORWARD_NET1), forward(db, "Сдай карту в аренду, 50 000 тг в день. Пиши @demo_arenda_kart")]
    arrivals = live.arrivals(snap_of(db), seen)
    assert [a.signal["id"] for a in arrivals] == ids
    assert [a.message.split("теперь в ней ")[1].split(".")[0] for a in arrivals] == ["18 объявлений"] * 2  # с обоими


def test_fresh_ids_are_recent_bot_signals_only(db):
    old = forward(db, FORWARD_NET1, minutes_ago=30)
    new = forward(db, FORWARD_NET1)
    snap = snap_of(db)
    assert live.fresh_ids(snap) == {new}
    assert old in live.fresh_ids(snap, window=timedelta(hours=1))
    assert not any(s["source"] == "demo" for s in snap.signals if s["id"] in live.fresh_ids(snap))


def test_empty_base():
    snap = build_snapshot([])
    assert live.last_id(snap) == 0 and live.arrivals(snap, 0) == [] and live.fresh_ids(snap) == frozenset()
