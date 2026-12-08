"""Премиум-эмодзи в сообщениях и на кнопках бота.

С Bot API 9.4 бот может показывать анимированные премиум-эмодзи в личных чатах и группах,
если у владельца бота есть Telegram Premium. Каналы не поддерживаются.

Как устроено:
- в текстах (core/i18n) стоят метки ⟦ключ⟧ или ⟦ключ|запасной эмодзи⟧;
- владелец присылает боту «/emoji ключ <премиум-эмодзи>» — id сохраняется в content/emoji.json;
- перед отправкой каждого сообщения middleware меняет метку на <tg-emoji>, а если для ключа
  ничего не выбрано — на запасной эмодзи (или убирает метку совсем). Клиент меток не видит никогда;
- кнопкам меню и анкеты (ключи btn_*, ds_*, dl_*, fmt_*…) ставится значок icon_custom_emoji_id.
"""

from __future__ import annotations

import html
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import InlineKeyboardMarkup, ReplyKeyboardMarkup

log = logging.getLogger(__name__)

MARK = re.compile(r"⟦([a-z_]+)(?:\|([^⟧]*))?⟧ ?")

# Метки в текстах: ключ → что это (для подсказки в /emoji)
MARKS: dict[str, str] = {
    "logo": "приветствие и главное меню",
    "price": "цены и оплата",
    "pack": "пакеты",
    "gift": "подарок за пакет",
    "works": "примеры работ",
    "help": "вопросы и ответ менеджера",
    "order": "заказ принят",
    "cover": "обложка готова",
    "paid": "оплата получена",
    "done": "презентация готова",
    "revise": "правки",
    "orders": "мои заказы",
    "star": "звёзды Telegram",
    "points": "баллы за покупки",
}

# Поля сообщения, где может быть текст с метками
TEXT_FIELDS = ("text", "caption")


class EmojiStore:
    """content/emoji.json: {"marks": {"logo": {"id": "...", "alt": "💎"}}, "buttons": {"btn_new": {...}}}."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._mtime = -1.0
        self._data: dict[str, dict[str, dict[str, str]]] = {"marks": {}, "buttons": {}}

    def data(self) -> dict[str, dict[str, dict[str, str]]]:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            return {"marks": {}, "buttons": {}}
        if mtime != self._mtime:
            with self._lock:
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    self._data = {"marks": dict(raw.get("marks") or {}), "buttons": dict(raw.get("buttons") or {})}
                except (OSError, ValueError) as e:
                    log.warning("emoji.json не прочитан: %s", e)
                self._mtime = mtime
        return self._data

    def set(self, group: str, key: str, emoji_id: str | None, alt: str = "") -> None:
        data = {g: dict(v) for g, v in self.data().items()}
        if emoji_id:
            data[group][key] = {"id": emoji_id, "alt": alt}
        else:
            data[group].pop(key, None)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)


def render(text: str, marks: dict[str, dict[str, str]], premium: bool) -> str:
    """Метки → <tg-emoji> (premium) или запасной эмодзи / ничего."""
    if "⟦" not in text:
        return text

    def sub(m: re.Match[str]) -> str:
        key, fallback = m.group(1), m.group(2) or ""
        item = marks.get(key)
        if premium and item and item.get("id"):
            alt = html.escape(item.get("alt") or fallback or "⭐")
            return f'<tg-emoji emoji-id="{html.escape(item["id"])}">{alt}</tg-emoji> '
        return f"{fallback} " if fallback else ""

    return MARK.sub(sub, text)


def strip(text: str) -> str:
    """Убрать метки совсем — для мест, где разметка не нужна (Mini App, логи)."""
    return render(text, {}, premium=False)


def _button_keys() -> dict[str, str]:
    """Текст кнопки на любом языке → ключ (btn_new, ds_ours…)."""
    from slidelab.core.i18n import TEXTS

    out: dict[str, str] = {}
    for texts in TEXTS.values():
        for key, value in texts.items():
            if key.startswith(("btn_", "ds_", "dl_", "fmt_", "slides_", "plang_", "x_")) and "{" not in value:
                out.setdefault(strip(value), key)
    return out


def button_keys() -> dict[str, str]:
    global _BUTTONS
    if _BUTTONS is None:
        _BUTTONS = _button_keys()
    return _BUTTONS


_BUTTONS: dict[str, str] | None = None


def _with_icons(markup: Any, icons: dict[str, dict[str, str]], with_icons: bool = True) -> Any:
    """Значки (премиум-эмодзи) и цвет кнопок. Цвет работает и без Premium, значки — только с ним."""
    if not isinstance(markup, (ReplyKeyboardMarkup, InlineKeyboardMarkup)):
        return markup
    keys = button_keys()
    attr = "keyboard" if isinstance(markup, ReplyKeyboardMarkup) else "inline_keyboard"
    changed = False
    rows = []
    for row in getattr(markup, attr):
        new_row = []
        for btn in row:
            key = keys.get(btn.text) or ""
            item = icons.get(key) if with_icons else None
            upd: dict[str, Any] = {}
            if item and item.get("id") and not getattr(btn, "icon_custom_emoji_id", None):
                upd["icon_custom_emoji_id"] = item["id"]
            if key in STYLES and not getattr(btn, "style", None):
                upd["style"] = STYLES[key]
            if upd:
                btn = btn.model_copy(update=upd)
                changed = True
            new_row.append(btn)
        rows.append(new_row)
    return markup.model_copy(update={attr: rows}) if changed else markup


class PremiumEmojiMiddleware(BaseRequestMiddleware):
    def __init__(self, store: EmojiStore) -> None:
        self.store = store
        self.icons_on = True

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Any:
        try:
            method = self._apply(method)
        except Exception:  # оформление не должно ломать отправку
            log.exception("Премиум-эмодзи: не удалось обработать %s", type(method).__name__)
        return await make_request(bot, method)

    def _apply(self, method: TelegramMethod[TelegramType]) -> TelegramMethod[TelegramType]:
        update: dict[str, Any] = {}
        has_text = any(isinstance(getattr(method, f, None), str) and "⟦" in getattr(method, f) for f in TEXT_FIELDS)
        markup = getattr(method, "reply_markup", None)
        if not has_text and markup is None:
            return method
        data = self.store.data()
        chat_id = getattr(method, "chat_id", None)
        # премиум — только в личных чатах и группах (каналы Telegram не пускает; id канала тоже отрицательный,
        # поэтому для надёжности — только личные чаты)
        premium = isinstance(chat_id, int) and chat_id > 0
        for field in TEXT_FIELDS:
            value = getattr(method, field, None)
            if isinstance(value, str) and "⟦" in value:
                update[field] = render(value, data["marks"], premium)
        if markup is not None and premium:
            new = _with_icons(markup, data["buttons"], with_icons=self.icons_on)
            if new is not markup:
                update["reply_markup"] = new
        return method.model_copy(update=update) if update else method


def install(bot: Bot, content_dir: Path) -> EmojiStore:
    store = EmojiStore(Path(content_dir) / "emoji.json")
    bot.session.middleware(PremiumEmojiMiddleware(store))
    return store


# --- Оформление целиком из наборов эмодзи: владелец ничего не выбирает по одному ---

AUTO_VERSION = 2  # поменяли подбор — бот при запуске переоформит всё, кроме выбранного владельцем вручную

# Живые анимированные наборы по важности: сначала анимированные иконки и эмоции, адаптивные — запасом
DEFAULT_PACKS = (
    "AnimatedIconsEmoji",
    "TgPremiumIcons",
    "FinanceAnimations",
    "MemeEmoji",
    "CherryEmoji",
    "AdaptiveIcons",
    "AdaptivePremium",
)

# По смыслу и неформально: эмоции и жесты там, где это реакция, предметы — где это вещь. По порядку желания.
PREFER: dict[str, tuple[str, ...]] = {
    # метки в текстах
    "logo": ("✨", "🎨", "💎", "⭐"),
    "price": ("🏷", "💸", "💰", "💵"),
    "pack": ("📦", "🗂", "🎁"),
    "gift": ("🎁", "🎉", "🎀", "🥳"),
    "works": ("🔥", "😍", "🖼", "👀"),
    "help": ("🙋", "💬", "🤝", "❓"),
    "order": ("🚀", "📝", "✍", "👌"),
    "cover": ("😍", "🤩", "🖼", "✨"),
    "paid": ("🤑", "💸", "✅", "💳"),
    "done": ("🥳", "🎉", "🏆", "✅"),
    "revise": ("✍", "✏", "🛠", "🔄"),
    "orders": ("📋", "🗂", "📁"),
    "star": ("⭐", "🌟"),
    "points": ("🪙", "💎", "⭐"),
    # кнопки
    "btn_new": ("🚀", "✨", "➕"),
    "btn_app": ("📱", "🚀"),
    "btn_open_app": ("📱", "👉", "🚀"),
    "btn_menu": ("🏠", "📋"),
    "btn_ask": ("💬", "🙋"),
    "btn_help": ("🙋", "❓", "💬"),
    "btn_cancel": ("🙅", "❌", "🚫"),
    "btn_hide": ("🙈", "🗑"),
    "btn_done": ("👌", "✅"),
    "btn_all_good": ("👍", "👌", "✅"),
    "btn_cover_ok": ("😍", "❤", "👍"),
    "btn_cover_change": ("🤔", "🔄", "✏"),
    "btn_cover_complete": ("🚀", "✅"),
    "btn_examples": ("👀", "🖼"),
    "btn_view": ("👀", "🔍"),
    "btn_get_files": ("📥", "📁", "⬇"),
    "btn_language": ("🌍", "🌐"),
    "btn_next": ("👉", "➡"),
    "btn_skip": ("⏭", "🤷", "➡"),
    "btn_orders": ("📋", "🗂"),
    "btn_packages": ("📦", "🗂"),
    "btn_wallet": ("👛", "💼", "💳"),
    "btn_pay": ("💳", "💸"),
    "btn_paid": ("✅", "🤑"),
    "btn_prices": ("🏷", "💰"),
    "btn_phone": ("📞", "☎", "📱"),
    "btn_renew": ("🔁", "🔄"),
    "btn_restart": ("🔄", "🔁"),
    "btn_revise": ("✍", "✏"),
    "btn_send": ("📨", "✈", "📤"),
    "btn_send_revision": ("📨", "✍"),
    "btn_send_gift": ("💌", "🎁"),
    "btn_claim_gift": ("🎁", "🥳"),
    "btn_claim_invite": ("🤝", "🎁"),
    "btn_open_cases": ("🎰", "🎲", "🎁"),
    "btn_open_lucky": ("🍀", "🎰", "🎁"),
    "btn_open_welcome": ("👋", "🎁"),
    "btn_chat_form": ("💬", "📝"),
    "btn_template_later": ("⏳", "⏰"),
    "dl_urgent": ("🔥", "⚡"),
    "dl_normal": ("⏰", "🕒"),
    "dl_relaxed": ("😌", "📅", "🗓"),
    "ds_ours": ("🎨", "✨"),
    "ds_own": ("📎", "📁"),
    "fmt_pptx": ("📊",),
    "fmt_pdf": ("📄",),
    "fmt_png": ("🖼",),
    "fmt_canva": ("🎨",),
    "fmt_gslides": ("📊", "📈"),
    "fmt_all": ("📦",),
    "fmt_sending": ("📤", "✈"),
    "slides_s10": ("📄",),
    "slides_s20": ("📑", "📄"),
    "slides_s30": ("📚", "📑"),
    "x_text": ("📝", "✍"),
    "x_notes": ("🎤", "🗒"),
    "x_humor": ("😂", "😄"),
}

# Цвет кнопок (Bot API 9.4, Premium не нужен): главное действие — синим, «да/готово» — зелёным, отмена — красным.
STYLES: dict[str, str] = {
    "btn_new": "primary",
    "btn_pay": "primary",
    "btn_open_app": "primary",
    "btn_app": "primary",
    "btn_cover_complete": "primary",
    "btn_send_revision": "primary",
    "btn_claim_gift": "success",
    "btn_claim_invite": "success",
    "btn_open_welcome": "success",
    "btn_cover_ok": "success",
    "btn_all_good": "success",
    "btn_paid": "success",
    "btn_cancel": "danger",
}


def _norm(emoji: str) -> str:
    return emoji.replace("\ufe0f", "").replace("\u200d", "").strip()


def pick_from_packs(
    packs: list[list[tuple[str, str]]], skip: set[str] | None = None
) -> dict[str, dict[str, dict[str, str]]]:
    """packs — наборы по важности, в каждом пары (обычный эмодзи, id премиум-эмодзи).
    Для каждой метки и кнопки — самый желанный по смыслу эмодзи из самого важного набора, где он есть.
    Один и тот же значок стараемся не ставить двум разным вещам: если занят — берём другой вариант."""
    index: dict[str, list[tuple[str, str]]] = {}
    for pack in packs:
        for base, emoji_id in pack:
            index.setdefault(_norm(base), []).append((emoji_id, base))
    result: dict[str, dict[str, dict[str, str]]] = {"marks": {}, "buttons": {}}
    buttons = set(button_keys().values())
    used: set[str] = set()
    for key, wanted in PREFER.items():
        if skip and key in skip:
            continue
        group = "marks" if key in MARKS else "buttons" if key in buttons else ""
        if not group:
            continue
        options = [o for w in wanted for o in index.get(_norm(w), [])]
        hit = next((o for o in options if o[0] not in used), options[0] if options else None)
        if hit:
            used.add(hit[0])
            result[group][key] = {"id": hit[0], "alt": hit[1]}
    return result


async def load_packs(bot: Bot, names: list[str]) -> tuple[list[list[tuple[str, str]]], list[str]]:
    """Скачать наборы по именам. Возвращает наборы и имена, которые не нашлись."""
    packs: list[list[tuple[str, str]]] = []
    missing: list[str] = []
    for name in names:
        try:
            st = await bot.get_sticker_set(name)
        except Exception:
            missing.append(name)
            continue
        packs.append([(s.emoji or "", s.custom_emoji_id) for s in st.stickers if s.custom_emoji_id])
    return packs, missing


def pack_name(arg: str) -> str:
    """t.me/addemoji/Name, https://t.me/addemoji/Name или просто Name → Name."""
    return arg.rstrip("/").rsplit("/", 1)[-1].split("?")[0].strip()


def _meta_path(store: EmojiStore) -> Path:
    return store.path.with_name("emoji_meta.json")


def read_meta(store: EmojiStore) -> dict[str, Any]:
    try:
        data = json.loads(_meta_path(store).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_meta(store: EmojiStore, meta: dict[str, Any]) -> None:
    _meta_path(store).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def mark_manual(store: EmojiStore, key: str, on: bool = True) -> None:
    """Владелец выбрал эмодзи сам (/emoji) — автоподбор его больше не трогает."""
    meta = read_meta(store)
    manual = set(meta.get("manual") or [])
    manual.add(key) if on else manual.discard(key)
    meta["manual"] = sorted(manual)
    write_meta(store, meta)


async def decorate(
    bot: Bot, store: EmojiStore, names: list[str]
) -> tuple[dict[str, dict[str, dict[str, str]]], list[str]]:
    """Подобрать эмодзи из наборов и сохранить разом. Выбранное владельцем вручную не трогаем."""
    packs, missing = await load_packs(bot, names)
    meta = read_meta(store)
    picked = pick_from_packs(packs, skip=set(meta.get("manual") or []))
    data = {g: dict(v) for g, v in store.data().items()}
    for group, items in picked.items():
        data.setdefault(group, {}).update(items)
    store.path.parent.mkdir(parents=True, exist_ok=True)
    tmp = store.path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(store.path)
    meta["auto"] = AUTO_VERSION
    meta["packs"] = [n for n in names if n not in missing]
    write_meta(store, meta)
    return picked, missing


def summary(picked: dict[str, dict[str, dict[str, str]]], names: list[str], missing: list[str]) -> str:
    """Одно сообщение владельцу: что где теперь стоит."""

    def show(items: dict[str, dict[str, str]]) -> str:
        return " ".join(
            f'<tg-emoji emoji-id="{v["id"]}">{html.escape(v.get("alt") or "⭐")}</tg-emoji>' for v in items.values()
        )

    used = [n for n in names if n not in missing]
    lines = [
        "<b>Оформление обновлено</b>",
        f"Наборы: {', '.join(used) or '—'}" + (f" (не нашлись: {', '.join(missing)})" if missing else ""),
        f"В сообщениях ({len(picked['marks'])}): {show(picked['marks'])}",
        f"На кнопках ({len(picked['buttons'])}): {show(picked['buttons'])}",
        "",
        "Главные кнопки цветные: заказать и оплатить — синие, «нравится» и подарки — зелёные, отмена — красная.",
        "Другой набор: <code>/emojipack</code> и вставьте пару эмодзи из него. Поменять одну: <code>/emoji</code>.",
    ]
    return "\n".join(lines)


async def autodecorate(bot: Bot, content_dir: Path, admin_id: int | None) -> None:
    """При запуске: оформления нет или подбор с тех пор улучшили — подобрать заново и прислать владельцу итог."""
    store = EmojiStore(Path(content_dir) / "emoji.json")
    meta = read_meta(store)
    if store.path.exists() and int(meta.get("auto") or (1 if store.path.exists() else 0)) >= AUTO_VERSION:
        return
    names = list(DEFAULT_PACKS)
    try:
        picked, missing = await decorate(bot, store, names)
    except Exception:
        log.exception("Оформление из наборов не удалось")
        return
    log.info("Премиум-эмодзи подобраны: %s в текстах, %s на кнопках", len(picked["marks"]), len(picked["buttons"]))
    if admin_id:
        try:
            await bot.send_message(admin_id, summary(picked, names, missing))
        except Exception as e:
            log.warning("Итог оформления не отправлен: %s", e)
