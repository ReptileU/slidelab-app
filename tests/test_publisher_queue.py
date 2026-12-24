"""Очередь постов канала: старый неотвеченный пост не держит новые."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest

from fakes import make_bot
from slidelab.bot import publisher


async def test_overdue_posts_do_not_block_new(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(publisher, "POSTS_DIR", tmp_path)
    monkeypatch.setattr(publisher, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(publisher, "_cfg", {"admin_id": 1})

    def post(name: str, days: int) -> None:
        when = datetime.now() + timedelta(days=days)
        (tmp_path / f"{name}.txt").write_text(f"time: {when:%Y-%m-%d %H:%M}\n---\n{name}", encoding="utf-8")

    def status() -> dict[str, str]:
        state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
        return {k: v["status"] for k, v in state.items()}

    bot, _ = make_bot()
    post("old1", -20)
    post("old2", -10)
    await publisher.tick(bot)
    assert status() == {"old1": "review", "old2": "queued"}
    await publisher.tick(bot)
    assert status()["old2"] == "queued"  # просроченные — по одному, а не каждую минуту

    post("new1", 1)
    post("new2", 2)
    await publisher.tick(bot)
    assert status() == {"old1": "review", "old2": "queued", "new1": "review", "new2": "queued"}
    await publisher.tick(bot)
    assert status()["new2"] == "queued"  # ждём ответа на new1


async def test_carousel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(publisher, "BASE_DIR", tmp_path)
    for n in range(3):
        (tmp_path / f"{n}.jpg").write_bytes(b"x")
    path = tmp_path / "p.txt"
    head = "time: 2027-01-01 10:00\nimages: 0.jpg, 1.jpg, 2.jpg\ncarousel: yes"
    path.write_text(head + "\n---\n<b>А</b>\nБ", encoding="utf-8")
    bot, tg = make_bot()
    post = publisher.parse_post(path)
    assert (await publisher.send_post(bot, 1, post))["kind"] == "carousel"
    rich = tg.of("SendRichMessage")[-1].rich_message
    assert rich.html.count("<img") == len(rich.media) == 3 and rich.html.endswith("<p><b>А</b></p><p>Б</p>")

    async def refuse(*_: object, **__: object) -> None:
        raise TelegramBadRequest(method=tg.of("SendRichMessage")[-1], message="RICH_MESSAGE_INVALID")

    monkeypatch.setattr(type(bot), "send_rich_message", refuse)
    monkeypatch.setattr(type(bot), "send_media_group", AsyncMock(return_value=[SimpleNamespace(message_id=7)]))
    assert (await publisher.send_post(bot, 1, post))["kind"] == "album"  # карусель не приняли — обычный альбом
