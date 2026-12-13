"""Служебные команды: /emoji, /emojipack, /demo, /logo, /test, /mcp."""

import html

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from slidelab.config import Settings
from slidelab.core.enums import Deadline, Design, Lang, OrderSource, SlideTier
from slidelab.core.models import User
from slidelab.core.schemas.order import OrderDraft
from slidelab.core.services.orders import OrderService
from slidelab.telegram.flows import Flows

router = Router(name="staff_tools")


@router.message(Command("emoji"))
async def cmd_emoji(message: Message, command: CommandObject, settings: Settings) -> None:
    """/emoji — премиум-эмодзи бота. /emoji <ключ> <премиум-эмодзи> — выбрать, /emoji <ключ> off — убрать."""
    from slidelab.telegram.premium import MARKS, EmojiStore, button_keys, mark_manual

    store = EmojiStore(settings.content_dir / "emoji.json")
    data = store.data()
    buttons = sorted(set(button_keys().values()))
    parts = (command.args or "").split()
    if not parts:

        def row(key: str, about: str, group: str) -> str:
            item = data[group].get(key)
            if not item:
                return f"— <code>{key}</code> · {about}"
            alt = html.escape(item.get("alt") or "⭐")
            mark = f'<tg-emoji emoji-id="{item["id"]}">{alt}</tg-emoji>'
            return f"{mark} <code>{key}</code> · {about}"

        lines = [row(k, v, "marks") for k, v in MARKS.items()]
        lines += [row(k, html.escape(strip_btn(k)), "buttons") for k in buttons]
        await message.answer(
            "<b>Премиум-эмодзи</b>\nНужен Telegram Premium у владельца бота. Работают в личке с клиентами "
            "(в канале Telegram их боту не разрешает).\n\n"
            "Выбрать: <code>/emoji logo</code> и сразу за ним премиум-эмодзи из своих наборов.\n"
            "Убрать: <code>/emoji logo off</code>\n\n" + "\n".join(lines)
        )
        return
    key = parts[0]
    group = "marks" if key in MARKS else "buttons" if key in buttons else ""
    if not group:
        await message.answer(f"Нет ключа <code>{html.escape(key)}</code>. Список — /emoji")
        return
    if len(parts) > 1 and parts[1].lower() == "off":
        store.set(group, key, None)
        mark_manual(store, key, on=False)
        await message.answer(f"Убрал эмодзи у <code>{key}</code>.")
        return
    found = next((e for e in (message.entities or []) if e.type == "custom_emoji" and e.custom_emoji_id), None)
    if found is None:
        await message.answer(
            "Не вижу премиум-эмодзи в сообщении. Напишите <code>/emoji " + key + "</code> и вставьте эмодзи из "
            "набора (обычные эмодзи не подойдут)."
        )
        return
    alt = found.extract_from(message.text or "") if hasattr(found, "extract_from") else ""
    store.set(group, key, found.custom_emoji_id, alt)
    mark_manual(store, key)
    await message.answer(
        f'Готово: <tg-emoji emoji-id="{found.custom_emoji_id}">{html.escape(alt or "⭐")}</tg-emoji> → '
        f"<code>{key}</code>. Клиенты увидят его в следующих сообщениях."
    )


@router.message(Command("emojipack"))
async def cmd_emojipack(message: Message, command: CommandObject, settings: Settings) -> None:
    """/emojipack [ссылки на наборы] — оформить бота эмодзи из наборов разом (без выбора по одному).
    Можно прислать вместе с командой премиум-эмодзи из нужных наборов. Пусто — наборы по умолчанию."""
    from slidelab.telegram.premium import DEFAULT_PACKS, EmojiStore, decorate, pack_name, summary

    if message.bot is None:
        return
    names = [pack_name(a) for a in (command.args or "").split() if not a.startswith("<")]
    ids = [e.custom_emoji_id for e in (message.entities or []) if e.type == "custom_emoji" and e.custom_emoji_id]
    if ids:
        stickers = await message.bot.get_custom_emoji_stickers(ids[:200])
        for st in stickers:
            if st.set_name and st.set_name not in names:
                names.append(st.set_name)
    names = [n for n in names if n] or list(DEFAULT_PACKS)
    store = EmojiStore(settings.content_dir / "emoji.json")
    picked, missing = await decorate(message.bot, store, names)
    await message.answer(summary(picked, names, missing))


def strip_btn(key: str) -> str:
    from slidelab.core.enums import Lang
    from slidelab.core.i18n import TEXTS

    return TEXTS[Lang.RU].get(key, key)


@router.message(Command("demo"))
async def cmd_demo(message: Message, settings: Settings) -> None:
    """/demo — открыть в приложении показ эффектов пакета (оплата, последняя презентация) без настоящего заказа."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

    base = settings.webapp_url.split("#")[0].split("?")[0].rstrip("/")
    if settings.legacy_webapp or not base.startswith("https://"):
        await message.answer("Приложение сейчас недоступно — нет ссылки.")
        return
    await message.answer(
        "🎬 Демо эффектов пакета — без заказов и списаний.",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="Открыть демо", web_app=WebAppInfo(url=f"{base}/?demo=1"))]]
        ),
    )


@router.message(Command("logo"))
async def cmd_logo(message: Message, command: CommandObject, settings: Settings) -> None:
    """/logo — логотип на аватар бота (avatar_bot.png, с подписью «Bot») и канала (avatar_mono.png)."""
    from aiogram.exceptions import TelegramAPIError
    from aiogram.types import FSInputFile, InputProfilePhotoStatic

    path = settings.content_dir / "media" / "avatar_mono.png"
    if not path.exists():
        await message.answer(f"Нет файла <code>{html.escape(str(path))}</code>.")
        return
    bot_path = settings.content_dir / "media" / "avatar_bot.png"
    if not bot_path.exists():
        bot_path = path
    bot = message.bot
    assert bot is not None
    report = []
    try:
        await bot.set_my_profile_photo(photo=InputProfilePhotoStatic(photo=FSInputFile(bot_path)))
        report.append("бот — готово")
    except TelegramAPIError as e:
        report.append(f"бот — не вышло ({html.escape(str(e))[:200]}). Можно вручную: @BotFather → /setuserpic")
    try:
        await bot.set_chat_photo(chat_id=settings.channel, photo=FSInputFile(path))
        report.append("канал — готово")
    except TelegramAPIError as e:
        report.append(
            f"канал — не вышло ({html.escape(str(e))[:200]}). Нужно право бота «Изменение профиля канала» "
            "в админах канала, или поставьте фото вручную"
        )
    await message.answer("<b>Логотип</b>\n" + "\n".join(f"— {r}" for r in report))


@router.message(Command("test"))
async def cmd_test(message: Message, command: CommandObject, session: AsyncSession, user: User, flows: Flows) -> None:
    """/test <тема> — тестовый заказ от себя: бесплатный, сразу оплаченный, проходит весь конвейер."""
    topic = (command.args or "").strip()
    if len(topic) < 3:
        await message.answer(
            "🧪 Тестовый заказ: <code>/test тема презентации</code>\n"
            "15 слайдов, наш дизайн, без спешки. Бесплатно, без баллов, не попадает в /stats.\n"
            "Нужны другие параметры — оформите в Mini App с галочкой «Тестовый заказ»."
        )
        return
    lang = user.lang or Lang.RU
    draft = OrderDraft(
        topic=topic[:200],
        slides=SlideTier.S10,
        deadline=Deadline.RELAXED,
        pres_lang=lang,
        design=Design.OURS,
        test=True,
    )
    order = await OrderService(session).create(user.id, draft, source=OrderSource.CHAT, ui_lang=lang, test=True)
    await session.commit()
    await flows.order_created(order, user)
    await session.commit()
    await message.answer(f"🧪 Тестовый заказ <b>#{order.id}</b> создан: {html.escape(order.topic)}")


@router.message(Command("mcp"))
async def cmd_mcp(message: Message, settings: Settings) -> None:
    """/mcp — адрес коннектора «SlideLab» для Claude: заказы видны в Claude напрямую. Только владельцу."""
    from slidelab.api.mcp_server import mcp_path

    if message.from_user is None or message.from_user.id != settings.admin_id:
        await message.answer("Адрес коннектора показывается только владельцу.")
        return
    path = mcp_path(settings)
    base = (settings.webhook_url or "").rstrip("/")
    if not path or not base:
        await message.answer("Коннектор работает только в облачном боте с PIPELINE_KEY.")
        return
    await message.answer(
        "🔌 <b>Коннектор SlideLab для Claude</b>\n\n"
        f"<code>{html.escape(base + path + '/')}</code>\n\n"
        "claude.ai → Настройки → Коннекторы → Добавить свой коннектор → название SlideLab, этот адрес.\n"
        "Адрес — как пароль: никому не пересылайте. Поменять — сменить PIPELINE_KEY в настройках сервера."
    )
