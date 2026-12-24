"""Конвейер: Claude делает → владелец проверяет → бот отправляет клиенту.

Контракт с сессией Claude — папка orders/<номер>/ (формат прежнего бота, менять нельзя):

    brief.json        задание: тема, объём, язык, дизайн, пожелания
    status.json       {"stage": "cover_todo" | "deck_todo" | "edit_todo" | …, "paid": bool, "status": "new" | …}
    notes.md          ход заказа: правки клиента, замечания владельца, оплата
    files/, edits/    материалы клиента и скриншоты к правкам
    review/           Claude кладёт сюда результат и review.json:
                      {"kind": "cover" | "deck" | "edit", "files": [...], "message": "...",
                       "urls": [{"name", "url"}], "canva": "...", "links": {"gslides", "canva", "view"}}
                      или failed.json {"reason": "..."}; claim.json — «взял в работу»
    sent_<kind>_<время>/      отправленное клиенту
    rejected_<kind>_<время>/  отклонённое владельцем
"""

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from slidelab.core.enums import Deadline, Design, OrderStatus, SlideTier, Stage
from slidelab.core.models import Order
from slidelab.core.models.base import as_utc

# Время в brief.json — местное, как писал прежний бот (Ташкент, без перехода на летнее время)
LOCAL_TZ = timezone(timedelta(hours=5), "Asia/Tashkent")

TODO: dict[Stage, str] = {Stage.COVER_TODO: "cover", Stage.DECK_TODO: "deck", Stage.EDIT_TODO: "edit"}
REVIEW_OF: dict[str, Stage] = {
    "cover": Stage.COVER_REVIEW,
    "deck": Stage.DECK_REVIEW,
    "edit": Stage.EDIT_REVIEW,
}
TODO_OF: dict[str, Stage] = {kind: stage for stage, kind in TODO.items()}
KIND_RU = {"cover": "Обложка", "deck": "Презентация", "edit": "Исправленная презентация"}
KIND_ACC = {"cover": "обложку", "deck": "презентацию", "edit": "правки"}

# Значения brief.json — по-русски, как их ждёт сессия Claude
SLIDES_RU = {SlideTier.S10: "до 15", SlideTier.S20: "16–20", SlideTier.S30: "21–30"}
DEADLINE_RU = {
    Deadline.URGENT: "⚡ Срочно (+50%)",
    Deadline.NORMAL: "📅 Обычно — к дате клиента",
    Deadline.RELAXED: "🐢 Не спешу",
}
# status.json хранит статус в словаре прежнего бота
LEGACY_STATUS = {
    OrderStatus.NEW: "new",
    OrderStatus.COVER: "cover",
    OrderStatus.AWAITING_PAYMENT: "cover",
    OrderStatus.WORK: "work",
    OrderStatus.REVISION: "edit",
    OrderStatus.DONE: "done",
    OrderStatus.CANCELLED: "cancel",
}

FORMAT_ORDER = ["pptx", "pdf", "png", "docx"]
_UNSAFE = re.compile(r'[\\/:*?"<>|]')


def due_tashkent(value: datetime | None) -> str:
    """Срок клиента для задания — по Ташкенту, чтобы не путаться с UTC."""
    if value is None:
        return ""
    return as_utc(value).astimezone(LOCAL_TZ).strftime("%d.%m.%Y %H:%M") + " (Ташкент)"


@dataclass(frozen=True, slots=True)
class ReadyReview:
    order_id: int
    kind: str
    files: list[Path]
    message: str = ""
    canva: str = ""
    urls: list[dict[str, str]] = field(default_factory=list)


def safe_name(name: str) -> str:
    return _UNSAFE.sub("_", name)[:120] or "file"


def fmt_of(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    return {"ppt": "pptx", "jpg": "png", "jpeg": "png", "doc": "docx"}.get(ext, ext)


def formats_of(files: list[Path]) -> list[str]:
    found = {fmt_of(f) for f in files}
    return [x for x in FORMAT_ORDER if x in found] + sorted(found - set(FORMAT_ORDER))


def title_plate(order: Order) -> dict[str, str]:
    """{"Выполнил(а)": …, "Группа": …, "Принял(а)": …} — только заполненные клиентом строки."""
    rows = (("Выполнил(а)", order.title_author), ("Группа", order.title_group), ("Принял(а)", order.title_teacher))
    return {label: value for label, value in rows if value}


log = logging.getLogger(__name__)


class Pipeline:
    def __init__(self, work_dir: Path) -> None:
        self.root = work_dir

    def dir(self, order_id: int) -> Path:
        d = self.root / str(order_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    # --- задание ---

    def write_brief(
        self, order: Order, client_name: str, style_name: str | None = None, style_key: str | None = None
    ) -> None:
        comment = order.comment or ""
        if order.skip_cover:
            comment = (
                f"Клиент выбрал сразу всю презентацию: обложку не согласовывали, делайте целиком. {comment}".strip()
            )
        if order.quick:
            comment = (
                "Короткая заявка: клиент пришёл за бесплатной обложкой. Сделайте только титульный слайд — "
                "он должен влюбить в стиль. Объём и срок клиент выберет, если обложка понравится. " + comment
            ).strip()
        if style_name:
            comment = f"Стиль из витрины: {style_name}. {comment}".strip()
        if order.is_test:
            comment = f"🧪 ТЕСТОВЫЙ ЗАКАЗ команды (не клиент): делайте как обычно, оплата не нужна. {comment}".strip()
        brief = {
            "id": order.id,
            "client_lang": order.ui_lang.value,
            "topic": order.topic,
            "slides": SLIDES_RU[order.slides],
            # дата клиента — в той же строке: формат задания не меняется
            "deadline": f"📅 Нужна к {due_tashkent(order.due_at)}" if order.due_at else DEADLINE_RU[order.deadline],
            "presentation_lang": order.pres_lang.value,
            "design": "свой шаблон клиента" if order.design is Design.OWN else "дизайн делаем мы по теме",
            # ключ готового стиля — паспорт в render/styles.json; пусто — стиль выводим из темы
            "style": style_key or "",
            "template_link": order.template_url or "",
            "need_text": order.extra_text,
            "need_notes": order.extra_notes,
            "need_humor": order.need_humor,  # стиль и база мемов — bot/memes.md на GitHub
            "comment": comment,
            # Плашка на титульном: ставить, только если есть хоть одно поле; пустые строки не показывать
            "title_plate": title_plate(order),
            "sources": order.sources or "",
            "client_will_send_files": order.has_source_files,
            "client": client_name,
            "created": as_utc(order.created_at).astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M"),
        }
        self._write_json(self.dir(order.id) / "brief.json", brief, indent=1)
        self.sync_status(order)

    def sync_status(self, order: Order) -> None:
        """status.json — что сейчас нужно делать по заказу (его читает Claude)."""
        self._write_json(
            self.dir(order.id) / "status.json",
            {
                "stage": order.stage.value if order.stage else None,
                "paid": order.is_paid,
                "status": LEGACY_STATUS[order.status],
            },
        )

    def add_note(self, order_id: int, who: str, text: str) -> None:
        with (self.dir(order_id) / "notes.md").open("a", encoding="utf-8") as f:
            f.write(f"\n## {datetime.now():%Y-%m-%d %H:%M} — {who}\n{text.strip()}\n")

    def material_path(self, order_id: int, name: str, sub: str = "files") -> Path:
        d = self.dir(order_id) / sub
        d.mkdir(exist_ok=True)
        return d / safe_name(name)

    # --- результат от Claude ---

    def ready_reviews(self, orders: dict[int, Order]) -> list[ReadyReview]:
        """Заказы, по которым Claude положил результат (review/review.json), пока стадия «сделать»."""
        found = []
        # Смотрим только папки заказов, которые сейчас в работе, а не весь архив
        for order_id in sorted(orders):
            order = orders[order_id]
            manifest = self.root / str(order_id) / "review" / "review.json"
            if order.stage not in TODO or not manifest.exists():
                continue
            data = self._read_json(manifest)
            kind = str(data.get("kind") or "")
            if kind not in REVIEW_OF:  # неизвестный вид — берём тот, что сейчас делается
                kind = TODO[order.stage]
            found.append(
                ReadyReview(
                    order_id=order.id,
                    kind=kind,
                    files=[manifest.parent / f for f in data.get("files", []) if (manifest.parent / f).exists()],
                    message=str(data.get("message", "")),
                    canva=str(data.get("canva", "")),
                    urls=[u for u in data.get("urls", []) if isinstance(u, dict) and u.get("url")],
                )
            )
        return found

    def add_downloaded(self, order_id: int, name: str) -> None:
        """Файл по ссылке из review.json скачан — дописать его в список файлов."""
        manifest = self.dir(order_id) / "review" / "review.json"
        data = self._read_json(manifest)
        files = data.setdefault("files", [])
        if name not in files:
            files.append(name)
        self._write_json(manifest, data)

    def review_files_pending(self, order_id: int) -> list[Path]:
        """Файлы из review.json — после докачки ссылок."""
        rv = self.dir(order_id) / "review"
        names = self._read_json(rv / "review.json").get("files", [])
        return [rv / n for n in names if (rv / n).exists()]

    def mark_review_sent(self, order_id: int) -> None:
        """Результат показан владельцу: review.json → review.sent.json, «взял в работу» снимаем."""
        rv = self.dir(order_id) / "review"
        manifest = rv / "review.json"
        if manifest.exists():
            manifest.rename(rv / "review.sent.json")
        (rv / "claim.json").unlink(missing_ok=True)

    def review_files(self, order_id: int) -> list[Path]:
        rv = self.dir(order_id) / "review"
        names = self._read_json(rv / "review.sent.json").get("files", [])
        files = [rv / n for n in names if (rv / n).exists()]
        if files:
            return files
        return sorted(p for p in rv.iterdir() if p.is_file() and not p.name.endswith(".json")) if rv.exists() else []

    def review_links(self, order_id: int) -> dict[str, str]:
        links = self._read_json(self.dir(order_id) / "review" / "review.sent.json").get("links", {})
        return {
            k: str(v) for k, v in links.items() if k in ("gslides", "canva", "view") and str(v).startswith("https://")
        }

    def set_review_link(self, order_id: int, key: str, url: str) -> None:
        manifest = self.dir(order_id) / "review" / "review.sent.json"
        data = self._read_json(manifest)
        data.setdefault("links", {})[key] = url
        self._write_json(manifest, data)

    def archive_target(self, order_id: int, kind: str, *, rejected: bool = False) -> Path:
        return self.dir(order_id) / f"{'rejected' if rejected else 'sent'}_{kind}_{datetime.now():%m%d_%H%M%S}"

    def archive_review(self, order_id: int, kind: str, *, rejected: bool = False, target: Path | None = None) -> Path:
        """review/ → sent_<kind>_<время>/ (или rejected_…), чтобы следующий этап начинался с чистой папки."""
        rv = self.dir(order_id) / "review"
        target = target or self.archive_target(order_id, kind, rejected=rejected)
        if target.exists():
            return target
        if rv.exists():
            rv.rename(target)
        else:
            target.mkdir()
        return target

    def mark_review_broken(self, order_id: int, reason: str) -> None:
        """Результат не удалось показать владельцу: убираем его из очереди и пишем failed.json —
        сторож предупредит с кнопкой «Переделать», а остальные заказы не ждут."""
        rv = self.dir(order_id) / "review"
        manifest = rv / "review.json"
        if manifest.exists():
            manifest.rename(rv / f"review.error_{datetime.now():%m%d_%H%M%S}.json")
        self._write_json(rv / "failed.json", {"reason": reason[:500]})

    def reset_attempt(self, order_id: int) -> None:
        rv = self.dir(order_id) / "review"
        for name in ("failed.json", "claim.json"):
            (rv / name).unlink(missing_ok=True)

    def latest_cover(self, order_id: int) -> Path | None:
        """Последняя отправленная клиенту обложка из конвейера (картинка)."""
        folders = sorted((self.root / str(order_id)).glob("sent_cover_*"))
        for folder in reversed(folders):
            images = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"))
            if images:
                return images[0]
        return None

    def deck_pdf(self, order: Order) -> Path | None:
        files = [p for p in self.delivered_files(order) if p.suffix.lower() == ".pdf"]
        return files[0] if files else None

    def first_slide(self, order: Order) -> Path | None:
        """Первый слайд готовой презентации (JPEG, кэш рядом с PDF), а пока её нет — последняя обложка.

        Рисует PDF при первом обращении — вызывать из потока (asyncio.to_thread).
        """
        pdf = self.deck_pdf(order)
        if pdf is not None:
            cached = pdf.parent / ".thumb.jpg"
            try:
                if not cached.exists() or cached.stat().st_mtime < pdf.stat().st_mtime:
                    render_first_page(pdf, cached)
                return cached
            except Exception:  # битый PDF — покажем обложку
                log.exception("Миниатюра заказа #%s не получилась", order.id)
        return self.latest_cover(order.id)

    def delivered_files(self, order: Order) -> list[Path]:
        if not order.deliver_dir:
            return []
        d = self.root / order.deliver_dir
        return [d / n for n in (order.deliver_files or []) if (d / n).exists()]

    # --- сторож ---

    def stuck_reason(self, order: Order, now: datetime, stuck_hours: float) -> tuple[str, str] | None:
        """(ключ, описание) — что не так с заказом, или None, если всё идёт как надо."""
        if order.hidden or order.no_alert or order.status in (OrderStatus.DONE, OrderStatus.CANCELLED):
            return None
        if order.stage is None:
            return ("legacy", "заказ не попал в конвейер — задания (brief.json) нет, Claude его не видит")
        if order.stage not in TODO:
            return None
        kind = TODO[order.stage]
        rv = self.root / str(order.id) / "review"
        if (rv / "failed.json").exists():
            why = str(self._read_json(rv / "failed.json").get("reason", "")) or "причина не указана"
            return (f"{order.stage.value}|failed", f"Claude не смог сделать {KIND_ACC[kind]}: {why}")
        if (rv / "review.json").exists():
            return None
        since = as_utc(order.stage_at) if order.stage_at else self._status_time(order.id)
        hours = (now - since).total_seconds() / 3600 if since else 0.0
        if hours >= stuck_hours:
            return (f"{order.stage.value}|late", f"{KIND_RU[kind]}: результата нет уже {hours:.0f} ч")
        return None

    def _status_time(self, order_id: int) -> datetime | None:
        """Перенесённые заказы без stage_at: как прежний бот — по времени изменения status.json."""
        try:
            return datetime.fromtimestamp((self.root / str(order_id) / "status.json").stat().st_mtime, UTC)
        except OSError:
            return None

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _write_json(path: Path, data: dict[str, Any], indent: int | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")


def render_first_page(pdf: Path, target: Path, width: int = 960) -> None:
    """Первая страница PDF → JPEG."""
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    doc = pdfium.PdfDocument(str(pdf))
    try:
        page = doc[0]
        image = page.render(scale=width / page.get_width()).to_pil().convert("RGB")
        page.close()
    finally:
        doc.close()
    tmp = target.with_suffix(".tmp")
    image.save(tmp, "JPEG", quality=85, optimize=True)
    tmp.replace(target)
