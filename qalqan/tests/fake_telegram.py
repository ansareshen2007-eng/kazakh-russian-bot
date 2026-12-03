"""Фальшивый Telegram для тестов: бот «отправляет» сообщения в список, ни интернета, ни токена не нужно."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import EditMessageText, SendMessage, TelegramMethod
from aiogram.types import (CallbackQuery, Chat, Message, MessageOriginHiddenUser, Update, User)

FAKE_TOKEN = "123456789:AAH_fake_token_for_tests_only_xxxxxxxxx"


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.requests: list[TelegramMethod] = []
        self.stamps: list[float] = []  # когда пришёл каждый запрос (для проверки скорости ответа)
        self._next_id = 1000

    async def close(self) -> None:
        pass

    async def stream_content(self, *args, **kwargs):  # не используется
        yield b""

    async def make_request(self, bot: Bot, method: TelegramMethod, timeout=None):
        self.requests.append(method)
        self.stamps.append(time.perf_counter())
        if isinstance(method, (SendMessage, EditMessageText)):
            self._next_id += 1
            chat_id = int(method.chat_id) if getattr(method, "chat_id", None) is not None else 1
            return Message(
                message_id=getattr(method, "message_id", None) or self._next_id, date=datetime.now(),
                chat=Chat(id=chat_id, type="private"), text=method.text,
            ).as_(bot)
        return True

    # --- удобные выборки ---
    def sent_texts(self) -> list[str]:
        return [m.text for m in self.requests if isinstance(m, (SendMessage, EditMessageText))]

    def kinds(self) -> list[str]:
        return [type(m).__name__ for m in self.requests]

    def last_markup(self):
        for m in reversed(self.requests):
            if isinstance(m, (SendMessage, EditMessageText)) and m.reply_markup:
                return m.reply_markup
        return None

    def button_texts(self) -> list[str]:
        markup = self.last_markup()
        return [b.text for row in markup.inline_keyboard for b in row] if markup else []


def make_bot() -> tuple[Bot, FakeSession]:
    session = FakeSession()
    return Bot(FAKE_TOKEN, session=session), session


_counter = {"n": 0}


def _uid() -> int:
    _counter["n"] += 1
    return _counter["n"]


def user(user_id: int = 424242, lang: str = "ru") -> User:
    return User(id=user_id, is_bot=False, first_name="Тестовый Студент", username="test_student", language_code=lang)


def message(text: str | None = None, *, user_id: int = 424242, lang: str = "ru", chat_type: str = "private",
            caption: str | None = None, photo: bool = False, forwarded: bool = False) -> Message:
    extra = {}
    if photo:
        from aiogram.types import PhotoSize
        extra["photo"] = [PhotoSize(file_id="f", file_unique_id="u", width=1, height=1)]
    if forwarded:
        extra["forward_origin"] = MessageOriginHiddenUser(
            type="hidden_user", date=datetime.now(), sender_user_name="Вербовщик")
    return Message(message_id=_uid(), date=datetime.now(), chat=Chat(id=user_id, type=chat_type),
                   from_user=user(user_id, lang), text=text, caption=caption, **extra)


def message_update(*args, **kwargs) -> Update:
    return Update(update_id=_uid(), message=message(*args, **kwargs))


def callback_update(data: str, *, user_id: int = 424242, lang: str = "ru") -> Update:
    return Update(update_id=_uid(), callback_query=CallbackQuery(
        id=str(_uid()), from_user=user(user_id, lang), chat_instance="ci", data=data,
        message=message("старое сообщение бота", user_id=user_id, lang=lang)))


def feed(dp, bot: Bot, update: Update) -> None:
    asyncio.run(dp.feed_update(bot, update))
