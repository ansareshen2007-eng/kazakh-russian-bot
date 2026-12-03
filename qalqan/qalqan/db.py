"""База QALQAN (SQLite): сигналы, контакты и связи между ними.

Что хранится:
  signals  — одна проверка = один сигнал: текст объявления, результат анализа, хэш студента
  contacts — уникальные контакты (@username, телефон, ссылка), найденные в объявлениях
  links    — «объявление содержит контакт» (из них потом строится граф в Мече)

Приватность:
  • Telegram ID студента в базу НЕ попадает — только user_hash = SHA-256(соль + ID).
    Соль лежит в .env; без неё по хэшу нельзя ни узнать ID, ни подобрать его перебором.
  • В Меч уходит только текст объявления и контакты из него. Имени, username и ID студента в базе нет.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from qalqan.config import MIN_SALT_LENGTH, settings
from qalqan.schema import Analysis, Contact

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL,                 -- время UTC, ISO 8601
    source      TEXT    NOT NULL DEFAULT 'shield',-- shield = студент через бота, demo = вымышленный датасет
    channel     TEXT,                             -- откуда объявление (для демо: вымышленный канал)
    user_hash   TEXT,                             -- SHA-256 студента (для demo пусто)
    text        TEXT    NOT NULL,
    text_hash   TEXT    NOT NULL,                 -- одно и то же объявление от разных студентов = один хэш
    risk        TEXT    NOT NULL,
    score       INTEGER NOT NULL,
    category    TEXT    NOT NULL,
    language    TEXT    NOT NULL,
    mixed       INTEGER NOT NULL DEFAULT 0,
    engine      TEXT    NOT NULL,
    signs       TEXT    NOT NULL DEFAULT '[]',    -- JSON-список
    explanation TEXT    NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS contacts (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    kind  TEXT NOT NULL,
    value TEXT NOT NULL,
    UNIQUE (kind, value)
);
CREATE TABLE IF NOT EXISTS links (
    signal_id  INTEGER NOT NULL REFERENCES signals(id) ON DELETE CASCADE,
    contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    PRIMARY KEY (signal_id, contact_id)
);
CREATE INDEX IF NOT EXISTS idx_signals_created ON signals(created_at);
CREATE INDEX IF NOT EXISTS idx_signals_text_hash ON signals(text_hash);
CREATE INDEX IF NOT EXISTS idx_links_contact ON links(contact_id);
"""


class PrivacyError(RuntimeError):
    """Не задана соль для хэширования — без неё нельзя сохранять данные студентов."""


def hash_user_id(user_id: int, salt: str) -> str:
    """SHA-256(соль + ID). Необратимо: по хэшу ID не восстановить."""
    if len(salt) < MIN_SALT_LENGTH:
        raise PrivacyError(
            f"HASH_SALT в .env пустой или короче {MIN_SALT_LENGTH} символов. "
            "Сотри всё после «HASH_SALT=» и запусти ещё раз — соль создастся сама."
        )
    return hashlib.sha256(f"{salt}:{user_id}".encode("utf-8")).hexdigest()


def hash_text(text: str) -> str:
    """Хэш объявления без учёта регистра и лишних пробелов — чтобы находить пересылки одного и того же."""
    normalized = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Тонкая обёртка над SQLite. Каждое действие открывает своё короткое соединение,
    поэтому бот (с потоками) и панель Streamlit могут работать с одним файлом одновременно."""

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or settings.db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")  # читатели (панель) не блокируют писателя (бот)
            conn.execute("PRAGMA foreign_keys=ON")
            with conn:  # транзакция: всё или ничего
                yield conn
        finally:
            conn.close()

    # ---------------- запись ----------------
    def save_signal(
        self,
        text: str,
        analysis: Analysis,
        *,
        user_hash: str | None = None,
        source: str = "shield",
        channel: str | None = None,
        created_at: str | None = None,
    ) -> int:
        """Сохранить проверку и её контакты. Возвращает id сигнала."""
        with self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO signals (created_at, source, channel, user_hash, text, text_hash, risk, score,
                                        category, language, mixed, engine, signs, explanation)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    created_at or _now(), source, channel, user_hash, text, hash_text(text),
                    analysis.risk, analysis.score, analysis.category, analysis.language,
                    int(analysis.mixed_language), analysis.engine,
                    json.dumps(analysis.signs, ensure_ascii=False), analysis.explanation,
                ),
            )
            signal_id = cur.lastrowid
            self._link_contacts(conn, signal_id, analysis.contacts)
            return signal_id

    @staticmethod
    def _link_contacts(conn: sqlite3.Connection, signal_id: int, contacts: list[Contact]) -> None:
        for c in contacts:
            conn.execute("INSERT OR IGNORE INTO contacts (kind, value) VALUES (?, ?)", (c.kind, c.value))
            contact_id = conn.execute(
                "SELECT id FROM contacts WHERE kind = ? AND value = ?", (c.kind, c.value)
            ).fetchone()["id"]
            conn.execute("INSERT OR IGNORE INTO links (signal_id, contact_id) VALUES (?, ?)", (signal_id, contact_id))

    def clear(self, source: str | None = None) -> None:
        """Удалить сигналы (все или только одного источника, например демо) и осиротевшие контакты."""
        with self._connect() as conn:
            if source:
                conn.execute("DELETE FROM signals WHERE source = ?", (source,))
            else:
                conn.execute("DELETE FROM signals")
            conn.execute("DELETE FROM contacts WHERE id NOT IN (SELECT contact_id FROM links)")

    # ---------------- чтение ----------------
    def count(self, source: str | None = None) -> int:
        with self._connect() as conn:
            if source:
                return conn.execute("SELECT COUNT(*) FROM signals WHERE source = ?", (source,)).fetchone()[0]
            return conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]

    def recent_signals(self, limit: int = 50, after_id: int = 0) -> list[dict]:
        """Последние сигналы (новые сверху) вместе с их контактами."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM signals WHERE id > ? ORDER BY id DESC LIMIT ?", (after_id, limit)
            ).fetchall()
            result = []
            for row in rows:
                item = dict(row)
                item["signs"] = json.loads(item["signs"])
                item["mixed"] = bool(item["mixed"])
                item["contacts"] = [
                    {"kind": c["kind"], "value": c["value"]}
                    for c in conn.execute(
                        """SELECT c.kind, c.value FROM links l JOIN contacts c ON c.id = l.contact_id
                           WHERE l.signal_id = ? ORDER BY c.id""",
                        (item["id"],),
                    )
                ]
                result.append(item)
            return result

    def all_signals(self) -> list[dict]:
        """Все сигналы для панели Меча (старые сначала) вместе с контактами.

        user_hash сюда НЕ попадает: панели не нужно знать, кто из студентов прислал объявление.
        """
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT id, created_at, source, channel, text, risk, score, category, language, mixed,
                          engine, signs, explanation
                   FROM signals ORDER BY id"""
            ).fetchall()
            links = conn.execute(
                """SELECT l.signal_id, c.id, c.kind, c.value
                   FROM links l JOIN contacts c ON c.id = l.contact_id
                   ORDER BY l.signal_id, c.id"""
            ).fetchall()
        contacts: dict[int, list[dict]] = {}
        for signal_id, contact_id, kind, value in links:
            contacts.setdefault(signal_id, []).append({"id": contact_id, "kind": kind, "value": value})
        result = []
        for row in rows:
            item = dict(row)
            item["signs"] = json.loads(item["signs"])
            item["mixed"] = bool(item["mixed"])
            item["contacts"] = contacts.get(item["id"], [])
            result.append(item)
        return result

    def version(self) -> tuple[int, int]:
        """«Версия» данных: (последний id, число сигналов). Меняется при любом добавлении или удалении,
        поэтому панель перечитывает базу, только когда в ней что-то изменилось."""
        with self._connect() as conn:
            last_id, total = conn.execute("SELECT COALESCE(MAX(id), 0), COUNT(*) FROM signals").fetchone()
        return int(last_id), int(total)

    def unique_students(self) -> int:
        """Сколько разных студентов проверяли объявления («датчики»). Демо-данные не считаются."""
        with self._connect() as conn:
            return conn.execute(
                "SELECT COUNT(DISTINCT user_hash) FROM signals WHERE source = 'shield' AND user_hash IS NOT NULL"
            ).fetchone()[0]

    def raw_dump(self) -> str:
        """Весь текст базы одной строкой — только для тестов приватности."""
        with closing(sqlite3.connect(self.path)) as conn:
            return "\n".join(conn.iterdump())
