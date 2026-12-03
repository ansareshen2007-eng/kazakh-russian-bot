"""Щит — Telegram-бот для студентов.

Студент присылает (или пересылает) подозрительное объявление → бот проверяет его (ИИ, при сбое —
правила) → отвечает уровнем риска, признаками, пояснением по закону и что делать →
проверка сохраняется в базу как обезличенный сигнал для Меча.

Запуск:  python -m qalqan.bot
"""
from __future__ import annotations

import asyncio
import logging
import sys
import time
from typing import Callable

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramUnauthorizedError
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from qalqan import heartbeat
from qalqan.analyzer import analyze, extract_contacts
from qalqan.bot import texts
from qalqan.config import ensure_salt, settings
from qalqan.db import Database, PrivacyError, hash_user_id
from qalqan.schema import Analysis

log = logging.getLogger("qalqan.bot")

PLACEHOLDER_AFTER = 3.0   # если ответ дольше этого — показываем «Проверяю…» (до этого виден статус «печатает»)
MIN_TEXT_LEN = 6          # короче — просим прислать полный текст
MAX_PARALLEL_CHECKS = 4   # сколько проверок одновременно (чтобы пачка сообщений не завалила ИИ)

AnalyzeFn = Callable[..., Analysis]


# ---------------------------------------------------------------------------
# Кнопки
# ---------------------------------------------------------------------------
def start_keyboard() -> InlineKeyboardMarkup:
    """Под /start — кнопки сразу на двух языках."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇰🇿 Дропперлік деген не?", callback_data="about:kk"),
         InlineKeyboardButton(text="🇷🇺 Что такое дропперство?", callback_data="about:ru")],
        [InlineKeyboardButton(text="🇰🇿 Қайда хабарласу керек", callback_data="where:kk"),
         InlineKeyboardButton(text="🇷🇺 Куда обращаться", callback_data="where:ru")],
    ])


def result_keyboard(lang: str, skip: str | None = None) -> InlineKeyboardMarkup:
    """Под ответом — три кнопки на языке ответа (кроме той, что только что нажали)."""
    s = texts.STR[lang]
    buttons = {
        "about": InlineKeyboardButton(text=s["btn_about"], callback_data=f"about:{lang}"),
        "where": InlineKeyboardButton(text=s["btn_where"], callback_data=f"where:{lang}"),
        "again": InlineKeyboardButton(text=s["btn_again"], callback_data=f"again:{lang}"),
    }
    rows = [[b] for key, b in buttons.items() if key != skip]
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ---------------------------------------------------------------------------
# Основная логика
# ---------------------------------------------------------------------------
class Shield:
    """Всё, что бот делает с сообщением студента. Отдельный класс, чтобы тестировать без Telegram."""

    def __init__(
        self,
        db: Database,
        salt: str,
        *,
        analyze_fn: AnalyzeFn = analyze,
        placeholder_after: float = PLACEHOLDER_AFTER,
        deadline: float | None = None,
    ):
        hash_user_id(0, salt)  # сразу падаем, если соли нет — бот не должен работать без приватности
        self.db, self.salt, self.analyze_fn = db, salt, analyze_fn
        self.placeholder_after = placeholder_after
        # ИИ получает LLM_TIMEOUT секунд; ещё чуть-чуть запаса, и дальше жёстко отвечают правила
        self.deadline = deadline if deadline is not None else settings.llm_timeout + 5
        self._slots = asyncio.Semaphore(MAX_PARALLEL_CHECKS)

    async def check(self, message: Message) -> None:
        text = (message.text or message.caption or "").strip()
        ui = texts.ui_lang(message.from_user.language_code if message.from_user else None)

        if len(text) < MIN_TEXT_LEN and not extract_contacts(text):
            await message.reply(texts.STR[ui]["too_short"])
            return

        started = time.perf_counter()
        task = asyncio.create_task(self._analyze(text))
        await self._typing(message)
        done, _ = await asyncio.wait({task}, timeout=self.placeholder_after)
        placeholder = None
        if not done:  # ИИ думает долго — даём понять, что бот жив
            placeholder = await self._safe(message.reply(texts.STR[ui]["checking"]))

        try:
            result = await task
        except Exception:  # noqa: BLE001 — сюда попасть не должны, но студент не должен остаться без ответа
            log.exception("проверка упала")
            await message.reply(texts.STR[ui]["error"].format(phone=texts.police_phone()))
            return

        await self._save(message, text, result)
        log.info("проверка: engine=%s risk=%s score=%s mixed=%s за %.1f с",
                 result.engine, result.risk, result.score, result.mixed_language, time.perf_counter() - started)

        reply_text, markup = texts.render_result(result), result_keyboard(result.language)
        if placeholder is not None:
            try:
                await placeholder.edit_text(reply_text, reply_markup=markup)
                return
            except TelegramAPIError:
                pass  # не получилось отредактировать — пришлём новым сообщением
        await message.reply(reply_text, reply_markup=markup)

    async def _analyze(self, text: str) -> Analysis:
        """Проверить текст. Не падает и не висит дольше deadline: при сбое отвечают правила."""
        async with self._slots:
            try:
                return await asyncio.wait_for(asyncio.to_thread(self.analyze_fn, text), timeout=self.deadline)
            except asyncio.TimeoutError:
                log.warning("ИИ не ответил за %.0f с — отвечают правила", self.deadline)
            except Exception:  # noqa: BLE001
                log.exception("анализатор упал — отвечают правила")
            return await asyncio.to_thread(self.analyze_fn, text, use_llm=False)

    async def _save(self, message: Message, text: str, result: Analysis) -> None:
        """Сохранить сигнал. Сбой базы не должен мешать ответу студенту."""
        try:
            user_hash = hash_user_id(message.from_user.id, self.salt) if message.from_user else None
            await asyncio.to_thread(self.db.save_signal, text, result, user_hash=user_hash)
        except Exception:  # noqa: BLE001
            log.exception("не удалось сохранить сигнал в базу")

    @staticmethod
    async def _typing(message: Message) -> None:
        try:
            await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        except TelegramAPIError:
            pass

    @staticmethod
    async def _safe(coro):
        try:
            return await coro
        except TelegramAPIError:
            return None


# ---------------------------------------------------------------------------
# Обработчики Telegram
# ---------------------------------------------------------------------------
def build_dispatcher(shield: Shield) -> Dispatcher:
    router = Router()
    private = F.chat.type == "private"  # в группах и каналах бот молчит

    @router.message(CommandStart(), private)
    @router.message(Command("help"), private)
    async def on_start(message: Message) -> None:
        await message.answer(texts.START, reply_markup=start_keyboard())

    @router.callback_query(F.data.regexp(r"^(about|where|again):(ru|kk)$"))
    async def on_button(callback: CallbackQuery) -> None:
        action, lang = callback.data.split(":")
        await callback.answer()
        if not isinstance(callback.message, Message):
            return
        if action == "about":
            await callback.message.answer(texts.render_about(lang), reply_markup=result_keyboard(lang, skip="about"))
        elif action == "where":
            await callback.message.answer(texts.render_where(lang), reply_markup=result_keyboard(lang, skip="where"))
        else:
            await callback.message.answer(texts.STR[lang]["send_next"])

    @router.message(private, (F.text & ~F.text.startswith("/")) | F.caption)
    async def on_text(message: Message) -> None:
        await shield.check(message)

    @router.message(private, ~F.text.startswith("/"))
    async def on_other(message: Message) -> None:
        ui = texts.ui_lang(message.from_user.language_code if message.from_user else None)
        await message.reply(texts.STR[ui]["not_text"])

    dp = Dispatcher()
    dp.include_router(router)
    return dp


# ---------------------------------------------------------------------------
# «Пульс» для панели Меча
# ---------------------------------------------------------------------------
async def beat_once(bot: Bot, username: str, ai: bool) -> bool:
    """Проверить связь с Telegram и отметиться. False — связи нет (панель покажет «бот не на связи»)."""
    try:
        await asyncio.wait_for(bot.get_me(), timeout=8)
        await asyncio.to_thread(heartbeat.beat, username, ai)
        return True
    except Exception as e:  # noqa: BLE001 — нет интернета или Telegram недоступен: просто не отмечаемся
        log.warning("нет связи с Telegram (%s)", e.__class__.__name__)
        return False


async def _heartbeat(bot: Bot, username: str, ai: bool) -> None:
    while True:
        await asyncio.sleep(heartbeat.BEAT_SECONDS)
        await beat_once(bot, username, ai)


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------
async def amain() -> int:
    if not settings.bot_token:
        print("❌ BOT_TOKEN пустой. Получи токен у @BotFather и впиши в .env (см. README).")
        return 1
    try:
        shield = Shield(Database(), ensure_salt())  # пустая соль создастся сама и запишется в .env
    except PrivacyError as e:
        print(f"❌ {e}")
        return 1

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        me = await bot.get_me()
    except TelegramUnauthorizedError:
        print("❌ Telegram не принял токен — проверь BOT_TOKEN в .env (получи новый у @BotFather: /token).")
        await bot.session.close()
        return 1
    except TelegramAPIError as e:
        print(f"❌ Не удалось связаться с Telegram: {e.__class__.__name__}. Проверь интернет.")
        await bot.session.close()
        return 1

    ai = f"включён ({settings.anthropic_model})" if settings.anthropic_api_key else "ВЫКЛЮЧЕН (нет ключа) — работают правила"
    print(f"✅ Щит запущен: https://t.me/{me.username}")
    print(f"   ИИ: {ai}")
    if settings.demo_mode:
        print("   🎬 DEMO_MODE: на 3 сценарных сообщения — мгновенные заготовленные ответы")
    print(f"   База: {shield.db.path}\n   Остановить: Ctrl+C\n")

    await bot.delete_webhook(drop_pending_updates=True)  # не отвечать на сообщения, пришедшие, пока бот спал
    ai_on = bool(settings.anthropic_api_key)
    heartbeat.beat(me.username, ai_on)  # панель Меча сразу видит «🤖 бот на связи»
    pulse = asyncio.create_task(_heartbeat(bot, me.username, ai_on))
    try:
        await build_dispatcher(shield).start_polling(bot)
    finally:
        pulse.cancel()
        heartbeat.clear()  # бот остановлен — панель покажет «бот не запущен»
        await bot.session.close()
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("aiogram").setLevel(logging.WARNING)
    try:
        return asyncio.run(amain())
    except KeyboardInterrupt:
        print("\nЩит остановлен.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
