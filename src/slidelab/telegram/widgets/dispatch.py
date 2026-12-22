"""Dispatcher, который отдаёт запросы из карточек (widget_query) в service.handle_query."""

from __future__ import annotations

import logging
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.types import Update

from . import service
from .api import CardQuery

log = logging.getLogger(__name__)
WIDGET_UPDATES = ["widget_query", "shared_widget_query"]


class WidgetDispatcher(Dispatcher):
    async def feed_update(self, bot: Bot, update: Update, **kwargs: Any) -> Any:
        query = update.widget_query or update.shared_widget_query
        if query is not None:
            try:
                await service.handle_query(self, bot, CardQuery.of(query))
            except Exception:
                log.exception("Запрос из карточки не обработан")
            return None
        return await super().feed_update(bot, update, **kwargs)

    def resolve_used_update_types(self, skip_events: set[str] | None = None) -> list[str]:
        # обработчиков в роутерах у этих событий нет — просим Telegram присылать их явно
        used = super().resolve_used_update_types(skip_events)
        return [*used, *(u for u in WIDGET_UPDATES if u not in used)]
