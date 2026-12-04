"""Сценарные сообщения для показа на сцене (этап 6) и заготовленные ответы к ним.

    python -m qalqan.demo.scenario            # показать 3 сценарных сообщения
    python -m qalqan.demo.scenario --copy 1   # скопировать сообщение №1 (в Telegram: Cmd+V → Enter)

DEMO_MODE=true в .env → на эти сообщения отвечает ИИ вживую, а заготовленный ответ из scenario.yaml —
запасной вариант вместо правил: если ключа ИИ нет — сразу он, если ИИ не ответил (нет связи, таймаут,
пустой баланс) — тоже он. Любое другое сообщение проверяется как обычно (ИИ или правила).
Тексты о законе бот всё равно берёт из legal.yaml — по ключу legal_note_key из ответа.

«План Б»: если у бота нет интернета совсем, панель в DEMO_MODE показывает кнопки, которые кладут
сценарное сообщение в базу с пометкой «имитация пересылки» (simulate) — сеть подсвечивается так же.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

from qalqan.schema import Analysis, LLMAnalysis

SCENARIO_FILE = Path(__file__).with_name("scenario.yaml")
MATCH_RATIO = 0.9    # 1.0 — точь-в-точь; лишний смайлик, пробел или опечатка совпадению не мешают
STAGE_SOURCE = "stage"  # источник сигнала «имитация пересылки» (План Б) — в панели и отчёте так и подписан


class Scenario(BaseModel):
    id: int
    title: str              # что показывает это сообщение
    button: str             # коротко — для кнопки «Плана Б» в панели
    network: int | None     # к какой сети прилипнет в панели (None — ни к какой)
    text: str               # что пересылать боту
    answer: LLMAnalysis     # заготовленный ответ — по той же схеме, что и ответ ИИ


@lru_cache(maxsize=4)
def load_scenarios(path: Path = SCENARIO_FILE) -> tuple[Scenario, ...]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return tuple(Scenario(**item) for item in data["scenarios"])


def by_id(scenario_id: int) -> Scenario | None:
    return next((s for s in load_scenarios() if s.id == scenario_id), None)


_JUNK = re.compile(r"[^\w@+]+")  # всё, кроме букв, цифр, @ и + (смайлики, знаки препинания, ₸)


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").casefold().replace("ё", "е")
    return " ".join(_JUNK.sub(" ", text).split())


def find(text: str) -> Scenario | None:
    """Какое сценарное сообщение прислали. Регистр, пробелы, смайлики и мелкие опечатки не важны."""
    msg = _norm(text)
    if not msg:
        return None
    for sc in load_scenarios():
        ref = _norm(sc.text)
        if msg == ref or ref in msg or SequenceMatcher(None, msg, ref, autojunk=False).ratio() >= MATCH_RATIO:
            return sc
    return None


def prepared(text: str) -> Analysis | None:
    """Готовый ответ, если это сценарное сообщение; иначе None. Контакты всё равно достаёт extract.py."""
    sc = find(text)
    if sc is None:
        return None
    # импорт здесь, а не наверху: сам анализатор импортирует этот модуль
    from qalqan.analyzer.extract import extract_contacts
    from qalqan.analyzer.rules import language_profile

    return Analysis(**sc.answer.model_dump(), contacts=extract_contacts(text),
                    engine="demo", mixed_language=language_profile(text)[1],
                    note=f"DEMO_MODE: заготовленный ответ на сценарное сообщение №{sc.id}")


def simulate(db, scenario_id: int) -> int:
    """План Б: положить сценарное сообщение в базу так, будто его переслали боту, но с пометкой «имитация».

    Студента за ним нет (user_hash пустой) — в счётчик «студентов-датчиков» он не попадает.
    """
    sc = by_id(scenario_id)
    if sc is None:
        raise ValueError(f"нет сценарного сообщения №{scenario_id}")
    return db.save_signal(sc.text, prepared(sc.text), source=STAGE_SOURCE)


# ---------------------------------------------------------------------------
# Командная строка
# ---------------------------------------------------------------------------
def copy_to_clipboard(text: str) -> bool:
    """Скопировать в буфер обмена Mac. UTF-8 указываем явно — иначе pbcopy может испортить кириллицу."""
    env = {**os.environ, "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}
    try:
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), env=env, check=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="QALQAN: сценарные сообщения для показа на сцене")
    parser.add_argument("--copy", type=int, metavar="N", help="скопировать сообщение №N в буфер обмена (Mac)")
    args = parser.parse_args(argv)

    if args.copy is not None:
        sc = by_id(args.copy)
        if sc is None:
            print(f"❌ Нет сообщения №{args.copy}. Есть: " + ", ".join(f"№{s.id}" for s in load_scenarios()))
            return 1
        if copy_to_clipboard(sc.text):
            print(f"✅ Сообщение №{sc.id} скопировано. Вставь его в Telegram: Cmd+V, потом Enter.")
        else:
            print(f"Скопируй вручную:\n\n{sc.text}")
        return 0

    for sc in load_scenarios():
        print(f"№{sc.id} — {sc.title}\n{sc.text}\n")
    print("Скопировать сообщение: python -m qalqan.demo.scenario --copy 1   (или 2, 3)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
