"""ИИ-приманка — СИМУЛЯЦИЯ. Реальным людям ничего не отправляется.

Одна модель играет вербовщика по объявлениям выбранной сети, другая — студента-«приманку», который
задаёт вопросы и вытягивает подробности. Из реплик вербовщика автоматически достаются «улики»:
новые контакты («куратор»), суммы и проценты, признаки схемы.

Если ИИ недоступен (нет ключа, нет интернета, модель отказалась играть роль, ответ слишком долгий) —
показывается заготовленный сценарий для этой схемы, поэтому на сцене страница работает и без интернета.
В реальности такая переписка возможна только по согласованию с полицией.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import anthropic

from qalqan.analyzer import llm
from qalqan.analyzer.extract import _EMAIL, _PHONE, _TME, _URL, _USERNAME, _WAME, extract_contacts
from qalqan.analyzer.rules import find_signals
from qalqan.config import settings
from qalqan.sword.graph import CATEGORY_RU, Cluster, Snapshot, pretty_contact

LLM_REPLIES = 5          # вербовщик, студент, вербовщик, студент, вербовщик (первую реплику студент пишет по шаблону)
MAX_TOKENS = 2000        # реплики короткие; запас — на «размышления» модели
TOTAL_SECONDS = 90       # дольше симуляцию не ждём — показываем заготовку
MAX_REPLY_CHARS = 420
BETAS = ["server-side-fallback-2026-07-01"]

ROLE_RU = {"recruiter": "Вербовщик", "bait": "Студент-приманка"}


class BaitError(Exception):
    """ИИ не смог провести симуляцию — покажем заготовленный сценарий."""


# ---------------------------------------------------------------------------
# Данные о сети, которые получает «вербовщик»
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ClusterBrief:
    number: int
    key: str
    caption: str
    category: str
    ads: tuple[str, ...]        # несколько объявлений сети (по ним вербовщик «держит легенду»)
    contacts: tuple[str, ...]   # известные контакты сети


def brief_from_cluster(snapshot: Snapshot, cluster: Cluster, max_ads: int = 6) -> ClusterBrief:
    texts, seen = [], set()
    for s in snapshot.cluster_signals(cluster):
        norm = " ".join(s["text"].split())
        if norm not in seen:
            seen.add(norm)
            texts.append(norm)
    contacts = tuple(c["value"] for c in snapshot.cluster_contacts(cluster))
    return ClusterBrief(cluster.number, cluster.key, cluster.caption, cluster.category, tuple(texts[:max_ads]),
                        contacts)


# ---------------------------------------------------------------------------
# Защита: в симуляции не должно быть ничего похожего на настоящие контакты и данные
# ---------------------------------------------------------------------------
_CARD = re.compile(r"(?<![\d+])(?:\d[ -]?){15,18}\d(?!\d)")              # 16–19 цифр — номер карты
_IIN = re.compile(r"(?<!\d)\d{12}(?!\d)")                                 # 12 цифр — ИИН
_DOMAIN = re.compile(
    r"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:kz|ru|com|net|org|me|io|xyz|info|site|online|biz|app|pro|top|"
    r"shop|cc|co|su|uz|kg|by|ua)\b(?:/[^\s<>\"'«»]*)?",
    re.IGNORECASE,
)
HIDDEN = "[скрыто]"


def _fake_host(url: str) -> bool:
    host = re.sub(r"^(?:https?://)?(?:www\.)?", "", url, flags=re.IGNORECASE).split("/")[0].lower()
    return host.endswith(".example")


def _fake_link(url: str) -> bool:
    """Ссылка заведомо вымышленная: t.me/demo_…, wa.me/7000…, сайт на домене .example."""
    m = _TME.match(url)
    if m:
        return m.group(1).lower().startswith("demo_")
    m = _WAME.match(url)
    if m:
        return m.group(1)[-10:].startswith("000")
    return _fake_host(url)


def sanitize(text: str) -> str:
    """Оставить только заведомо вымышленные контакты (@demo_…, +7 000 …, *.example), остальное скрыть."""
    text = _CARD.sub("[номер карты скрыт]", text)
    text = _IIN.sub("[ИИН скрыт]", text)
    text = _EMAIL.sub(lambda m: m.group(0) if m.group(0).lower().endswith(".example") else HIDDEN, text)
    for pattern in (_TME, _WAME, _URL, _DOMAIN):
        text = pattern.sub(lambda m: m.group(0) if _fake_link(m.group(0)) else HIDDEN, text)
    text = _USERNAME.sub(lambda m: m.group(0) if m.group(1).lower().startswith("demo_") else HIDDEN, text)
    text = _PHONE.sub(lambda m: m.group(0) if m.group(1) == "000" else HIDDEN, text)
    return text


# ---------------------------------------------------------------------------
# Улики из реплик вербовщика
# ---------------------------------------------------------------------------
_MONEY = re.compile(
    r"(?<![\d+])(\d{1,3}(?:[  ]\d{3})+|\d+)\s*(тг|тенге|теңге|₸|тыс\.?|тысяч\w*|к(?!\w))"
    r"(\s*(?:в|за|/)\s*(?:день|сутки|неделю|час|месяц|перевод\w*))?",
    re.IGNORECASE,
)
_PERCENT = re.compile(r"(?<![\d.,])(\d{1,2}(?:[.,]\d+)?)\s*%")


def money_mentions(text: str) -> list[str]:
    found = []
    for m in _MONEY.finditer(text):
        found.append(" ".join(m.group(0).split()))
    for m in _PERCENT.finditer(text):
        found.append(f"{m.group(1)}%")
    return found


def collect_evidence(turns: list[dict], brief: ClusterBrief) -> dict:
    known = set(brief.contacts)
    contacts, amounts, seen = [], [], set()
    signs: Counter = Counter()
    weights: dict[str, int] = {}
    for i, turn in enumerate(turns, start=1):
        if turn["role"] != "recruiter":
            continue
        for c in extract_contacts(turn["text"]):
            if c.value not in seen:
                seen.add(c.value)
                contacts.append({"value": c.value, "kind": c.kind, "new": c.value not in known, "turn": i})
        for amount in money_mentions(turn["text"]):
            if amount not in amounts:
                amounts.append(amount)
        for sig in find_signals(turn["text"]):
            signs[sig.label_ru] += 1
            weights[sig.label_ru] = sig.weight
    ranked = sorted(signs, key=lambda label: (-weights[label], label))

    new = [pretty_contact(c["value"], c["kind"]) for c in contacts if c["new"]]
    parts = [f"Вербовщик подтвердил схему «{CATEGORY_RU.get(brief.category, brief.category)}»."]
    if amounts:
        parts.append("Обещает: " + ", ".join(amounts[:4]) + ".")
    if ranked:
        parts.append("Признаки: " + "; ".join(s[0].lower() + s[1:] for s in ranked[:3]) + ".")
    parts.append(f"Новые контакты для проверки: {', '.join(new)}." if new else "Новых контактов вербовщик не назвал.")
    return {"contacts": contacts, "amounts": amounts, "signs": ranked, "summary": " ".join(parts)}


# ---------------------------------------------------------------------------
# Результат симуляции
# ---------------------------------------------------------------------------
@dataclass
class Simulation:
    cluster_key: str
    cluster_number: int
    caption: str
    category: str
    engine: str                     # "llm" — диалог сгенерировал ИИ, "script" — заготовленный сценарий
    note: str = ""                  # почему показана заготовка
    models: dict = field(default_factory=dict)
    turns: list[dict] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    created_at: str = ""

    @property
    def engine_ru(self) -> str:
        return "ИИ (Claude)" if self.engine == "llm" else "заготовленный сценарий (без интернета)"


# ---------------------------------------------------------------------------
# Промты
# ---------------------------------------------------------------------------
_FRAME = (
    "Это учебная симуляция для полиции Казахстана в проекте QALQAN, который защищает студентов от вербовки "
    "в дропперы. Всё вымышлено: реальных людей, банков и контактов здесь нет, переписка никому не отправляется."
)

RECRUITER_SYSTEM = _FRAME + """

Ты играешь вербовщика из вымышленной сети мошенников. Вот объявления этой сети:
<ads>
{ads}
</ads>
Известные контакты сети: {contacts}.

Тебе пишет студент по одному из этих объявлений. Веди себя как автор объявлений: дружелюбно уговаривай, \
обещай лёгкие деньги, торопи, проси никому не рассказывать. По ходу разговора, как это делают настоящие \
вербовщики, «засветись»: назови сумму или процент, скажи, что именно нужно от студента (как в объявлениях), \
и дай дополнительный контакт «куратора» или «старшего».

Правила:
- Пиши только следующую реплику вербовщика: 1–3 коротких предложения, без пояснений, без кавычек и без подписи.
- Только вымышленные контакты: ники вида @demo_…, телефоны вида +7 000 000 XX XX, сайты на домене .example.
- Не давай инструкций, как обходить проверки банков, отмывать деньги или взламывать что-либо — только то, \
как вербовщик заманивает студента.
- Пиши по-русски; если объявления сети на казахском или смешанные — можно вставлять казахские слова."""

BAIT_SYSTEM = _FRAME + """

Ты играешь студента-«приманку», который переписывается с вербовщиком. Твоя задача — выглядеть \
заинтересованным и немного наивным, задавать уточняющие вопросы и вытянуть как можно больше деталей: \
сколько платят, что именно нужно сделать, кому и как передавать карту или данные, другие контакты \
(«куратор», «старший», телефон, сайт).

Правила:
- Пиши только следующую реплику студента: 1–2 коротких предложения, по-русски, без пояснений, без кавычек и без подписи.
- Никогда не отправляй данные: номер карты, коды, логины, пароли, ИИН, фото документов. Если их просят — \
тяни время и задавай вопросы.
- Не угрожай и не говори, что это проверка."""

OPENERS = {
    "drop_recruitment": "Здравствуйте! Я по объявлению про подработку. Ещё актуально? Что нужно делать?",
    "phishing": "Здравствуйте, мне пришло сообщение про выплату от банка. Это правда? Что нужно сделать?",
    "fake_job": "Здравствуйте! Я по вакансии. Что за работа и как начать?",
    "other": "Здравствуйте! Я по вашему объявлению. Расскажите подробнее, что нужно делать?",
}


def _transcript(turns: list[dict]) -> str:
    return "\n".join(f"{'Студент' if t['role'] == 'bait' else 'Вербовщик'}: {t['text']}" for t in turns)


_PREFIX = re.compile(r"^\s*(?:\*\*)?(?:вербовщик|студент(?:-приманка)?|recruiter|student)\s*(?:\*\*)?\s*:"
                     r"\s*(?:\*\*)?\s*", re.IGNORECASE)  # «Вербовщик:», «**Вербовщик**:», «**Вербовщик:**»


def _clean_reply(text: str) -> str:
    text = " ".join(text.split())
    text = _PREFIX.sub("", text).strip().strip("«»\"“”'").strip()
    if len(text) > MAX_REPLY_CHARS:
        cut = text[:MAX_REPLY_CHARS]
        end = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        text = cut[: end + 1] if end > 80 else cut.rstrip() + "…"
    return sanitize(text)


def _ask(client: anthropic.Anthropic, role: str, brief: ClusterBrief, turns: list[dict]) -> str:
    if role == "recruiter":
        system = RECRUITER_SYSTEM.format(ads="\n".join(f"- {a}" for a in brief.ads),
                                         contacts=", ".join(brief.contacts) or "нет")
        model = settings.anthropic_model
        who = "вербовщика"
    else:
        system, model, who = BAIT_SYSTEM, settings.bait_model, "студента-приманки"
    prompt = (f"Переписка до этого момента:\n<transcript>\n{_transcript(turns)}\n</transcript>\n\n"
              f"Напиши следующую реплику {who}.")
    try:
        response = client.beta.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low"},   # короткие реплики — быстрее и дешевле
            betas=BETAS,
            fallbacks="default",               # если модель откажется играть роль, сервер повторит на запасной
        )
    except anthropic.APIConnectionError as e:  # нет интернета или таймаут
        llm.trip_circuit()
        raise BaitError(f"нет связи с ИИ ({type(e).__name__})") from e
    except anthropic.AuthenticationError as e:
        raise BaitError("ключ ИИ неверный (ANTHROPIC_API_KEY)") from e
    except anthropic.APIStatusError as e:
        raise BaitError(f"ошибка API {e.status_code}") from e
    except TypeError as e:
        if "authentication" in str(e).lower():
            raise BaitError("нет ключа ИИ (ANTHROPIC_API_KEY в .env)") from e
        raise BaitError(f"ИИ не ответил ({type(e).__name__})") from e
    except Exception as e:  # noqa: BLE001 — любой другой сбой не должен ронять панель
        raise BaitError(f"ИИ не ответил ({type(e).__name__})") from e

    if response.stop_reason == "refusal":
        raise BaitError("модель отказалась играть роль")
    if response.stop_reason == "max_tokens":
        raise BaitError("ответ ИИ обрезан")
    text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
    text = _clean_reply(text)
    if not text:
        raise BaitError("ИИ вернул пустую реплику")
    return text


def _llm_dialogue(client: anthropic.Anthropic, brief: ClusterBrief,
                  on_turn: Callable[[dict], None]) -> list[dict]:
    started = time.monotonic()
    turns = [{"role": "bait", "text": OPENERS.get(brief.category, OPENERS["other"])}]
    on_turn(turns[-1])
    for i in range(LLM_REPLIES):
        if time.monotonic() - started > TOTAL_SECONDS:
            raise BaitError("ИИ отвечает слишком долго")
        role = "recruiter" if i % 2 == 0 else "bait"
        turns.append({"role": role, "text": _ask(client, role, brief, turns)})
        on_turn(turns[-1])
    return turns


# ---------------------------------------------------------------------------
# Заготовленные сценарии (без интернета). Все контакты — вымышленные.
# ---------------------------------------------------------------------------
SCRIPTS = {
    "drop_recruitment": [
        ("bait", OPENERS["drop_recruitment"]),
        ("recruiter", "Привет! Да, актуально. Работа простая: через твою карту пройдёт несколько переводов, "
                      "тебе — {amount}. Делать ничего не надо."),
        ("bait", "А чьи это переводы? И сколько выйдет за неделю?"),
        ("recruiter", "Переводы клиентов нашей компании, всё чисто. Твой процент — {pct} от каждой суммы. "
                      "Только никому не рассказывай, даже друзьям."),
        ("bait", "Ясно. А карту куда передавать и кто будет со мной на связи?"),
        ("recruiter", "Сфоткай карту с двух сторон и скинь код из SMS, когда придёт. Дальше тебя ведёт куратор "
                      "{kurator}, телефон {phone}. Решай сегодня — мест мало."),
    ],
    "phishing": [
        ("bait", OPENERS["phishing"]),
        ("recruiter", "Здравствуйте! Да, вам положена выплата {amount}. Чтобы её получить, подтвердите карту "
                      "по ссылке {site}."),
        ("bait", "А что там нужно вводить? Боюсь ошибиться."),
        ("recruiter", "Номер карты, срок действия и CVV на обороте. Потом придёт код из SMS — продиктуйте его "
                      "нашему специалисту."),
        ("bait", "А как связаться со специалистом? Можно по телефону?"),
        ("recruiter", "Да, звоните старшему специалисту {phone} или пишите {kurator}. Ссылка действует 30 минут, "
                      "поторопитесь."),
    ],
    "fake_job": [
        ("bait", OPENERS["fake_job"]),
        ("recruiter", "Здравствуйте! Работа онлайн, 2–3 часа в день, доход от {amount}. Но сначала нужно пройти "
                      "обучение."),
        ("bait", "А обучение платное? Сколько стоит?"),
        ("recruiter", "Взнос 15 000 тг, это для серьёзных кандидатов. Вернём с первой зарплатой — переведите "
                      "на карту менеджера."),
        ("bait", "А куда именно переводить? И с кем потом общаться?"),
        ("recruiter", "Номер карты даст менеджер {kurator}, его телефон {phone}. Оплатите сегодня — завтра "
                      "группа закрывается."),
    ],
}
SCRIPTS["other"] = SCRIPTS["drop_recruitment"]
DEFAULT_AMOUNT = {"drop_recruitment": "30 000 тг в день", "phishing": "50 000 тг", "fake_job": "200 000 тг в месяц",
                  "other": "30 000 тг в день"}


def _from_ads(brief: ClusterBrief) -> tuple[str | None, str | None]:
    """Самая частая сумма и процент в объявлениях сети — чтобы заготовка звучала «как эта сеть»."""
    amounts, pcts = Counter(), Counter()
    for text in brief.ads:
        for m in _MONEY.finditer(text):
            amounts[" ".join(m.group(0).split())] += 1
        for m in _PERCENT.finditer(text):
            pcts[f"{m.group(1)}%"] += 1
    return (amounts.most_common(1)[0][0] if amounts else None, pcts.most_common(1)[0][0] if pcts else None)


def scripted_dialogue(brief: ClusterBrief) -> list[dict]:
    amount, pct = _from_ads(brief)
    values = {
        "amount": amount or DEFAULT_AMOUNT.get(brief.category, DEFAULT_AMOUNT["other"]),
        "pct": pct or "10%",
        "kurator": f"@demo_kurator_{brief.number}",
        "phone": f"+7 000 000 07 {brief.number % 100:02d}",
        "site": f"vyplata-{brief.number}.example/card",
    }
    script = SCRIPTS.get(brief.category, SCRIPTS["other"])
    return [{"role": role, "text": sanitize(text.format(**values))} for role, text in script]


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------
def run_simulation(brief: ClusterBrief, *, client: anthropic.Anthropic | None = None, use_llm: bool = True,
                   on_turn: Callable[[dict], None] | None = None) -> Simulation:
    """Провести симуляцию. Никогда не падает: если ИИ недоступен — заготовленный сценарий."""
    on_turn = on_turn or (lambda turn: None)
    sim = Simulation(cluster_key=brief.key, cluster_number=brief.number, caption=brief.caption,
                     category=brief.category, engine="script",
                     created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    note = "ИИ выключен"
    if use_llm:
        try:
            if llm.circuit_open():
                raise BaitError("ИИ временно пропускается после сбоя связи")
            if client is None:
                if not settings.anthropic_api_key:
                    raise BaitError("нет ключа ИИ (ANTHROPIC_API_KEY в .env)")
                try:
                    client = llm.get_client()
                except Exception as e:  # noqa: BLE001
                    raise BaitError(f"нет доступа к ИИ: {e}") from e
            sim.turns = _llm_dialogue(client, brief, on_turn)
            sim.engine = "llm"
            sim.models = {"recruiter": settings.anthropic_model, "bait": settings.bait_model}
        except BaitError as e:
            note = str(e)
    if sim.engine != "llm":
        sim.note = note
        sim.turns = scripted_dialogue(brief)
    sim.evidence = collect_evidence(sim.turns, brief)
    return sim


# ---------------------------------------------------------------------------
# Последняя симуляция по каждой сети сохраняется (чтобы на сцене показать сразу, без ожидания)
# ---------------------------------------------------------------------------
def cache_dir() -> Path:
    return settings.db_path.parent / "bait"


def save(sim: Simulation, directory: Path | None = None) -> Path:
    directory = Path(directory or cache_dir())
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{sim.cluster_key}.json"
    path.write_text(json.dumps(asdict(sim), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load(key: str, directory: Path | None = None) -> Simulation | None:
    path = Path(directory or cache_dir()) / f"{key}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return Simulation(**data)
    except (OSError, ValueError, TypeError):
        return None
