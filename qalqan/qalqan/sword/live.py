"""Живое обновление панели (этап 5): какие сигналы из бота новые и что про них сказать.

Панель раз в несколько секунд перечитывает базу. Новый сигнал от студента:
- всплывает уведомлением «прилип к сети №1 — теперь в ней 17 объявлений»;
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


@dataclass(frozen=True)
class Arrival:
    """Новый сигнал из бота и куда он попал."""

    signal: dict
    cluster: Cluster | None    # сеть, к которой он прилип (None — общих контактов с другими нет)
    new_cluster: bool          # сеть появилась именно из-за этого сигнала

    @property
    def message(self) -> str:
        if self.cluster is None:
            return "Новый сигнал из бота. Общих контактов с другими объявлениями пока нет."
        n, ads = self.cluster.number, count(len(self.cluster.signal_ids), ADS_FORMS)
        if self.new_cluster:
            return f"Новый сигнал из бота связал объявления в новую сеть №{n}: {ads}."
        return f"Новый сигнал из бота прилип к сети №{n} — теперь в ней {ads}."


def last_id(snapshot: Snapshot) -> int:
    return snapshot.signals[-1]["id"] if snapshot.signals else 0


def arrivals(snapshot: Snapshot, seen_id: int) -> list[Arrival]:
    """Сигналы из бота, пришедшие после seen_id, по порядку. Демо-объявления сюда не попадают."""
    result = []
    for s in snapshot.signals:
        if s["id"] <= seen_id or s["source"] != "shield":
            continue
        cluster = snapshot.cluster(snapshot.cluster_of.get(s["id"]))
        result.append(Arrival(signal=s, cluster=cluster,
                              new_cluster=cluster is not None and cluster.formed_at == s["id"]))
    return result


def fresh_ids(snapshot: Snapshot, now: datetime | None = None, window: timedelta = NEW_WINDOW) -> frozenset[int]:
    """Сигналы из бота за последние window минут — их подсвечиваем на графе и в таблице."""
    since = (now or datetime.now(timezone.utc)) - window
    return frozenset(s["id"] for s in snapshot.signals
                     if s["source"] == "shield" and datetime.fromisoformat(s["created_at"]) >= since)


def focus(new: list[Arrival]) -> int | None:
    """Какую сеть показать после новых сигналов: последнюю, к которой что-то прилипло."""
    clustered = [a.cluster.number for a in new if a.cluster is not None]
    return clustered[-1] if clustered else None
