"""Чтение legal.yaml — единственного источника юридических текстов."""
from __future__ import annotations

from functools import lru_cache

import yaml

from qalqan.config import PACKAGE_DIR

LEGAL_FILE = PACKAGE_DIR / "legal.yaml"


@lru_cache(maxsize=1)
def load_legal() -> dict:
    with open(LEGAL_FILE, encoding="utf-8") as f:
        return yaml.safe_load(f)


def note(key: str, lang: str) -> dict:
    """Пояснение по закону: {'title': ..., 'text': ...}."""
    notes = load_legal()["notes"]
    item = notes.get(key) or notes["safe"]
    return item.get(lang) or item["ru"]


def actions(key: str, lang: str) -> list[str]:
    notes = load_legal()["notes"]
    item = notes.get(key) or notes["safe"]
    return list(item["actions"].get(lang) or item["actions"]["ru"])


def about_dropper(lang: str) -> str:
    data = load_legal()["about_dropper"]
    return data.get(lang) or data["ru"]


def where_to_go(lang: str) -> list[str]:
    data = load_legal()["where_to_go"]
    return list(data.get(lang) or data["ru"])


def report_texts() -> dict:
    """Тексты для отчёта Меча: правовая справка и оговорка (только по-русски — панель на русском)."""
    return dict(load_legal()["report"])
