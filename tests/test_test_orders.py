"""Тестовые заказы команды: бесплатные, сразу оплаченные, помечены, не в статистике и не отнимают скидку новичка."""

import json
from typing import Any

import pytest
from sqlalchemy import select

from slidelab.core.enums import OrderStatus
from slidelab.core.models import Order, OrderEvent
from slidelab.core.models.base import utcnow
from test_api import CLIENT_TG, ORDER, auth
from test_api import env as _api_env  # noqa: F401  фикстура клиента API из test_api

ADMIN = 4242


@pytest.fixture
def api_env(_api_env: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    _api_env["client"]._transport.app.state.settings.admin_id = ADMIN
    return _api_env


TEST_ORDER = {**ORDER, "deadline": "relaxed", "test": True}


async def test_staff_creates_free_test_order(api_env: dict[str, Any]) -> None:
    c, tg = api_env["client"], api_env["tg"]
    assert (await c.get("/api/me", headers=auth(ADMIN))).json()["is_staff"] is True
    assert (await c.get("/api/me", headers=auth())).json()["is_staff"] is False

    r = await c.post("/api/orders", json=TEST_ORDER, headers=auth(ADMIN))
    assert r.status_code == 201, r.text
    o = r.json()
    assert o["price"] == 0

    async with api_env["sm"]() as s:
        order = await s.get(Order, o["id"])
        assert order is not None and order.is_test and order.is_paid
    # карточка команде помечена
    cards = [m.text for m in tg.of("SendMessage") if m.text and f"#{o['id']}" in m.text]
    assert cards and cards[0].startswith("🧪 <b>ТЕСТ</b>")
    # дизайнер видит пометку в задании, формат brief.json прежний
    brief = json.loads((api_env["work"] / str(o["id"]) / "brief.json").read_text(encoding="utf-8"))
    assert brief["comment"].startswith("🧪 ТЕСТОВЫЙ ЗАКАЗ") and "test" not in brief
    # скидка новичка у админа не пропала
    assert (await c.get("/api/me", headers=auth(ADMIN))).json()["first_order_price"] is not None


async def test_client_cannot_make_test_order(api_env: dict[str, Any]) -> None:
    c = api_env["client"]
    r = await c.post("/api/orders", json=TEST_ORDER, headers=auth(CLIENT_TG))
    assert r.status_code == 403


async def test_test_orders_not_in_stats(api_env: dict[str, Any]) -> None:
    from slidelab.bot.routers.staff.reports import _reached

    c = api_env["client"]
    await c.post("/api/orders", json=TEST_ORDER, headers=auth(ADMIN))
    async with api_env["sm"]() as s:
        order = (await s.scalars(select(Order))).one()
        s.add(OrderEvent(order_id=order.id, from_status=OrderStatus.NEW, to_status=OrderStatus.COVER))
        await s.commit()
        assert await _reached(s, OrderStatus.COVER, utcnow().replace(year=2000)) == 0
