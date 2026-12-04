"""Бот целиком, но без Telegram: вместо него фальшивая сессия (tests/fake_telegram.py)."""
import time

import pytest
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendChatAction

from qalqan.analyzer import analyze
from qalqan.bot import texts
from qalqan.bot.main import Shield, build_dispatcher
from qalqan.db import Database, hash_user_id
from qalqan.schema import Analysis
from tests import fake_telegram as tg

SALT = "s" * 32
DROP_RU = "Ищем ребят 18+! Нужна твоя карта Kaspi, через неё будут проходить переводы, тебе 10% от суммы. Пиши в лс @demo_rabota_1, никому не рассказывай."
DROP_KK = "Картаңды бір аптаға жалға бер, күніне 40 000 теңге төлейміз. Ешкімге айтпа. Жаз: @demo_jumys_kz"
MIXED = "Брат, картаң бар ма? Жалға беріп тұршы, неделяға 40 000 береміз. Никому не айтпа."
SAFE = "Требуется продавец-консультант в магазин одежды. График 5/2, зарплата 220 000 тг, официальное оформление."


def make(tmp_path, **shield_kwargs):
    db = Database(tmp_path / "bot.db")
    shield = Shield(db, SALT, **shield_kwargs)
    bot, session = tg.make_bot()
    return build_dispatcher(shield), bot, session, db


def test_start_is_bilingual_with_buttons(tmp_path):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.message_update("/start", lang="kk"))
    [text] = session.sent_texts()
    assert "Сәлем" in text and "Привет" in text and "QALQAN" in text
    assert session.button_texts() == ["🇰🇿 Дропперлік деген не?", "🇷🇺 Что такое дропперство?",
                                      "🇰🇿 Қайда хабарласу керек", "🇷🇺 Куда обращаться"]


def test_help_works_like_start(tmp_path):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.message_update("/help"))
    assert "Привет" in session.sent_texts()[0]


def test_russian_ad_gets_full_answer(tmp_path):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    [answer] = session.sent_texts()
    assert answer.startswith("<b>🔴 Высокий риск</b>")
    for part in ("Признаки:", "Что это значит:", "232-1", "до 7 лет лишения свободы с конфискацией",
                 "Что делать:", "полицию (102)"):
        assert part in answer, part
    assert session.button_texts() == ["ℹ️ Что такое дропперство?", "📞 Куда обращаться", "🔄 Проверить ещё"]
    assert "SendChatAction" in session.kinds()  # пока думает — виден статус «печатает»


def test_kazakh_ad_gets_kazakh_answer(tmp_path):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(DROP_KK, lang="ru"))  # интерфейс русский, а сообщение казахское
    [answer] = session.sent_texts()
    assert answer.startswith("<b>🔴 Жоғары қауіп</b>") and "Белгілері:" in answer and "232-1" in answer
    assert "Что делать" not in answer
    assert session.button_texts() == ["ℹ️ Дропперлік деген не?", "📞 Қайда хабарласу керек", "🔄 Тағы тексеру"]


def test_mixed_language_ad(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(MIXED))
    assert session.sent_texts()[0].startswith("<b>🔴 Жоғары қауіп</b>")
    assert db.recent_signals()[0]["mixed"] is True


def test_safe_ad_is_green(tmp_path):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(SAFE))
    assert session.sent_texts()[0].startswith("<b>🟢 Низкий риск</b>")


def test_forwarded_message_is_checked(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(DROP_RU, forwarded=True))
    assert "🔴" in session.sent_texts()[0] and db.count() == 1


def test_photo_with_caption_is_checked(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(None, caption=DROP_RU, photo=True))
    assert "🔴" in session.sent_texts()[0] and db.count() == 1


def test_photo_without_text_asks_for_text(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(None, photo=True))
    assert "только текст" in session.sent_texts()[0] and db.count() == 0


def test_too_short_message_asks_for_full_text(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update("привет"[:4]))
    assert "слишком короткое" in session.sent_texts()[0] and db.count() == 0
    session.requests.clear()
    tg.feed(dp, bot, tg.message_update("Сәлем", lang="kk"))
    assert "тым қысқа" in session.sent_texts()[0]


def test_group_chats_are_ignored(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(DROP_RU, chat_type="supergroup"))
    tg.feed(dp, bot, tg.message_update("/start", chat_type="group"))
    assert session.requests == [] and db.count() == 0


def test_unknown_command_is_not_analyzed(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update("/сдай_карту_в_аренду"))
    assert session.requests == [] and db.count() == 0


# ---------------- кнопки ----------------
@pytest.mark.parametrize("data,expected", [
    ("about:ru", "Дроппер — человек, через чью карту"),
    ("about:kk", "Дроппер — алаяқтар ұрланған ақшаны"),
    ("where:ru", "Полиция — 102"),
    ("where:kk", "Полиция — 102"),
    ("again:ru", "Присылай следующее"),
    ("again:kk", "Келесі хабарламаны"),
])
def test_buttons(tmp_path, data, expected):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.callback_update(data))
    assert any(isinstance(r, AnswerCallbackQuery) for r in session.requests)  # убрали «часики» на кнопке
    assert expected in session.sent_texts()[0]


def test_about_button_has_no_about_button(tmp_path):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.callback_update("about:ru"))
    assert session.button_texts() == ["📞 Куда обращаться", "🔄 Проверить ещё"]


def test_garbage_callback_is_ignored(tmp_path):
    dp, bot, session, _ = make(tmp_path)
    tg.feed(dp, bot, tg.callback_update("hack:../../etc"))
    assert session.sent_texts() == []


# ---------------- сохранение и приватность ----------------
def test_check_is_saved_as_signal(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(DROP_RU, user_id=777000111))
    [row] = db.recent_signals()
    assert row["text"] == DROP_RU and row["risk"] == "high" and row["source"] == "shield"
    assert row["user_hash"] == hash_user_id(777000111, SALT)
    assert [c["value"] for c in row["contacts"]] == ["@demo_rabota_1"]


def test_database_has_no_personal_data(tmp_path):
    dp, bot, session, db = make(tmp_path)
    tg.feed(dp, bot, tg.message_update(DROP_RU, user_id=777000111))
    tg.feed(dp, bot, tg.message_update(DROP_KK, user_id=777000222))
    dump = db.raw_dump()
    for secret in ("777000111", "777000222", "Тестовый Студент", "test_student", SALT):
        assert secret not in dump, f"в базе нашлось {secret!r}"
    assert hash_user_id(777000111, SALT) in dump  # а хэш — есть


def test_no_text_in_logs(tmp_path, caplog):
    dp, bot, session, _ = make(tmp_path)
    with caplog.at_level("DEBUG"):
        tg.feed(dp, bot, tg.message_update(DROP_RU))
    assert "Kaspi" not in caplog.text and "demo_rabota_1" not in caplog.text and "424242" not in caplog.text


def test_shield_refuses_to_work_without_salt(tmp_path):
    from qalqan.db import PrivacyError
    with pytest.raises(PrivacyError):
        Shield(Database(tmp_path / "x.db"), "")


# ---------------- устойчивость ----------------
def test_database_failure_does_not_break_reply(tmp_path):
    dp, bot, session, db = make(tmp_path)
    db.save_signal = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("диск полон"))
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    assert "🔴" in session.sent_texts()[0]


def slow_analyze(delay):
    def fn(text, use_llm=True):
        if use_llm:
            time.sleep(delay)
        return analyze(text, use_llm=False)
    return fn


def test_slow_ai_shows_placeholder_then_edits_it(tmp_path):
    dp, bot, session, _ = make(tmp_path, analyze_fn=slow_analyze(0.4), placeholder_after=0.1)
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    texts_sent = session.sent_texts()
    assert texts_sent[0] == "⏳ Проверяю…" and "🔴" in texts_sent[1]
    assert session.kinds().count("SendMessage") == 1 and session.kinds().count("EditMessageText") == 1


def test_fast_answer_has_no_placeholder(tmp_path):
    dp, bot, session, _ = make(tmp_path, analyze_fn=slow_analyze(0), placeholder_after=1)
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    assert len(session.sent_texts()) == 1 and "Проверяю" not in session.sent_texts()[0]


def test_placeholder_is_in_users_language(tmp_path):
    dp, bot, session, _ = make(tmp_path, analyze_fn=slow_analyze(0.3), placeholder_after=0.05)
    tg.feed(dp, bot, tg.message_update(DROP_KK, lang="kk"))
    assert session.sent_texts()[0] == "⏳ Тексеріп жатырмын…"


def test_ai_hanging_forever_falls_back_to_rules(tmp_path):
    dp, bot, session, db = make(tmp_path, analyze_fn=slow_analyze(2), placeholder_after=0.05, deadline=0.2)
    started = time.perf_counter()
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    # ответ студенту ушёл вскоре после дедлайна 0.2 с, а не через 2 с, когда «проснулся» бы зависший ИИ
    # (сам тест дольше — asyncio.run на выходе дожидается зависшего потока; в живом боте этого нет)
    assert session.stamps[-1] - started < 1.0
    assert "🔴" in session.sent_texts()[-1] and db.count() == 1


def test_analyzer_crash_falls_back_to_rules(tmp_path):
    def broken(text, use_llm=True):
        if use_llm:
            raise RuntimeError("баг в анализаторе")
        return analyze(text, use_llm=False)
    dp, bot, session, _ = make(tmp_path, analyze_fn=broken)
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    assert "🔴" in session.sent_texts()[0]


def test_total_failure_still_answers_with_police_number(tmp_path):
    def broken(text, use_llm=True):
        raise RuntimeError("всё сломалось")
    dp, bot, session, _ = make(tmp_path, analyze_fn=broken)
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    assert "102" in session.sent_texts()[0] and "Что-то пошло не так" in session.sent_texts()[0]


def test_rules_engine_is_disclosed_to_student(tmp_path):
    dp, bot, session, _ = make(tmp_path)  # в тестах ИИ недоступен — отвечают правила
    tg.feed(dp, bot, tg.message_update(DROP_RU))
    assert "Проверено по правилам, без ИИ" in session.sent_texts()[0]


# ---------------- оформление ----------------
def test_html_in_ai_answer_is_escaped():
    a = Analysis(risk="high", score=90, language="ru", category="drop_recruitment",
                 signs=["<b>инъекция</b> & <a href='x'>"], explanation="<script>alert(1)</script>",
                 legal_note_key="drop_232_1", actions=["нажми <i>сюда</i>"], engine="llm")
    out = texts.render_result(a)
    assert "<script>" not in out and "&lt;script&gt;" in out and "<a href" not in out and "<i>сюда" not in out
    assert out.count("<b>") == out.count("</b>")  # наша разметка не сломана


def test_longest_answer_fits_telegram_limit():
    a = analyze(DROP_RU + " " + DROP_KK, use_llm=False)
    assert len(texts.render_result(a)) < 4096


# ---------------- DEMO_MODE (этап 6) ----------------
def test_demo_mode_answers_scenario_instantly(tmp_path):
    from functools import partial

    from qalqan.demo import scenario

    sc = scenario.load_scenarios()[0]
    dp, bot, session, db = make(tmp_path, analyze_fn=partial(analyze, demo=True), placeholder_after=0.5)
    started = time.perf_counter()
    tg.feed(dp, bot, tg.message_update(sc.text, forwarded=True))
    assert time.perf_counter() - started < 0.5  # без «Проверяю…» и без ожидания ИИ
    [answer] = session.sent_texts()
    assert answer.startswith("<b>🔴 Высокий риск</b> — 97/100")
    assert "Это вербовка в дропперы." in answer and "232-1" in answer  # закон — как всегда, из legal.yaml
    assert "без ИИ" not in answer and "EditMessageText" not in session.kinds()
    [saved] = db.recent_signals()
    assert saved["engine"] == "demo" and saved["user_hash"]  # обычный сигнал от студента


def test_demo_mode_kazakh_scenario(tmp_path):
    from functools import partial

    from qalqan.demo import scenario

    sc = scenario.load_scenarios()[1]
    dp, bot, session, _ = make(tmp_path, analyze_fn=partial(analyze, demo=True))
    tg.feed(dp, bot, tg.message_update(sc.text, lang="ru"))
    answer = session.sent_texts()[0]
    assert answer.startswith("<b>🔴 Жоғары қауіп</b>") and "Бұл — дропперлікке тарту." in answer


# ---------------- Сцена с ИИ (этап 7) ----------------
def test_demo_mode_with_ai_key_answers_with_live_ai(tmp_path):
    """Ключ есть — на сценарное сообщение на сцене отвечает настоящий ИИ, а не заготовка."""
    from functools import partial

    from qalqan.demo import scenario
    from tests.test_llm import GOOD_ANSWER, FakeAPI

    sc = scenario.load_scenarios()[0]
    api = FakeAPI(GOOD_ANSWER)
    dp, bot, session, db = make(tmp_path, analyze_fn=partial(analyze, demo=True, client=api.client()))
    tg.feed(dp, bot, tg.message_update(sc.text, forwarded=True))
    answer = session.sent_texts()[-1]
    assert GOOD_ANSWER["explanation"] in answer and "232-1" in answer and "без ИИ" not in answer
    assert len(api.requests) == 1 and db.recent_signals()[0]["engine"] == "llm"


def test_demo_mode_ai_hanging_gives_prepared_answer_not_rules(tmp_path):
    """ИИ завис на сцене — через дедлайн студент получает заготовку (проверенный текст), а не правила."""
    from qalqan.demo import scenario

    sc = scenario.load_scenarios()[0]

    def hanging_ai(text, use_llm=True):
        if use_llm:
            time.sleep(2)  # «ИИ думает» дольше дедлайна
        return analyze(text, use_llm=use_llm, demo=True)

    dp, bot, session, db = make(tmp_path, analyze_fn=hanging_ai, placeholder_after=0.05, deadline=0.2)
    started = time.perf_counter()
    tg.feed(dp, bot, tg.message_update(sc.text, forwarded=True))
    assert session.stamps[-1] - started < 1.0
    answer = session.sent_texts()[-1]
    assert answer.startswith("<b>🔴 Высокий риск</b> — 97/100") and "без ИИ" not in answer
    assert db.recent_signals()[0]["engine"] == "demo"
