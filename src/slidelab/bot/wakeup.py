"""Будильник задачи-дизайнера: как только по заказу появилась работа — сразу запускаем задачу Claude.

Задача «делать заказы» (Claude Code routine) с триггером API запускается POST-запросом на её адрес
(ROUTINE_FIRE_URL) с токеном (ROUTINE_FIRE_TOKEN) — оба берутся на claude.ai/code/routines → API.
В текст запуска бот кладёт номера и стадии заказов и адрес коннектора SlideLab (api/mcp_server.py):
им задача читает задание и сдаёт результат.

Будим, когда заказ впервые попал в cover_todo / deck_todo / edit_todo, и повторно — если за REPEAT
его так и не взяли (claim.json) и не сдали (review.json / failed.json): за запуск задача делает ≤ 2 заказов.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

import aiohttp
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from slidelab.config import Settings
from slidelab.core import repositories as repo
from slidelab.core.models.base import utcnow
from slidelab.core.services.pipeline import TODO, Pipeline

log = logging.getLogger(__name__)

EVERY = 15  # секунд
REPEAT = timedelta(minutes=25)
BETA = "experimental-cc-routine-2026-04-01"


class Waker:
    def __init__(
        self,
        settings: Settings,
        fire: Callable[[str], Awaitable[bool]] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.settings = settings
        self.pipeline = Pipeline(settings.work_dir)
        self.fire = fire or self._post
        self.now = now or utcnow
        self.seen: dict[tuple[int, str], datetime] = {}  # (заказ, стадия) → когда будили последний раз

    def _busy(self, order_id: int) -> bool:
        rv = self.pipeline.dir(order_id) / "review"
        return any((rv / name).exists() for name in ("claim.json", "review.json", "failed.json"))

    async def check(self, session: AsyncSession) -> list[int]:
        """Кого будить сейчас. Возвращает номера заказов, ради которых запустили задачу."""
        orders = await repo.orders_in_stages(session, TODO)
        now = self.now()
        due: list[tuple[int, str]] = []
        for order in sorted(orders.values(), key=lambda o: o.id):
            if order.stage is None or self._busy(order.id):
                continue
            key = (order.id, order.stage.value)
            last = self.seen.get(key)
            if last is None or now - last >= REPEAT:
                due.append(key)
        # заказ ушёл со стадии — забываем, чтобы при возврате на неё (новые правки) разбудить снова
        live = {(o.id, o.stage.value) for o in orders.values() if o.stage is not None}
        for key in [k for k in self.seen if k not in live]:
            del self.seen[key]
        if not due:
            return []
        if await self.fire(self._text(due)):
            for key in due:
                self.seen[key] = now
            return [i for i, _ in due]
        return []

    def _text(self, due: list[tuple[int, str]]) -> str:
        """Номера, стадии и адрес коннектора SlideLab (MCP) — им задача работает с заказами, даже если коннектор
        ещё не подключён в claude.ai. Сам PIPELINE_KEY в текст не попадает: адрес из него только выводится."""
        from slidelab.api.mcp_server import mcp_path

        lines = ["Запуск от бота: появилась работа по заказам."]
        lines += [f"- заказ #{i}: {stage}" for i, stage in due]
        base = (self.settings.webhook_url or "").rstrip("/")
        path = mcp_path(self.settings)
        if base and path:
            lines += ["", f"SLIDELAB_MCP={base}{path}/"]
        return "\n".join(lines)

    async def _post(self, text: str) -> bool:
        s = self.settings
        if not s.routine_fire_url or not s.routine_fire_token:
            return False
        headers = {
            "Authorization": f"Bearer {s.routine_fire_token.get_secret_value()}",
            "anthropic-version": "2023-06-01",
            "anthropic-beta": BETA,
            "Content-Type": "application/json",
        }
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as http,
                http.post(s.routine_fire_url, json={"text": text}, headers=headers) as r,
            ):
                if r.status >= 300:
                    log.warning("Задача-дизайнер не запустилась: %s %s", r.status, (await r.text())[:300])
                    return False
                log.info("Задача-дизайнер запущена")
                return True
        except (aiohttp.ClientError, TimeoutError):
            log.exception("Задача-дизайнер не запустилась")
            return False


async def loop(sessionmaker: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    waker = Waker(settings)
    while True:
        await asyncio.sleep(EVERY)
        try:
            async with sessionmaker() as session:
                await waker.check(session)
        except Exception:
            log.exception("Будильник задачи-дизайнера")
