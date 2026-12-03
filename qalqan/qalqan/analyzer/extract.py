"""Извлечение контактов из текста объявления.

Находим:
  • Telegram: @username, t.me/username, telegram.me/username  → «@username»
  • Приглашения в чаты: t.me/+abc, t.me/joinchat/abc          → «t.me/+abc»
  • Телефоны Казахстана/РФ: +7 700 123 45 67, 8(700)1234567, wa.me/77001234567 → «+77001234567»
  • Ссылки: https://..., www..., короткие ссылки bit.ly/...    → «домен/путь»
  • E-mail                                                     → «name@mail.kz»

Всё приводим к одному виду, чтобы в графе Меча «@Demo_Rabota» и «t.me/demo_rabota»
стали ОДНИМ контактом.
"""
from __future__ import annotations

import re

from qalqan.schema import Contact

# t.me/xxx или telegram.me/xxx (с http/https или без)
_TME = re.compile(
    r"(?:https?://)?(?:www\.)?(?:t|telegram)\.me/(joinchat/[\w-]+|\+[\w-]+|[A-Za-z][\w]{3,31})",
    re.IGNORECASE,
)
# wa.me/77001234567 — WhatsApp-ссылка = телефон
_WAME = re.compile(r"(?:https?://)?(?:api\.)?wa\.me/\+?(\d{10,12})", re.IGNORECASE)
# e-mail (ищем до юзернеймов, чтобы «name@mail.kz» не принять за @mail)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.IGNORECASE)
# @username: перед @ не должно быть буквы/цифры/точки (иначе это e-mail)
_USERNAME = re.compile(r"(?<![\w.@/])@([A-Za-z][A-Za-z0-9_]{3,31})\b")
# Телефон: +7 / 8 / 7, затем 10 цифр с любыми разделителями «пробел - ( ) .»
_SEP = r"[\s\-().]{0,3}"
_PHONE = re.compile(
    rf"(?<![\d+])(?:\+7|8|7){_SEP}(\d{{3}}){_SEP}(\d{{3}}){_SEP}(\d{{2}}){_SEP}(\d{{2}})(?!\d)"
)
# Ссылки: http(s)://..., www...., и популярные сокращатели без http
_URL = re.compile(
    r"(?:https?://|www\.)[^\s<>\"'«»]+"
    r"|\b(?:bit\.ly|clck\.ru|tinyurl\.com|goo\.gl|cutt\.ly|is\.gd|t\.co)/[^\s<>\"'«»]+",
    re.IGNORECASE,
)
_TRAILING = ".,;:!?)]}»\"'"


def _norm_username(name: str) -> str:
    return "@" + name.lower()


def _norm_url(url: str) -> str:
    url = url.rstrip(_TRAILING)
    url = re.sub(r"^(?:https?://)?(?:www\.)?", "", url, flags=re.IGNORECASE)
    host, _, path = url.partition("/")
    return host.lower() + ("/" + path if path else "")


def extract_contacts(text: str) -> list[Contact]:
    """Вернуть список уникальных контактов в порядке появления."""
    found: list[Contact] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: str) -> None:
        if (kind, value) not in seen:
            seen.add((kind, value))
            found.append(Contact(kind=kind, value=value))

    # Вырезаем уже разобранные куски, чтобы не посчитать их дважды
    rest = text

    for m in _TME.finditer(rest):
        target = m.group(1)
        if target.startswith("+") or target.lower().startswith("joinchat/"):
            add("link", "t.me/" + target)
        else:
            add("telegram", _norm_username(target))
    rest = _TME.sub(" ", rest)

    for m in _WAME.finditer(rest):
        digits = m.group(1)[-10:]
        add("phone", "+7" + digits)
    rest = _WAME.sub(" ", rest)

    for m in _EMAIL.finditer(rest):
        add("email", m.group(0).lower())
    rest = _EMAIL.sub(" ", rest)

    for m in _URL.finditer(rest):
        add("link", _norm_url(m.group(0)))
    rest = _URL.sub(" ", rest)

    for m in _USERNAME.finditer(rest):
        add("telegram", _norm_username(m.group(1)))

    for m in _PHONE.finditer(rest):
        add("phone", "+7" + "".join(m.groups()))

    return found
