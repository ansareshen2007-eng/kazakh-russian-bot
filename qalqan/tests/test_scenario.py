"""Этап 6: сценарные сообщения для сцены и DEMO_MODE (заготовленные ответы, План Б)."""
import dataclasses
import re

import pytest

import qalqan.analyzer as analyzer_pkg
from qalqan import legal
from qalqan.analyzer import analyze
from qalqan.db import Database
from qalqan.demo import load, scenario
from qalqan.sword import live
from qalqan.sword.graph import build_snapshot

SCENARIOS = scenario.load_scenarios()
DATA = load.load_dataset()


def test_three_scenarios_with_valid_answers():
    assert [s.id for s in SCENARIOS] == [1, 2, 3]
    assert [s.answer.language for s in SCENARIOS] == ["ru", "kk", "ru"]
    assert [s.answer.risk for s in SCENARIOS] == ["high", "high", "low"]
    for s in SCENARIOS:
        legal.note(s.answer.legal_note_key, s.answer.language)  # ключ есть в legal.yaml
        assert 2 <= len(s.answer.actions) <= 4 and s.answer.signs and s.answer.explanation


def test_answers_do_not_invent_law():
    """Закон — только из legal.yaml: в заготовках нет статей, сроков и названий кодексов (кроме номера 102)."""
    for s in SCENARIOS:
        text = " ".join([s.answer.explanation, *s.answer.signs, *s.answer.actions])
        assert not re.search(r"232|\bУК\b|\bҚК\b|кодекс|стать[яи]|\bбаб|\bлет\b|\bжыл", text, re.I), (s.id, text)


@pytest.mark.parametrize("sc", SCENARIOS, ids=lambda s: f"№{s.id}")
def test_forwarded_scenario_is_found(sc):
    assert scenario.find(sc.text) is sc
    assert scenario.find("  " + sc.text.upper().replace(" ", "   ") + " 🔥🔥 ") is sc  # регистр, пробелы, смайлики
    assert scenario.find(sc.text[:40] + sc.text[41:]) is sc                            # опечатка: пропала буква
    assert scenario.find("Смотри, что пришло:\n" + sc.text) is sc                      # с припиской


@pytest.mark.parametrize("text", [
    "", "   ", "Привет! Это бот?", "Сдай карту в аренду, 50 000 тг в день. Пиши @demo_arenda_kart",
    *(ad["text"] for ad in DATA["ads"]),
])
def test_other_messages_are_not_scenarios(text):
    assert scenario.find(text) is None


@pytest.mark.parametrize("sc", SCENARIOS, ids=lambda s: f"№{s.id}")
def test_demo_mode_without_ai_key_answers_instantly_with_prepared_answer(sc):
    a = analyze(sc.text, demo=True)  # ключа нет (тесты его прячут) — до ИИ даже не дошло, ждать нечего
    assert a.engine == "demo" and a.explanation == sc.answer.explanation and a.risk == sc.answer.risk
    assert a.contacts == analyze(sc.text, use_llm=False, demo=False).contacts  # контакты — из текста, как всегда
    assert a.note == f"DEMO_MODE: заготовленный ответ на сценарное сообщение №{sc.id}"


def test_demo_mode_with_ai_answers_live():
    """Ключ есть — на сцене отвечает настоящий ИИ, заготовка не нужна."""
    from tests.test_llm import GOOD_ANSWER, FakeAPI

    api = FakeAPI(GOOD_ANSWER)
    sc = SCENARIOS[0]
    a = analyze(sc.text, demo=True, client=api.client())
    assert a.engine == "llm" and a.note is None and len(api.requests) == 1
    assert a.explanation == GOOD_ANSWER["explanation"]  # ответ ИИ, а не заготовка
    assert a.contacts == analyze(sc.text, use_llm=False, demo=False).contacts


@pytest.mark.parametrize("make_api, reason", [
    (lambda F: F(status=402, error_type="billing_error"), "на балансе Anthropic нет денег"),
    (lambda F: F(status=529, error_type="overloaded_error"), "перегружен"),
    (lambda F: F(raw_text="не json"), "не прошёл проверку"),
], ids=["пустой-баланс", "перегрузка", "сломанный-ответ"])
def test_demo_mode_falls_back_to_prepared_answer_not_rules(make_api, reason):
    """ИИ не ответил на сценарное сообщение — показываем заготовку (её текст проверен заранее), а не правила."""
    from tests.test_llm import FakeAPI

    sc = SCENARIOS[1]  # қазақша
    a = analyze(sc.text, demo=True, client=make_api(FakeAPI).client())
    assert a.engine == "demo" and a.explanation == sc.answer.explanation
    assert a.note.startswith(f"DEMO_MODE: заготовленный ответ на сценарное сообщение №{sc.id}; ИИ не ответил: ")
    assert reason in a.note


def test_demo_mode_without_internet_answers_with_prepared_answer_at_once_next_time():
    import httpx2

    from tests.test_llm import FakeAPI

    api = FakeAPI(error=httpx2.ConnectError("нет сети"))
    first = analyze(SCENARIOS[0].text, demo=True, client=api.client())
    second = analyze(SCENARIOS[2].text, demo=True, client=api.client())
    assert first.engine == second.engine == "demo" and second.risk == "low"
    assert len(api.requests) == 1  # после сбоя связи ИИ минуту не дёргаем — следующая заготовка мгновенно


def test_demo_mode_with_ai_checks_other_messages_as_usual():
    from tests.test_llm import GOOD_ANSWER, FakeAPI

    a = analyze("Требуется курьер, оплата каждый день", demo=True, client=FakeAPI(GOOD_ANSWER).client())
    assert a.engine == "llm"
    a = analyze("Требуется курьер, оплата каждый день", demo=True, client=FakeAPI(status=500).client())
    assert a.engine == "rules"  # не сценарное — заготовки нет, отвечают правила


@pytest.mark.parametrize("sc", SCENARIOS, ids=lambda s: f"№{s.id}")
def test_without_demo_mode_rules_give_the_same_risk(sc):
    """Если DEMO_MODE забыли включить, а ИИ недоступен, сцена всё равно не развалится."""
    a = analyze(sc.text, use_llm=False, demo=False)
    assert a.engine == "rules" and a.risk == sc.answer.risk and a.category == sc.answer.category


def test_demo_mode_follows_env(monkeypatch):
    sc = SCENARIOS[0]
    assert analyze(sc.text, use_llm=False).engine == "rules"  # по умолчанию DEMO_MODE выключен
    monkeypatch.setattr(analyzer_pkg, "settings", dataclasses.replace(analyzer_pkg.settings, demo_mode=True))
    assert analyze(sc.text, use_llm=False).engine == "demo"
    assert analyze("Требуется курьер, оплата каждый день", use_llm=False).engine == "rules"  # остальное как обычно


def test_scenarios_stick_to_the_networks_from_the_script(tmp_path):
    """Номера сетей в scenario.yaml (и в SCRIPT.md) совпадают с тем, что покажет панель."""
    db = Database(tmp_path / "q.db")
    load.load_into(db, DATA)
    keys = {c.number: c.key for c in build_snapshot(db.all_signals()).clusters}
    ids = {sc.id: db.save_signal(sc.text, analyze(sc.text, demo=True), user_hash="a" * 64) for sc in SCENARIOS}
    snap = build_snapshot(db.all_signals())
    for sc in SCENARIOS:
        assert snap.cluster_of.get(ids[sc.id]) == sc.network, sc.id
    # ключи сетей не изменились — ИИ-приманка, прогнанная накануне, покажется сразу и после пересылки
    assert {c.number: c.key for c in snap.clusters} == keys
    script = (scenario.SCENARIO_FILE.parent / "SCRIPT.md").read_text(encoding="utf-8")
    for sc in SCENARIOS:
        if sc.network:
            assert f"сети №{sc.network}" in script, sc.id


def test_plan_b_signal_is_marked_and_not_a_student(tmp_path):
    db = Database(tmp_path / "q.db")
    load.load_into(db, DATA)
    seen = live.last_id(build_snapshot(db.all_signals()))
    scenario.simulate(db, 1)
    [arrival] = live.arrivals(build_snapshot(db.all_signals()), seen)
    assert arrival.signal["source"] == "stage" and arrival.cluster.number == 1
    assert arrival.message == "Сигнал (имитация пересылки) прилип к сети №1 — теперь в ней 17 объявлений."
    assert db.unique_students() == 0  # имитация — не студент-датчик
    with pytest.raises(ValueError):
        scenario.simulate(db, 9)


def test_doctor_checks_stage_readiness(tmp_path, monkeypatch, capsys):
    """doctor при DEMO_MODE: сообщения прилипнут к сетям из SCRIPT.md, приманка готова, хвостов репетиции нет."""
    from qalqan import doctor
    from qalqan.sword import bait_sim

    monkeypatch.setattr(doctor, "problems", [])
    bait_dir = tmp_path / "bait"
    db = Database(tmp_path / "q.db")
    doctor.check_stage(db, bait_dir)
    assert "база пустая" in capsys.readouterr().out

    load.load_into(db, DATA)
    doctor.check_stage(db, bait_dir, ai=False)
    out = capsys.readouterr().out
    assert "приманка для сети №1 не прогнана" in out and "приманка для сети №3 не прогнана" in out

    snap = build_snapshot(db.all_signals())
    for n in (1, 3):
        brief = bait_sim.brief_from_cluster(snap, snap.cluster(n))
        bait_sim.save(bait_sim.run_simulation(brief, use_llm=False), bait_dir)
    doctor.check_stage(db, bait_dir, ai=False)
    out = capsys.readouterr().out
    assert "сообщение №1 прилипнет к сети №1, ИИ-приманка для неё готова" in out
    assert "сообщение №2 прилипнет к сети №3, ИИ-приманка для неё готова" in out
    assert "репетиции" not in out and not doctor.problems

    doctor.check_stage(db, bait_dir, ai=True)  # ключ появился, а приманка прогнана без него — заготовка
    out = capsys.readouterr().out
    assert "приманка для неё — заготовленный диалог. Ключ ИИ есть — прогони её заново" in out
    assert not doctor.problems  # предупреждение: с заготовкой показ всё равно пройдёт

    db.save_signal(SCENARIOS[0].text, analyze(SCENARIOS[0].text, demo=True), user_hash="a" * 64)  # проба
    doctor.check_stage(db, bait_dir)
    assert "в базе 1 сигнал с репетиции" in capsys.readouterr().out
    assert not doctor.problems  # предупреждение, а не ошибка

    moved = [sc.model_copy(update={"network": 2}) if sc.id == 1 else sc for sc in SCENARIOS]
    monkeypatch.setattr(scenario, "load_scenarios", lambda: moved)
    doctor.check_stage(db, bait_dir)
    assert "сообщение №1 не прилипнет к сети №2" in capsys.readouterr().out and doctor.problems


def test_cli_lists_and_copies(monkeypatch, capsys):
    assert scenario.main([]) == 0
    out = capsys.readouterr().out
    assert all(sc.text in out for sc in SCENARIOS)

    copied = {}

    def fake_run(cmd, input, env, check):
        copied.update(cmd=cmd, text=input.decode("utf-8"), lang=env["LC_ALL"])

    monkeypatch.setattr(scenario.subprocess, "run", fake_run)
    assert scenario.main(["--copy", "2"]) == 0
    assert copied == {"cmd": ["pbcopy"], "text": SCENARIOS[1].text, "lang": "en_US.UTF-8"}
    assert "скопировано" in capsys.readouterr().out
    assert scenario.main(["--copy", "7"]) == 1


def test_cli_without_clipboard_prints_text(monkeypatch, capsys):
    def no_pbcopy(*args, **kwargs):
        raise FileNotFoundError("pbcopy")

    monkeypatch.setattr(scenario.subprocess, "run", no_pbcopy)
    assert scenario.main(["--copy", "1"]) == 0
    assert SCENARIOS[0].text in capsys.readouterr().out


def test_bait_for_the_stage_is_prepared_by_itself(tmp_path, monkeypatch, capsys):
    """start_mac.sh сам готовит ИИ-приманку для сетей №1 и №3 — и делает только то, чего не хватает."""
    from qalqan import doctor
    from qalqan.sword import bait_sim

    db = Database(tmp_path / "q.db")
    load.load_into(db, DATA)
    bait_dir = tmp_path / "bait"
    calls = []
    real_run = bait_sim.run_simulation

    def fake_run(brief, *, client=None, use_llm=True, on_turn=None):
        calls.append((brief.number, use_llm))
        sim = real_run(brief, use_llm=False)  # в тестах без сети: диалог — заготовка, «ИИ» — только пометка
        if use_llm:
            sim.engine = "llm"
        return sim

    monkeypatch.setattr(bait_sim, "run_simulation", fake_run)

    assert scenario.prepare_bait(db, bait_dir, ai=False, quick=True)  # --stage без ключа: заготовка, мгновенно
    assert calls == [(1, False), (3, False)]
    out = capsys.readouterr().out
    assert "сеть №1: ИИ-приманка готова — заготовленный сценарий" in out and "сеть №3" in out

    assert scenario.prepare_bait(db, bait_dir, ai=True, quick=True)  # --stage: есть — значит, не трогаем и молчим
    assert len(calls) == 2 and capsys.readouterr().out == ""

    assert scenario.prepare_bait(db, bait_dir, ai=True)  # появился ключ: заготовку меняем на диалог ИИ
    assert calls[2:] == [(1, True), (3, True)]
    assert "сеть №3: ИИ-приманка готова — ИИ (Claude)" in capsys.readouterr().out

    assert scenario.prepare_bait(db, bait_dir, ai=True)  # диалог ИИ уже есть — денег второй раз не тратим
    assert len(calls) == 4 and "сеть №1: ИИ-приманка уже готова — ИИ (Claude)" in capsys.readouterr().out

    monkeypatch.setattr(doctor, "problems", [])
    doctor.check_stage(db, bait_dir, ai=True)  # и doctor перед сценой доволен
    assert capsys.readouterr().out.count("ИИ-приманка для неё готова — ИИ (Claude)") == 2


def test_bait_without_working_ai_keeps_prepared_dialog(tmp_path, capsys):
    db = Database(tmp_path / "q.db")
    load.load_into(db, DATA)
    assert scenario.prepare_bait(db, tmp_path / "bait", ai=True)  # ключа в тестах нет — ИИ не ответит
    out = capsys.readouterr().out
    assert "сеть №1: ИИ не ответил (нет ключа ИИ" in out and "сохранён заготовленный диалог" in out


def test_bait_reports_missing_network(tmp_path, capsys):
    assert not scenario.prepare_bait(Database(tmp_path / "q.db"), tmp_path / "bait", ai=False)  # пустая база
    assert "сеть №1 не найдена" in capsys.readouterr().out


def test_cli_prepares_bait(monkeypatch):
    seen = []
    monkeypatch.setattr(scenario, "prepare_bait", lambda **kw: seen.append(kw) or True)
    assert scenario.main(["--bait", "--quick"]) == 0 and scenario.main(["--bait"]) == 0
    assert seen == [{"quick": True}, {"quick": False}]
    monkeypatch.setattr(scenario, "prepare_bait", lambda **kw: False)
    assert scenario.main(["--bait"]) == 1
