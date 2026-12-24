"""Счёт из Mini App: звёзды и Click — ссылка для openInvoice, перевод — реквизиты и кнопка «Я оплатил» в чат."""

import base64
import binascii
import html
import logging

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, LabeledPrice

from slidelab.api.schemas import InvoiceOut, PayCardOut
from slidelab.core.enums import PaymentProvider, PlanCode
from slidelab.core.errors import DomainError, InvalidTransitionError
from slidelab.core.i18n import money
from slidelab.core.models import Order, Payment, User
from slidelab.core.services.packages import Credit
from slidelab.core.services.paylink import PayTarget, pay_url
from slidelab.core.services.payments import invoice_amount
from slidelab.telegram import keyboards as kb
from slidelab.telegram import views
from slidelab.telegram.notifier import Notifier

log = logging.getLogger(__name__)
MAX_RECEIPT = 3_000_000


def online_provider(notifier: Notifier, name: str) -> PaymentProvider:
    """«stars» или «click» из приложения → способ оплаты, если он включён."""
    if name == "click":
        if notifier.settings.click_provider_token is None:
            raise InvalidTransitionError("Оплата через Click пока не подключена — выберите другой способ")
        return PaymentProvider.CLICK
    if not notifier.settings.stars:
        raise InvalidTransitionError("Оплата звёздами сейчас выключена — выберите перевод на карту")
    return PaymentProvider.STARS


async def online_invoice(payment: Payment, title: str, description: str, *, notifier: Notifier) -> InvoiceOut:
    token = notifier.settings.click_provider_token
    click = payment.provider is PaymentProvider.CLICK
    try:
        url = await notifier.bot.create_invoice_link(
            title=title[:32],
            description=description[:255],
            payload=f"pay:{payment.id}",
            currency=payment.currency,
            prices=[LabeledPrice(label=title[:32], amount=invoice_amount(payment))],
            provider_token=token.get_secret_value() if click and token else None,
        )
    except TelegramAPIError as e:
        if not click:
            raise
        log.error("Счёт Click не создался: %s", e)
        raise InvalidTransitionError("Click сейчас не отвечает — выберите другой способ оплаты") from None
    return InvoiceOut(provider="click" if click else "stars", url=url, amount=payment.amount, currency=payment.currency)


async def card_in_chat(
    notifier: Notifier,
    user: User,
    amount: int,
    *,
    order: Order | None = None,
    plan: PlanCode | None = None,
    credit: Credit | None = None,
) -> InvoiceOut:
    """Реквизиты — в чат с ботом: там клиент нажмёт «Я оплатил» и пришлёт чек."""
    await notifier.send_pay(user, amount=amount, order=order, plan=plan, credit=credit)
    return InvoiceOut(provider="card", amount=amount, currency="UZS")


def card_in_app(notifier: Notifier, amount: int, target: PayTarget) -> InvoiceOut:
    """Перевод из приложения: на сервере — ссылка на страницу оплаты, иначе реквизиты прямо в приложение."""
    url = pay_url(target, notifier.settings)
    if url:
        return InvoiceOut(provider="card", url=url, amount=amount, currency="UZS")
    cards = notifier.settings.pay_cards
    if not cards:
        raise InvalidTransitionError("Перевод на карту сейчас недоступен — выберите другой способ")
    return InvoiceOut(
        provider="card",
        amount=amount,
        currency="UZS",
        cards=[PayCardOut(label=label, number=number) for label, number in cards],
        name=notifier.settings.pay_name,
    )


def decode_image(raw: str) -> tuple[bytes, str]:
    """data:image/...;base64,... → байты и расширение. Только JPEG/PNG/WebP разумного размера."""
    data = raw.split(",", 1)[1] if raw.startswith("data:") else raw
    try:
        blob = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise DomainError("Не получилось прочитать скриншот — попробуйте другой файл") from None
    if blob[:4] == b"\x89PNG":
        ext = "png"
    elif blob[:2] == b"\xff\xd8":
        ext = "jpg"
    elif blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        ext = "webp"
    else:
        raise DomainError("Пришлите скриншот картинкой (JPG или PNG)")
    if len(blob) > MAX_RECEIPT:
        raise DomainError("Скриншот слишком большой — до 3 МБ")
    return blob, ext


async def receipt_to_staff(
    notifier: Notifier,
    user: User,
    payment: Payment,
    what: str,
    blob: bytes,
    ext: str,
    *,
    source: str = "из приложения",
) -> None:
    """Чек из приложения — владельцу, как чек из чата: подпись, скриншот и кнопки «Деньги пришли?»."""
    await notifier.staff(
        f"🧾 <b>Чек {source}: {what}</b> · {money(payment.amount)} сум\n"
        f"{html.escape(views.client_name(user))} · ID: <code>{user.tg_id}</code>\n"
        "Проверьте поступление на карту 👇",
        user=user,
    )
    chat_id = notifier.settings.staff_chat_id
    if chat_id is not None:
        try:
            thread = await notifier.topic(user)
            file = BufferedInputFile(blob, filename=f"check_{payment.id}.{ext}")
            try:
                await notifier.bot.send_photo(chat_id, file, message_thread_id=thread)
            except TelegramAPIError:  # необычный формат или размер — отправим файлом
                await notifier.bot.send_document(chat_id, file, message_thread_id=thread)
        except TelegramAPIError as e:
            log.error("Не удалось переслать чек: %s", e)
    await notifier.staff("Деньги пришли?", kb.staff_receipt(payment.id), user=user)
