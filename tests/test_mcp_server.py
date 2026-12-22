"""Коннектор SlideLab для Claude: заказы как инструменты MCP по секретному адресу."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from slidelab.api.mcp_server import LazyMCP, build, mcp_path
from slidelab.config import Settings

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, bot_token="1:x", work_dir=tmp_path, pipeline_key=SecretStr("pk"))  # type: ignore[call-arg]


@pytest.fixture
def order(tmp_path: Path) -> Path:
    d = tmp_path / "5"
    (d / "files").mkdir(parents=True)
    (d / "status.json").write_text(json.dumps({"stage": "cover_todo", "paid": True}), encoding="utf-8")
    brief = {"topic": "Аральское море", "slides": "до 15", "comment": "🧪 ТЕСТОВЫЙ ЗАКАЗ команды"}
    (d / "brief.json").write_text(json.dumps(brief, ensure_ascii=False), encoding="utf-8")
    (d / "notes.md").write_text("Клиент (правки): ярче", encoding="utf-8")
    (d / "files" / "лекция.pdf").write_bytes(b"%PDF-1.4 x")
    (tmp_path / "6").mkdir()
    (tmp_path / "6" / "status.json").write_text(json.dumps({"stage": "done"}), encoding="utf-8")
    return d


async def call(c: httpx.AsyncClient, url: str, method: str, params: dict[str, Any] | None = None) -> Any:
    r = await c.post(url, headers=HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()


async def tool(c: httpx.AsyncClient, url: str, name: str, **args: Any) -> Any:
    res = (await call(c, url, "tools/call", {"name": name, "arguments": args}))["result"]
    if res.get("isError"):
        return {"error": res["content"][0]["text"]}
    return res.get("structuredContent", {}).get("result", res.get("structuredContent"))


async def test_orders_through_mcp(tmp_path: Path, order: Path) -> None:
    s = settings(tmp_path)
    path = mcp_path(s)
    assert path and "pk" not in path  # сам ключ в адрес не попадает
    app = FastAPI()
    app.mount(path, LazyMCP(build(s)))
    url = path + "/"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot") as c:
        init = await call(
            c, url, "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
        )  # fmt: skip
        assert init["result"]["serverInfo"]["name"] == "SlideLab"
        names = {t["name"] for t in (await call(c, url, "tools/list"))["result"]["tools"]}
        assert {"list_orders", "get_order", "read_file", "claim_order", "submit_result", "report_failure"} <= names

        todo = await tool(c, url, "list_orders")
        assert [(o["id"], o["stage"], o["test"]) for o in todo] == [(5, "cover_todo", True)]
        full = await tool(c, url, "get_order", order_id=5)
        assert full["brief"]["topic"] == "Аральское море" and "ярче" in full["notes"]
        assert {"path": "files/лекция.pdf", "size": 10} in full["files"]
        pdf = await tool(c, url, "read_file", order_id=5, path="files/лекция.pdf")
        assert pdf["mime"] == "application/pdf" and pdf["base64"]

        # записывать можно только своё
        bad = await tool(c, url, "read_file", order_id=5, path="../6/status.json")
        assert "error" in bad
        assert (await tool(c, url, "claim_order", order_id=5))["ok"]
        # презентация на 5 МБ: в base64 это ~6,7 МБ — больше лимита библиотеки MCP по умолчанию (4 МБ)
        import base64

        big = base64.b64encode(b"x" * 5 * 1024 * 1024).decode()
        args = {"order_id": 5, "name": "Тема.pptx", "content_base64": big}
        res = (await call(c, url, "tools/call", {"name": "put_review_file", "arguments": args}))["result"]
        assert not res.get("isError"), res
        assert (order / "review" / "Тема.pptx").stat().st_size == 5 * 1024 * 1024
        await tool(c, url, "save_work", order_id=5, work={"canva_design_id": "DAx"})
        await tool(
            c, url, "submit_result", order_id=5, kind="cover", message="Готово",
            urls=[{"url": "https://export.canva.com/a.png", "name": "Обложка.png"}],
        )  # fmt: skip
        review = json.loads((order / "review" / "review.json").read_text(encoding="utf-8"))
        assert review["kind"] == "cover" and review["urls"][0]["name"] == "Обложка.png"
        assert json.loads((order / "work.json").read_text())["canva_design_id"] == "DAx"
        assert await tool(c, url, "list_orders") == []  # сдан — работы больше нет

        assert (await c.get(url)).status_code == 405  # потока уведомлений нет — сразу 405, без зависания

        # чужой адрес — ничего
        r = await c.post("/mcp/wrong/", headers=HEADERS, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 404


async def test_recent_designs_skip_current_order_and_orders_without_design(tmp_path: Path, order: Path) -> None:
    s = settings(tmp_path)
    path = mcp_path(s)
    app = FastAPI()
    app.mount(str(path), LazyMCP(build(s)))
    (tmp_path / "6" / "work.json").write_text(json.dumps({"design": {"accent": "#112233"}}), encoding="utf-8")
    (order / "work.json").write_text(json.dumps({"design": {"accent": "#FFFFFF"}}), encoding="utf-8")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot") as c:
        got = await tool(c, f"{path}/", "recent_designs", exclude_order=5)
        assert got == [{"id": 6, "design": {"accent": "#112233"}}]
        assert len(await tool(c, f"{path}/", "recent_designs")) == 2


async def test_upload_link_for_big_files(tmp_path: Path, order: Path) -> None:
    """Большой PPTX/PDF задача загружает curl'ом по разовой ссылке, а не base64 в аргументе."""
    from urllib.parse import urlsplit

    from slidelab.api.routes import pipeline

    s = settings(tmp_path)
    s.webhook_url = "https://bot.example"
    path = mcp_path(s)
    assert path
    app = FastAPI()
    app.state.settings = s
    app.include_router(pipeline.router)
    app.mount(path, LazyMCP(build(s)))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bot") as c:
        await call(
            c, path + "/", "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
        )  # fmt: skip
        args = {"name": "upload_link", "arguments": {"order_id": 5, "name": "Тема.pptx"}}
        link = (await call(c, path + "/", "tools/call", args))["result"]["structuredContent"]
        assert link["url"].startswith("https://bot.example/pipeline/upload/5/") and "pk" not in link["url"]
        u = urlsplit(link["url"])
        rel = f"{u.path}?{u.query}"
        r = await c.put(rel, content=b"P" * 3_000_000)
        assert r.status_code == 200, r.text
        assert (order / "review" / "Тема.pptx").stat().st_size == 3_000_000
        # подделанная подпись и чужой заказ не проходят
        assert (await c.put(rel.replace("sig=", "sig=0"), content=b"x")).status_code == 403
        assert (await c.put(rel.replace("/upload/5/", "/upload/6/"), content=b"x")).status_code == 403
        args = {"name": "upload_link", "arguments": {"order_id": 5, "name": "review.json"}}
        assert (await call(c, path + "/", "tools/call", args))["result"].get("isError")
