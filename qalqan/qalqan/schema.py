"""Схема результата анализа. Ответ ИИ проверяется по этим моделям (pydantic)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Risk = Literal["high", "medium", "low"]
Language = Literal["kk", "ru"]
Category = Literal["drop_recruitment", "phishing", "fake_job", "safe", "other"]
# ИИ может выбрать ТОЛЬКО один из этих ключей. Тексты к ним — в legal.yaml.
LegalKey = Literal["drop_232_1", "phishing", "fake_job", "safe"]
Engine = Literal["llm", "rules", "demo"]


class LLMAnalysis(BaseModel):
    """То, что возвращает ИИ (и запасной анализатор) — строго по этой схеме."""

    risk: Risk = Field(description="high / medium / low")
    score: int = Field(ge=0, le=100, description="Оценка риска от 0 до 100")
    language: Language = Field(description="Язык сообщения: kk или ru")
    category: Category
    signs: list[str] = Field(description="Короткие признаки, найденные в тексте, на языке сообщения")
    explanation: str = Field(description="2–3 предложения простыми словами, на языке сообщения")
    legal_note_key: LegalKey = Field(description="Ключ пояснения о законе из списка")
    actions: list[str] = Field(description="2–4 конкретных шага для студента, на языке сообщения")


ContactKind = Literal["telegram", "phone", "link", "email"]


class Contact(BaseModel):
    kind: ContactKind
    value: str  # нормализованное значение: @username, +77001234567, t.me/+abc, example.com/path

    def __str__(self) -> str:
        return self.value


class Analysis(LLMAnalysis):
    """Итоговый результат: ответ анализатора + контакты + кто отвечал."""

    contacts: list[Contact] = Field(default_factory=list)
    engine: Engine = "rules"
    mixed_language: bool = False  # казахский и русский вперемешку (определяет код, не ИИ)
    note: str | None = None  # почему сработал запасной анализатор (для логов и отладки)


RISK_THRESHOLDS = {"high": 60, "medium": 30}  # score >= 60 → high, >= 30 → medium, иначе low


def risk_from_score(score: int) -> Risk:
    if score >= RISK_THRESHOLDS["high"]:
        return "high"
    if score >= RISK_THRESHOLDS["medium"]:
        return "medium"
    return "low"
