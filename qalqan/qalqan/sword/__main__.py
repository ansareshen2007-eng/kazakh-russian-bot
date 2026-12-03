"""Запуск панели Меча одной командой:

    python -m qalqan.sword             # откроется браузер с панелью
    python -m qalqan.sword --port 8502 # если порт 8501 занят
    python -m qalqan.sword --no-browser

Остановить — Ctrl+C в этом окне.
"""
from __future__ import annotations

import argparse
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

from qalqan.config import PROJECT_ROOT
from qalqan.db import Database

APP = Path(__file__).with_name("app.py")
HOST = "127.0.0.1"
START_TIMEOUT = 60  # секунд ждём, пока Streamlit поднимется


def port_busy(port: int, host: str = HOST) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def streamlit_command(port: int) -> list[str]:
    return [sys.executable, "-m", "streamlit", "run", str(APP),
            "--server.port", str(port), "--server.address", HOST,
            "--server.headless", "true", "--browser.gatherUsageStats", "false"]


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Запустить панель Меча (Streamlit)")
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--no-browser", action="store_true", help="не открывать браузер")
    args = parser.parse_args(argv)
    url = f"http://localhost:{args.port}"

    if port_busy(args.port):
        print(f"ℹ️ Порт {args.port} уже занят — скорее всего, панель уже запущена: {url}")
        print(f"   Если это не она, запусти на другом порту: python -m qalqan.sword --port {args.port + 1}")
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    signals = Database().count()
    if signals == 0:
        print("⚠️ База пустая. Загрузи демо-датасет: python -m qalqan.demo.load (или кнопкой в панели).")

    print("⏳ Запускаю панель Меча…")
    proc = subprocess.Popen(streamlit_command(args.port), cwd=PROJECT_ROOT)
    try:
        deadline = time.monotonic() + START_TIMEOUT
        while not port_busy(args.port):
            if proc.poll() is not None:
                print("❌ Панель не запустилась — ошибка выше. Проверь: python -m qalqan.doctor")
                return proc.returncode or 1
            if time.monotonic() > deadline:
                print("❌ Панель долго не отвечает. Останови (Ctrl+C) и запусти ещё раз.")
                break
            time.sleep(0.3)
        else:
            print(f"✅ Меч запущен: {url}  (сигналов в базе: {signals}). Остановить — Ctrl+C.")
            if not args.no_browser:
                webbrowser.open(url)
        return proc.wait()
    except KeyboardInterrupt:
        print("\n🛑 Останавливаю панель…")
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 0


if __name__ == "__main__":
    sys.exit(main())
