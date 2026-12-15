"""Запуск бота.

uv run python -m slidelab.bot.main        — long polling (домашний компьютер, разработка)
WEBHOOK_URL=https://… в .env              — вебхук (сервер)
"""

import asyncio
import contextlib
import logging
import os

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    MenuButtonWebApp,
    WebAppInfo,
)
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from slidelab.bot import publisher, tasks, wakeup
from slidelab.bot.middlewares import ContextMiddleware, DbSessionMiddleware, SerialMiddleware
from slidelab.bot.routers import build_router
from slidelab.config import Settings, get_settings
from slidelab.core.db import make_engine, make_sessionmaker
from slidelab.designer import worker as designer_worker
from slidelab.telegram import app_link, premium
from slidelab.telegram.widgets import service as widgets
from slidelab.telegram.widgets.dispatch import WidgetDispatcher

log = logging.getLogger(__name__)
WEBHOOK_PATH = "/telegram/webhook"

# Команды клиента: короткие глаголы, как пункты меню
COMMANDS = {
    "ru": [
        ("start", "Главное меню"),
        ("new", "Новая презентация"),
        ("orders", "Мои заказы"),
        ("prices", "Цены"),
        ("packages", "Пакеты — дешевле"),
        ("invite", "Пригласить друга — +100 баллов"),
        ("help", "Вопросы"),
        ("language", "Язык"),
        ("paysupport", "Оплата и возвраты"),
    ],
    "uz": [
        ("start", "Bosh menyu"),
        ("new", "Yangi taqdimot"),
        ("orders", "Buyurtmalarim"),
        ("prices", "Narxlar"),
        ("packages", "Paketlar — arzonroq"),
        ("invite", "Do‘stni taklif qilish — +100 ball"),
        ("help", "Savollar"),
        ("language", "Til"),
        ("paysupport", "To‘lov va qaytarish"),
    ],
    "en": [
        ("start", "Main menu"),
        ("new", "New presentation"),
        ("orders", "My orders"),
        ("prices", "Prices"),
        ("packages", "Packs — cheaper"),
        ("invite", "Invite a friend — +100 points"),
        ("help", "Questions"),
        ("language", "Language"),
        ("paysupport", "Payments & refunds"),
    ],
}
STAFF_COMMANDS = [
    ("stats", "Статистика за 7 и 30 дней"),
    ("test", "Тестовый заказ: /test тема"),
    ("mcp", "Адрес коннектора SlideLab для Claude"),
    ("subs", "Активные пакеты"),
    ("grant", "Выдать пакет: /grant ID month"),
    ("refund", "Вернуть звёзды: /refund 12"),
    ("posts", "Посты канала"),
    ("repost", "Опубликовать пост заново"),
    ("emoji", "Премиум-эмодзи бота"),
    ("logo", "Логотип на аватар бота и канала"),
    ("id", "Мой Telegram ID"),
]

# Описание до нажатия «Старт» и в профиле: что это и почему стоит попробовать
DESCRIPTIONS: dict[str | None, tuple[str, str]] = {
    None: (
        "SlideLab — презентации с дизайном под вашу тему.\n\n"
        "• Обложка бесплатно — платите, только если понравится\n"
        "• Живой PPTX: каждый текст и график редактируется\n"
        "• Русский, узбекский, английский\n\n"
        "Примеры работ — @slidelab_uz",
        "Презентации с дизайном под вашу тему. Обложка бесплатно.",
    ),
    "uz": (
        "SlideLab — mavzuingizga mos dizayndagi taqdimotlar.\n\n"
        "• Muqova bepul — yoqsagina to‘laysiz\n"
        "• Jonli PPTX: har bir matn va grafik tahrirlanadi\n"
        "• Rus, o‘zbek, ingliz tilida\n\n"
        "Ishlar namunasi — @slidelab_uz",
        "Mavzuingizga mos dizayndagi taqdimotlar. Muqova bepul.",
    ),
    "en": (
        "SlideLab — presentations designed for your topic.\n\n"
        "• Free cover — pay only if you like it\n"
        "• Editable PPTX: every text and chart can be changed\n"
        "• Russian, Uzbek, English\n\n"
        "Our work — @slidelab_uz",
        "Presentations designed for your topic. The cover is free.",
    ),
}


def make_storage(settings: Settings) -> BaseStorage:
    """Redis на сервере; на домашнем компьютере — память (анкеты сбросятся при перезапуске)."""
    return RedisStorage.from_url(settings.redis_url) if settings.redis_url else MemoryStorage()


def build_dispatcher(
    settings: Settings,
    *,
    storage: BaseStorage | None = None,
    sessionmaker: async_sessionmaker[AsyncSession] | None = None,
    extra_router: Router | None = None,
) -> Dispatcher:
    """storage и sessionmaker подменяются в тестах (память вместо Redis, SQLite вместо PostgreSQL)."""
    dp = WidgetDispatcher(storage=storage or make_storage(settings), settings=settings)
    if sessionmaker is None:
        engine = make_engine(settings.database_url)
        sessionmaker = make_sessionmaker(engine)
        dp.shutdown.register(engine.dispose)
    dp.update.outer_middleware(SerialMiddleware())  # до сессии БД: второй апдейт видит итог первого
    dp.update.outer_middleware(DbSessionMiddleware(sessionmaker))
    dp.update.outer_middleware(ContextMiddleware(settings))
    dp.include_router(build_router(extra_router))
    dp["sessionmaker"] = sessionmaker
    return dp


async def set_profile(bot: Bot, settings: Settings) -> None:
    """Команды, описание и кнопка меню — то, что клиент видит до первого сообщения."""
    # Кнопка меню — первой: описания Telegram часто притормаживает лимитом, она не должна ждать их
    if settings.webapp_url.startswith("https://"):
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text=settings.menu_button, web_app=WebAppInfo(url=settings.webapp_url))
        )
    scope = BotCommandScopeAllPrivateChats()
    for lang, items in COMMANDS.items():
        commands = [BotCommand(command=c, description=d) for c, d in items]
        await bot.set_my_commands(commands, scope=scope, language_code=None if lang == "ru" else lang)
    if settings.admin_id:
        staff = [BotCommand(command=c, description=d) for c, d in COMMANDS["ru"] + STAFF_COMMANDS]
        await bot.set_my_commands(staff, scope=BotCommandScopeChat(chat_id=settings.admin_id))
    for code, (description, short) in DESCRIPTIONS.items():
        with contextlib.suppress(Exception):  # Telegram ограничивает частоту — не критично
            await bot.set_my_description(description=description, language_code=code)
        with contextlib.suppress(Exception):
            await bot.set_my_short_description(short_description=short, language_code=code)


async def reset_menu_buttons(bot: Bot, sm: "async_sessionmaker[AsyncSession]", settings: Settings) -> None:
    """Прежний бот ставил каждому (и админу) личную кнопку меню со старой витриной.
    Личная кнопка важнее общей, поэтому при запуске сбрасываем их — у всех будет общая кнопка новой Mini App."""
    from sqlalchemy import select

    from slidelab.core.models.user import User

    ids: set[int] = {settings.admin_id} if settings.admin_id else set()
    try:
        async with sm() as session:
            ids |= set((await session.scalars(select(User.tg_id))).all())
    except Exception as e:
        log.warning("Не удалось прочитать клиентов для сброса кнопки меню: %s", e)
    done = 0
    for tg_id in ids:
        with contextlib.suppress(Exception):
            await bot.set_chat_menu_button(chat_id=tg_id)
            done += 1
        await asyncio.sleep(0.05)
    log.info("Кнопка меню сброшена на общую у %s чатов", done)


def start_background(bot: Bot, dp: Dispatcher, settings: Settings) -> list["asyncio.Task[None]"]:
    sm: async_sessionmaker[AsyncSession] = dp["sessionmaker"]
    jobs = [
        asyncio.create_task(tasks.watch_reviews(bot, sm, settings)),
        asyncio.create_task(tasks.watch_stuck(bot, sm, settings)),
        asyncio.create_task(tasks.watch_packages(bot, sm, settings)),
        asyncio.create_task(widgets.watch_statuses(bot, sm, widgets.store_for(settings.data_dir))),
    ]
    if settings.admin_id and settings.channel:
        jobs.append(asyncio.create_task(publisher.loop(bot)))
    if settings.webhook_url and os.environ.get("RENDER"):  # только на Render: не даём сервису уснуть
        jobs.append(asyncio.create_task(tasks.keep_awake(settings.webhook_url)))
    if designer_worker.enabled(settings):  # ключ Claude API задан — заказы делаются сразу, без расписания
        jobs.append(asyncio.create_task(designer_worker.watch_orders(sm, settings)))
    if settings.pipeline_key:  # без ключей задачи будильник всё равно работает — чтобы сказать команде, что заказ ждёт

        async def alert(text: str) -> None:
            if settings.staff_chat_id is not None:
                with contextlib.suppress(Exception):
                    await bot.send_message(settings.staff_chat_id, text, disable_web_page_preview=True)

        jobs.append(asyncio.create_task(wakeup.loop(sm, settings, alert=alert)))
    return jobs


EXTRA_BOTS: list[Bot] = []  # отдельный бот для постов — закрываем его сессию при остановке


def make_publisher_router(bot: Bot, settings: Settings) -> Router | None:
    if not (settings.admin_id and settings.channel):
        log.info("Публикация постов выключена: нужны ADMIN_ID и CHANNEL_URL")
        return None
    post_bot = (
        Bot(settings.post_bot_token.get_secret_value(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        if settings.post_bot_token
        else bot
    )
    if post_bot is not bot:
        EXTRA_BOTS.append(post_bot)
    return publisher.setup(settings.admin_id, settings.channel, post_bot, settings.content_dir)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    if not settings.admin_id:
        log.warning("ADMIN_ID не задан — заявки некуда отправлять. Напишите боту /id и впишите число в .env")
    bot = Bot(settings.bot_token.get_secret_value(), default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    premium.install(bot, settings.content_dir)
    dp = build_dispatcher(settings, extra_router=make_publisher_router(bot, settings))

    async def on_startup(bot: Bot) -> None:
        try:
            await set_profile(bot, settings)
        except Exception as e:
            log.warning("Профиль бота не обновлён: %s", e)
        dp["jobs"] = start_background(bot, dp, settings)
        dp["jobs"].append(asyncio.create_task(reset_menu_buttons(bot, dp["sessionmaker"], settings)))
        dp["jobs"].append(asyncio.create_task(app_link.publish(settings)))
        dp["jobs"].append(asyncio.create_task(premium.autodecorate(bot, settings.content_dir, settings.admin_id)))

    async def on_shutdown() -> None:
        jobs = dp.workflow_data.get("jobs", [])
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)  # дождаться, пока фоновые задачи закроют сессии БД
        for extra in EXTRA_BOTS:
            await extra.session.close()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    hook = settings.webhook_url
    if not hook:

        async def polling() -> None:
            await bot.delete_webhook(drop_pending_updates=False)
            await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())

        asyncio.run(polling())
        return

    webhook_url = hook.rstrip("/") + WEBHOOK_PATH
    secret = settings.webhook_secret.get_secret_value() if settings.webhook_secret else None

    async def set_webhook(bot: Bot) -> None:
        await bot.set_webhook(webhook_url, secret_token=secret, allowed_updates=dp.resolve_used_update_types())

    dp.startup.register(set_webhook)
    app = web.Application()
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=settings.bot_port)


if __name__ == "__main__":
    main()
