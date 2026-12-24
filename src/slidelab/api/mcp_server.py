"""MCP-сервер конвейера: Claude подключает бота как коннектор и видит заказы напрямую.

Тот же контракт, что папка orders/<номер>/ (core/services/pipeline.py) и HTTP API /api/pipeline,
только в виде инструментов MCP: задача-дизайнер и чат Claude читают задание и кладут результат
без curl, сетевых разрешений и ключа в тексте задачи.

Адрес — секретный путь /mcp/<токен>/ (токен выводится из PIPELINE_KEY, сам ключ наружу не уходит).
Владелец получает адрес командой /mcp в боте и добавляет его в Claude: Настройки → Коннекторы →
Добавить свой коннектор. Без PIPELINE_KEY сервера нет.
"""

import asyncio
import base64
import hashlib
import json
import mimetypes
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from slidelab.config import Settings
from slidelab.core.services.pipeline import LOCAL_TZ

MAX_READ = 8 * 1024 * 1024
MAX_WRITE = 25 * 1024 * 1024
TEXT = {".json", ".md", ".txt", ".csv"}
TODO = {"cover_todo", "deck_todo", "edit_todo"}

INSTRUCTIONS = """Заказы студии SlideLab (Telegram-бот). Каждый заказ — папка: brief.json (задание),
status.json (stage: cover_todo / deck_todo / edit_todo — нужна работа; *_review — у владельца на проверке;
cover_sent / cover_ok — у клиента; done — готово), notes.md (правки: последние записи главные),
files/ (материалы клиента), edits/ (скриншоты к правкам), work.json (твой рабочий файл),
review/ (результат на проверку). Порядок: list_orders → get_order → claim_order →
recent_designs (чем новый дизайн должен отличаться) → работа →
файлы результата: upload_link + curl (большие) или put_review_file (маленькие) →
submit_result (или report_failure). Клиентам бот отправляет сам после проверки владельцем."""


def mcp_token(settings: Settings) -> str | None:
    if not settings.pipeline_key:
        return None
    raw = settings.pipeline_key.get_secret_value().encode()
    return hashlib.sha256(b"slidelab-mcp:" + raw).hexdigest()[:40]


def mcp_path(settings: Settings) -> str | None:
    token = mcp_token(settings)
    return f"/mcp/{token}" if token else None


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


class Orders:
    """Работа с папками заказов: только чтение, кроме work.json и review/…"""

    def __init__(self, root: Path) -> None:
        self.root = root

    def dir(self, order_id: int) -> Path:
        d = self.root / str(int(order_id))
        if not d.is_dir():
            raise ValueError(f"Заказа #{order_id} нет в конвейере")
        return d

    def inside(self, order_id: int, rel: str) -> Path:
        base = self.dir(order_id)
        parts = PurePosixPath(rel.replace("\\", "/")).parts
        if not parts or any(p in ("..", "") or p.startswith("/") for p in parts):
            raise ValueError("Плохой путь")
        return base.joinpath(*parts)

    def writable(self, order_id: int, rel: str) -> Path:
        rel = rel.replace("\\", "/")
        if not (rel == "work.json" or rel.startswith("review/")):
            raise ValueError("Записывать можно только work.json и review/…")
        return self.inside(order_id, rel)

    @staticmethod
    def write(target: Path, data: bytes) -> None:
        if len(data) > MAX_WRITE:
            raise ValueError("Слишком большой файл — дайте ссылку в submit_result(urls=…)")
        if target.suffix == ".json":
            json.loads(data.decode("utf-8"))  # битый JSON бот не прочтёт
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        tmp.write_bytes(data)
        tmp.replace(target)  # бот не увидит недописанный файл

    def summary(self, d: Path) -> dict[str, Any]:
        status = _json(d / "status.json") or {}
        brief = _json(d / "brief.json") or {}
        review = d / "review"
        comment = str(brief.get("comment") or "")
        return {
            "id": int(d.name),
            "stage": status.get("stage"),
            "paid": status.get("paid"),
            "topic": brief.get("topic"),
            "slides": brief.get("slides"),
            "deadline": brief.get("deadline"),
            "test": comment.startswith("🧪"),
            "review": sorted(f.name for f in review.iterdir() if f.is_file()) if review.is_dir() else [],
            "claim": _json(review / "claim.json"),
        }

    def all(self) -> list[Path]:
        if not self.root.is_dir():
            return []
        return sorted((p for p in self.root.iterdir() if p.is_dir() and p.name.isdigit()), key=lambda p: int(p.name))


def build(settings: Settings) -> MCPServer:
    orders = Orders(settings.work_dir)
    server: MCPServer = MCPServer(name="SlideLab", instructions=INSTRUCTIONS)

    @server.tool(
        description="Заказы конвейера. only_work=true — только те, где нужна работа (cover_todo / "
        "deck_todo / edit_todo) и результат ещё не сдан."
    )
    def list_orders(only_work: bool = True) -> list[dict[str, Any]]:
        out = [orders.summary(d) for d in orders.all()]
        if only_work:
            out = [o for o in out if o["stage"] in TODO and not {"review.json", "failed.json"} & set(o["review"])]
        return out

    @server.tool(description="Всё о заказе: status.json, brief.json, notes.md и список файлов (path, size).")
    def get_order(order_id: int) -> dict[str, Any]:
        d = orders.dir(order_id)
        notes = d / "notes.md"
        return {
            **orders.summary(d),
            "status": _json(d / "status.json"),
            "brief": _json(d / "brief.json"),
            "notes": notes.read_text(encoding="utf-8") if notes.is_file() else "",
            "work": _json(d / "work.json"),
            "files": [
                {"path": f.relative_to(d).as_posix(), "size": f.stat().st_size}
                for f in sorted(d.rglob("*"))
                if f.is_file() and not f.name.endswith(".part")
            ],
        }

    @server.tool(
        description="Отпечатки дизайна последних заказов (палитра, шрифт, облик, порядок макетов) — новая презентация "
        "должна от них отличаться. Сохрани ответ в recent.json и передай в build.py --history. exclude_order — номер "
        "заказа, который делаешь сейчас."
    )
    def recent_designs(exclude_order: int = 0, limit: int = 12) -> list[dict[str, Any]]:
        out = []
        for d in reversed(orders.all()):
            design = (_json(d / "work.json") or {}).get("design")
            if int(d.name) != exclude_order and isinstance(design, dict):
                out.append({"id": int(d.name), "design": design})
            if len(out) >= max(1, min(limit, 30)):
                break
        return out

    @server.tool(
        description="Прочитать файл заказа (путь из get_order, например files/лекция.pdf). Текст "
        "(json, md, txt) — как есть; остальное — base64 с mime (до 8 МБ)."
    )
    def read_file(order_id: int, path: str) -> dict[str, Any]:
        target = orders.inside(order_id, path)
        if not target.is_file():
            raise ValueError("Файла нет")
        size = target.stat().st_size
        if size > MAX_READ:
            raise ValueError(f"Файл {size // 1024 // 1024} МБ — слишком большой для чтения через MCP")
        if target.suffix.lower() in TEXT:
            return {"path": path, "text": target.read_text(encoding="utf-8", errors="replace")}
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return {"path": path, "mime": mime, "size": size, "base64": base64.b64encode(target.read_bytes()).decode()}

    @server.tool(description="Взять заказ в работу: кладёт review/claim.json. Вызывайте перед началом работы.")
    def claim_order(order_id: int) -> dict[str, Any]:
        target = orders.writable(order_id, "review/claim.json")
        claim = _json(target)
        if claim and (orders.dir(order_id) / "review" / "review.json").exists():
            raise ValueError("Результат по заказу уже сдан")
        started = datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
        orders.write(target, json.dumps({"started": started}, ensure_ascii=False).encode())
        return {"ok": True, "started": started}

    @server.tool(
        description="Сохранить рабочий файл work.json (deck, images, design — отпечаток из out/design.json) — "
        "чтобы следующий этап продолжал тот же дизайн."
    )
    def save_work(order_id: int, work: dict[str, Any]) -> dict[str, Any]:
        orders.write(orders.writable(order_id, "work.json"), json.dumps(work, ensure_ascii=False, indent=1).encode())
        return {"ok": True}

    @server.tool(
        description="Положить свой файл в review/ (например конспект .docx). content_base64 — содержимое "
        "в base64, до 25 МБ. Крупные экспорты лучше отдавать ссылками в submit_result(urls=…)."
    )
    def put_review_file(order_id: int, name: str, content_base64: str) -> dict[str, Any]:
        if "/" in name or "\\" in name or name in ("review.json", "failed.json", "claim.json"):
            raise ValueError("Имя файла без папок; review.json/failed.json — через submit_result/report_failure")
        data = base64.b64decode(content_base64, validate=True)
        orders.write(orders.writable(order_id, f"review/{name}"), data)
        return {"ok": True, "name": name, "size": len(data)}

    @server.tool(
        description="Разовая ссылка (2 часа), чтобы загрузить БОЛЬШОЙ файл результата (PPTX, PDF, PNG) в review/ "
        "одной командой curl из своей среды: curl -fsS -T '<файл>' '<url>'. Используй вместо put_review_file для "
        "файлов больше ~100 КБ. Потом перечисли имя в submit_result(files=[…])."
    )
    def upload_link(order_id: int, name: str) -> dict[str, Any]:
        from urllib.parse import quote

        from slidelab.api.routes.pipeline import RESERVED, upload_sig

        if "/" in name or "\\" in name or name in RESERVED or name.startswith("."):
            raise ValueError("Имя файла без папок; review.json/failed.json — через submit_result/report_failure")
        orders.dir(order_id)
        base = (settings.webhook_url or settings.webapp_url or "").rstrip("/")
        if not base.startswith("https://") or not settings.pipeline_key:
            raise ValueError("У бота нет внешнего адреса — загрузите файл через put_review_file")
        exp = int(time.time()) + 2 * 3600
        sig = upload_sig(settings.pipeline_key.get_secret_value(), order_id, name, exp)
        url = f"{base}/pipeline/upload/{order_id}/{quote(name)}?exp={exp}&sig={sig}"
        return {"url": url, "command": f"curl -fsS -T '<путь к файлу>' '{url}'", "valid_hours": 2}

    @server.tool(
        description="Сдать результат владельцу на проверку (пишет review/review.json — последним шагом). "
        "kind: cover | deck | edit; urls: [{url, name}] — ссылки экспорта Canva (PNG обложки; для deck/"
        "edit — PPTX и PDF); files — имена файлов, положенных через put_review_file; canva — ссылка на "
        "дизайн; message — 3–6 строк владельцу."
    )
    def submit_result(
        order_id: int,
        kind: str,
        message: str,
        urls: list[dict[str, str]] | None = None,
        files: list[str] | None = None,
        canva: str = "",
    ) -> dict[str, Any]:
        if kind not in ("cover", "deck", "edit"):
            raise ValueError("kind: cover, deck или edit")
        if not urls and not files:
            raise ValueError("Нужен хотя бы один файл или ссылка")
        review = {"kind": kind, "urls": urls or [], "files": files or [], "canva": canva, "message": message}
        # повторная попытка удалась — прежняя неудача больше не актуальна (иначе сторож напоминал бы о ней)
        (orders.dir(order_id) / "review" / "failed.json").unlink(missing_ok=True)
        orders.write(orders.writable(order_id, "review/review.json"), json.dumps(review, ensure_ascii=False).encode())
        return {"ok": True, "note": "Бот пришлёт результат владельцу на проверку в течение минуты"}

    @server.tool(
        description="Не получилось сделать заказ: пишет review/failed.json с причиной (1–3 строки: что, на "
        "каком шаге, что нужно от владельца). Бот сразу сообщит владельцу."
    )
    def report_failure(order_id: int, reason: str) -> dict[str, Any]:
        data = json.dumps({"reason": reason}, ensure_ascii=False).encode()
        orders.write(orders.writable(order_id, "review/failed.json"), data)
        return {"ok": True}

    return server


class LazyMCP:
    """ASGI-приложение MCP для монтирования в бота.

    У облачного приложения свой lifespan, поэтому менеджер сессий MCP запускается при первом запросе —
    в отдельной фоновой задаче, которая живёт, пока жив процесс (вход и выход из его task group
    должны быть в одной задаче). Принимает адрес и со слэшем на конце, и без.
    """

    def __init__(self, server: MCPServer) -> None:
        self.app: ASGIApp = server.streamable_http_app(
            streamable_http_path="/",
            stateless_http=True,
            json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
            host="0.0.0.0",
            # файл до MAX_WRITE приходит в base64 (+33%) внутри JSON — лимит библиотеки по умолчанию меньше
            max_request_body_size=MAX_WRITE * 4 // 3 + 1024 * 1024,
        )
        self.server = server
        self._ready: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None

    async def _serve(self) -> None:
        assert self._ready is not None
        async with self.server.session_manager.run():
            self._ready.set()
            await asyncio.Event().wait()  # до остановки процесса

    async def _start(self) -> None:
        if self._ready is None:
            self._ready = asyncio.Event()
            self._task = asyncio.create_task(self._serve())
        await self._ready.wait()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("method") == "GET":
            # Потока уведомлений нет (сервер без состояния): по спецификации MCP отвечаем 405, а не держим
            # пустой поток открытым — иначе клиент (claude.ai) может ждать его до таймаута
            await send({"type": "http.response.start", "status": 405, "headers": [(b"allow", b"POST")]})
            await send({"type": "http.response.body", "body": b""})
            return
        if scope["type"] == "http":
            await self._start()
            scope = {**scope, "path": "/", "root_path": scope.get("root_path", "")}
        await self.app(scope, receive, send)
