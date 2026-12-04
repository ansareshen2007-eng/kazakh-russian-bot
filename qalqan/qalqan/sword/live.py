"""Живое обновление панели (этап 5): какие сигналы из бота новые и что про них сказать.

Панель раз в несколько секунд перечитывает базу. Новый сигнал от студента (или «План Б» — имитация
пересылки из панели в DEMO_MODE, когда у бота нет интернета):
- всплывает уведомлением «прилип к сети №1 — теперь в ней 17 объявлений. Ответ бота — от ИИ.»
  (кто ответил студенту — ИИ, правила или заготовка: на сцене так видно, можно ли сказать «это ответил ИИ»);
- на графе обведён кольцом с подписью «новое» (первые NEW_WINDOW минут);
- в таблице сигналов помечен 🆕.
Здесь только логика, без Streamlit, — чтобы её можно было проверить тестами.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from qalqan.sword.graph import ADS_FORMS, Cluster, Snapshot, count

REFRESH_SECONDS = 3                  # как часто панель перечитывает базу
NEW_WINDOW = timedelta(minutes=10)   # столько сигнал из бота считается «новым»
MAX_TOASTS = 3                       # больше уведомлений за раз не показываем — остальные одной строкой
LIVE_SOURCES = ("shield", "stage")   # что считается «пришло сейчас»: бот и имитация пересылки (План Б)
SUBJECT = {"shield": "Новый сигнал из бота", "stage": "Сигнал (имитация пересылки)"}
ANSWERED_BY = {"llm": "Ответ бота — от ИИ.", "rules": "Ответ бота — по правилам, без ИИ.",
               "demo": "Ответ бота — заготовка для показа."}


@dataclass(frozen=True)
class Arrival:
    """Новый сигнал из бота и куда он попал."""

    signal: dict
    cluster: Cluster | None    # сеть, к которой он прилип (None — общих контактов с другими нет)
    new_cluster: bool          # сеть появилась именно из-за этого сигнала

    @property
    def message(self) -> str:
        who = SUBJECT.get(self.signal["source"], SUBJECT["shield"])
        if self.cluster is None:
            text = f"{who}. Общих контактов с другими объявлениями пока нет."
        elif self.new_cluster:
            text = f"{who} связал объявления в новую сеть №{self.cluster.number}: " \
                   f"{count(len(self.cluster.signal_ids), ADS_FORMS)}."
        else:
            text = f"{who} прилип к сети №{self.cluster.number} — " \
                   f"теперь в ней {count(len(self.cluster.signal_ids), ADS_FORMS)}."
        by = ANSWERED_BY.get(self.signal.get("engine", "")) if self.signal["source"] == "shield" else None
        return f"{text} {by}" if by else text  # «имитация пересылки» и так подписана — ей приписка не нужна


def last_id(snapshot: Snapshot) -> int:
    return snapshot.signals[-1]["id"] if snapshot.signals else 0


def arrivals(snapshot: Snapshot, seen_id: int) -> list[Arrival]:
    """Сигналы из бота (и имитации пересылки), пришедшие после seen_id, по порядку. Демо-датасет сюда не попадает."""
    result = []
    for s in snapshot.signals:
        if s["id"] <= seen_id or s["source"] not in LIVE_SOURCES:
            continue
        cluster = snapshot.cluster(snapshot.cluster_of.get(s["id"]))
        result.append(Arrival(signal=s, cluster=cluster,
                              new_cluster=cluster is not None and cluster.formed_at == s["id"]))
    return result


def fresh_ids(snapshot: Snapshot, now: datetime | None = None, window: timedelta = NEW_WINDOW) -> frozenset[int]:
    """Сигналы из бота за последние window минут — их подсвечиваем на графе и в таблице."""
    since = (now or datetime.now(timezone.utc)) - window
    return frozenset(s["id"] for s in snapshot.signals
                     if s["source"] in LIVE_SOURCES and datetime.fromisoformat(s["created_at"]) >= since)


def focus(new: list[Arrival]) -> int | None:
    """Какую сеть показать после новых сигналов: последнюю, к которой что-то прилипло."""
    clustered = [a.cluster.number for a in new if a.cluster is not None]
    return clustered[-1] if clustered else None
