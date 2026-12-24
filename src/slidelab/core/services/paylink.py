"""Личная ссылка на страницу оплаты (/pay/<токен>): что оплачивает клиент, подписано ключом бота.

Сумма в ссылку не входит — страница считает её заново, поэтому подменить её нельзя.
"""

import hashlib
import hmac
import time
from dataclasses import dataclass

from slidelab.config import Settings
from slidelab.core.enums import PlanCode

TTL = 7 * 24 * 60 * 60


@dataclass(frozen=True, slots=True)
class PayTarget:
    user_id: int
    order_id: int | None = None
    plan: PlanCode | None = None
    credit_id: int | None = None  # заказ, который засчитывается в пакет
    gift: bool = False


def _sign(body: str, settings: Settings) -> str:
    key = hashlib.sha256(b"pay-page:" + settings.bot_token.get_secret_value().encode()).digest()
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()[:32]


def make_token(target: PayTarget, settings: Settings, *, now: float | None = None) -> str:
    kind, ref = ("p", target.plan.value) if target.plan else ("o", str(target.order_id))
    expires = int(now if now is not None else time.time()) + TTL
    body = f"{kind}.{ref}.{target.user_id}.{target.credit_id or 0}.{int(target.gift)}.{expires}"
    return f"{body}.{_sign(body, settings)}"


def read_token(token: str, settings: Settings, *, now: float | None = None) -> PayTarget | None:
    """None — ссылка подделана, испорчена или устарела."""
    body, _, sig = token.rpartition(".")
    if not hmac.compare_digest(sig.encode(), _sign(body, settings).encode()):
        return None
    kind, ref, user_id, credit, gift, expires = body.split(".")
    if int(expires) < (now if now is not None else time.time()):
        return None
    if kind == "p":
        return PayTarget(int(user_id), plan=PlanCode(ref), credit_id=int(credit) or None, gift=gift == "1")
    return PayTarget(int(user_id), order_id=int(ref))


def pay_url(target: PayTarget, settings: Settings) -> str | None:
    """Адрес страницы оплаты или None, если её нет (бот на компьютере, выключена, карты не заданы)."""
    if not (settings.pay_site and settings.webhook_url and settings.pay_cards):
        return None
    return f"{settings.webhook_url.rstrip('/')}/pay/{make_token(target, settings)}"
