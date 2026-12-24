"""Лимиты карточек-виджетов и запрос из карточки в удобном виде (сами методы — в aiogram)."""

from __future__ import annotations

import zlib
from dataclasses import dataclass

from aiogram.types import SharedWidgetQuery, User, WidgetQuery

HTML_MAX = 32768  # байт UTF-8
HTML_ZLIB_MAX = 4096  # байт после zlib -9
DATA_MAX = 1024  # байт состояния (chat_data / public_data)


class WidgetTooLarge(ValueError):
    pass


def check_html(html: str) -> str:
    raw = html.encode()
    packed = len(zlib.compress(raw, 9))
    if len(raw) > HTML_MAX or packed > HTML_ZLIB_MAX:
        raise WidgetTooLarge(f"виджет {len(raw)} байт, сжатый {packed} (лимиты {HTML_MAX}/{HTML_ZLIB_MAX})")
    return html


def check_data(data: str) -> str:
    if len(data.encode()) > DATA_MAX:
        raise WidgetTooLarge(f"состояние виджета {len(data.encode())} байт > {DATA_MAX}")
    return data


@dataclass(frozen=True)
class CardQuery:
    """Запрос из карточки: TelegramWidget.request(data) → бот."""

    id: str
    data: str
    user: User
    chat_id: int
    message_id: int | None

    @classmethod
    def of(cls, q: WidgetQuery | SharedWidgetQuery) -> CardQuery:
        # Карточки работают только в личных чатах, поэтому без chat номер чата — это номер клиента
        chat = q.chat if isinstance(q, WidgetQuery) else None
        message_id = q.message_id if isinstance(q, WidgetQuery) else None
        return cls(q.id, q.data, q.from_user, chat.id if chat else q.from_user.id, message_id)
