"""Соль создаётся сама: пустая строка HASH_SALT в .env заполняется один раз и больше не меняется."""
import dataclasses
import re

import pytest

from qalqan import config, doctor
from qalqan.config import MIN_SALT_LENGTH, ensure_salt

TEMPLATE = "BOT_TOKEN=123:abc\nHASH_SALT=\nDB_PATH=data/qalqan.db\n"


@pytest.fixture(autouse=True)
def _empty_salt_env(monkeypatch):
    # setenv запоминает исходное состояние — после теста переменная вернётся как была
    monkeypatch.setenv("HASH_SALT", "")


def salt_in(path) -> str:
    return re.search(r"^HASH_SALT=(.*?)\r?$", path.read_text("utf-8"), re.M).group(1)


def test_empty_salt_is_created_and_saved(tmp_path):
    env = tmp_path / ".env"
    env.write_text(TEMPLATE, "utf-8")
    salt = ensure_salt(env)
    assert re.fullmatch(r"[0-9a-f]{64}", salt)
    assert env.read_text("utf-8") == TEMPLATE.replace("HASH_SALT=\n", f"HASH_SALT={salt}\n")  # остальное не тронуто
    assert config.os.environ["HASH_SALT"] == salt


def test_salt_is_created_only_once(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(TEMPLATE, "utf-8")
    first = ensure_salt(env)
    monkeypatch.setenv("HASH_SALT", "")  # «новый запуск»: в окружении пусто, соль читается из файла
    assert ensure_salt(env) == first
    assert salt_in(env) == first


def test_existing_salt_is_kept(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(TEMPLATE.replace("HASH_SALT=", "HASH_SALT=my-own-long-salt-123"), "utf-8")
    before = env.read_bytes()
    monkeypatch.setenv("HASH_SALT", "my-own-long-salt-123")
    assert ensure_salt(env) == "my-own-long-salt-123"
    assert env.read_bytes() == before


def test_salt_from_file_wins_over_empty_environment(tmp_path):
    env = tmp_path / ".env"
    env.write_text(TEMPLATE.replace("HASH_SALT=", "HASH_SALT=file-salt-0123456789"), "utf-8")
    before = env.read_bytes()
    assert ensure_salt(env) == "file-salt-0123456789"  # окружение пустое, но соль в файле не перезаписываем
    assert env.read_bytes() == before


def test_missing_line_is_appended(tmp_path):
    env = tmp_path / ".env"
    env.write_text("BOT_TOKEN=123:abc", "utf-8")  # без строки соли и без перевода строки в конце
    salt = ensure_salt(env)
    assert env.read_text("utf-8") == f"BOT_TOKEN=123:abc\nHASH_SALT={salt}\n"


def test_windows_file_keeps_bom_and_crlf(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes(b"\xef\xbb\xbfBOT_TOKEN=123:abc\r\nHASH_SALT=\r\nDEMO_MODE=false\r\n")
    salt = ensure_salt(env)
    raw = env.read_bytes()
    assert raw == b"\xef\xbb\xbfBOT_TOKEN=123:abc\r\nHASH_SALT=" + salt.encode() + b"\r\nDEMO_MODE=false\r\n"


@pytest.mark.parametrize("line", ['HASH_SALT = ""', "HASH_SALT=''", "export HASH_SALT=", "HASH_SALT=   # пусто"])
def test_other_empty_spellings(tmp_path, line):
    env = tmp_path / ".env"
    env.write_text(f"BOT_TOKEN=123:abc\n{line}\n", "utf-8")
    salt = ensure_salt(env)
    assert env.read_text("utf-8") == f"BOT_TOKEN=123:abc\nHASH_SALT={salt}\n"


def test_no_env_file_creates_nothing(tmp_path):
    env = tmp_path / ".env"
    assert ensure_salt(env) == ""
    assert not env.exists()


def test_doctor_creates_salt(tmp_path, monkeypatch, capsys):
    env = tmp_path / ".env"
    env.write_text(TEMPLATE, "utf-8")
    monkeypatch.setattr(config, "ENV_FILE", env)
    monkeypatch.setattr(config, "settings", config.load_settings())
    monkeypatch.setattr(doctor, "problems", [])
    doctor.check_env()
    out = capsys.readouterr().out
    assert "HASH_SALT создан автоматически" in out
    assert len(salt_in(env)) >= MIN_SALT_LENGTH
    assert not any("HASH_SALT" in p for p in doctor.problems)
    assert salt_in(env) not in out  # саму соль не печатаем


# ---------------- doctor --online: проверка Telegram ----------------
class _NoAI:
    def __init__(self, **kwargs):
        raise RuntimeError("в тестах настоящий API запрещён")


def _online(monkeypatch, capsys, urlopen) -> str:
    import anthropic

    monkeypatch.setattr(doctor.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(anthropic, "Anthropic", _NoAI)
    monkeypatch.setattr(doctor, "problems", [])
    doctor.check_online(dataclasses.replace(config.settings, bot_token="1:x"))
    return capsys.readouterr().out


def test_doctor_checks_telegram_with_bots_certificates(monkeypatch, capsys):
    """Как у бота: свой набор сертификатов, а не системный (на Mac он бывает пустым)."""
    import io
    import json
    import ssl

    seen = {}

    def urlopen(url, timeout, context):
        seen["context"] = context
        return io.BytesIO(json.dumps({"result": {"username": "qalqan_shield_bot"}}).encode())

    out = _online(monkeypatch, capsys, urlopen)
    assert "бот @qalqan_shield_bot отвечает" in out
    assert isinstance(seen["context"], ssl.SSLContext) and seen["context"].verify_mode == ssl.CERT_REQUIRED
    assert "1:x" not in out  # токен не печатаем


def test_doctor_explains_network_that_breaks_https(monkeypatch, capsys):
    import ssl
    import urllib.error

    def urlopen(url, timeout, context):
        raise urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))

    out = _online(monkeypatch, capsys, urlopen)
    assert "подменяет сертификаты" in out and "Раздай интернет с телефона" in out
    assert doctor.problems
