"""Поддельный Telegram Bot API: запоминает вызовы и отвечает правдоподобными объектами."""

import types
import typing
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from itertools import count
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import TelegramMethod
from aiogram.types import (
    BotFullInfo,
    Chat,
    Document,
    File,
    ForumTopic,
    Message,
    MessageId,
    PhotoSize,
    PreparedInlineMessage,
    TelegramObject,
)

TOKEN = "42:TEST-token-for-slidelab"


class FakeSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod[Any]] = []
        self._ids = count(100)
        self.widgets = False  # виджеты Bot API 10.4: по умолчанию «не поддерживаются» — работает прежняя анкета

    def of(self, name: str) -> list[Any]:
        return [c for c in self.calls if type(c).__name__ == name]

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout: int | None = None) -> Any:
        self.calls.append(method)
        if type(method).__name__ == "SendWidget" and not self.widgets:
            raise TelegramBadRequest(method=method, message="Not Found: method not found")
        result = self._result(method, method.__returning__)
        # как в настоящем aiogram: ответы привязаны к боту (message.delete() и т.п. работают)
        return result.as_(bot) if isinstance(result, TelegramObject) else result

    def _result(self, method: TelegramMethod[Any], returning: Any) -> Any:
        origin = typing.get_origin(returning)
        if origin in (typing.Union, types.UnionType):
            returning = typing.get_args(returning)[0]
        if returning is bool:
            return True
        if returning is str:
            return "https://t.me/$fake_invoice"
        if returning is Message:
            chat_id = getattr(method, "chat_id", 1)
            photo = (
                [PhotoSize(file_id=f"photo{next(self._ids)}", file_unique_id="u", width=1280, height=720)]
                if type(method).__name__ == "SendPhoto"
                else None
            )
            document = (
                Document(file_id=f"doc{next(self._ids)}", file_unique_id="u")
                if type(method).__name__ == "SendDocument"
                else None
            )
            return Message(
                message_id=next(self._ids),
                date=datetime.now(UTC),
                chat=Chat(id=int(chat_id), type="private"),
                photo=photo,
                document=document,
            )
        if returning is PreparedInlineMessage:
            return PreparedInlineMessage(id=f"prep{next(self._ids)}", expiration_date=datetime.now(UTC))
        if returning is MessageId:
            return MessageId(message_id=next(self._ids))
        if returning is ForumTopic:
            return ForumTopic(message_thread_id=next(self._ids), name="topic", icon_color=0)
        if returning is File:
            return File(file_id="f", file_unique_id="u", file_path="cover.jpg")
        if returning is BotFullInfo:
            flags = {k: False for k, f in BotFullInfo.model_fields.items() if f.annotation is bool}
            return BotFullInfo.model_validate({**flags, "id": 42, "is_bot": True, "first_name": "SlideLab"})
        return True

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        yield b"\x89PNG fake"

    async def close(self) -> None:
        pass


def make_bot() -> tuple[Bot, FakeSession]:
    from pathlib import Path

    from slidelab.telegram import premium

    session = FakeSession()
    bot = Bot(TOKEN, session=session)
    premium.install(bot, Path("/nonexistent-slidelab-content"))  # как в проде: метки ⟦…⟧ не доходят до клиента
    return bot, session
