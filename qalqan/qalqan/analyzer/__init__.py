"""Анализатор QALQAN: analyze(text) → Analysis.

Сам выбирает движок:
  1. ИИ (Claude) — если есть ключ и интернет;
  2. запасной анализатор на правилах — если ИИ недоступен, тормозит или ответил не по схеме.
На сцене (DEMO_MODE=true) у 3 сценарных сообщений вместо правил запасной вариант — заготовленный ответ
(demo/scenario.yaml): с ключом отвечает ИИ вживую, без ключа или при сбое — сразу заготовка.
Контакты (@username, телефоны, ссылки) всегда достаёт extract.py — не ИИ.
Понимает казахский, русский и смешанный текст (шала-казахский), в том числе без казахских букв.
"""
from __future__ import annotations

import logging

from qalqan.analyzer import llm
from qalqan.analyzer.extract import extract_contacts
from qalqan.analyzer.rules import analyze_rules, language_profile
from qalqan.config import settings
from qalqan.schema import Analysis

log = logging.getLogger("qalqan.analyzer")

__all__ = ["analyze", "extract_contacts"]


def analyze(text: str, *, use_llm: bool = True, client=None, demo: bool | None = None) -> Analysis:
    """Проверить текст объявления. Никогда не падает: в худшем случае ответят правила.

    demo — режим показа (DEMO_MODE), по умолчанию — как в .env. На сценарное сообщение отвечает ИИ,
    а если ключа нет или ИИ не ответил — заготовленный ответ (не правила).
    """
    text = (text or "").strip()
    ready = None
    if settings.demo_mode if demo is None else demo:
        from qalqan.demo import scenario  # здесь, а не наверху: scenario сам пользуется анализатором

        ready = scenario.prepared(text)
        ai_ready = use_llm and (client is not None or bool(settings.anthropic_api_key))
        if ready is not None and not ai_ready:
            return ready  # ИИ выключен — заготовка сразу, без ожидания
    contacts = extract_contacts(text)
    mixed = language_profile(text)[1]

    if not text:
        base = analyze_rules("")
        return Analysis(**base.model_dump(), contacts=[], engine="rules", note="пустое сообщение")

    note = "ИИ выключен"
    if use_llm:
        try:
            base = llm.analyze_llm(text, client=client)
            return Analysis(**base.model_dump(), contacts=contacts, engine="llm", mixed_language=mixed)
        except llm.LLMError as e:
            if ready is not None:  # сцена: ИИ не ответил — заготовка лучше правил
                log.warning("ИИ не ответил на сценарное сообщение — показываю заготовку (%s)", e)
                return ready.model_copy(update={"note": f"{ready.note}; ИИ не ответил: {e}"})
            note = f"ИИ недоступен: {e}"
            log.warning("Переключаюсь на правила — %s", e)

    base = analyze_rules(text)
    return Analysis(**base.model_dump(), contacts=contacts, engine="rules", note=note, mixed_language=mixed)
