"""Будильник задачи-дизайнера: запуск сразу, когда появилась работа, без повторов и с ключом конвейера."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import FakeClock
from slidelab.bot.wakeup import REPEAT, Waker
from slidelab.config import Settings
from slidelab.core.enums import Stage
from test_pipeline import new_order


def settings(tmp_path: Path) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        bot_token="1:x",
        work_dir=tmp_path,
        webhook_url="https://slidelab-test.onrender.com",
        pipeline_key=SecretStr("pk-123"),
        routine_fire_url="https://api.anthropic.com/v1/claude_code/routines/trig_x/fire",
        routine_fire_token=SecretStr("tok"),
    )


async def test_wakes_once_per_stage_and_repeats_if_untaken(
    session: AsyncSession, clock: FakeClock, make_user: Callable[..., Any], tmp_path: Path
) -> None:
    texts: list[str] = []

    async def fire(text: str) -> bool:
        texts.append(text)
        return True

    order = await new_order(session, clock, make_user)
    await session.commit()
    assert order.stage is Stage.COVER_TODO
    waker = Waker(settings(tmp_path), fire=fire, now=clock)

    assert await waker.check(session) == [order.id]
    assert f"заказ #{order.id}: cover_todo" in texts[0]
    assert "pk-123" not in texts[0]  # самого ключа в тексте нет — только адрес коннектора
    assert "SLIDELAB_MCP=https://slidelab-test.onrender.com/mcp/" in texts[0]

    assert await waker.check(session) == []  # уже будили
    clock.advance(seconds=int(REPEAT.total_seconds()) + 1)
    assert await waker.check(session) == [order.id]  # так и не взяли — будим снова

    # взяли в работу — не трогаем
    (tmp_path / str(order.id) / "review").mkdir(parents=True, exist_ok=True)
    (tmp_path / str(order.id) / "review" / "claim.json").write_text("{}")
    clock.advance(seconds=int(REPEAT.total_seconds()) + 1)
    assert await waker.check(session) == []


async def test_failed_fire_retries_next_check(
    session: AsyncSession, clock: FakeClock, make_user: Callable[..., Any], tmp_path: Path
) -> None:
    calls: list[str] = []

    async def fire(text: str) -> bool:
        calls.append(text)
        return len(calls) > 1  # первый раз сеть упала

    order = await new_order(session, clock, make_user)
    await session.commit()
    waker = Waker(settings(tmp_path), fire=fire, now=clock)
    assert await waker.check(session) == []
    clock.advance(seconds=15)
    assert await waker.check(session) == [order.id]


async def test_silent_without_keys(
    session: AsyncSession, clock: FakeClock, make_user: Callable[..., Any], tmp_path: Path
) -> None:
    alerts: list[str] = []

    async def alert(text: str) -> None:
        alerts.append(text)

    await new_order(session, clock, make_user)
    await session.commit()
    s = settings(tmp_path)
    s.routine_fire_url = None  # ключей нет — заказы берёт задача по расписанию
    waker = Waker(s, now=clock, alert=alert)
    assert await waker.check(session) == []
    assert alerts == []


async def test_tells_staff_once_when_cannot_wake(
    session: AsyncSession, clock: FakeClock, make_user: Callable[..., Any], tmp_path: Path
) -> None:
    alerts: list[str] = []

    async def alert(text: str) -> None:
        alerts.append(text)

    order = await new_order(session, clock, make_user)
    await session.commit()
    s = settings(tmp_path)

    def make() -> Waker:
        w = Waker(s, now=clock, alert=alert)

        async def broken(text: str) -> bool:
            w.error = "API задач ответил 500"
            return False

        w.fire = broken
        return w

    waker = make()
    assert await waker.check(session) == []
    assert len(alerts) == 1 and f"#{order.id} (cover_todo)" in alerts[0] and "500" in alerts[0]
    clock.advance(seconds=15)
    assert await waker.check(session) == []
    assert len(alerts) == 1  # не спамим каждые 15 секунд
    # бот перезапустился (Render проснулся) — память пустая, но повтор не шлём
    assert await make().check(session) == []
    assert len(alerts) == 1
    clock.advance(hours=13)
    await make().check(session)
    assert len(alerts) == 2  # через 12 часов — напомнить можно
