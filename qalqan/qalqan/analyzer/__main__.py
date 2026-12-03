"""Проверка объявления из командной строки.

    python -m qalqan.analyzer "текст объявления"
    python -m qalqan.analyzer --rules "текст"   # только правила, без ИИ
    python -m qalqan.analyzer --json "текст"    # вывести сырой JSON
"""
from __future__ import annotations

import argparse
import logging
import sys

from qalqan import legal
from qalqan.analyzer import analyze

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

RISK = {
    "high": ("🔴", "Высокий риск", "Жоғары қауіп"),
    "medium": ("🟡", "Средний риск", "Орташа қауіп"),
    "low": ("🟢", "Низкий риск", "Төмен қауіп"),
}


def main() -> int:
    parser = argparse.ArgumentParser(description="QALQAN: проверить объявление на признаки дропперства")
    parser.add_argument("text", nargs="+", help="текст объявления (в кавычках)")
    parser.add_argument("--rules", action="store_true", help="только запасной анализатор, без ИИ")
    parser.add_argument("--json", action="store_true", help="вывести результат как JSON")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)  # причину переключения печатаем сами, ниже

    result = analyze(" ".join(args.text), use_llm=not args.rules)

    if args.json:
        print(result.model_dump_json(indent=2))
        return 0

    emoji, ru, kk = RISK[result.risk]
    print(f"\n{emoji} {kk if result.language == 'kk' else ru} — {result.score}/100   [{result.category}]")
    engine = {"llm": "ИИ (Claude)", "rules": "правила", "demo": "заготовка (DEMO_MODE)"}[result.engine]
    print(f"Движок: {engine}" + (f" — {result.note}" if result.note else ""))
    lang = {"kk": "казахский", "ru": "русский"}[result.language]
    print(f"Язык ответа: {lang}" + ("  (сообщение на смешанном казахско-русском)" if result.mixed_language else ""))
    if result.signs:
        print("\nПризнаки:")
        for s in result.signs:
            print(f"  • {s}")
    print(f"\n{result.explanation}")
    n = legal.note(result.legal_note_key, result.language)
    print(f"\n⚖️  {n['title']}: {n['text']}")
    print("\nЧто делать:")
    for a in result.actions:
        print(f"  → {a}")
    if result.contacts:
        print("\nКонтакты из объявления:", ", ".join(str(c) for c in result.contacts))
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
