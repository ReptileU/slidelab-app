"""Страница оплаты переводом: открывается в браузере по личной подписанной ссылке, вход не нужен."""

import html
from dataclasses import dataclass

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from slidelab.api import payments_flow
from slidelab.api.deps import FlowsDep, SessionDep, SettingsDep
from slidelab.api.paypage_html import TEXTS, message_page, pay_page
from slidelab.api.schemas import OkOut, ReceiptIn
from slidelab.config import Settings
from slidelab.core import repositories as repo
from slidelab.core.enums import Lang, PaymentProvider
from slidelab.core.errors import DomainError, InvalidTransitionError, NotFoundError
from slidelab.core.i18n import t
from slidelab.core.models import Order, User
from slidelab.core.services.orders import PAYABLE
from slidelab.core.services.paylink import PayTarget, read_token
from slidelab.core.services.payments import PaymentService

router = APIRouter(tags=["pay"])

HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",  # ссылка личная — не отдаём её другим сайтам
    "X-Robots-Tag": "noindex, nofollow",
    "X-Frame-Options": "DENY",
}


@dataclass(frozen=True, slots=True)
class Bill:
    target: PayTarget
    user: User
    title: str
    subtitle: str
    amount: int
    order: Order | None = None


async def _bill(token: str, session: SessionDep, settings: Settings) -> Bill | None:
    target = read_token(token, settings)
    user = await session.get(User, target.user_id) if target else None
    if target is None or user is None:
        return None
    lang = user.lang or Lang.RU
    tx = TEXTS[lang]
    if target.order_id is not None:
        order = await session.get(Order, target.order_id)
        if order is None or order.user_id != user.id:
            return None
        return Bill(target, user, tx["order"].format(id=order.id), order.topic[:140], order.price, order)
    assert target.plan is not None
    quote = await PaymentService(session).plan_quote(target.plan, target.credit_id, user.id)
    plan = await repo.get_plan(session, target.plan)
    title = tx["plan"].format(name=t(lang, "plan_" + target.plan.value))
    return Bill(
        target,
        user,
        ("🎁 " if target.gift else "") + title,
        tx["plan_x"].format(days=plan.days),
        quote.amount,
    )


@router.get("/pay/{token}", response_class=HTMLResponse, include_in_schema=False)
async def page(token: str, session: SessionDep, settings: SettingsDep) -> HTMLResponse:
    try:
        bill = await _bill(token, session, settings)
    except DomainError:
        bill = None
    bot = f"https://t.me/{settings.bot_username}"
    if bill is None:
        return HTMLResponse(message_page(Lang.RU, "expired", bot), status_code=404, headers=HEADERS)
    lang = bill.user.lang or Lang.RU
    order = bill.order
    if order is not None and order.is_paid:
        return HTMLResponse(message_page(lang, "paid", bot), headers=HEADERS)
    if bill.amount <= 0 or (order is not None and order.status not in PAYABLE) or not settings.pay_cards:
        return HTMLResponse(message_page(lang, "closed", bot), headers=HEADERS)
    return HTMLResponse(
        pay_page(
            lang,
            title=bill.title,
            subtitle=bill.subtitle,
            amount=bill.amount,
            cards=settings.pay_cards,
            holder=settings.pay_name,
            token=token,
            bot_url=bot,
        ),
        headers=HEADERS,
    )


@router.post("/api/pay/{token}/receipt")
async def receipt(token: str, body: ReceiptIn, session: SessionDep, settings: SettingsDep, flows: FlowsDep) -> OkOut:
    """Скриншот перевода — владельцу с кнопками «Деньги пришли?», как чек из приложения и из чата."""
    bill = await _bill(token, session, settings)
    if bill is None:
        raise NotFoundError("Ссылка на оплату устарела — откройте оплату в боте ещё раз")
    blob, ext = payments_flow.decode_image(body.image)
    payments = PaymentService(session)
    target = bill.target
    if bill.order is not None:
        payment = await payments.for_order(bill.order, PaymentProvider.MANUAL_CARD)
        what = f"заказ #{bill.order.id}"
    elif target.plan is not None:
        payment = await payments.for_plan(
            bill.user.id, target.plan, PaymentProvider.MANUAL_CARD, target.credit_id, as_gift=target.gift
        )
        credit = f" (засчитан #{payment.credit_order_id})" if payment.credit_order_id else ""
        what = ("🎁 в подарок: " if target.gift else "") + f"пакет «{t(None, 'plan_' + target.plan.value)}»{credit}"
    else:  # pragma: no cover — токен всегда про заказ или пакет
        raise InvalidTransitionError("Нечего оплачивать")
    await session.commit()
    if bill.order is not None:
        flows.pipeline.add_note(bill.order.id, "Клиент", "сообщил об оплате переводом на сайте (чек у владельца)")
    await payments_flow.receipt_to_staff(
        flows.n, bill.user, payment, html.escape(what), blob, ext, source="со страницы оплаты"
    )
    await session.commit()
    return OkOut()
