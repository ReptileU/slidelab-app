"""Очередь постов канала: старый неотвеченный пост не держит новые."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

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
