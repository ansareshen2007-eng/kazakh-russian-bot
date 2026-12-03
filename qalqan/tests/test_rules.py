"""Запасной анализатор должен ловить очевидные случаи и не пугать обычными вакансиями."""
import pytest

from qalqan.analyzer.rules import analyze_rules, detect_language
from qalqan.schema import risk_from_score
from qalqan.analyzer.samples import CASES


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


from qalqan.analyzer.samples import FALSE_ALARM_CASES  # noqa: E402


@pytest.mark.parametrize("text,lang", FALSE_ALARM_CASES)
def test_no_false_alarm(text, lang):
    r = analyze_rules(text)
    assert r.risk == "low", f"ложная тревога: {r.score} {r.signs}"
    assert r.category == "safe"
    assert r.language == lang


def test_only_card_phrase():
    r = analyze_rules("Нужна только твоя карта Kaspi, остальное сделаем сами")
    assert r.category == "drop_recruitment" and r.risk == "high"


# ---------- смешанный язык (шала-казахский) ----------
from qalqan.analyzer.rules import language_profile  # noqa: E402
from qalqan.analyzer.samples import MIXED_CASES  # noqa: E402


@pytest.mark.parametrize("case_id,text,category,risk,lang,mixed", MIXED_CASES, ids=[c[0] for c in MIXED_CASES])
def test_mixed_language(case_id, text, category, risk, lang, mixed):
    r = analyze_rules(text)
    assert r.category == category, f"{case_id}: категория {r.category}, признаки: {r.signs}"
    assert r.risk == risk, f"{case_id}: риск {r.risk} (score {r.score}), признаки: {r.signs}"
    assert language_profile(text) == (lang, mixed)


@pytest.mark.parametrize("case_id,text,category,risk,lang", CASES, ids=[c[0] for c in CASES])
def test_pure_russian_is_not_mixed(case_id, text, category, risk, lang):
    if lang == "ru":
        assert language_profile(text) == ("ru", False)


def test_kazakh_without_kazakh_letters_same_result():
    with_letters = analyze_rules("Картаңды жалға бер, күніне 20 000 теңге, ешкімге айтпа")
    without = analyze_rules("Картанды жалга бер, кунине 20 000 тенге, ешкимге айтпа")
    assert (with_letters.category, with_letters.risk) == (without.category, without.risk) == ("drop_recruitment", "high")
    assert with_letters.language == without.language == "kk"


def test_promocode_is_not_sms_code():
    assert analyze_rules("Скидка 10%, промокод отправим в чате магазина").risk == "low"


@pytest.mark.parametrize("case_id,text,category,risk,lang", CASES, ids=[c[0] for c in CASES])
def test_pure_kazakh_is_not_mixed(case_id, text, category, risk, lang):
    if lang == "kk":
        assert language_profile(text) == ("kk", False)


# Фразы, которые правила научились ловить на этапе 3 (демо-датасет показал пропуски)
NEW_PHRASES = [
    ("Жастарға жеңіл ақша: картаңа түскен ақшаны басқа шотқа аударасың, пайызы 5%.", "drop_recruitment", "high"),
    ("Принимаешь переводы на свою карту и перекидываешь на другие карты, 5% твои.", "drop_recruitment", "high"),
    ("Я оформил карту на себя, отдал куратору и получил 40 000 тг.", "drop_recruitment", "high"),
    ("Оформляешь карты на свои данные и передаёшь нам, за каждую 30 000 тг.", "drop_recruitment", "high"),
    ("Өз атыңа карта ашып, бізге бер — бірден 50 000 теңге.", "drop_recruitment", "high"),
    ("Студентам — государственная выплата 50 000 тг. Продиктуйте код из SMS оператору.", "phishing", "high"),
    # этап 5: казахское «нужна твоя карта»
    ("Картаң керек, күніне 25 000 тг. Жаз @demo_x", "drop_recruitment", "high"),
    ("Картаңыз керек бір аптаға, 20 000 теңге береміз.", "drop_recruitment", "high"),
    ("Сенің шотың бізге қажет, айына 100 000 теңге.", "drop_recruitment", "high"),
]


@pytest.mark.parametrize("text,category,risk", NEW_PHRASES)
def test_new_phrases(text, category, risk):
    r = analyze_rules(text)
    assert (r.category, r.risk) == (category, risk), f"score {r.score}, признаки: {r.signs}"


@pytest.mark.parametrize("text", [
    "Курьер на своём велосипеде, выплаты на карту раз в неделю.",
    "Банк выдаст зарплатную карту, оформление официальное, документы передаём в бухгалтерию.",
    "Жалақы картаға аударылады, ресми рәсімдеу, бізге түйіндеме жіберіңіз.",
    "Оплата переводом на карту после каждой смены.",
    "Жұмысқа карта керек, жалақы картаға түседі.",
    "Жалақы картаңа аптасына бір рет түседі.",
])
def test_new_phrases_do_not_scare_honest_ads(text):
    assert analyze_rules(text).risk == "low", analyze_rules(text).signs
