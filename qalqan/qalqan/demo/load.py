"""Загрузить ВЫМЫШЛЕННЫЙ демо-датасет в базу Меча (этап 3).

    python -m qalqan.demo.load              # заменить демо-объявления; проверки из бота остаются
    python -m qalqan.demo.load --wipe-all   # очистить ВСЮ базу (и проверки из бота) и загрузить демо

Объявления проверяются запасным анализатором на правилах: быстро, бесплатно, без интернета
и каждый раз с одинаковым результатом. Даты считаются от момента загрузки («N минут назад»),
поэтому перед выступлением загрузи датасет заново — объявления будут «свежими».
Повторный запуск не создаёт дублей: старые демо-объявления сначала удаляются.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from qalqan.analyzer import analyze
from qalqan.db import Database
from qalqan.demo.generate_dataset import DATASET_FILE

SOURCE = "demo"


def load_dataset(path: Path | str = DATASET_FILE) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_into(db: Database, dataset: dict, *, now: datetime | None = None, wipe_all: bool = False) -> Counter:
    """Записать объявления в базу (от старых к новым). Возвращает, сколько получилось каждого уровня риска."""
    now = now or datetime.now(timezone.utc)
    if wipe_all:
        db.clear()
    else:
        db.clear(source=SOURCE)
    risks: Counter = Counter()
    for ad in sorted(dataset["ads"], key=lambda a: -a["minutes_ago"]):
        created_at = (now - timedelta(minutes=ad["minutes_ago"])).isoformat(timespec="seconds")
        analysis = analyze(ad["text"], use_llm=False, demo=False)
        db.save_signal(ad["text"], analysis, source=SOURCE, channel=ad["channel"], created_at=created_at)
        risks[analysis.risk] += 1
    return risks


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Загрузить вымышленный демо-датасет в базу QALQAN")
    parser.add_argument("--wipe-all", action="store_true", help="очистить всю базу, включая проверки из бота")
    args = parser.parse_args(argv)

    dataset = load_dataset()
    db = Database()
    risks = load_into(db, dataset, wipe_all=args.wipe_all)

    print(f"✅ Загружено вымышленных объявлений: {db.count(SOURCE)} → {db.path}")
    print(f"   Риск: 🔴 высокий {risks['high']} · 🟡 средний {risks['medium']} · 🟢 низкий {risks['low']}")
    for net in dataset["networks"]:
        print(f"   Сеть {net['id']} «{net['name']}»: объявлений {net['ads']}, контактов {len(net['contacts'])}")
    if args.wipe_all:
        print("   Проверки из бота удалены (--wipe-all).")
    else:
        print(f"   Проверки из бота не тронуты: {db.count('shield')}.")
    print("   ⚠️ Все объявления, каналы и контакты придуманы (см. qalqan/demo/dataset.json → notice).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
