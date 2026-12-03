"""Отчёт по сети: всё нужное на месте, правовой текст только из legal.yaml, данных студентов нет."""
import re
from datetime import datetime, timedelta, timezone

import pytest

from qalqan import legal
from qalqan.analyzer import analyze
from qalqan.db import Database
from qalqan.demo import load
from qalqan.sword import bait_sim, report
from qalqan.sword.graph import build_snapshot, pretty_contact

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
SECRET_HASH = "e" * 64
FORWARDED = "Срочно! Карту в аренду, 15 000 тг в день. Пиши @demo_rabota_kz_1"


@pytest.fixture(scope="module")
def snap(tmp_path_factory):
    db = Database(tmp_path_factory.mktemp("report") / "q.db")
    load.load_into(db, load.load_dataset(), now=NOW)
    db.save_signal(FORWARDED, analyze(FORWARDED, use_llm=False), user_hash=SECRET_HASH,
                   created_at=(NOW - timedelta(hours=1)).isoformat())
    return build_snapshot(db.all_signals())


def test_report_has_everything(snap):
    cluster = snap.cluster(1)
    html = report.build_report(snap, cluster, now=NOW)
    assert html.startswith("<!DOCTYPE html>") and html.rstrip().endswith("</html>")
    assert "<h1>Сеть №1: 17 объявлений, 3 контакта</h1>" in html
    assert "ПРОТОТИП" in html and "вымышлены" in html  # демо-данные помечены
    for section in ("Кратко", "Граф связей", "Контакты сети", "Объявления (17)", "Выводы",
                    "Предлагаемые шаги", "Правовая справка"):
        assert f"<h2>{section}</h2>" in html
    assert "<svg" in html and "window.print()" in html
    for c in snap.cluster_contacts(cluster):
        assert pretty_contact(c["value"], c["kind"]) in html
    assert html.count("<tr><td class='num'>") == 17  # все объявления сети в таблице


def test_legal_text_comes_only_from_legal_yaml(snap):
    html = report.build_report(snap, snap.cluster(1), now=NOW)
    texts = legal.report_texts()
    assert texts["legal_ru"] in html and texts["disclaimer_ru"] in html
    assert "232-1" in texts["legal_ru"] and "16 сентября 2025" in texts["legal_ru"] and "102" in texts["legal_ru"]
    # других статей и сроков отчёт не придумывает
    assert set(re.findall(r"ст\. ?\d[\d-]*", html)) == {"ст. 232-1"}


def test_no_student_data(snap):
    html = report.build_report(snap, snap.cluster(1), now=NOW)
    assert SECRET_HASH not in html
    assert "переслано студентом в бот" in html  # откуда сигнал — да, кто именно — нет
    assert "студенты переслали в бот QALQAN" in html


def test_text_is_escaped():
    signals = [{"id": i, "created_at": NOW.isoformat(), "source": "demo", "channel": "<b>Канал</b> (демо)",
                "text": '<script>alert("x")</script> Карта в аренду', "risk": "high", "score": 90,
                "category": "drop_recruitment", "language": "ru", "mixed": False, "engine": "rules", "signs": [],
                "explanation": "", "contacts": [{"id": 1, "kind": "telegram", "value": "@demo_evil"}]}
               for i in (1, 2)]
    snap = build_snapshot(signals)
    html = report.build_report(snap, snap.clusters[0], now=NOW)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<b>Канал</b>" not in html


def test_simulation_section_only_when_there_is_one(snap):
    cluster = snap.cluster(1)
    without = report.build_report(snap, cluster, now=NOW)
    assert "ИИ-приманка" not in without and "СИМУЛЯЦИЯ" not in without

    sim = bait_sim.run_simulation(bait_sim.brief_from_cluster(snap, cluster), use_llm=False)
    html = report.build_report(snap, cluster, simulation=sim, now=NOW)
    assert "<h2>ИИ-приманка</h2>" in html
    assert "СИМУЛЯЦИЯ. В реальности — только по согласованию с полицией." in html
    assert "Улики из диалога" in html and "@demo_kurator_1" in html
    assert html.count('<div class="msg ') == len(sim.turns)


def test_conclusions(snap):
    cluster = snap.cluster(1)
    found, steps = report.conclusions(snap, cluster, now=NOW)
    assert found[0].startswith("17 объявлений за период") and "через 3 контакта" in found[0]
    assert any("сеть активна прямо сейчас" in x for x in found)
    assert any("студенты переслали" in x for x in found)
    assert steps[0].startswith("Проверить, кому принадлежат контакты сети")
    assert any("банкам" in x for x in steps)

    later, _ = report.conclusions(snap, cluster, now=NOW + timedelta(days=30))
    assert not any("прямо сейчас" in x for x in later) and any("Последняя активность" in x for x in later)

    sim = bait_sim.run_simulation(bait_sim.brief_from_cluster(snap, cluster), use_llm=False)
    with_sim, _ = report.conclusions(snap, cluster, sim, now=NOW)
    assert any("@demo_kurator_1" in x and "вымышленные данные симуляции" in x for x in with_sim)


def test_save_report(snap, tmp_path):
    cluster = snap.cluster(2)
    html = report.build_report(snap, cluster, now=NOW)
    path = report.save_report(html, cluster, directory=tmp_path / "reports", now=NOW)
    assert path.parent == tmp_path / "reports"
    assert re.fullmatch(r"qalqan_set-2_\d{8}-\d{6}\.html", path.name)
    assert path.read_text(encoding="utf-8") == html
