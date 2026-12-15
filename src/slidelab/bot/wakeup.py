"""Будильник задачи-дизайнера: как только по заказу появилась работа — сразу запускаем задачу Claude.

Задача «делать заказы» (Claude Code routine) с триггером API запускается POST-запросом на её адрес
(ROUTINE_FIRE_URL) с токеном (ROUTINE_FIRE_TOKEN) — оба берутся на claude.ai/code/routines → API.
В текст запуска бот кладёт номера и стадии заказов и адрес коннектора SlideLab (api/mcp_server.py):
им задача читает задание и сдаёт результат.

Будим, когда заказ впервые попал в cover_todo / deck_todo / edit_todo, и повторно — если за REPEAT
его так и не взяли (claim.json) и не сдали (review.json / failed.json): за запуск задача делает ≤ 2 заказов.

Если позвать задачу нельзя (нет ключей в настройках бота, ошибка API) — бот ОДИН раз на заказ и стадию пишет об этом
в чат команды, чтобы заказ не лежал молча.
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
WARN_AGAIN = timedelta(hours=12)  # «не смог позвать дизайнера» по тому же заказу и стадии — не чаще
WARN_FILE = "wake_warned.json"
BETA = "experimental-cc-routine-2026-04-01"


class Waker:
    def __init__(
        self,
        settings: Settings,
        fire: Callable[[str], Awaitable[bool]] | None = None,
        now: Callable[[], datetime] | None = None,
        alert: Callable[[str], Awaitable[object]] | None = None,
    ) -> None:
        self.settings = settings
        self.pipeline = Pipeline(settings.work_dir)
        self.fire = fire or self._post
        self.now = now or utcnow
        self.seen: dict[tuple[int, str], datetime] = {}  # (заказ, стадия) → когда будили последний раз
        self.alert = alert
        self.alerted: set[tuple[int, str]] = set()  # о каких (заказ, стадия) уже сказали команде
        self.error = ""  # почему не получилось позвать задачу в последний раз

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
        self.alerted &= live
        if not due:
            return []
        self.error = ""
        if await self.fire(self._text(due)):
            for key in due:
                self.seen[key] = now
                self.alerted.discard(key)
            return [i for i, _ in due]
        if not self.settings.routine_fire_url or not self.settings.routine_fire_token:
            # ключей нет — заказы берёт задача по расписанию (раз в час); молчим, это не ошибка
            for key in due:
                self.seen[key] = now
            return []
        await self._warn([k for k in due if k not in self.alerted and not self._warned_recently(k, now)])
        return []

    def _warned_recently(self, key: tuple[int, str], now: datetime) -> bool:
        """Отметка лежит в папке заказа, а не в памяти: бесплатный Render засыпает и перезапускается,
        и раньше после каждого пробуждения команда получала то же предупреждение заново."""
        data = self.pipeline._read_json(self.pipeline.dir(key[0]) / "review" / WARN_FILE)
        try:
            when = datetime.fromisoformat(str(data.get("at", "")))
        except ValueError:
            return False
        if when.tzinfo is None:
            when = when.replace(tzinfo=now.tzinfo)
        return data.get("stage") == key[1] and now - when < WARN_AGAIN

    async def _warn(self, keys: list[tuple[int, str]]) -> None:
        if not keys or self.alert is None:
            return
        self.alerted.update(keys)
        for order_id, stage in keys:
            rv = self.pipeline.dir(order_id) / "review"
            rv.mkdir(parents=True, exist_ok=True)
            self.pipeline._write_json(rv / WARN_FILE, {"stage": stage, "at": self.now().isoformat()})
        orders = ", ".join(f"#{i} ({stage})" for i, stage in keys)
        why = self.error or "задача-дизайнер не ответила"
        await self.alert(
            f"⚠️ Заказ {orders} ждёт дизайнера, но бот не смог его позвать: {why}.\n"
            "Бот будет пробовать снова сам; про этот заказ напомнит не раньше чем через 12 часов."
        )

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
            self.error = (
                "не заданы ROUTINE_FIRE_URL и ROUTINE_FIRE_TOKEN в настройках бота "
                "(claude.ai/code/routines → задача → API)"
            )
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
                    self.error = f"API задач ответил {r.status}" + (
                        " — проверьте ROUTINE_FIRE_TOKEN" if r.status in (401, 403) else ""
                    )
                    return False
                log.info("Задача-дизайнер запущена")
                return True
        except (aiohttp.ClientError, TimeoutError) as e:
            log.exception("Задача-дизайнер не запустилась")
            self.error = f"сеть: {type(e).__name__}"
            return False


async def loop(
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    alert: Callable[[str], Awaitable[object]] | None = None,
) -> None:
    waker = Waker(settings, alert=alert)
    while True:
        await asyncio.sleep(EVERY)
        try:
            async with sessionmaker() as session:
                await waker.check(session)
        except Exception:
            log.exception("Будильник задачи-дизайнера")
