"""ИИ-приманка (СИМУЛЯЦИЯ): без интернета работает заготовка, ИИ вызывается правильно, реальных данных нет."""
import dataclasses
import json

import anthropic
import httpx2
import pytest

from qalqan.analyzer import llm
from qalqan.config import settings
from qalqan.sword import bait_sim
from qalqan.sword.bait_sim import ClusterBrief, collect_evidence, run_simulation, sanitize, scripted_dialogue

BRIEF = ClusterBrief(
    number=3, key="abc123def456", caption="Сеть №3: 14 объявлений, 3 контакта", category="drop_recruitment",
    ads=("Шұғыл! Картаңды жалға бер, күніне 15 000 теңге. Тел: +7 000 000 00 23",
         "Нужна карта на неделю, плачу 15 000 тг в день. Пиши @demo_jumys_kz"),
    contacts=("@demo_jumys_kz", "+70000000023", "+70000000022"),
)


@pytest.fixture
def ai_settings(monkeypatch):
    """Ключ есть (фальшивый), у студента-приманки своя модель — проверим, что роли идут в нужные модели."""
    fake = dataclasses.replace(settings, anthropic_api_key="sk-ant-test", bait_model="claude-test-bait")
    monkeypatch.setattr(bait_sim, "settings", fake)
    return fake


class FakeAPI:
    """Фальшивый сервер Anthropic: отвечает репликами по очереди и запоминает запросы."""

    def __init__(self, replies=None, *, stop_reason="end_turn", error=None):
        self.replies = list(replies or [])
        self.requests = []
        self.stop_reason, self.error = stop_reason, error

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.error:
            raise self.error
        text = self.replies[len(self.requests) - 1] if len(self.requests) <= len(self.replies) else "Ок."
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": text}],
            "stop_reason": self.stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 10},
        })

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="sk-ant-test", max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self.handler)),
        )


REPLIES = [
    "Вербовщик: Привет! Да, актуально. За неделю выйдет 100 000 тг, делать ничего не надо.",
    "А что именно нужно сделать с картой?",
    "**Вербовщик:** «Просто передай карту и скинь код из SMS. Твой процент — 10%.»",
    "А кто будет со мной на связи?",
    "Пиши куратору @demo_kurator_9 или звони +7 701 555 44 33. Никому не рассказывай.",
]


# ---------------- защита от реальных данных ----------------
@pytest.mark.parametrize("raw, expected", [
    ("Звони +7 701 123 45 67 или +7 000 000 07 03", "Звони [скрыто] или +7 000 000 07 03"),
    ("Пиши @ivan_petrov или @demo_kurator_3", "Пиши [скрыто] или @demo_kurator_3"),
    ("Канал t.me/realchannel и t.me/demo_x", "Канал [скрыто] и t.me/demo_x"),
    ("Сайт https://kaspi.kz/pay и vyplata-1.example/card", "Сайт [скрыто] и vyplata-1.example/card"),
    ("Заходи на halyk-bonus.kz/login", "Заходи на [скрыто]"),
    ("wa.me/77011234567 и wa.me/70000000703", "[скрыто] и wa.me/70000000703"),
    ("Почта mail@gmail.com и x@bank.example", "Почта [скрыто] и x@bank.example"),
    ("Карта 4400 1234 5678 9012, ИИН 990101300123", "Карта [номер карты скрыт], ИИН [ИИН скрыт]"),
])
def test_sanitize_keeps_only_fake_contacts(raw, expected):
    assert sanitize(raw) == expected


def test_clean_reply_strips_role_prefix_quotes_and_length():
    assert bait_sim._clean_reply("**Вербовщик:** «Привет! Пиши @demo_x»") == "Привет! Пиши @demo_x"
    assert bait_sim._clean_reply("Студент-приманка: А сколько?") == "А сколько?"
    long = bait_sim._clean_reply("Предложение номер один. " * 40)
    assert len(long) <= bait_sim.MAX_REPLY_CHARS and long.endswith(".")


# ---------------- заготовка (без интернета) ----------------
@pytest.mark.parametrize("category", ["drop_recruitment", "phishing", "fake_job", "other"])
def test_scripted_dialogue_for_every_scheme(category):
    brief = dataclasses.replace(BRIEF, category=category)
    turns = scripted_dialogue(brief)
    assert [t["role"] for t in turns] == ["bait", "recruiter"] * 3
    text = " ".join(t["text"] for t in turns)
    assert "{" not in text and "[скрыто]" not in text
    assert "@demo_kurator_3" in text and "+7 000 000 07 03" in text

    evidence = collect_evidence(turns, brief)
    new = {c["value"] for c in evidence["contacts"] if c["new"]}
    assert {"@demo_kurator_3", "+70000000703"} <= new
    assert evidence["summary"].startswith("Вербовщик подтвердил схему")
    assert "Новые контакты для проверки" in evidence["summary"]


def test_script_uses_amounts_from_the_network_ads():
    text = " ".join(t["text"] for t in scripted_dialogue(BRIEF))
    assert "15 000 теңге" in text or "15 000 тг" in text


def test_without_key_shows_script(monkeypatch):
    monkeypatch.setattr(bait_sim, "settings", dataclasses.replace(settings, anthropic_api_key=""))
    sim = run_simulation(BRIEF)
    assert sim.engine == "script" and "нет ключа" in sim.note
    assert sim.evidence["contacts"] and sim.created_at


def test_llm_switched_off_shows_script():
    sim = run_simulation(BRIEF, client=FakeAPI(REPLIES).client(), use_llm=False)
    assert sim.engine == "script" and sim.note == "ИИ выключен"


# ---------------- ИИ (через фальшивый сервер) ----------------
def test_llm_dialogue_and_requests(ai_settings):
    api, seen = FakeAPI(REPLIES), []
    sim = run_simulation(BRIEF, client=api.client(), on_turn=seen.append)

    assert sim.engine == "llm" and sim.note == ""
    assert sim.models == {"recruiter": ai_settings.anthropic_model, "bait": "claude-test-bait"}
    assert [t["role"] for t in sim.turns] == ["bait", "recruiter", "bait", "recruiter", "bait", "recruiter"]
    assert seen == sim.turns  # реплики показываются по мере появления
    assert sim.turns[1]["text"].startswith("Привет!")  # «Вербовщик:» срезано
    assert sim.turns[3]["text"] == "Просто передай карту и скинь код из SMS. Твой процент — 10%."
    assert "[скрыто]" in sim.turns[5]["text"] and "701" not in sim.turns[5]["text"]  # похожий на настоящий номер

    assert len(api.requests) == bait_sim.LLM_REPLIES
    bodies = [json.loads(r.content) for r in api.requests]
    assert [b["model"] for b in bodies] == [ai_settings.anthropic_model, "claude-test-bait"] * 2 + [
        ai_settings.anthropic_model]
    for request, body in zip(api.requests, bodies):
        assert body["output_config"] == {"effort": "low"}
        assert body["fallbacks"] == "default"
        assert "server-side-fallback-2026-07-01" in request.headers["anthropic-beta"]
        assert "СИМУЛЯЦИЯ" not in body["system"] and "учебная симуляция" in body["system"]
    assert BRIEF.ads[1] in bodies[0]["system"]  # вербовщик играет по объявлениям сети
    assert "студента-приманки" in bodies[1]["messages"][0]["content"]
    assert "Никогда не отправляй данные" in bodies[1]["system"]

    ev = sim.evidence
    assert [c["value"] for c in ev["contacts"] if c["new"]] == ["@demo_kurator_9"]
    assert "100 000 тг" in ev["amounts"] and "10%" in ev["amounts"]


def test_refusal_falls_back_to_script(ai_settings):
    sim = run_simulation(BRIEF, client=FakeAPI(REPLIES, stop_reason="refusal").client())
    assert sim.engine == "script" and "отказалась" in sim.note
    assert sim.turns == scripted_dialogue(BRIEF)


def test_cut_answer_falls_back_to_script(ai_settings):
    sim = run_simulation(BRIEF, client=FakeAPI(REPLIES, stop_reason="max_tokens").client())
    assert sim.engine == "script" and "обрезан" in sim.note


def test_no_internet_falls_back_and_skips_ai_for_a_while(ai_settings):
    api = FakeAPI(error=httpx2.ConnectError("offline"))
    sim = run_simulation(BRIEF, client=api.client())
    assert sim.engine == "script" and "нет связи" in sim.note
    assert llm.circuit_open()  # следующие попытки сразу идут в заготовку, без ожидания
    again = run_simulation(BRIEF, client=FakeAPI(REPLIES).client())
    assert again.engine == "script" and "пропускается" in again.note


def test_empty_reply_falls_back(ai_settings):
    sim = run_simulation(BRIEF, client=FakeAPI(["   "] * 5).client())
    assert sim.engine == "script" and "пустую" in sim.note


# ---------------- сохранение последней симуляции ----------------
def test_save_and_load(tmp_path):
    sim = run_simulation(BRIEF, use_llm=False)
    path = bait_sim.save(sim, tmp_path)
    assert path.name == f"{BRIEF.key}.json"
    assert bait_sim.load(BRIEF.key, tmp_path) == sim
    assert bait_sim.load("missing", tmp_path) is None
    (tmp_path / "broken.json").write_text("{not json", encoding="utf-8")
    assert bait_sim.load("broken", tmp_path) is None
