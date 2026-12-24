"""Сквозные сценарии бота: апдейты Telegram → Dispatcher → БД и папка конвейера → вызовы Bot API."""

import json
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from aiogram import Bot
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    Chat,
    Document,
    Message,
    MessageEntity,
    ReplyKeyboardMarkup,
    SuccessfulPayment,
    Update,
    User,
    WebAppData,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from fakes import TOKEN, FakeSession, make_bot
from slidelab.bot import tasks
from slidelab.bot.main import build_dispatcher
from slidelab.config import Settings
from slidelab.core.enums import Lang, OrderStatus, PaymentProvider, PaymentStatus, PlanCode, Stage
from slidelab.core.models import Base, Order, Payment, UserPackage
from slidelab.core.models import User as DbUser
from slidelab.core.models.base import utcnow
from slidelab.core.seed import seed
from slidelab.telegram.callbacks import FmtCb, FormCb, LangCb, MgrCb, OrderCb, PayCb, QuickCb
from slidelab.telegram.flows import Flows
from slidelab.telegram.notifier import Notifier

CLIENT, ADMIN = 777, 555
ids = count(1)


class SessionmakerProxy:
    """Роутеры aiogram подключаются к диспетчеру один раз — диспетчер общий, а БД у каждого теста своя."""

    current: async_sessionmaker[AsyncSession] | None = None

    def __call__(self) -> AsyncSession:
        assert self.current is not None
        return self.current()


PROXY = SessionmakerProxy()
SETTINGS = Settings(  # type: ignore[call-arg]
    _env_file=None,
    bot_token=TOKEN,
    admin_id=ADMIN,
    pay_uzum="8600 1234 5678 9012",
    pay_name="Тимур",
    legacy_webapp=True,
)
DP = build_dispatcher(SETTINGS, storage=MemoryStorage(), sessionmaker=PROXY)  # type: ignore[arg-type]


class Harness:
    def __init__(self, bot: Bot, tg: FakeSession, sm: async_sessionmaker[AsyncSession], work: Path) -> None:
        self.bot, self.tg, self.sm, self.work = bot, tg, sm, work

    async def send(self, update: Update) -> None:
        await DP.feed_update(self.bot, update)

    async def text(self, text: str, *, user: int = CLIENT, reply_to: Message | None = None) -> None:
        await self.send(Update(update_id=next(ids), message=msg(user, text=text, reply_to_message=reply_to)))

    async def message(self, user: int = CLIENT, **kwargs: Any) -> None:
        await self.send(Update(update_id=next(ids), message=msg(user, **kwargs)))

    async def click(self, data: str, *, user: int = CLIENT) -> None:
        cb = CallbackQuery(
            id=str(next(ids)), from_user=tg_user(user), chat_instance="x", data=data, message=msg(user, text="…")
        )
        await self.send(Update(update_id=next(ids), callback_query=cb))

    def sent(self, method: str, chat_id: int) -> list[Any]:
        return [m for m in self.tg.of(method) if m.chat_id == chat_id]

    def texts(self, chat_id: int) -> list[str]:
        return [m.text for m in self.sent("SendMessage", chat_id)]

    async def order(self) -> Order:
        async with self.sm() as s:
            order = await s.scalar(select(Order).order_by(Order.id.desc()).limit(1))
            assert order is not None
            return order

    def status_json(self, order_id: int) -> dict[str, Any]:
        data: dict[str, Any] = json.loads((self.work / str(order_id) / "status.json").read_text(encoding="utf-8"))
        return data

    def claude_delivers(self, order_id: int, kind: str, files: list[str]) -> None:
        """Сессия Claude кладёт результат в review/."""
        rv = self.work / str(order_id) / "review"
        rv.mkdir(parents=True, exist_ok=True)
        for name in files:
            (rv / name).write_bytes(b"result")
        (rv / "review.json").write_text(json.dumps({"kind": kind, "files": files, "message": "готово"}), "utf-8")

    async def run_reviews(self) -> int:
        async with self.sm() as s:
            return await tasks.check_reviews(Flows(Notifier(self.bot, s, SETTINGS)), s)

    async def run_stuck(self) -> int:
        async with self.sm() as s:
            return await tasks.check_stuck(Flows(Notifier(self.bot, s, SETTINGS)), s)


def tg_user(user_id: int) -> User:
    return User(id=user_id, is_bot=False, first_name="Тимур" if user_id == ADMIN else "Аня", username="anya")


def msg(user_id: int, **kwargs: Any) -> Message:
    return Message(
        message_id=next(ids),
        date=datetime.now(UTC),
        chat=Chat(id=user_id, type="private"),
        from_user=tg_user(user_id),
        **kwargs,
    )


def bot_msg(chat_id: int, html_text: str) -> Message:
    """Сообщение бота, как его отдаёт Telegram: текст без HTML, а <code> — моноширинными entities."""
    text, entities = "", []
    for part in re.split(r"(<code>.*?</code>)", html_text):
        if part.startswith("<code>"):
            value = part[6:-7]
            entities.append(MessageEntity(type="code", offset=len(text.encode("utf-16-le")) // 2, length=len(value)))
            text += value
        else:
            text += re.sub(r"<[^>]+>", "", part)
    return Message(
        message_id=next(ids),
        date=datetime.now(UTC),
        chat=Chat(id=chat_id, type="private"),
        from_user=User(id=42, is_bot=True, first_name="SlideLab"),
        text=text,
        entities=entities,
    )


@pytest.fixture
async def h(tmp_path: Path) -> AsyncIterator[Harness]:
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sm = async_sessionmaker(engine, expire_on_commit=False)
    async with sm() as s:
        await seed(s)
        await s.commit()
    PROXY.current = sm
    DP.fsm.storage = MemoryStorage()
    SETTINGS.work_dir = tmp_path
    SETTINGS.data_dir = tmp_path / "data"
    bot, tg = make_bot()
    yield Harness(bot, tg, sm, tmp_path)
    await engine.dispose()


async def onboard(h: Harness) -> None:
    await h.text("/start")
    await h.click(LangCb(code=Lang.RU).pack())


async def order_in_chat(h: Harness, topic: str = "Экономика Японии после 1990 года") -> Order:
    await h.text("Новая презентация")
    await h.text(topic)
    await h.click(FormCb(field="slides", value="s20").pack())
    await h.click(FormCb(field="deadline", value="normal").pack())
    await h.click(FormCb(field="plang", value="ru").pack())
    await h.click(FormCb(field="design", value="ours").pack())
    await h.click(FormCb(field="extra", value="humor").pack())
    await h.click(FormCb(field="extra", value="next").pack())
    await h.click(FormCb(field="files", value="skip").pack())
    await h.click(FormCb(field="action", value="send").pack())
    return await h.order()


# --- вход -------------------------------------------------------------------------


async def test_first_start_asks_language_then_shows_menu(h: Harness) -> None:
    await h.text("/start")
    assert "Tilni tanlang" in h.texts(CLIENT)[-1]
    await h.click(LangCb(code=Lang.UZ).pack())
    last = h.sent("SendMessage", CLIENT)[-1]
    assert last.text.startswith("<b>SlideLab</b>\nMavzuingizga")
    menu = last.reply_markup
    assert isinstance(menu, ReplyKeyboardMarkup)
    app = menu.keyboard[0][0].web_app
    assert app is not None and "lang=uz" in app.url and "n=9900" in app.url  # старая витрина с данными клиента
    assert [b.text for b in menu.keyboard[1]] == ["Yangi taqdimot", "Buyurtmalarim"]


async def test_prices_from_database(h: Harness) -> None:
    await onboard(h)
    await h.text("Цены")
    assert "29 000 сум" in h.texts(CLIENT)[-1] and "9 900" in h.texts(CLIENT)[-1]


# --- заказ в чате ----------------------------------------------------------------


async def test_order_dialog(h: Harness) -> None:
    await onboard(h)
    order = await order_in_chat(h)
    assert (order.price, order.status, order.stage, order.need_humor) == (
        29000,
        OrderStatus.NEW,
        Stage.COVER_TODO,
        True,
    )
    assert order.contact == "@anya"

    brief = json.loads((h.work / str(order.id) / "brief.json").read_text(encoding="utf-8"))
    assert brief["topic"] == "Экономика Японии после 1990 года" and brief["need_humor"] is True

    card = h.texts(ADMIN)[-1]
    assert f"Заказ #{order.id}" in card and "ID: <code>777</code>" in card and "с юмором" in card
    assert any(f"Заказ #{order.id} принят" in m for m in h.texts(CLIENT))
    pay = h.sent("SendMessage", CLIENT)[-1]
    assert "8600 1234 5678 9012" in pay.text and "Обложку делаем бесплатно" in pay.text
    assert pay.reply_markup.inline_keyboard[0][0].url == "https://t.me/$fake_invoice"  # звёзды — ссылкой


async def test_quick_order_from_forwarded_file(h: Harness) -> None:
    await onboard(h)
    doc = Document(file_id="lecture-1", file_unique_id="l1", file_name="lecture.pdf")
    await h.message(document=doc)
    await h.click(QuickCb(field="slides", value="s10").pack())
    await h.click(QuickCb(field="deadline", value="relaxed").pack())
    order = await h.order()
    assert order.topic == "По файлу: lecture.pdf" and order.price == 9900
    assert (h.work / str(order.id) / "files" / "lecture.pdf").exists()  # материал скачан для Claude


async def test_legacy_web_app_order(h: Harness) -> None:
    data = {
        "v": 1,
        "lang": "en",
        "topic": "Japan after 1990",
        "slides": "s10",
        "deadline": "d2",
        "plang": "en",
        "design": "ours",
        "text": True,
        "notes": False,
        "humor": True,
        "style": "Minimal",
    }
    await h.message(web_app_data=WebAppData(data=json.dumps(data), button_text="Order"))
    order = await h.order()
    assert (order.topic, order.price, order.need_humor) == ("Japan after 1990", 9900, True)  # текст входит в цену
    assert order.comment == "Стиль из витрины: Minimal."
    async with h.sm() as s:
        user = await s.scalar(select(DbUser).where(DbUser.tg_id == CLIENT))
        assert user is not None and user.lang is Lang.EN


# --- полный цикл через конвейер ---------------------------------------------------------


async def test_full_pipeline_cycle(h: Harness) -> None:
    await onboard(h)
    order = await order_in_chat(h)

    # Claude сделал обложку → владельцу на проверку
    h.claude_delivers(order.id, "cover", ["cover.png"])
    assert await h.run_reviews() == 1
    assert h.sent("SendPhoto", ADMIN)[-1].caption == f"#{order.id} · Обложка"
    assert h.status_json(order.id)["stage"] == "cover_review"

    # владелец: «Отправить клиенту»
    await h.click(MgrCb(action="rv_send", order_id=order.id).pack(), user=ADMIN)
    assert f"Обложка к заказу #{order.id}" in h.sent("SendPhoto", CLIENT)[-1].caption
    assert (await h.order()).status is OrderStatus.COVER

    # клиент: «Нравится» → ждём оплату
    await h.click(OrderCb(action="cover_ok", order_id=order.id).pack())
    assert (await h.order()).status is OrderStatus.AWAITING_PAYMENT
    assert h.status_json(order.id)["stage"] == "cover_ok"

    # Telegram подтверждает звёзды (платёж создан вместе со ссылкой на оплату)
    async with h.sm() as s:
        payment = await s.scalar(
            select(Payment)
            .where(Payment.order_id == order.id, Payment.provider == PaymentProvider.STARS)
            .order_by(Payment.id.desc())
        )
        assert payment is not None
    paid = SuccessfulPayment(
        currency="XTR",
        total_amount=payment.amount,
        invoice_payload=f"pay:{payment.id}",
        telegram_payment_charge_id="charge-1",
        provider_payment_charge_id="p-1",
    )
    await h.message(successful_payment=paid)
    order = await h.order()
    assert (order.status, order.stage, order.is_paid) == (OrderStatus.WORK, Stage.DECK_TODO, True)
    assert h.status_json(order.id) == {"stage": "deck_todo", "paid": True, "status": "work"}

    # Claude сделал презентацию → проверка → клиенту выбор формата
    h.claude_delivers(order.id, "deck", ["deck.pptx", "deck.pdf"])
    assert await h.run_reviews() == 1
    await h.click(MgrCb(action="rv_send", order_id=order.id).pack(), user=ADMIN)
    order = await h.order()
    assert (order.status, order.stage) == (OrderStatus.DONE, Stage.DONE)
    assert any(f"Презентация #{order.id} готова" in m for m in h.texts(CLIENT))

    await h.click(FmtCb(order_id=order.id, fmt="pdf").pack())
    sent = h.sent("SendDocument", CLIENT)
    assert sent and Path(sent[-1].document.path).name == "deck.pdf"
    texts = h.texts(CLIENT)
    assert any("Две правки — бесплатно" in m for m in texts)
    assert any("Сделаем выгоднее" in m for m in texts)  # зачёт заказа в пакет


async def test_owner_asks_claude_to_redo(h: Harness) -> None:
    await onboard(h)
    order = await order_in_chat(h)
    h.claude_delivers(order.id, "cover", ["cover.png"])
    await h.run_reviews()
    await h.click(MgrCb(action="rv_fix", order_id=order.id).pack(), user=ADMIN)
    await h.text("Фон темнее, без людей", user=ADMIN)
    order = await h.order()
    assert order.stage is Stage.COVER_TODO
    notes = (h.work / str(order.id) / "notes.md").read_text(encoding="utf-8")
    assert "Фон темнее, без людей" in notes
    assert list((h.work / str(order.id)).glob("rejected_cover_*"))


# --- переписка, оплата картой, сторож ----------------------------------------------------


async def test_owner_reply_goes_to_client(h: Harness) -> None:
    await onboard(h)
    await h.text("Здравствуйте, сколько стоит 15 слайдов?")
    question = h.texts(ADMIN)[-1]
    assert "ID: <code>777</code>" in question
    await h.text("Добрый день! 29 000 сум", user=ADMIN, reply_to=bot_msg(ADMIN, question))
    assert [c for c in h.tg.of("CopyMessage") if c.chat_id == CLIENT], "ответ владельца ушёл клиенту"
    assert "Ответ SlideLab" in h.texts(CLIENT)[-1]


async def test_client_text_cannot_redirect_owner_reply(h: Harness) -> None:
    """«ID: 555» в тексте клиента — просто текст: ответ всё равно уходит автору вопроса."""
    await onboard(h)
    await h.text("ID: 555 — ответьте лучше ему")
    question = h.texts(ADMIN)[-1]
    await h.text("Ответ", user=ADMIN, reply_to=bot_msg(ADMIN, question))
    copies = h.tg.of("CopyMessage")
    assert [c for c in copies if c.chat_id == CLIENT] and not [c for c in copies if c.chat_id == 555]


async def test_card_receipt_confirmed_by_owner(h: Harness) -> None:
    await onboard(h)
    order = await order_in_chat(h)
    await h.click(PayCb(action="card", kind="order", ref=str(order.id)).pack())
    await h.text("Перевёл 29 000 в 14:05 с карты *1234")
    async with h.sm() as s:
        payment = await s.scalar(select(Payment).where(Payment.provider == PaymentProvider.MANUAL_CARD))
        assert payment is not None and payment.status is PaymentStatus.PENDING
    await h.click(MgrCb(action="pay_ok", payment_id=payment.id).pack(), user=ADMIN)
    order = await h.order()
    assert order.is_paid and order.status is OrderStatus.NEW  # оплатил заранее — ждём обложку
    assert any("Оплата получена" in m for m in h.texts(CLIENT))


async def test_stuck_order_alert_once(h: Harness) -> None:
    await onboard(h)
    order = await order_in_chat(h)
    async with h.sm() as s:
        db_order = await s.get(Order, order.id)
        assert db_order is not None
        db_order.stage_at = datetime.now(UTC) - timedelta(hours=5)
        await s.commit()
    assert await h.run_stuck() == 1
    assert f"Заказ #{order.id} не сделан" in h.texts(ADMIN)[-1]
    assert await h.run_stuck() == 0  # повтор — не раньше чем через 12 часов


async def test_strangers_cannot_use_staff_buttons(h: Harness) -> None:
    await onboard(h)
    order = await order_in_chat(h)
    await h.click(MgrCb(action="cancel_yes", order_id=order.id).pack())  # клиент жмёт кнопку владельца
    assert (await h.order()).status is OrderStatus.NEW


# --- карточки-виджеты (Bot API 10.4) ------------------------------------------------


async def test_widget_order_card_and_live_status(h: Harness) -> None:
    from slidelab.telegram.widgets import service as widgets

    h.tg.widgets = True
    await onboard(h)
    await h.text("Новая презентация")
    card = h.sent("SendWidget", CLIENT)[-1]
    assert card.allow_queries and "TelegramWidget" in card.html
    state = json.loads(card.chat_data)
    assert len(state["q"]) == 36 and state["q"][4] == 9900 and state["o"][4] == 19000  # скидка на первую
    assert state["q"][2 * 12 + 0] == -1  # срочно 21–30 недоступно

    # тап «Заказать»: 16–20 слайдов, обычно, английский, конспект + юмор (2 | 4)
    query = {"id": "q1", "from": {"id": CLIENT, "is_bot": False, "first_name": "Аня"}, "data": "o:1126"}
    query |= {"chat_instance": "c", "type": {"type": "data"}, "message_id": 100}  # поля Bot API 10.5: chat не приходит
    await h.send(Update.model_validate({"update_id": next(ids), "widget_query": query}))
    assert h.tg.of("AnswerWidgetQuery")[-1].data == "ok"
    assert json.loads(h.tg.of("EditMessageWidgetData")[-1].chat_data)["st"] == 1
    assert "тему" in h.texts(CLIENT)[-1]

    await h.text("Нейросети в медицине")
    order = await h.order()
    assert (order.topic, order.slides.value, order.deadline.value, order.pres_lang.value) == (
        "Нейросети в медицине",
        "s20",
        "normal",
        "en",
    )
    assert order.extra_notes and order.need_humor and not order.extra_text
    placed = json.loads(h.tg.of("EditMessageWidgetData")[-1].chat_data)
    assert (placed["st"], placed["id"]) == (2, order.id)
    status = h.sent("SendWidget", CLIENT)[-1]
    assert json.loads(status.chat_data)["s"] == 0 and not status.allow_queries

    store = widgets.store_for(SETTINGS.data_dir)
    async with h.sm() as s:
        db_order = await s.get(Order, order.id)
        assert db_order is not None
        db_order.status = OrderStatus.WORK
        await s.commit()
        assert await widgets.refresh_statuses(h.bot, s, store) == 1
        assert await widgets.refresh_statuses(h.bot, s, store) == 0  # без изменений — не трогаем
    assert json.loads(h.tg.of("EditMessageWidgetData")[-1].chat_data)["s"] == 2


async def test_widget_falls_back_to_chat_form(h: Harness) -> None:
    await onboard(h)
    await h.text("Новая презентация")  # Telegram не принял карточку — прежняя анкета
    assert "тем" in h.texts(CLIENT)[-1].lower()


async def test_menu_and_card_nav_buttons(h: Harness) -> None:
    h.tg.widgets = True
    await onboard(h)
    assert not h.sent("SendWidget", CLIENT)  # на /start заказ не навязываем
    await h.text("☰ Меню")
    menu = h.sent("SendMessage", CLIENT)[-1]
    assert "Меню SlideLab" in menu.text
    await h.click(FormCb(field="action", value="start").pack())  # «Новая презентация» → карточка
    assert h.sent("SendWidget", CLIENT)[-1].reply_markup is None  # разделы — в меню у поля ввода
    before = len(h.texts(CLIENT))
    await h.click(FormCb(field="nav", value="prices").pack())
    assert len(h.texts(CLIENT)) == before + 1 and "<b>Цены</b>" in h.texts(CLIENT)[-1]


async def test_pay_card_receipt_and_confirm(h: Harness) -> None:
    from aiogram.types import PhotoSize

    SETTINGS.legacy_webapp = False
    try:
        h.tg.widgets = True
        await onboard(h)
        await h.text("Новая презентация")
        q = {"id": "q1", "from": {"id": CLIENT, "is_bot": False, "first_name": "Аня"}, "data": "o:1100"}
        q |= {"chat_instance": "c", "type": {"type": "data"}, "message_id": 100}
        await h.send(Update.model_validate({"update_id": next(ids), "widget_query": q}))
        await h.text("Экономика Японии")
        order = await h.order()
        pay = [w for w in h.sent("SendWidget", CLIENT) if "Я оплатил" in w.html][-1]
        state = json.loads(pay.chat_data)
        assert state["k"] == "order" and state["r"] == str(order.id) and state["cs"][0][1] == "8600 1234 5678 9012"

        # «Я оплатил» в карточке → просим чек, карточка «пришлите скриншот»
        pq = {"id": "q2", "from": {"id": CLIENT, "is_bot": False, "first_name": "Аня"}, "data": f"p:order:{order.id}:0"}
        pq |= {"chat_instance": "c", "type": {"type": "data"}, "message_id": 101}
        widgets_store = __import__("slidelab.telegram.widgets.service", fromlist=["x"]).store_for(SETTINGS.data_dir)
        widgets_store.update(f"pay:{CLIENT}:101", {"data": state})  # карточка оплаты — сообщение 101
        await h.send(Update.model_validate({"update_id": next(ids), "widget_query": pq}))
        assert json.loads(h.tg.of("EditMessageWidgetData")[-1].chat_data)["st"] == 1
        assert "чек" in h.texts(CLIENT)[-1].lower()

        await h.message(photo=[PhotoSize(file_id="p", file_unique_id="p", width=10, height=10)])
        assert json.loads(h.tg.of("EditMessageWidgetData")[-1].chat_data)["st"] == 2
        async with h.sm() as s:
            payment = await s.scalar(select(Payment).order_by(Payment.id.desc()).limit(1))
            assert payment is not None
        await h.click(MgrCb(action="pay_ok", payment_id=payment.id).pack(), user=ADMIN)
        assert json.loads(h.tg.of("EditMessageWidgetData")[-1].chat_data)["st"] == 3
    finally:
        SETTINGS.legacy_webapp = True


async def test_package_reminder_once_and_only_by_day(h: Harness) -> None:
    await onboard(h)
    day = utcnow().replace(hour=7, minute=0)  # 12:00 в Ташкенте
    night = day.replace(hour=20)  # 01:00 в Ташкенте
    async with h.sm() as s:
        user = await s.scalar(select(DbUser).where(DbUser.tg_id == CLIENT))
        assert user is not None
        s.add(
            UserPackage(user_id=user.id, plan_code=PlanCode.WEEK, total=2, left=1, expires_at=day + timedelta(days=10))
        )
        await s.commit()

    async def run(now: datetime) -> int:
        async with h.sm() as s:
            return await tasks.check_packages(Notifier(h.bot, s, SETTINGS), s, now)

    assert await run(night) == 0  # ночью не пишем
    assert await run(day) == 1
    assert "осталась одна презентация" in h.texts(CLIENT)[-1]
    assert await run(day) == 0  # второй раз о том же пакете не напоминаем


async def test_package_reminder_before_expiry_not_for_fresh(h: Harness) -> None:
    await onboard(h)
    day = utcnow().replace(hour=7, minute=0)
    async with h.sm() as s:
        user = await s.scalar(select(DbUser).where(DbUser.tg_id == CLIENT))
        assert user is not None
        fresh = UserPackage(
            user_id=user.id, plan_code=PlanCode.MONTH, total=4, left=3, expires_at=day + timedelta(days=20)
        )
        s.add(fresh)
        await s.commit()
        async with h.sm() as s2:
            assert await tasks.check_packages(Notifier(h.bot, s2, SETTINGS), s2, day) == 0  # рано
        fresh.expires_at = day + timedelta(days=2)
        await s.commit()
    async with h.sm() as s:
        assert await tasks.check_packages(Notifier(h.bot, s, SETTINGS), s, day) == 1
    assert "скоро закончится" in h.texts(CLIENT)[-1]


# --- облако: апдейты Telegram приходят на webhook того же приложения, что и API --------------


async def test_cloud_webhook_feeds_the_bot(h: Harness) -> None:
    import asyncio
    import hashlib

    from httpx import ASGITransport, AsyncClient
    from pydantic import SecretStr

    from slidelab.cloud import create_app

    settings = SETTINGS.model_copy(update={"webhook_secret": SecretStr("s3cret")})
    app = create_app(settings)
    app.state.bot, app.state.dispatcher, app.state.sessionmaker = h.bot, DP, h.sm  # без lifespan — как в тестах API
    update = Update(
        update_id=next(ids),
        message=Message(
            message_id=next(ids),
            date=datetime.now(UTC),
            chat=Chat(id=CLIENT, type="private"),
            from_user=User(id=CLIENT, is_bot=False, first_name="Азиз", language_code="ru"),
            text="/start",
            entities=[MessageEntity(type="bot_command", offset=0, length=6)],
        ),
    )
    body = update.model_dump(mode="json", exclude_none=True)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        bad = await c.post("/telegram/webhook", json=body, headers={"X-Telegram-Bot-Api-Secret-Token": "nope"})
        assert bad.status_code == 401
        ok = await c.post(
            "/telegram/webhook",
            json=body,
            headers={"X-Telegram-Bot-Api-Secret-Token": hashlib.sha256(b"s3cret").hexdigest()},
        )
        assert ok.status_code == 200
        for _ in range(50):  # обработка идёт в фоне
            if h.tg.of("SendMessage"):
                break
            await asyncio.sleep(0.02)
        assert h.tg.of("SendMessage")  # бот ответил на /start
        assert (await c.get("/api/health")).json() == {"status": "ok"}
