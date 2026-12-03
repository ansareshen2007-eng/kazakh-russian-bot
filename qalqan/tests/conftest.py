"""Общие настройки тестов: тесты НИКОГДА не ходят в настоящий API (ни денег, ни интернета)."""
import pytest

from qalqan.analyzer import llm


@pytest.fixture(autouse=True)
def _no_real_api(monkeypatch):
    def _blocked():
        raise RuntimeError("в тестах настоящий API запрещён — передай client явно")

    monkeypatch.setattr(llm, "get_client", _blocked)
    llm.reset_circuit()
