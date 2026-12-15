"""Фоновые задачи бота: результат от Claude → владельцу на проверку; сторож застрявших заказов."""

import asyncio
import html
import logging
from datetime import datetime, timedelta

import aiohttp
from aiogram import Bot
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from slidelab.config import Settings
from slidelab.core import repositories as repo
from slidelab.core.enums import Lang
from slidelab.core.models import Order
from slidelab.core.models.base import as_utc, utcnow
from slidelab.core.services.orders import OrderService
from slidelab.core.services.pipeline import KIND_RU, REVIEW_OF, TODO, ReadyReview, safe_name
from slidelab.telegram import keyboards as kb
from slidelab.telegram import views
from slidelab.telegram.flows import Flows
from slidelab.telegram.notifier import Notifier

log = logging.getLogger(__name__)

REVIEW_EVERY = 20  # секунд
STUCK_EVERY = 600
STUCK_REPEAT = timedelta(hours=12)
PACK_EVERY = 1800
PACK_SOON = timedelta(days=3)  # за сколько до конца срока напоминаем
PACK_HOURS = range(9, 21)  # пишем клиенту только днём (время Ташкента)
TASHKENT = timedelta(hours=5)


async def watch_reviews(bot: Bot, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    """Claude кладёт результат в orders/<id>/review/ + review.json → бот присылает владельцу на проверку."""
    while True:
        await asyncio.sleep(REVIEW_EVERY)
        try:
            async with sessionmaker() as session:
                await check_reviews(Flows(Notifier(bot, session, settings)), session)
        except Exception:
            log.exception("Проверка папки заказов")


async def check_reviews(flows: Flows, session: AsyncSession) -> int:
    orders = await repo.orders_in_stages(session, TODO)
    ready = flows.pipeline.ready_reviews(orders)
    for review in ready:
        order = orders.get(review.order_id)
        if order is None:
            continue
        try:
            await _send_review(flows, session, order, review)
        except Exception as e:
            # Один сломанный результат (огромный файл, битая ссылка) не должен держать очередь
            # и слать владельцу одно и то же каждые 20 секунд
            log.exception("Результат заказа #%s не отправлен на проверку", review.order_id)
            flows.pipeline.mark_review_broken(review.order_id, f"не удалось показать результат владельцу: {e}")
            await session.rollback()
            orders = await repo.orders_in_stages(session, TODO)  # после отката объекты устарели
    return len(ready)


async def _send_review(flows: Flows, session: AsyncSession, order: Order, review: ReadyReview) -> None:
    await download_urls(flows, review)
    files = flows.pipeline.review_files_pending(order.id)
    text = (
        f"🤖 <b>{KIND_RU.get(review.kind, review.kind)} к заказу #{order.id} готова — проверьте</b>\n"
        f"«{html.escape(order.topic[:80])}»"
    )
    if review.message:
        text += f"\n\n{html.escape(review.message)[:700]}"
    if review.canva:
        text += f"\n\nПоправить самому: {html.escape(review.canva)}"
    await flows.n.staff(text)
    caption = f"#{order.id} · {KIND_RU.get(review.kind, review.kind)}"
    if files:
        chat_id = flows.settings.staff_chat_id
        if chat_id is not None:
            await flows.send_files(chat_id, files, caption, kb.staff_review(order.id))
    else:
        await flows.n.staff(f"{caption}: файлов нет", kb.staff_review(order.id))
    flows.pipeline.mark_review_sent(order.id)
    OrderService(session).set_stage(order, REVIEW_OF[review.kind])
    await flows.sync(order)
    await session.commit()


async def download_urls(flows: Flows, review: ReadyReview) -> None:
    """Claude может дать ссылки (например, экспорт из Canva) — скачиваем их здесь."""
    if not review.urls:
        return
    folder = flows.pipeline.dir(review.order_id) / "review"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as http:
        for item in review.urls:
            name = safe_name(item.get("name") or "file")
            target = folder / name
            if not target.exists():
                async with http.get(item["url"]) as resp:
                    resp.raise_for_status()
                    data = await resp.read()
                await asyncio.to_thread(target.write_bytes, data)
            flows.pipeline.add_downloaded(review.order_id, name)


async def watch_stuck(bot: Bot, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    """Сторож: заказ не сделан или застрял — предупредить владельца и дать кнопку «Переделать»."""
    await asyncio.sleep(60)
    while True:
        try:
            async with sessionmaker() as session:
                await check_stuck(Flows(Notifier(bot, session, settings)), session)
        except Exception:
            log.exception("Сторож заказов")
        await asyncio.sleep(STUCK_EVERY)


async def check_stuck(flows: Flows, session: AsyncSession) -> int:
    now = utcnow()
    alerted = 0
    for order in await repo.orders_to_watch(session):
        reason = flows.pipeline.stuck_reason(order, now, flows.settings.stuck_hours)
        if reason is None:
            continue
        key, why = reason
        if order.alerted == key and order.alerted_at and now - as_utc(order.alerted_at) < STUCK_REPEAT:
            continue
        await flows.n.staff(
            f"⚠️ <b>Заказ #{order.id} не сделан</b>\n«{html.escape(order.topic[:80])}»\n\n{html.escape(why)[:600]}",
            kb.staff_stuck(order.id, legacy=key == "legacy"),
        )
        order.alerted, order.alerted_at = key, now
        alerted += 1
    await session.commit()
    return alerted


async def watch_packages(bot: Bot, sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    """Напоминание клиенту: в пакете осталась одна презентация или срок скоро выйдет."""
    await asyncio.sleep(90)
    while True:
        try:
            async with sessionmaker() as session:
                await check_packages(Notifier(bot, session, settings), session)
        except Exception:
            log.exception("Напоминания о пакетах")
        await asyncio.sleep(PACK_EVERY)


async def check_packages(notifier: Notifier, session: AsyncSession, now: datetime | None = None) -> int:
    now = now or utcnow()
    if (now + TASHKENT).hour not in PACK_HOURS:
        return 0  # ночью не будим — напомним утром
    sent = 0
    for pkg in await repo.packages_to_remind(session, now, now + PACK_SOON):
        user = await repo.get_user(session, pkg.user_id)
        lang = user.lang or Lang.RU
        key = "pkg_remind_last" if pkg.left == 1 else "pkg_remind_soon"
        settings = notifier.settings
        markup = None if settings.legacy_webapp else kb.renew_pack(lang, settings.webapp_url)
        await notifier.client(user, key, markup, left=pkg.left, date=views.date_short(pkg.expires_at))
        pkg.reminded_at = now  # даже если клиент заблокировал бота — второй раз не пробуем
        await session.commit()
        sent += 1
    return sent


KEEPALIVE_EVERY = 600  # секунд: бесплатный Render засыпает через 15 минут без входящих запросов


async def keep_awake(url: str) -> None:
    """Сам себя будит через внешний адрес: запрос идёт через прокси Render и считается входящим,
    поэтому сервис не засыпает, а Mini App и бот отвечают сразу (без экрана «SERVICE WAKING UP»)."""
    import aiohttp

    target = url.rstrip("/") + "/api/health"
    while True:
        await asyncio.sleep(KEEPALIVE_EVERY)
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as http,
                http.get(target) as resp,
            ):
                await resp.read()
        except Exception:
            log.warning("Самопинг %s не прошёл", target)
