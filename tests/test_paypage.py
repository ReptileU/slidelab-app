"""Страница оплаты /pay/<токен>: подпись, сумма, чек владельцу, состояния «оплачено» и «ссылка устарела»."""

import base64
import time
from typing import Any

import pytest

from slidelab.core.enums import PlanCode
from slidelab.core.models import Order
from slidelab.core.services.paylink import TTL, PayTarget, make_token, read_token
from test_api import ORDER, auth, env  # noqa: F401 — фикстура

SHOT = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff fake jpeg").decode()


@pytest.fixture
def site(env: dict[str, Any]) -> dict[str, Any]:  # noqa: F811
    env["settings"].webhook_url = "https://slidelab.example"
    return env


def path_of(url: str) -> str:
    assert url.startswith("https://slidelab.example/pay/")
    return url.removeprefix("https://slidelab.example")


def test_token_is_signed_and_expires(env: dict[str, Any]) -> None:  # noqa: F811
    s = env["settings"]
    target = PayTarget(5, plan=PlanCode.MONTH, credit_id=12, gift=False)
    token = make_token(target, s)
    assert read_token(token, s) == target
    assert read_token(token.replace("month", "vip"), s) is None
    assert read_token(token, s, now=time.time() + TTL + 5) is None
    for junk in ("", "x", "a.b.c", "привет.мир"):
        assert read_token(junk, s) is None


async def test_order_page_and_receipt(site: dict[str, Any]) -> None:
    c, tg = site["client"], site["tg"]
    draft = {**ORDER, "topic": "<script>alert(1)</script>"}
    oid = (await c.post("/api/orders", json=draft, headers=auth())).json()["id"]
    inv = (await c.post(f"/api/orders/{oid}/invoice", json={"provider": "card", "app": True}, headers=auth())).json()
    assert inv["cards"] == []  # номера карт — только на странице
    path = path_of(inv["url"])
    page = await c.get(path)
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert "8600 0000" in page.text and 'data-copy="86000000"' in page.text and 'data-copy="29000"' in page.text
    assert "<script>alert(1)" not in page.text

    assert (await c.post(f"/api{path}/receipt", json={"image": SHOT})).json() == {"ok": True}
    texts = [m.text for m in tg.of("SendMessage")]
    assert tg.of("SendPhoto") and any(f"Чек со страницы оплаты: заказ #{oid}" in x for x in texts)
    assert any("Деньги пришли?" in x for x in texts)
    assert (await c.post(f"/api{path}/receipt", json={"image": "data:text/plain;base64,aGk="})).status_code >= 400

    async with site["sm"]() as s:
        order = await s.get(Order, oid)
        order.is_paid = True
        await s.commit()
    assert "Уже оплачено" in (await c.get(path)).text
    assert (await c.post(f"/api{path}/receipt", json={"image": SHOT})).status_code == 409


async def test_plan_page_gift_and_bad_link(site: dict[str, Any]) -> None:
    c = site["client"]
    body = {"provider": "card", "app": True, "gift": True}
    inv = (await c.post("/api/packages/month/invoice", json=body, headers=auth())).json()
    path = path_of(inv["url"])
    page = (await c.get(path)).text
    assert "🎁" in page and 'data-copy="64000"' in page
    assert (await c.post(f"/api{path}/receipt", json={"image": SHOT})).status_code == 200
    assert any("в подарок" in m.text for m in site["tg"].of("SendMessage"))
    assert (await c.get(path + "0")).status_code == 404
    assert (await c.post(f"/api{path}0/receipt", json={"image": SHOT})).status_code == 404


async def test_chat_gets_button_instead_of_numbers(site: dict[str, Any]) -> None:
    c, tg = site["client"], site["tg"]
    oid = (await c.post("/api/orders", json=ORDER, headers=auth())).json()["id"]
    await c.post(f"/api/orders/{oid}/invoice", json={"provider": "card"}, headers=auth())
    msg = [m for m in tg.of("SendMessage") if "странице оплаты" in m.text][-1]
    assert "8600" not in msg.text
    urls = [b.url for row in msg.reply_markup.inline_keyboard for b in row if b.url]
    assert (await c.get(path_of(next(u for u in urls if "/pay/" in u)))).status_code == 200


async def test_catalog_hides_card_without_numbers(site: dict[str, Any]) -> None:
    c = site["client"]
    data = (await c.get("/api/catalog")).json()
    assert (data["card"], data["pay_site"]) == (True, True)
    site["settings"].pay_uzum = ""
    data = (await c.get("/api/catalog")).json()
    assert (data["card"], data["pay_site"]) == (False, False)
