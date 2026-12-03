"""Скрипты для Mac (setup_mac.sh, start_mac.sh): синтаксис, отказ на другой системе, поиск установщика Python.

Сами установка и запуск проверяются на Mac; здесь — то, что можно проверить где угодно.
"""
import functools
import http.server
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = [ROOT / "setup_mac.sh", ROOT / "start_mac.sh"]
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="нет bash")


def run(script: str, *, env: dict | None = None, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, "-c", script], cwd=cwd, env={**os.environ, **(env or {})},
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_syntax(path):
    assert subprocess.run([BASH, "-n", str(path)], capture_output=True).returncode == 0


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_refuses_to_run_outside_mac(path, tmp_path):
    if os.uname().sysname == "Darwin":
        pytest.skip("это и есть Mac")
    result = subprocess.run([BASH, str(path)], cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1 and "для Mac" in result.stderr
    assert list(tmp_path.iterdir()) == []  # ничего не скачал и не создал


def test_one_line_install_command_points_to_this_branch():
    text = (ROOT / "setup_mac.sh").read_text(encoding="utf-8")
    branch = text.split('BRANCH="')[1].split('"')[0]
    url = f"raw.githubusercontent.com/ansareshen2007-eng/kazakh-russian-bot/refs/heads/{branch}/qalqan/setup_mac.sh"
    assert url in text
    assert url in (ROOT / "README.md").read_text(encoding="utf-8")


@pytest.fixture
def fake_python_org(tmp_path):
    """Мини-копия https://www.python.org/ftp/python/: у 3.13.11 установщика для Mac нет (только исходники)."""
    (tmp_path / "index.html").write_text(
        "".join(f'<a href="{v}/">{v}/</a>   01-Jan-2026 00:00   -\n'
                for v in ("3.12.12", "3.13.9", "3.13.10", "3.13.11", "3.14.2")), encoding="utf-8")
    for version, has_pkg in (("3.13.9", True), ("3.13.10", True), ("3.13.11", False), ("3.14.2", True)):
        folder = tmp_path / version
        folder.mkdir()
        if has_pkg:
            (folder / f"python-{version}-macos11.pkg").write_bytes(b"pkg")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *args: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def test_latest_python_picks_newest_313_with_mac_installer(fake_python_org):
    result = run("QALQAN_SOURCE_ONLY=1 source ./setup_mac.sh && latest_python",
                 env={"QALQAN_PY_FTP": fake_python_org, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "3.13.10"  # 3.13.11 без установщика; 10 новее 9 (сравнение чисел, не строк)


def test_find_python_accepts_only_313():
    result = run("QALQAN_SOURCE_ONLY=1 source ./setup_mac.sh && find_python")
    if result.returncode != 0:
        assert shutil.which("python3.13") is None, result.stderr  # не нашёл — значит, 3.13 и правда нет
        return
    version = subprocess.run([result.stdout.strip(), "--version"], capture_output=True, text=True).stdout
    assert version.startswith("Python 3.13")
