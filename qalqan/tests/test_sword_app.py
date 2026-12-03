"""Панель Меча: каждая страница открывается и работает (Streamlit AppTest, без браузера и интернета)."""
import dataclasses
import socket

import pytest
from streamlit.testing.v1 import AppTest

import qalqan.db as qdb
from qalqan.config import settings
from qalqan.db import Database
from qalqan.demo import load
from qalqan.sword import __main__ as launcher
from qalqan.sword import app as sword_app
from qalqan.sword import bait_sim, report

DATA = load.load_dataset()


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Своя база и папки во временной папке; ключа ИИ нет — как на сцене без интернета."""
    fake = dataclasses.replace(settings, db_path=tmp_path / "data" / "q.db", anthropic_api_key="")
    for module in (qdb, bait_sim, sword_app):
        monkeypatch.setattr(module, "settings", fake)
    monkeypatch.setattr(report, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(sword_app, "SCRIPT_PAUSE", 0)
    return tmp_path


@pytest.fixture
def loaded(env):
    load.load_into(Database(), DATA)
    return env


def _page(name):
    from qalqan.sword import app

    getattr(app, name)()


def page(name: str) -> AppTest:
    at = AppTest.from_function(_page, args=(name,), default_timeout=60)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def metric(at: AppTest, label: str) -> str:
    return next(m.value for m in at.metric if m.label == label)


def texts(elements) -> str:
    return "\n".join(str(e.value) for e in elements)


# ---------------- Сигналы ----------------
def test_empty_base_offers_demo_dataset(env):
    at = page("page_signals")
    assert "В базе пока нет сигналов" in texts(at.info)
    at.button[0].click().run()
    assert not at.exception
    assert metric(at, "Сигналов") == str(len(DATA["ads"]))
    assert metric(at, "Найдено сетей") == "4"


def test_signals_metrics_and_filters(loaded):
    at = page("page_signals")
    high = sum(s["risk"] == "high" for s in Database().all_signals())
    assert metric(at, "Сигналов") == "80" and metric(at, "🔴 Высокий риск") == str(high)
    assert metric(at, "Студентов-датчиков") == "0"  # демо-объявления никто из студентов не присылал
    assert "вымышленный демо-датасет" in texts(at.markdown)

    at.pills[0].set_value(["high"]).run()
    assert metric(at, "Сигналов") == str(high)
    at.text_input[0].input("@demo_bonus_support").run()
    assert 0 < int(metric(at, "Сигналов")) < high
    at.text_input[0].input("ничего такого нет").run()
    assert "Под фильтры ничего не попало" in texts(at.info)


def test_search_by_phone_digits():
    s = {"text": "Карта в аренду", "contacts": [{"value": "+70000000011"}]}
    assert sword_app._matches(s, "") and sword_app._matches(s, "аренду")
    assert sword_app._matches(s, "000 00 11") and not sword_app._matches(s, "99 99")


# ---------------- Граф ----------------
def test_graph_page_and_network_details(loaded):
    at = page("page_graph")
    assert at.selectbox[0].value is None  # сначала — все сети
    assert "Найденные сети" in texts(at.markdown)
    at.selectbox[0].set_value(1).run()
    assert not at.exception
    assert "Сеть №1: 16 объявлений, 3 контакта" in texts(at.markdown)
    assert [b.label for b in at.button] == ["🎣 ИИ-приманка для этой сети", "📄 Сформировать отчёт"]
    at.selectbox[0].set_value(0).run()
    assert "Не связаны с другими" in texts(at.markdown)


def test_graph_click_selects_network():
    """То, что делает клик по узлу: в выборе графа приходит номер сети."""
    import streamlit as st

    st.session_state.clear()
    st.session_state["g"] = {"selection": {"pick": [{"cluster_no": 3}]}}
    sword_app._on_graph_select("g")
    assert st.session_state["cluster_no"] == 3
    st.session_state["g"] = {"selection": {}}  # двойной клик — сброс
    sword_app._on_graph_select("g")
    assert st.session_state["cluster_no"] is None


# ---------------- ИИ-приманка ----------------
def test_bait_page_runs_offline_simulation(loaded):
    at = page("page_bait")
    assert sword_app.SIM_LABEL in texts(at.markdown)  # крупная надпись «СИМУЛЯЦИЯ…»
    assert "ИИ недоступен" in texts(at.caption)
    assert "Нажми «Запустить симуляцию»" in texts(at.info)

    at.button[0].click().run()
    assert not at.exception
    assert len(at.chat_message) >= 6
    assert "Улики из диалога" in texts(at.markdown)
    assert "Новые контакты для проверки" in texts(at.info)
    assert list((loaded / "data" / "bait").glob("*.json"))  # последняя симуляция сохранена

    again = page("page_bait")  # при следующем открытии показывается сразу, без ожидания
    assert "Улики из диалога" in texts(again.markdown)


# ---------------- Отчёт ----------------
def test_report_page_makes_a_file(loaded):
    at = page("page_report")
    at.button[0].click().run()
    assert not at.exception
    assert "Отчёт сохранён" in texts(at.success)
    [path] = list((loaded / "reports").glob("qalqan_set-1_*.html"))
    assert "Сеть №1: 16 объявлений" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["page_graph", "page_bait", "page_report"])
def test_pages_with_empty_base(env, name):
    at = page(name)
    assert at.info  # подсказка, что делать, а не ошибка


# ---------------- запуск одной командой ----------------
def test_streamlit_command():
    cmd = launcher.streamlit_command(8502)
    assert cmd[1:4] == ["-m", "streamlit", "run"] and cmd[4].endswith("app.py")
    assert cmd[cmd.index("--server.port") + 1] == "8502"
    assert cmd[cmd.index("--server.address") + 1] == "127.0.0.1"
    assert cmd[cmd.index("--server.headless") + 1] == "true"


def test_port_busy():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        assert launcher.port_busy(port)
    assert not launcher.port_busy(port)


def test_launcher_when_panel_already_runs(monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(launcher, "port_busy", lambda port, host=launcher.HOST: True)
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    assert launcher.main(["--port", "8510"]) == 0
    assert "уже занят" in capsys.readouterr().out
    assert opened == ["http://localhost:8510"]
