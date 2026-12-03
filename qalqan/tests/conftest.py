"""Общие настройки тестов: тесты НИКОГДА не ходят в настоящий API (ни денег, ни интернета)."""
import dataclasses
import sys

import pytest

from qalqan import config
from qalqan.analyzer import llm


@pytest.fixture(autouse=True)
def _no_real_api(monkeypatch):
    def _blocked():
        raise RuntimeError("в тестах настоящий API запрещён — передай client явно")

    monkeypatch.setattr(llm, "get_client", _blocked)
    llm.reset_circuit()


@pytest.fixture(autouse=True)
def _no_demo_mode_from_env(monkeypatch):
    """DEMO_MODE=true в .env этого компьютера (после репетиции) не должен менять тесты.

    Тесты режима показа включают его сами. Подменяем settings везде, где модули его импортировали.
    """
    real = config.settings
    if not real.demo_mode:
        return
    calm = dataclasses.replace(real, demo_mode=False)
    for name, module in list(sys.modules.items()):
        ours = name == "qalqan" or name.startswith(("qalqan.", "tests"))
        if ours and vars(module).get("settings") is real:  # vars, а не getattr: не будим чужие ленивые импорты
            monkeypatch.setattr(module, "settings", calm)
