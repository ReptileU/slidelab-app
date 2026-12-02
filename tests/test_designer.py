"""Дизайнер на Claude API: цикл инструментов, сдача слайдов, воркер заказов (API и браузер подменены)."""

import json
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from anthropic.types import Message
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from conftest import FakeClock
from slidelab.config import Settings
from slidelab.core.services.pipeline import Pipeline
from slidelab.designer import worker
from slidelab.designer.agent import Designer, Job
from slidelab.designer.photos import Photo
from slidelab.designer.render import Rendered, prepare
from test_pipeline import new_order

COVER = "<html><head></head><body><h1 data-t='title'>Арал</h1></body></html>"


def msg(*blocks: dict[str, Any], stop: str = "tool_use") -> Message:
    return Message.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": list(blocks),
            "stop_reason": stop,
            "usage": {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 2000},
        }
    )


def call(i: int, name: str, **args: Any) -> dict[str, Any]:
    return {"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": args}


class FakeClient:
    """Отвечает заранее заготовленными сообщениями и запоминает, что ему прислали."""

    def __init__(self, replies: list[Message]) -> None:
        self.replies = replies
        self.sent: list[list[dict[str, Any]]] = []
        self.messages = self

    @asynccontextmanager
    async def stream(self, **kw: Any) -> Any:
        self.sent.append(json.loads(json.dumps(kw["messages"])))
        reply = self.replies.pop(0)

        class S:
            async def get_final_message(self) -> Message:
                return reply

        yield S()


class FakeRenderer:
    async def render(self, slides: dict[int, str], base: Path, out: Path, **_: Any) -> Rendered:
        out.mkdir(parents=True, exist_ok=True)
        r = Rendered()
        for n in sorted(slides):
            p = out / f"s{n:02d}.png"
            Image.new("RGB", (192, 108), "navy").save(p)
            r.pngs.append(p)
        r.issues = {1: ["у края: Арал"]} if "edge" in slides.get(1, "") else {}
        r.pdf, r.pptx = out / "deck.pdf", out / "deck.pptx"
        r.pdf.write_bytes(b"%PDF")
        r.pptx.write_bytes(b"PK")
        return r


class FakePhotos:
    async def search(self, query: str, count: int = 6) -> list[Photo]:
        return [
            Photo("https://upload.wikimedia.org/x.jpg", "Ship", "Фото: A, CC BY / Wikimedia Commons", 1920, 1280, "p")
        ]

    async def previews(self, photos: list[Photo]) -> list[tuple[str, str] | None]:
        return [None for _ in photos]


def designer(replies: list[Message]) -> tuple[Designer, FakeClient]:
    client = FakeClient(replies)
    return Designer("k", client=client, photos=FakePhotos(), renderer=FakeRenderer()), client  # type: ignore[arg-type]


async def test_cover_loop_shows_result_and_fixes(tmp_path: Path) -> None:
    d, client = designer(
        [
            msg(call(1, "find_photos", query="Aral Sea ship")),
            msg(call(2, "submit_slides", slides=[{"n": 1, "html": COVER.replace("Арал", "Арал edge")}])),
            msg(call(3, "submit_slides", slides=[{"n": 1, "html": COVER}])),
            msg(call(4, "finish", total=1, message="Стиль: песок, ржавчина, надежда")),
        ]
    )
    job = Job(kind="cover", order_dir=tmp_path, brief={"id": 7, "topic": "Арал", "slides": "до 15"})
    result = await d.run(job)

    assert result.total == 1 and "песок" in result.message
    assert (tmp_path / "design" / "s01.html").read_text() == COVER
    # дизайнер видит фото с автором и замечания к своему слайду
    photo_reply = json.dumps(client.sent[1][-1], ensure_ascii=False)
    assert "Wikimedia Commons" in photo_reply
    first_check = json.dumps(client.sent[2][-1], ensure_ascii=False)
    assert "у края" in first_check and '"type": "image"' in first_check
    assert result.cost_usd > 0 and result.usage["output_tokens"] == 2000


async def test_finish_rejected_until_all_slides(tmp_path: Path) -> None:
    slides = [{"n": n, "html": COVER} for n in range(1, 11)]
    d, client = designer(
        [
            msg(call(1, "submit_slides", slides=slides[:5])),
            msg(call(2, "finish", total=10, message="готово")),
            msg(call(3, "submit_slides", slides=slides[5:])),
            msg(call(4, "finish", total=10, message="готово")),
        ]
    )
    job = Job(kind="deck", order_dir=tmp_path, brief={"id": 8, "topic": "Т", "slides": "до 15"})
    result = await d.run(job)
    assert result.total == 10
    refused = json.dumps(client.sent[2][-1], ensure_ascii=False)
    assert "Не хватает слайдов" in refused
    assert len(list((tmp_path / "design").glob("s*.html"))) == 10


async def test_deck_keeps_approved_cover(tmp_path: Path) -> None:
    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "s01.html").write_text(COVER, encoding="utf-8")
    d, client = designer([msg(call(1, "finish", total=1, message="x"), stop="tool_use")] * 4)
    job = Job(kind="deck", order_dir=tmp_path, brief={"id": 9, "topic": "Т", "slides": "до 15"})
    with pytest.raises(Exception, match=r"шагов|остановился|pop"):
        await d.run(job)
    assert "уже утверждена" in json.dumps(client.sent[0], ensure_ascii=False)


def test_prepare_adds_fonts_and_base(tmp_path: Path) -> None:
    html = prepare(COVER, tmp_path)
    assert "@font-face" in html and tmp_path.as_uri() in html and html.index("<base") < html.index("<h1")


class OneSession:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @asynccontextmanager
    async def __call__(self) -> Any:
        yield self.session


async def test_worker_takes_new_cover_and_hands_to_review(
    tmp_path: Path, session: AsyncSession, clock: FakeClock, make_user: Callable[..., Any]
) -> None:
    order = await new_order(session, clock, make_user)
    Pipeline(tmp_path).write_brief(order, "Аня")
    settings = Settings(bot_token="1:x", work_dir=tmp_path, anthropic_api_key="sk-test")  # type: ignore[arg-type]
    d, _ = designer(
        [
            msg(call(1, "submit_slides", slides=[{"n": 1, "html": COVER}])),
            msg(call(2, "finish", total=1, message="Обложка в стиле досье")),
        ]
    )
    assert worker.enabled(settings)
    assert await worker.work_one(settings, d, OneSession(session))  # type: ignore[arg-type]

    rv = tmp_path / str(order.id) / "review"
    manifest = json.loads((rv / "review.json").read_text(encoding="utf-8"))
    assert manifest["kind"] == "cover" and manifest["files"] == ["cover.png"]
    assert "досье" in manifest["message"] and "$" in manifest["message"]
    assert (rv / "cover.png").exists() and not (rv / "claim.json").exists()
    # результат уже лежит — второй раз тот же заказ не берём
    assert not await worker.work_one(settings, d, OneSession(session))  # type: ignore[arg-type]


async def test_worker_failure_is_reported(
    tmp_path: Path, session: AsyncSession, clock: FakeClock, make_user: Callable[..., Any]
) -> None:
    order = await new_order(session, clock, make_user)
    Pipeline(tmp_path).write_brief(order, "Аня")
    settings = Settings(bot_token="1:x", work_dir=tmp_path, anthropic_api_key="sk-test")  # type: ignore[arg-type]
    d, _ = designer([msg({"type": "text", "text": "не буду"}, stop="end_turn")] * 5)
    assert await worker.work_one(settings, d, OneSession(session))  # type: ignore[arg-type]
    failed = json.loads((tmp_path / str(order.id) / "review" / "failed.json").read_text(encoding="utf-8"))
    assert "дизайнер" in failed["reason"]
    assert not worker.enabled(Settings(bot_token="1:x"))  # type: ignore[arg-type]
