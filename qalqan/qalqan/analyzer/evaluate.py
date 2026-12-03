"""Прогнать все примеры объявлений через анализатор и сравнить с правильными ответами.

    python -m qalqan.analyzer.evaluate            # через ИИ (нужен ключ в .env; ~36 запросов, около $0.5–1)
    python -m qalqan.analyzer.evaluate --rules    # только правила, бесплатно и без интернета
    python -m qalqan.analyzer.evaluate --filter mix   # только примеры, в названии которых есть «mix»

Вывод можно смело присылать в чат: ключа и других секретов в нём нет.
"""
from __future__ import annotations

import argparse
import logging
import statistics
import sys
import time

from qalqan.analyzer import analyze
from qalqan.analyzer.samples import CASES, FALSE_ALARM_CASES, MIXED_CASES
from qalqan.config import settings

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SHORT = {"drop_recruitment": "drop", "phishing": "phish", "fake_job": "fake", "safe": "safe", "other": "other"}


def all_samples() -> list[tuple[str, str, str, str, str]]:
    """(id, текст, категория, риск, язык) для всех наборов примеров."""
    items = [tuple(c) for c in CASES]
    items += [(c[0], c[1], c[2], c[3], c[4]) for c in MIXED_CASES]
    items += [(f"false_alarm_{i + 1}", text, "safe", "low", lang) for i, (text, lang) in enumerate(FALSE_ALARM_CASES)]
    return items


def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка анализатора QALQAN на примерах")
    parser.add_argument("--rules", action="store_true", help="только правила, без ИИ")
    parser.add_argument("--filter", default="", help="брать только примеры, в id которых есть эта строка")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)

    samples = [s for s in all_samples() if args.filter in s[0]]
    engine = "правила" if args.rules else f"ИИ ({settings.anthropic_model}), при сбое — правила"
    print(f"\nQALQAN — проверка на {len(samples)} примерах. Движок: {engine}\n")
    print(f"{'№':>2}  {'пример':26} {'ожидалось':12} {'получено':12}    {'язык':9} {'движок':7} время")

    misses, llm_times, engines = [], [], {"llm": 0, "rules": 0, "demo": 0}
    fallback_reasons: set[str] = set()
    for i, (case_id, text, category, risk, lang) in enumerate(samples, 1):
        started = time.perf_counter()
        r = analyze(text, use_llm=not args.rules, demo=False)
        took = time.perf_counter() - started
        engines[r.engine] += 1
        if r.engine == "llm":
            llm_times.append(took)
        elif not args.rules and r.note:
            fallback_reasons.add(r.note)

        ok = r.category == category and r.risk == risk and r.language == lang
        expected = f"{SHORT[category]}/{risk}"
        got = f"{SHORT[r.category]}/{r.risk}"
        lang_col = r.language + ("+mix" if r.mixed_language else "") + ("" if r.language == lang else f"≠{lang}")
        print(f"{i:>2}  {case_id:26} {expected:12} {got:12} {'✅' if ok else '❌'}  {lang_col:9} "
              f"{r.engine:7} {took:4.1f} с")
        if not ok:
            misses.append((case_id, expected, got, lang, r))

    print(f"\nИтого: совпало {len(samples) - len(misses)} из {len(samples)}. "
          f"Ответил ИИ: {engines['llm']}, правила: {engines['rules']}.")
    if llm_times:
        print(f"Время ответа ИИ: в среднем {statistics.mean(llm_times):.1f} с, максимум {max(llm_times):.1f} с.")
    if fallback_reasons:
        print("Почему вместо ИИ отвечали правила: " + "; ".join(sorted(fallback_reasons)))

    if misses:
        print("\nРасхождения:")
        for case_id, expected, got, lang, r in misses:
            print(f"\n• {case_id}: ожидалось {expected} ({lang}), получено {got} ({r.language}), движок {r.engine}")
            print(f"  признаки: {'; '.join(r.signs) or '—'}")
            print(f"  объяснение: {r.explanation}")
    print("\nСкопируй весь вывод и пришли в чат — ключа и секретов в нём нет.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
