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


def test_doctor_says_plainly_when_there_is_no_ai_key(monkeypatch, capsys):
    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", _NoAI)
    monkeypatch.setattr(doctor, "problems", [])
    doctor.check_online(dataclasses.replace(config.settings, bot_token="", anthropic_api_key=""))
    out = capsys.readouterr().out
    assert "ANTHROPIC_API_KEY пустой" in out and "RuntimeError" not in out
    assert not doctor.problems  # без ключа работают правила — это не ошибка


def _ai_check(monkeypatch, capsys, api, **overrides) -> str:
    """doctor --online с ключом: вместо Anthropic — фальшивый сервер из test_llm (ни денег, ни интернета)."""
    import anthropic

    client, seen = api.client(), {}

    def make(**kwargs):
        seen.update(kwargs)
        return client

    monkeypatch.setattr(anthropic, "Anthropic", make)
    monkeypatch.setattr(doctor, "problems", [])
    doctor.check_ai(dataclasses.replace(config.settings, anthropic_api_key="sk-ant-test-123", **overrides))
    assert seen["api_key"] == "sk-ant-test-123" and seen["max_retries"] == 0
    return capsys.readouterr().out


def test_doctor_ai_check_makes_the_same_request_as_the_bot(monkeypatch, capsys):
    """Бесплатная проверка «есть ли модель» не видит пустой баланс и отклонённые параметры — нужна настоящая."""
    from tests.test_llm import GOOD_ANSWER, FakeAPI

    api = FakeAPI(GOOD_ANSWER)
    out = _ai_check(monkeypatch, capsys, api)
    assert f"ИИ работает: {config.settings.anthropic_model}, пробное объявление — 🔴 93/100 за" in out
    assert len(api.requests) == 1 and "/v1/messages" in str(api.requests[0].url)
    assert "sk-ant-test-123" not in out and not doctor.problems


@pytest.mark.parametrize("status, kind, message, expected", [
    (402, "billing_error", "Your credit balance is too low to access the Anthropic API.",
     ["❌ ИИ не работает: на балансе Anthropic нет денег — пополни в Console"]),
    (401, "authentication_error", "invalid x-api-key", ["❌ ИИ не работает: ключ ИИ неверный", "start_mac.sh --key"]),
], ids=["пустой-баланс", "неверный-ключ"])
def test_doctor_ai_check_says_what_to_do(monkeypatch, capsys, status, kind, message, expected):
    from tests.test_llm import FakeAPI

    out = _ai_check(monkeypatch, capsys, FakeAPI(status=status, error_type=kind, message=message))
    for text in expected:
        assert text in out, text
    assert doctor.problems  # ключ есть, а ИИ не работает — это ошибка: на сцене ждут ИИ


def test_doctor_warns_when_ai_is_slow(monkeypatch, capsys):
    from tests.test_llm import GOOD_ANSWER, FakeAPI

    monkeypatch.setattr(doctor, "SLOW_AI_SECONDS", -1.0)
    out = _ai_check(monkeypatch, capsys, FakeAPI(GOOD_ANSWER))
    assert "ИИ работает" in out and "долгая пауза" in out
    assert not doctor.problems  # медленно — предупреждение, не ошибка


# ---------------- запись настроек в .env из Терминала (setup_mac.sh, start_mac.sh) ----------------
from qalqan import setenv  # noqa: E402

TOKEN = "123456789:" + "A" * 35


def test_set_env_value_replaces_and_appends(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes(b"\xef\xbb\xbfBOT_TOKEN=\r\n# comment\r\nDEMO_MODE=false\r\n")
    config.set_env_value("BOT_TOKEN", TOKEN, env)
    config.set_env_value("DEMO_MODE", "true", env)
    config.set_env_value("BAIT_MODEL", "claude-opus-5-5", env)
    assert env.read_bytes() == (b"\xef\xbb\xbfBOT_TOKEN=" + TOKEN.encode() + b"\r\n# comment\r\nDEMO_MODE=true\r\n"
                                b"BAIT_MODEL=claude-opus-5-5\r\n")
    for bad in ("a b", 'x"y', "x#y", "line\nbreak"):
        with pytest.raises(ValueError):
            config.set_env_value("BAIT_MODEL", bad, env)


@pytest.fixture
def env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(TEMPLATE + "ANTHROPIC_API_KEY=\nDEMO_MODE=false\n", "utf-8")
    monkeypatch.setattr(setenv, "ENV_FILE", env)
    monkeypatch.setattr(config, "ENV_FILE", env)
    for name in ("BOT_TOKEN", "ANTHROPIC_API_KEY", "DEMO_MODE"):
        monkeypatch.setenv(name, "")  # set_env_value пишет и в окружение — после теста вернётся как было
    return env


def test_setenv_reads_secret_from_stdin_and_hides_it(env_file, monkeypatch, capsys):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(TOKEN + "\n"))
    assert setenv.main(["BOT_TOKEN", "-"]) == 0
    out = capsys.readouterr().out
    assert "BOT_TOKEN: задан" in out and TOKEN not in out
    assert f"BOT_TOKEN={TOKEN}\n" in env_file.read_text("utf-8")


@pytest.mark.parametrize("args, message", [
    (["BOT_TOKEN", "привет"], "не похоже на токен"),
    (["ANTHROPIC_API_KEY", "abc"], "sk-ant-"),
    (["DEMO_MODE", "maybe"], "true или false"),
    (["HASH_SALT", "x"], "так менять нельзя"),
])
def test_setenv_refuses_bad_values(env_file, capsys, args, message):
    before = env_file.read_text("utf-8")
    assert setenv.main(args) == 1
    assert message in capsys.readouterr().out
    assert env_file.read_text("utf-8") == before  # файл не тронут


def test_setenv_demo_mode_words(env_file, capsys):
    assert setenv.main(["demo_mode", "ON"]) == 0
    assert "DEMO_MODE=true\n" in env_file.read_text("utf-8") and "DEMO_MODE: true" in capsys.readouterr().out
    assert setenv.main(["DEMO_MODE", "off"]) == 0
    assert "DEMO_MODE=false\n" in env_file.read_text("utf-8")


def test_doctor_checks_demo_mode(monkeypatch, capsys):
    monkeypatch.setattr(doctor, "problems", [])
    doctor.check_demo_mode(True)
    assert "заготовленные ответы на 3 сценарных сообщения (ключа ИИ нет)" in capsys.readouterr().out
    doctor.check_demo_mode(True, ai=True)
    assert "на 3 сценарных сообщения отвечает ИИ, а если он не ответит — заготовленный ответ" in capsys.readouterr().out
    doctor.check_demo_mode(False)
    assert "DEMO_MODE=false" in capsys.readouterr().out
    assert not doctor.problems
