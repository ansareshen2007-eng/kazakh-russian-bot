"""ИИ-анализатор: проверяем без интернета — вместо API подставляем фальшивый сервер."""
import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from qalqan.analyzer import analyze, llm
from qalqan.config import settings

DROP_TEXT = "Сдай карту в аренду, 50 000 тг в день. Пиши @demo_rabota_kz_1, +7 000 000 02 12"

GOOD_ANSWER = {
    "risk": "high", "score": 93, "language": "ru", "category": "drop_recruitment",
    "signs": ["Просят сдать карту в аренду"],
    "explanation": "Это вербовка в дропперы. Через твою карту пойдут чужие деньги.",
    "legal_note_key": "drop_232_1",
    "actions": ["Не передавай карту", "Сохрани скриншот"],
}


class FakeAPI:
    """Фальшивый сервер Anthropic: запоминает запросы и отдаёт заготовленный ответ."""

    def __init__(self, answer=None, *, status=200, stop_reason="end_turn", raw_text=None, error=None,
                 error_type="api_error", message="boom", details=None):
        self.requests = []
        self.answer, self.status, self.stop_reason, self.raw_text, self.error = answer, status, stop_reason, raw_text, error
        self.error_body = {"type": error_type, "message": message, **({"details": details} if details else {})}

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if self.error:
            raise self.error
        if self.status != 200:
            return httpx2.Response(self.status, json={"type": "error", "error": self.error_body})
        text = self.raw_text if self.raw_text is not None else json.dumps(self.answer, ensure_ascii=False)
        return httpx2.Response(200, json={
            "id": "msg_test", "type": "message", "role": "assistant", "model": settings.anthropic_model,
            "content": [{"type": "thinking", "thinking": "", "signature": "sig"}, {"type": "text", "text": text}],
            "stop_reason": self.stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 10},
        })

    def client(self) -> anthropic.Anthropic:
        return anthropic.Anthropic(
            api_key="sk-ant-test", max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self.handler)),
        )


def test_llm_success_and_request_shape():
    api = FakeAPI(GOOD_ANSWER)
    r = analyze(DROP_TEXT, client=api.client())

    assert r.engine == "llm" and r.note is None
    assert r.risk == "high" and r.category == "drop_recruitment" and r.legal_note_key == "drop_232_1"
    assert [c.value for c in r.contacts] == ["@demo_rabota_kz_1", "+70000000212"]  # контакты достаёт код, не ИИ

    req = api.requests[0]
    body = json.loads(req.content)
    assert body["model"] == settings.anthropic_model
    assert body["output_config"]["effort"] == "low"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert set(body["output_config"]["format"]["schema"]["properties"]["legal_note_key"]["enum"]) == {
        "drop_232_1", "phishing", "fake_job", "safe"}
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in req.headers["anthropic-beta"]
    assert "<message>" in body["messages"][0]["content"]
    [system] = body["system"]
    assert "## Примеры" in system["text"]
    # кэш — на неизменном промте, а не на всём запросе: иначе метка встанет после текста студента и не прочитается
    assert system["cache_control"] == {"type": "ephemeral", "ttl": "1h"} and "cache_control" not in body


def test_llm_legal_claims_are_removed():
    answer = dict(GOOD_ANSWER,
                  explanation="Это вербовка в дропперы. По ст. 232-1 УК РК грозит до 10 лет.",
                  actions=["Не передавай карту", "Помни, что за это штраф"])
    r = analyze(DROP_TEXT, client=FakeAPI(answer).client())
    assert r.engine == "llm"
    assert r.explanation == "Это вербовка в дропперы."
    assert r.actions == ["Не передавай карту"]


def test_llm_score_matches_risk():
    r = analyze(DROP_TEXT, client=FakeAPI(dict(GOOD_ANSWER, score=40)).client())
    assert r.risk == "high" and r.score == 60


@pytest.mark.parametrize("api,reason", [
    (FakeAPI(raw_text='{"risk": "high", "score": 150}'), "не прошёл проверку"),
    (FakeAPI(dict(GOOD_ANSWER, legal_note_key="article_190")), "не прошёл проверку"),
    (FakeAPI(GOOD_ANSWER, stop_reason="refusal"), "отказалась"),
    (FakeAPI(GOOD_ANSWER, stop_reason="max_tokens"), "обрезан"),
    (FakeAPI(status=500), "перегружен или недоступен (500)"),
])
def test_llm_failures_fall_back_to_rules(api, reason):
    r = analyze(DROP_TEXT, client=api.client())
    assert r.engine == "rules"
    assert reason in r.note
    assert r.category == "drop_recruitment" and r.risk == "high"  # правила всё равно поймали


@pytest.mark.parametrize("api,reason", [
    (FakeAPI(status=401, error_type="authentication_error"), "ключ ИИ неверный"),
    (FakeAPI(status=402, error_type="billing_error", message="Your credit balance is too low to access the Anthropic API."),
     "на балансе Anthropic нет денег"),
    (FakeAPI(status=400, error_type="invalid_request_error",  # так эта ошибка выглядела раньше
             message="Your credit balance is too low to access the Anthropic API."), "на балансе Anthropic нет денег"),
    (FakeAPI(status=403, error_type="permission_error"), "доступ запрещён"),
    (FakeAPI(status=404, error_type="not_found_error"), "не найдена"),
    (FakeAPI(status=429, error_type="rate_limit_error"), "слишком много запросов"),
    (FakeAPI(status=429, error_type="rate_limit_error", details={"error_code": "enforced_spend_limit_reached"}),
     "лимит расходов"),
    (FakeAPI(status=529, error_type="overloaded_error"), "перегружен"),
    (FakeAPI(status=400, error_type="invalid_request_error", message="fallbacks: unknown beta"),
     "ИИ отклонил запрос (400): fallbacks: unknown beta"),
])
def test_api_errors_are_explained_in_plain_words(api, reason):
    """Автор читает это в doctor и в окне бота: из причины должно быть понятно, что делать."""
    r = analyze(DROP_TEXT, client=api.client())
    assert r.engine == "rules" and reason in r.note
    assert "sk-ant" not in r.note  # ключ в тексты не попадает


def test_no_internet_falls_back_and_skips_ai_for_a_while():
    api = FakeAPI(error=httpx2.ConnectError("нет сети"))
    first = analyze(DROP_TEXT, client=api.client())
    second = analyze(DROP_TEXT, client=api.client())
    assert first.engine == second.engine == "rules"
    assert "нет связи" in first.note
    assert "временно" in second.note
    assert len(api.requests) == 1  # второй раз ИИ даже не дёргали — ответ мгновенный


def test_no_key_falls_back():
    r = analyze(DROP_TEXT)  # get_client() в тестах заблокирован — как будто ключа нет
    assert r.engine == "rules" and "нет доступа" in r.note


def test_rules_only_mode():
    r = analyze(DROP_TEXT, use_llm=False)
    assert r.engine == "rules" and r.note == "ИИ выключен"


def test_empty_text():
    r = analyze("   ")
    assert r.risk == "low" and r.note == "пустое сообщение"


def test_prompt_has_few_shot_in_both_languages():
    assert 4 <= len(llm.FEW_SHOT) <= 6
    assert {ans["language"] for _, ans in llm.FEW_SHOT} == {"ru", "kk"}
    assert llm.SYSTEM_PROMPT.count("<example>") == len(llm.FEW_SHOT)


def test_missing_key_reason_is_clear():
    # Клиент-заглушка ведёт себя как SDK без ключа. В сеть не ходит, даже если ключ есть в .env.
    def parse(**kwargs):
        raise TypeError("Could not resolve authentication method. Expected one of api_key, auth_token")

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    r = analyze(DROP_TEXT, client=client)
    assert r.engine == "rules" and "нет ключа" in r.note


def test_wrong_key_reason_is_clear():
    r = analyze(DROP_TEXT, client=FakeAPI(status=401).client())
    assert r.engine == "rules" and "ключ ИИ неверный" in r.note


def test_prompt_explains_mixed_language():
    assert "Смешанный язык" in llm.SYSTEM_PROMPT
    mixed_examples = [t for t, _ in llm.FEW_SHOT if "картаң" in t and "никому" in t]
    assert mixed_examples, "нужен хотя бы один смешанный пример"


def test_mixed_flag_is_set_by_code():
    r = analyze("Брат, картаң бар ма? Жалға беріп тұршы, никому не айтпа", use_llm=False)
    assert r.mixed_language is True
    assert analyze("Сдай карту в аренду", use_llm=False).mixed_language is False
