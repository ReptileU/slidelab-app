"""Оформление бота из наборов эмодзи и цвет кнопок."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from slidelab.core.enums import Lang
from slidelab.core.i18n import TEXTS
from slidelab.telegram import premium


def test_pick_prefers_first_pack_and_best_emoji() -> None:
    packs = [
        [("💰", "p1-money"), ("📦", "p1-box")],
        [("💎", "p2-gem"), ("💰", "p2-money"), ("❌", "p2-x")],
    ]
    picked = premium.pick_from_packs(packs)
    assert picked["marks"]["price"]["id"] == "p1-money"  # тот же эмодзи — из первого набора
    assert picked["marks"]["logo"]["id"] == "p2-gem"
    assert picked["buttons"]["btn_cancel"]["id"] == "p2-x"
    assert "help" not in picked["marks"]  # подходящего нет — не трогаем


def test_buttons_get_color_without_premium_icons() -> None:
    ru = TEXTS[Lang.RU]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=ru["btn_pay"], callback_data="a")],
            [InlineKeyboardButton(text=ru["btn_cancel"], callback_data="b")],
            [InlineKeyboardButton(text=ru["btn_help"], callback_data="c")],
        ]
    )
    out = premium._with_icons(kb, {"btn_pay": {"id": "123"}}, with_icons=False)
    pay, cancel, helpb = (row[0] for row in out.inline_keyboard)
    assert pay.style == "primary" and pay.icon_custom_emoji_id is None
    assert cancel.style == "danger"
    assert helpb.style is None
    out2 = premium._with_icons(kb, {"btn_pay": {"id": "123"}})
    assert out2.inline_keyboard[0][0].icon_custom_emoji_id == "123"


def test_pack_name_from_link() -> None:
    assert premium.pack_name("https://t.me/addemoji/AdaptiveIcons") == "AdaptiveIcons"
    assert premium.pack_name("t.me/addemoji/AdaptiveLines/") == "AdaptiveLines"


def test_pick_avoids_same_icon_twice_and_skips_manual() -> None:
    packs = [[("💳", "card"), ("💸", "money"), ("🤑", "rich")]]
    picked = premium.pick_from_packs(packs, skip={"btn_wallet"})
    assert picked["marks"]["price"]["id"] == "money"
    assert picked["marks"]["paid"]["id"] == "rich"
    assert picked["buttons"]["btn_pay"]["id"] == "card"  # 💸 уже у цены — берём следующий по смыслу
    assert "btn_wallet" not in picked["buttons"]  # выбран вручную — не трогаем
