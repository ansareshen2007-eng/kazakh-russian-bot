"""Анализатор QALQAN: analyze(text) → Analysis.

Сам выбирает движок:
  0. DEMO_MODE=true и это одно из 3 сценарных сообщений для сцены — сразу готовый ответ (demo/scenario.yaml);
  1. ИИ (Claude) — если есть ключ и интернет;
  2. запасной анализатор на правилах — если ИИ недоступен, тормозит или ответил не по схеме.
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

    demo — режим показа (DEMO_MODE): на сценарные сообщения сразу готовый ответ. По умолчанию — как в .env.
    """
    text = (text or "").strip()
    if settings.demo_mode if demo is None else demo:
        from qalqan.demo import scenario  # здесь, а не наверху: scenario сам пользуется анализатором

        ready = scenario.prepared(text)
        if ready is not None:
            return ready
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
            note = f"ИИ недоступен: {e}"
            log.warning("Переключаюсь на правила — %s", e)

    base = analyze_rules(text)
    return Analysis(**base.model_dump(), contacts=contacts, engine="rules", note=note, mixed_language=mixed)
