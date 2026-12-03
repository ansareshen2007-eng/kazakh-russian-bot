"""Запасной анализатор должен ловить очевидные случаи и не пугать обычными вакансиями."""
import pytest

from qalqan.analyzer.rules import analyze_rules, detect_language
from qalqan.schema import risk_from_score
from tests.cases import CASES


@pytest.mark.parametrize("case_id,text,category,risk,lang", CASES, ids=[c[0] for c in CASES])
def test_rules_case(case_id, text, category, risk, lang):
    r = analyze_rules(text)
    assert r.category == category, f"{case_id}: категория {r.category}, признаки: {r.signs}"
    assert r.risk == risk, f"{case_id}: риск {r.risk} (score {r.score}), признаки: {r.signs}"
    assert r.language == lang


def test_enough_cases():
    assert len(CASES) >= 15
    assert {c[4] for c in CASES} == {"ru", "kk"}


@pytest.mark.parametrize("case_id,text,category,risk,lang", CASES, ids=[c[0] for c in CASES])
def test_result_is_consistent(case_id, text, category, risk, lang):
    r = analyze_rules(text)
    assert 0 <= r.score <= 100
    assert r.risk == risk_from_score(r.score)
    assert r.actions, "всегда должны быть шаги для студента"
    if r.category != "safe":
        assert r.signs, "если риск есть — должны быть признаки"


def test_drop_case_gets_232_note():
    r = analyze_rules("Сдай карту в аренду, 50 000 тг в день")
    assert r.legal_note_key == "drop_232_1"


def test_language_detection():
    assert detect_language("Картаңды жалға бер") == "kk"
    assert detect_language("Сдай карту в аренду") == "ru"
    assert detect_language("") == "ru"


from tests.cases import FALSE_ALARM_CASES  # noqa: E402


@pytest.mark.parametrize("text,lang", FALSE_ALARM_CASES)
def test_no_false_alarm(text, lang):
    r = analyze_rules(text)
    assert r.risk == "low", f"ложная тревога: {r.score} {r.signs}"
    assert r.category == "safe"
    assert r.language == lang


def test_only_card_phrase():
    r = analyze_rules("Нужна только твоя карта Kaspi, остальное сделаем сами")
    assert r.category == "drop_recruitment" and r.risk == "high"
