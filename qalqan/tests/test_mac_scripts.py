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


def test_open_window_writes_a_command_file_that_runs(tmp_path):
    """Окна бота и панели — через .command-файлы (без AppleScript и разрешения «Автоматизация»).
    Терминал подменён: проверяем, что файл открывается в нём и сам делает cd, .venv и команду."""
    project = tmp_path / "my project"  # пробел в пути не должен ничего сломать
    (project / ".venv" / "bin").mkdir(parents=True)
    (project / ".venv" / "bin" / "activate").write_text("export QALQAN_VENV=on\n")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "open").write_text('#!/bin/bash\nprintf "%s\\n" "$@" > "$OPEN_LOG"\n')
    (fake_bin / "open").chmod(0o755)
    log = tmp_path / "open.log"
    script = ('QALQAN_SOURCE_ONLY=1 source ./start_mac.sh && DIR="$PROJECT" && '
              "open_window bot 'QALQAN · Щит (бот)' 'echo $QALQAN_VENV > ran.txt'")
    result = run(script, env={"PATH": f"{fake_bin}:{os.environ['PATH']}", "OPEN_LOG": str(log),
                              "PROJECT": str(project)})
    assert result.returncode == 0, result.stderr
    command = project / "data" / "bot.command"
    assert log.read_text(encoding="utf-8").splitlines() == ["-a", "Terminal", str(command)]
    assert os.access(command, os.X_OK)

    ran = subprocess.run([BASH, str(command)], cwd=tmp_path, capture_output=True, text=True, timeout=30,
                         env={**os.environ, "TERM": "dumb"})  # так его запустит Терминал
    assert ran.returncode == 0, ran.stderr
    assert "\x1b]0;QALQAN · Щит (бот)\x07" in ran.stdout  # заголовок окна
    assert (project / "ran.txt").read_text().strip() == "on"  # перешёл в папку проекта и включил .venv


@pytest.mark.parametrize("args, shown, hidden", [
    ("--stage online 0", ["Готово к показу"], ["не всё в порядке"]),
    ("--stage online 1", ["не всё в порядке", "❌"], ["Готово к показу", "Бот не на связи"]),
    ("--stage off 1", ["не всё в порядке", "Бот не на связи", "План Б"], ["Готово к показу"]),
    ("'' lost 1", ["не всё в порядке", "Бот не на связи"], ["Готово к показу", "План Б"]),  # без --stage Плана Б нет
], ids=["всё-хорошо", "doctor-нашёл-ошибку", "сцена-без-бота", "обычный-запуск-без-бота"])
def test_final_line_says_ready_only_when_it_is(args, shown, hidden):
    """За 15 минут до выхода читают последнюю строку: «Готово к показу» — только если проблем не было."""
    result = run(f"QALQAN_SOURCE_ONLY=1 source ./start_mac.sh && finish {args}")
    assert result.returncode == 0, result.stderr
    for text in shown:
        assert text in result.stdout, text
    for text in hidden:
        assert text not in result.stdout, text


@pytest.fixture
def fake_vpy(tmp_path):
    """Фальшивый python для start_mac.sh: setenv кладёт ключ из stdin в файл, doctor --ai отвечает кодом AI_EXIT."""
    script = tmp_path / "python"
    script.write_text(
        '#!/bin/bash\n'
        'case "$2" in\n'
        '  qalqan.setenv) v="$(cat)"; v="${v//[[:space:]]/}"\n'
        '    case "$v" in sk-ant-*) printf "%s" "$v" > "$KEY_FILE"; echo "✅ ANTHROPIC_API_KEY: задан";;\n'
        '      *) echo "❌ ANTHROPIC_API_KEY: ключ Anthropic начинается с sk-ant-"; exit 1;; esac;;\n'
        '  qalqan.doctor) echo "doctor $3" >> "$LOG"; exit "${AI_EXIT:-0}";;\n'
        'esac\n', encoding="utf-8")
    script.chmod(0o755)
    return script


def ask_key(fake_vpy, tmp_path, typed: str, ai_exit: int = 0) -> tuple[subprocess.CompletedProcess, Path, Path]:
    key_file, log = tmp_path / "key.txt", tmp_path / "log.txt"
    result = subprocess.run([BASH, "-c", 'QALQAN_SOURCE_ONLY=1 source ./start_mac.sh && VPY="$FAKE_VPY" && ask_key'],
                            cwd=ROOT, input=typed, capture_output=True, text=True, timeout=30,
                            env={**os.environ, "FAKE_VPY": str(fake_vpy), "KEY_FILE": str(key_file),
                                 "LOG": str(log), "AI_EXIT": str(ai_exit)})
    return result, key_file, log


def test_key_is_saved_from_hidden_input_and_checked_at_once(fake_vpy, tmp_path):
    result, key_file, log = ask_key(fake_vpy, tmp_path, "sk-ant-test-123\n")
    assert result.returncode == 0, result.stderr
    assert key_file.read_text() == "sk-ant-test-123"  # ключ дошёл до .env через stdin
    assert log.read_text().split() == ["doctor", "--ai"]  # и сразу пробная проверка ИИ
    assert "sk-ant-test-123" not in result.stdout + result.stderr  # на экране ключа нет


def test_key_prompt_forgives_empty_input_and_typos(fake_vpy, tmp_path):
    result, key_file, _ = ask_key(fake_vpy, tmp_path, "\nне-ключ\n  sk-ant-ok  \n")
    assert result.returncode == 0, result.stderr
    assert "пусто" in result.stdout and "начинается с sk-ant-" in result.stdout
    assert key_file.read_text() == "sk-ant-ok"


def test_key_saved_but_ai_not_working_is_said_plainly(fake_vpy, tmp_path):
    result, key_file, _ = ask_key(fake_vpy, tmp_path, "sk-ant-test\n", ai_exit=1)
    assert result.returncode == 1 and key_file.exists()
    assert "ИИ пока не отвечает" in result.stdout and "отвечают правила" in result.stdout


def test_key_prompt_gives_up_after_three_tries(fake_vpy, tmp_path):
    result, key_file, _ = ask_key(fake_vpy, tmp_path, "\n\n\n")
    assert result.returncode == 1 and "Ключ не записан" in result.stderr and not key_file.exists()


@pytest.mark.parametrize(("mode", "expected"), [("", "--bait"), ("--stage", "--bait --quick")],
                         ids=["запуск-и-ключ", "перед-сценой"])
def test_start_prepares_bait_itself(tmp_path, mode, expected):
    """ИИ-приманку для сцены готовит start_mac.sh: обычный запуск — с ИИ, --stage — мгновенно, без ИИ."""
    vpy, log = tmp_path / "python", tmp_path / "log.txt"
    vpy.write_text('#!/bin/bash\necho "$*" >> "$LOG"\nexit "${BAIT_EXIT:-0}"\n', encoding="utf-8")
    vpy.chmod(0o755)
    script = f'QALQAN_SOURCE_ONLY=1 source ./start_mac.sh && VPY="$FAKE_VPY" && bait_step "{mode}"'
    result = run(script, env={"FAKE_VPY": str(vpy), "LOG": str(log)})
    assert result.returncode == 0, result.stderr
    assert log.read_text().strip() == f"-m qalqan.demo.scenario {expected}"
    assert run(script, env={"FAKE_VPY": str(vpy), "LOG": str(log), "BAIT_EXIT": "1"}).returncode == 1


@pytest.mark.parametrize("git_works", [True, False], ids=["git-есть", "только-заглушка"])
def test_git_stub_without_command_line_tools_gets_a_clear_message(tmp_path, git_works):
    """На Mac /usr/bin/git есть всегда, но без «инструментов командной строки» это заглушка, которая падает."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    (fake_bin / "git").write_text(f"#!/bin/bash\nexit {0 if git_works else 1}\n")
    (fake_bin / "xcode-select").write_text('#!/bin/bash\necho "$@" >> "$XCODE_LOG"\n')  # настоящий открыл бы окно
    for f in fake_bin.iterdir():
        f.chmod(0o755)
    log = tmp_path / "xcode.log"
    result = run("QALQAN_SOURCE_ONLY=1 source ./setup_mac.sh && need_git && echo GIT_OK",
                 env={"PATH": f"{fake_bin}:{os.environ['PATH']}", "XCODE_LOG": str(log)})
    if git_works:
        assert result.returncode == 0 and "GIT_OK" in result.stdout and not log.exists()
    else:
        assert result.returncode == 1 and "Нет git" in result.stderr and "инструменты командной строки" in result.stderr
        assert log.read_text().split() == ["--install"]  # macOS сам предложит их поставить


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
