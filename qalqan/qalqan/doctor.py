"""Проверка окружения QALQAN — «всё ли готово к запуску».

    python -m qalqan.doctor            # без интернета: Python, пакеты, .env
    python -m qalqan.doctor --online   # + проверка токена бота и ключа ИИ через интернет

Секреты НЕ печатаются — только «задан / не задан».
"""
from __future__ import annotations

import importlib
import json
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

# чтобы эмодзи не ломали вывод в старой консоли Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

OK, WARN, FAIL = "✅", "⚠️ ", "❌"
problems: list[str] = []


def report(status: str, text: str) -> None:
    print(f"  {status} {text}")
    if status == FAIL:
        problems.append(text)


def check_python() -> None:
    print("\n1) Python")
    v = sys.version_info
    if v >= (3, 11):
        report(OK, f"Python {v.major}.{v.minor}.{v.micro}")
    else:
        report(FAIL, f"Python {v.major}.{v.minor} — нужен 3.11 или новее (лучше 3.12/3.13)")
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    if in_venv:
        report(OK, "виртуальное окружение активно")
    else:
        report(WARN, "виртуальное окружение НЕ активно (в начале строки терминала нет «(.venv)»)")


PACKAGES = [
    ("aiogram", "aiogram"), ("anthropic", "anthropic"), ("pydantic", "pydantic"),
    ("python-dotenv", "dotenv"), ("PyYAML", "yaml"), ("streamlit", "streamlit"),
    ("pandas", "pandas"), ("networkx", "networkx"), ("altair", "altair"), ("pytest", "pytest"),
]


def check_packages() -> None:
    print("\n2) Пакеты")
    missing = []
    for pip_name, module in PACKAGES:
        try:
            mod = importlib.import_module(module)
            ver = getattr(mod, "__version__", "")
            report(OK, f"{pip_name} {ver}".strip())
        except Exception:  # noqa: BLE001 — любой сбой импорта = пакета нет
            missing.append(pip_name)
            report(FAIL, f"{pip_name} не установлен")
    if missing:
        print("     → выполни: pip install -r requirements.txt")


def check_env():
    print("\n3) Файл .env")
    from qalqan.config import BOT_TOKEN_RE, ENV_FILE, MIN_SALT_LENGTH, ensure_salt, settings

    if not ENV_FILE.exists():
        report(FAIL, f".env не найден ({ENV_FILE}). Скопируй .env.example в .env и заполни")
        return settings
    report(OK, ".env найден")

    if BOT_TOKEN_RE.fullmatch(settings.bot_token):
        report(OK, "BOT_TOKEN задан, формат правильный")
    elif settings.bot_token:
        report(FAIL, "BOT_TOKEN задан, но формат странный (ожидается 123456789:AAH...)")
    else:
        report(FAIL, "BOT_TOKEN пустой — получи его у @BotFather")

    if settings.anthropic_api_key.startswith("sk-ant-"):
        report(OK, "ANTHROPIC_API_KEY задан")
    elif settings.anthropic_api_key:
        report(FAIL, "ANTHROPIC_API_KEY задан, но не начинается с sk-ant-")
    else:
        report(WARN, "ANTHROPIC_API_KEY пустой — ИИ выключен, будет работать запасной анализатор")
    report(OK, f"модель: {settings.anthropic_model}, таймаут ИИ: {settings.llm_timeout:g} с")

    salt = ensure_salt()  # пустую соль создаём сами и записываем в .env
    if len(salt) >= MIN_SALT_LENGTH:
        report(OK, "HASH_SALT задан" if settings.hash_salt else "HASH_SALT создан автоматически и записан в .env")
    else:
        report(FAIL, f"HASH_SALT короче {MIN_SALT_LENGTH} символов — сотри всё после «HASH_SALT=», "
                     "и при следующей проверке соль создастся сама")

    report(OK, f"база: {settings.db_path}")
    check_demo_mode(settings.demo_mode)
    if settings.demo_mode:
        check_stage()
    return settings


def check_demo_mode(enabled: bool) -> None:
    """Режим показа: заготовленные ответы должны читаться — иначе на сцене ответят правила."""
    if not enabled:
        report(OK, "DEMO_MODE=false — обычный режим")
        return
    from qalqan.demo import scenario

    try:
        n = len(scenario.load_scenarios())
    except Exception as e:  # noqa: BLE001 — сломанный scenario.yaml должен быть виден до выхода на сцену
        report(FAIL, f"DEMO_MODE=true, но заготовки не читаются ({type(e).__name__}) — проверь demo/scenario.yaml")
        return
    report(WARN, f"DEMO_MODE=true — режим показа: заготовленные ответы на {n} сценарных сообщения")


def check_stage(db=None, bait_dir: Path | None = None) -> None:
    """Готовность к показу (при DEMO_MODE): сценарные сообщения прилипнут к своим сетям из SCRIPT.md,
    ИИ-приманка для этих сетей прогнана заранее, в базе нет сигналов с репетиции."""
    try:
        from qalqan.analyzer.extract import extract_contacts
        from qalqan.db import Database
        from qalqan.demo import scenario
        from qalqan.sword import bait_sim, live
        from qalqan.sword.graph import build_snapshot, count

        snap = build_snapshot((db or Database()).all_signals())
        scenarios = scenario.load_scenarios()
    except Exception as e:  # noqa: BLE001 — проверка сцены не должна ронять doctor
        report(WARN, f"сцена: не получилось проверить ({type(e).__name__})")
        return
    if not snap.signals:
        report(WARN, "сцена: база пустая — загрузи демо-датасет: python -m qalqan.demo.load")
        return
    for sc in scenarios:
        if sc.network is None:
            continue
        cluster = snap.cluster(sc.network)
        values = {c.value for c in extract_contacts(sc.text)}
        if cluster is None or not values & {c["value"] for c in snap.cluster_contacts(cluster)}:
            report(FAIL, f"сцена: сообщение №{sc.id} не прилипнет к сети №{sc.network} — "
                         "перезагрузи датасет: python -m qalqan.demo.load --wipe-all")
            continue
        sim = bait_sim.load(cluster.key, bait_dir)
        if sim is None:
            report(WARN, f"сцена: ИИ-приманка для сети №{sc.network} не прогнана заранее — на сцене пришлось бы "
                         "ждать около минуты (SCRIPT.md, пункт 1.4)")
        else:
            report(OK, f"сцена: сообщение №{sc.id} прилипнет к сети №{sc.network}, ИИ-приманка для неё готова — "
                       f"{sim.engine_ru}")
    left = sum(s["source"] in live.LIVE_SOURCES for s in snap.signals)
    if left:
        report(WARN, f"сцена: в базе {count(left, ('сигнал', 'сигнала', 'сигналов'))} с репетиции — перед выходом "
                     "запусти start_mac.sh --stage, он их сотрёт")


def _https_context() -> ssl.SSLContext:
    """Те же сертификаты, что у бота (aiogram берёт их из certifi).

    Без этого на Mac с Python от python.org проверка пишет «Telegram недоступен»,
    пока не запущен Install Certificates.command, хотя сам бот работает.
    """
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


def check_online(settings) -> None:
    print("\n4) Связь (интернет)")
    # Telegram: getMe — безопасный запрос «кто я», ничего не меняет
    if settings.bot_token:
        url = f"https://api.telegram.org/bot{settings.bot_token}/getMe"
        try:
            with urllib.request.urlopen(url, timeout=10, context=_https_context()) as resp:
                data = json.load(resp)
            report(OK, f"Telegram: бот @{data['result']['username']} отвечает")
        except urllib.error.HTTPError as e:
            report(FAIL, f"Telegram отклонил токен (HTTP {e.code}) — проверь BOT_TOKEN")
        except urllib.error.URLError as e:
            if isinstance(e.reason, ssl.SSLCertVerificationError):
                report(FAIL, "Telegram: эта сеть подменяет сертификаты HTTPS (так бывает в Wi-Fi организаций) — "
                             "бот через неё не подключится. Раздай интернет с телефона")
            else:
                report(FAIL, f"Telegram недоступен: {type(e).__name__} — проверь интернет")
        except Exception as e:  # noqa: BLE001
            report(FAIL, f"Telegram недоступен: {type(e).__name__}")
    else:
        report(WARN, "Telegram: пропускаю, BOT_TOKEN пустой")

    # Anthropic: запрос описания модели — бесплатный, токены не тратит
    import anthropic

    kwargs = {"timeout": 10.0, "max_retries": 0}
    if settings.anthropic_api_key:
        kwargs["api_key"] = settings.anthropic_api_key
    try:
        client = anthropic.Anthropic(**kwargs)
        model = client.models.retrieve(settings.anthropic_model)
        report(OK, f"Anthropic: ключ работает, модель «{model.display_name}» доступна")
    except anthropic.AuthenticationError:
        report(FAIL, "Anthropic: ключ неверный")
    except anthropic.PermissionDeniedError:
        report(FAIL, "Anthropic: доступ запрещён (проверь ключ и оплату в Console)")
    except anthropic.NotFoundError:
        report(FAIL, f"Anthropic: модель {settings.anthropic_model} не найдена — проверь ANTHROPIC_MODEL")
    except anthropic.APIConnectionError:
        report(FAIL, "Anthropic: нет связи с сервером")
    except anthropic.APIStatusError as e:
        report(FAIL, f"Anthropic: ошибка сервера {e.status_code}")
    except Exception as e:  # noqa: BLE001 — например, ключа нет совсем
        if not settings.anthropic_api_key:
            report(WARN, "Anthropic: пропускаю, ANTHROPIC_API_KEY пустой — будет запасной анализатор")
        else:
            report(WARN, f"Anthropic: ИИ недоступен ({type(e).__name__}) — будет запасной анализатор")


def main() -> int:
    print("QALQAN — проверка окружения")
    check_python()
    check_packages()
    settings = check_env()
    if "--online" in sys.argv:
        check_online(settings)
    print()
    if problems:
        print(f"{FAIL} Есть проблемы: {len(problems)}. Исправь пункты с ❌ и запусти проверку снова.")
        return 1
    print(f"{OK} Всё готово!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
