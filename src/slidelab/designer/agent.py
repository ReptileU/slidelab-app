"""Дизайнер на Claude API: задание заказа → HTML-слайды → проверка своего результата глазами → готовые файлы.

Модель работает в цикле инструментов:
    web_search      — исследование темы (серверный инструмент Anthropic)
    find_photos     — настоящие фото с Wikimedia Commons (мы ищем и показываем миниатюры)
    submit_slides   — сдать слайды (HTML); в ответ — их картинки и автоматические замечания
    finish          — работа готова: сообщение владельцу
"""

import base64
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from anthropic import AsyncAnthropic

from slidelab.designer.photos import PhotoSearch, media_type
from slidelab.designer.render import Rendered, Renderer, contact_sheet

log = logging.getLogger(__name__)

Kind = Literal["cover", "deck", "edit"]
RULES = (Path(__file__).parent / "rules.md").read_text(encoding="utf-8")
MAX_STEPS = 60
MAX_TOKENS = 64_000
SEARCHES = {"cover": 3, "deck": 12, "edit": 4}
# сколько слайдов делать по объёму заказа: (от, до)
SLIDES_RANGE = {"до 15": (10, 14), "16–20": (16, 20), "21–30": (21, 28)}
PRICE = {  # $ за миллион токенов (вход, выход) — для отчёта владельцу
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (1.0, 5.0),
    "claude-fable-5-2": (8.0, 40.0),
}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "find_photos",
        "description": (
            "Найти настоящие фото на Wikimedia Commons. Запрос лучше по-английски, конкретно "
            "(«Aral Sea ship graveyard Moynaq», а не «экология»). Возвращает до 6 фото: url для слайда, размер, "
            "подпись-автора (credit) и миниатюры, чтобы ты выбрал. Если ничего хорошего — переформулируй запрос."
        ),
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "count": {"type": "integer", "minimum": 1, "maximum": 6}},
            "required": ["query"],
        },
    },
    {
        "name": "submit_slides",
        "description": (
            "Сдать слайды: каждый — номер n (с 1) и полный HTML 1920×1080 по правилам; notes — заметки докладчика. "
            "Можно сдавать частями и пересдавать слайд с тем же номером (заменит прежний). В ответ придут картинки "
            "этих слайдов и автоматические замечания."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "slides": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "n": {"type": "integer", "minimum": 1},
                            "html": {"type": "string"},
                            "notes": {"type": "string"},
                        },
                        "required": ["n", "html"],
                    },
                }
            },
            "required": ["slides"],
        },
    },
    {
        "name": "finish",
        "description": (
            "Работа готова и проверена глазами. total — сколько слайдов в итоге (лишние номера будут отброшены). "
            "message — коротко для владельца студии: стиль (3 слова и почему), что важного сделано, на что "
            "посмотреть при проверке. passport — паспорт темы (для всей презентации), sources — список источников."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "total": {"type": "integer", "minimum": 1},
                "message": {"type": "string"},
                "passport": {"type": "string"},
                "sources": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["total", "message"],
        },
    },
]


@dataclass
class Job:
    kind: Kind
    order_dir: Path  # папка заказа: brief.json, notes.md, files/, edits/
    brief: dict[str, Any]
    notes: str = ""  # хвост notes.md: замечания владельца, правки клиента
    style_images: list[str] = field(default_factory=list)  # картинки выбранного стиля витрины (URL)
    design_dir: Path | None = None  # где хранятся HTML слайдов заказа между этапами

    @property
    def design(self) -> Path:
        return self.design_dir or self.order_dir / "design"


@dataclass
class Result:
    rendered: Rendered
    total: int
    message: str
    passport: str = ""
    sources: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float = 0.0


class DesignError(Exception):
    pass


def _img_b64(path: Path, width: int = 1280) -> dict[str, Any]:
    from PIL import Image

    im = Image.open(path).convert("RGB")
    if im.width > width:
        im = im.resize((width, im.height * width // im.width))
    import io

    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(buf.getvalue()).decode()},
    }


class Designer:
    def __init__(
        self,
        api_key: str,
        model: str = "claude-opus-5-5",
        *,
        client: Any = None,
        photos: PhotoSearch | None = None,
        renderer: Renderer | None = None,
    ) -> None:
        self.client: Any = client or AsyncAnthropic(api_key=api_key, max_retries=4)
        self.model = model
        self.photos = photos or PhotoSearch()
        self.renderer = renderer or Renderer()

    # --- задание ---

    def _slides_range(self, job: Job) -> tuple[int, int]:
        if job.kind == "cover":
            return 1, 1
        return SLIDES_RANGE.get(str(job.brief.get("slides", "")), (12, 16))

    def _task(self, job: Job, current: dict[int, str]) -> list[dict[str, Any]]:
        b = job.brief
        lo, hi = self._slides_range(job)
        brief_text = json.dumps(b, ensure_ascii=False, indent=1)
        files = (
            sorted(p.name for p in (job.order_dir / "files").glob("*")) if (job.order_dir / "files").exists() else []
        )
        parts: list[str] = [f"Задание заказа №{b.get('id')} (brief.json):\n{brief_text}"]
        if files:
            parts.append("Материалы клиента (путь для слайда — files/<имя>): " + ", ".join(files))
        if job.notes.strip():
            parts.append("Ход заказа (замечания владельца и клиента — выполни их):\n" + job.notes.strip()[-4000:])
        if job.kind == "cover":
            parts.append(
                "Сделай ОБЛОЖКУ (титульный слайд, n=1). Она продаёт весь дизайн: стиль под тему, сильное изображение, "
                "плашка автора из title_plate (если есть). Исследование не нужно — 1–3 поиска максимум, если тема "
                "незнакома. Сдай через submit_slides, посмотри на результат, исправь, затем finish."
            )
        elif job.kind == "deck":
            parts.append(
                f"Сделай ВСЮ ПРЕЗЕНТАЦИЮ: от {lo} до {hi} слайдов (включая обложку и источники). "
                "Сначала исследование и паспорт темы, затем сюжет, затем слайды. Сдавай частями по 3–5 слайдов. "
                "В конце — слайд источников. Затем посмотри на все слайды вместе, исправь слабые и вызови finish."
            )
            if current.get(1):
                parts.append(
                    "Обложка (слайд 1) уже утверждена клиентом — оставь её как есть (не пересдавай без нужды) и держи "
                    "весь стиль презентации в её духе. Её HTML:\n" + current[1]
                )
        else:
            parts.append(
                "Клиент прислал ПРАВКИ (см. ход заказа и картинки ниже). Измени только то, что просили, и пересдай "
                "изменённые слайды через submit_slides (номера те же). Затем finish с total = число слайдов. "
                "Текущие слайды:\n" + "\n\n".join(f"--- слайд {n} ---\n{h}" for n, h in sorted(current.items()))
            )
        content: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(parts)}]
        for url in job.style_images[:3]:
            content.append({"type": "image", "source": {"type": "url", "url": url}})
        if job.style_images:
            content.append(
                {"type": "text", "text": "Выше — выбранный клиентом стиль из нашей витрины: повтори его характер."}
            )
        if job.kind == "edit":
            for p in sorted((job.order_dir / "edits").glob("*"))[-6:] if (job.order_dir / "edits").exists() else []:
                data = p.read_bytes()
                if (mt := media_type(data)) and len(data) < 4_500_000:
                    content.append(
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": mt, "data": base64.b64encode(data).decode()},
                        }
                    )
        for p in [p for p in (job.order_dir / "files").glob("*")][:4] if (job.order_dir / "files").exists() else []:
            data = p.read_bytes()
            if (mt := media_type(data)) and len(data) < 4_500_000:
                content.append({"type": "text", "text": f"Материал клиента files/{p.name}:"})
                content.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": mt, "data": base64.b64encode(data).decode()},
                    }
                )
        return content

    # --- цикл ---

    async def run(self, job: Job) -> Result:
        job.design.mkdir(parents=True, exist_ok=True)
        slides = self._load(job.design)
        notes = self._load_notes(job.design)
        if job.kind == "cover":
            slides, notes = {}, {}
        tools = [{"type": "web_search_20250305", "name": "web_search", "max_uses": SEARCHES[job.kind]}, *TOOLS]
        messages: list[dict[str, Any]] = [{"role": "user", "content": self._task(job, slides)}]
        usage: dict[str, int] = {}
        submitted = False
        nudges = 0
        lo, hi = self._slides_range(job)
        last: Rendered | None = None
        for _ in range(MAX_STEPS):
            self._mark_cache(messages)
            async with self.client.messages.stream(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=[{"type": "text", "text": RULES, "cache_control": {"type": "ephemeral"}}],
                tools=tools,
                messages=messages,
            ) as stream:
                resp = await stream.get_final_message()
            self._count(usage, resp.usage)
            content = [b.model_dump(exclude_none=True) for b in resp.content]
            messages.append({"role": "assistant", "content": content})
            if resp.stop_reason == "pause_turn":
                continue
            calls = [b for b in resp.content if b.type == "tool_use"]
            if not calls:
                nudges += 1
                if nudges > 3:
                    raise DesignError("дизайнер остановился, не сдав работу")
                messages.append(
                    {"role": "user", "content": "Продолжай работу инструментами: submit_slides, затем finish."}
                )
                continue
            results: list[dict[str, Any]] = []
            finished: dict[str, Any] | None = None
            for call in calls:
                args = dict(call.input) if isinstance(call.input, dict) else {}
                if call.name == "find_photos":
                    results.append(await self._find_photos(call.id, args))
                elif call.name == "submit_slides":
                    got = self._accept(job, args, slides, notes, hi)
                    submitted = submitted or bool(got)
                    last = await self.renderer.render(slides, job.order_dir, job.design / "r", notes=notes)
                    results.append(self._report(call.id, got, last, len(slides), lo, hi, job.kind))
                elif call.name == "finish":
                    total = int(args.get("total") or len(slides))
                    missing = [n for n in range(1, total + 1) if n not in slides]
                    if not submitted and job.kind != "edit":
                        results.append(self._err(call.id, "Слайды ещё не сданы — сначала submit_slides."))
                    elif missing:
                        results.append(self._err(call.id, f"Не хватает слайдов: {missing}. Сдай их."))
                    elif job.kind != "cover" and not lo <= total <= hi + 2:
                        results.append(self._err(call.id, f"Нужно от {lo} до {hi} слайдов, а сейчас {total}."))
                    else:
                        finished = args | {"total": total}
                        results.append({"type": "tool_result", "tool_use_id": call.id, "content": "Принято."})
                else:
                    results.append(self._err(call.id, f"Нет такого инструмента: {call.name}"))
            messages.append({"role": "user", "content": results})
            if finished:
                total = finished["total"]
                final = {n: slides[n] for n in range(1, total + 1)}
                for n in [n for n in slides if n > total]:
                    slides.pop(n)
                self._save(job.design, final, {n: notes.get(n, "") for n in final})
                title = str(job.brief.get("topic", ""))[:120]
                last = await self.renderer.render(final, job.order_dir, job.design / "r", title=title, notes=notes)
                cost = self._cost(usage)
                log.info("Заказ %s: %s готов, %s, $%.2f", job.brief.get("id"), job.kind, usage, cost)
                return Result(
                    rendered=last,
                    total=total,
                    message=str(finished.get("message", "")),
                    passport=str(finished.get("passport", "")),
                    sources=[str(s) for s in finished.get("sources") or []],
                    usage=usage,
                    cost_usd=cost,
                )
        raise DesignError("дизайнер не уложился в число шагов")

    # --- инструменты ---

    async def _find_photos(self, tool_id: str, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("query", "")).strip()
        try:
            photos = await self.photos.search(query, int(args.get("count") or 6))
            prevs = await self.photos.previews(photos) if photos else []
        except Exception as e:
            log.warning("Поиск фото «%s» не удался: %s", query, e)
            return self._err(tool_id, "Поиск фото сейчас не работает — обойдись без фото или попробуй позже.")
        if not photos:
            return {
                "type": "tool_result",
                "tool_use_id": tool_id,
                "content": "Ничего не нашлось. Переформулируй запрос.",
            }
        blocks: list[dict[str, Any]] = []
        for i, (ph, pv) in enumerate(zip(photos, prevs, strict=True), 1):
            blocks.append(
                {
                    "type": "text",
                    "text": json.dumps(
                        {
                            "№": i,
                            "url": ph.url,
                            "size": f"{ph.width}×{ph.height}",
                            "title": ph.title,
                            "credit": ph.credit,
                        },
                        ensure_ascii=False,
                    ),
                }
            )
            if pv:
                blocks.append({"type": "image", "source": {"type": "base64", "media_type": pv[1], "data": pv[0]}})
        return {"type": "tool_result", "tool_use_id": tool_id, "content": blocks}

    def _accept(
        self, job: Job, args: dict[str, Any], slides: dict[int, str], notes: dict[int, str], hi: int
    ) -> list[int]:
        got: list[int] = []
        for s in args.get("slides") or []:
            if not isinstance(s, dict) or not s.get("html"):
                continue
            n = int(s.get("n") or 0)
            if n < 1 or n > max(hi + 2, 1):
                continue
            slides[n] = str(s["html"])
            if s.get("notes"):
                notes[n] = str(s["notes"])
            got.append(n)
        self._save(job.design, slides, notes)
        return got

    def _report(
        self, tool_id: str, got: list[int], r: Rendered, have: int, lo: int, hi: int, kind: str
    ) -> dict[str, Any]:
        if not got:
            return self._err(tool_id, "Ни одного слайда не принято: нужны поля n и html.")
        blocks: list[dict[str, Any]] = []
        by_n = {int(p.stem[1:]): p for p in r.pngs}
        for n in got:
            blocks.append({"type": "text", "text": f"Слайд {n}:"})
            blocks.append(_img_b64(by_n[n], 1280 if len(got) <= 2 else 960))
        issues = [f"слайд {n}: {t}" for n in got for t in r.issues.get(n, [])]
        summary = f"Принято слайдов: {got}. Всего сейчас: {have}"
        if kind != "cover":
            summary += f" (нужно {lo}–{hi})."
        if issues:
            summary += "\nАвтоматические замечания — исправь:\n" + "\n".join(issues)
        else:
            summary += "\nАвтоматических замечаний нет. Посмотри на картинки сам."
        if kind != "cover" and have >= lo:
            sheet = contact_sheet(r.pngs, r.pngs[0].parent / "all.jpg")
            blocks.append({"type": "text", "text": "Вся презентация сейчас:"})
            blocks.append(_img_b64(sheet, 1600))
        blocks.append({"type": "text", "text": summary})
        return {"type": "tool_result", "tool_use_id": tool_id, "content": blocks}

    @staticmethod
    def _err(tool_id: str, text: str) -> dict[str, Any]:
        return {"type": "tool_result", "tool_use_id": tool_id, "content": text, "is_error": True}

    # --- хранение слайдов заказа ---

    @staticmethod
    def _load(d: Path) -> dict[int, str]:
        return {int(p.stem[1:]): p.read_text(encoding="utf-8") for p in d.glob("s*.html") if p.stem[1:].isdigit()}

    @staticmethod
    def _load_notes(d: Path) -> dict[int, str]:
        f = d / "notes.json"
        try:
            return {int(k): v for k, v in json.loads(f.read_text(encoding="utf-8")).items()} if f.exists() else {}
        except Exception:
            return {}

    @staticmethod
    def _save(d: Path, slides: dict[int, str], notes: dict[int, str]) -> None:
        d.mkdir(parents=True, exist_ok=True)
        for p in d.glob("s*.html"):
            if p.stem[1:].isdigit() and int(p.stem[1:]) not in slides:
                p.unlink()
        for n, h in slides.items():
            (d / f"s{n:02d}.html").write_text(h, encoding="utf-8")
        (d / "notes.json").write_text(json.dumps({n: t for n, t in notes.items() if t}, ensure_ascii=False), "utf-8")

    # --- учёт ---

    @staticmethod
    def _mark_cache(messages: list[dict[str, Any]]) -> None:
        """Кэшируем всё, что уже было: метка только на последнем блоке последнего сообщения пользователя."""
        for m in messages:
            if isinstance(m["content"], list):
                for b in m["content"]:
                    if isinstance(b, dict):
                        b.pop("cache_control", None)
        last = messages[-1]
        if isinstance(last["content"], str):
            last["content"] = [{"type": "text", "text": last["content"]}]
        if last["content"]:
            last["content"][-1]["cache_control"] = {"type": "ephemeral"}

    @staticmethod
    def _count(usage: dict[str, int], u: Any) -> None:
        for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            usage[k] = usage.get(k, 0) + int(getattr(u, k, 0) or 0)
        st = getattr(u, "server_tool_use", None)
        usage["web_search_requests"] = usage.get("web_search_requests", 0) + int(
            getattr(st, "web_search_requests", 0) or 0
        )

    def _cost(self, usage: dict[str, int]) -> float:
        pin, pout = PRICE.get(self.model, (4.0, 20.0))
        return (
            usage.get("input_tokens", 0) * pin
            + usage.get("cache_creation_input_tokens", 0) * pin * 1.25
            + usage.get("cache_read_input_tokens", 0) * pin * 0.1
            + usage.get("output_tokens", 0) * pout
        ) / 1e6 + usage.get("web_search_requests", 0) * 0.01
