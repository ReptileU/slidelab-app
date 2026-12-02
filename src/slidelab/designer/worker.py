"""Воркер: заказ пришёл → сразу в работу дизайнеру на Claude API → результат владельцу на проверку.

Смотрит папку конвейера каждые несколько секунд (это бесплатно — платим только за работу дизайнера).
Берёт заказы, у которых стадия «сделать» (обложка, презентация, правки), а в review/ ещё нет ни результата,
ни отметки «взял в работу». Результат кладёт в review/ + review.json — дальше его подхватывает обычная
проверка (bot/tasks.py: watch_reviews) и присылает владельцу с кнопками «Отправить клиенту / Исправить».
"""

import asyncio
import json
import logging
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from slidelab.config import Settings
from slidelab.core import repositories as repo
from slidelab.core.models import Order, ShowcaseStyle
from slidelab.core.services.pipeline import TODO, safe_name
from slidelab.designer.agent import Designer, Job, Kind, Result

log = logging.getLogger(__name__)

EVERY = 5  # секунд между проверками
STALE = timedelta(hours=2)  # «взял в работу», но результата нет так долго — считаем, что упало


def enabled(settings: Settings) -> bool:
    return bool(settings.anthropic_api_key and settings.anthropic_api_key.get_secret_value())


def kinds(settings: Settings) -> set[str]:
    return {k.strip() for k in settings.designer_kinds.split(",") if k.strip()}


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def free_for_work(order_dir: Path, now: datetime) -> bool:
    rv = order_dir / "review"
    if (rv / "review.json").exists() or (rv / "failed.json").exists():
        return False
    claim = rv / "claim.json"
    if claim.exists():
        at = _read(claim).get("at")
        try:
            return now - datetime.fromisoformat(str(at)) > STALE
        except ValueError:
            return False
    return (order_dir / "brief.json").exists()


async def pick(session: AsyncSession, settings: Settings, now: datetime) -> tuple[Order, Kind] | None:
    """Следующий заказ для дизайнера — самый старый из ждущих."""
    allowed = kinds(settings)
    orders = await repo.orders_in_stages(session, TODO)
    for order in sorted(orders.values(), key=lambda o: o.id):
        if order.hidden or order.stage is None:
            continue
        kind: Kind = TODO[order.stage]  # type: ignore[assignment]
        if kind not in allowed:
            continue
        d = settings.work_dir / str(order.id)
        # правки делаем только по презентации, которую собрал сам дизайнер (её HTML лежит в design/)
        if kind == "edit" and not any((d / "design").glob("s*.html")):
            continue
        if free_for_work(d, now):
            return order, kind
    return None


async def style_images(session: AsyncSession, order: Order) -> list[str]:
    if not order.style_id:
        return []
    style = await session.get(ShowcaseStyle, order.style_id)
    return [u for u in (style.images if style else []) if isinstance(u, str) and u.startswith("http")][:3]


def deliver(order_dir: Path, kind: Kind, topic: str, result: Result) -> list[str]:
    """Файлы результата → review/ (так их ждёт проверка владельцем)."""
    rv = order_dir / "review"
    rv.mkdir(parents=True, exist_ok=True)
    r = result.rendered
    names: list[str] = []
    if kind == "cover":
        shutil.copy(r.pngs[0], rv / "cover.png")
        names.append("cover.png")
        return names
    base = safe_name(topic)[:60].strip() or "presentation"
    for src, ext in ((r.pptx, "pptx"), (r.pdf, "pdf")):
        if src and src.exists():
            shutil.copy(src, rv / f"{base}.{ext}")
            names.append(f"{base}.{ext}")
    return names


def owner_message(result: Result, model: str) -> str:
    u = result.usage
    cost = (
        f"Дизайнер: {model}, ${result.cost_usd:.2f} "
        f"(вход {u.get('input_tokens', 0) + u.get('cache_read_input_tokens', 0) + u.get('cache_creation_input_tokens', 0):,}"
        f" ток., выход {u.get('output_tokens', 0):,}, поисков {u.get('web_search_requests', 0)})"
    ).replace(",", " ")
    return f"{result.message.strip()[:520]}\n\n{cost}"


async def work_one(settings: Settings, designer: Designer, sm: async_sessionmaker[AsyncSession]) -> bool:
    now = datetime.now(UTC)
    async with sm() as session:
        got = await pick(session, settings, now)
        if not got:
            return False
        order, kind = got
        images = await style_images(session, order)
        order_id, topic = order.id, order.topic
    d = settings.work_dir / str(order_id)
    _write(d / "review" / "claim.json", {"by": "api", "kind": kind, "at": now.isoformat()})
    notes = (d / "notes.md").read_text(encoding="utf-8") if (d / "notes.md").exists() else ""
    job = Job(kind=kind, order_dir=d, brief=_read(d / "brief.json"), notes=notes, style_images=images)
    log.info("Дизайнер взял заказ #%s: %s", order_id, kind)
    try:
        result = await designer.run(job)
        files = deliver(d, kind, topic, result)
        if result.passport:
            (d / "passport.md").write_text(result.passport + "\n\nИсточники:\n" + "\n".join(result.sources), "utf-8")
        _write(
            d / "review" / "review.json",
            {"kind": kind, "files": files, "message": owner_message(result, designer.model)},
        )
    except Exception as e:
        log.exception("Дизайнер не справился с заказом #%s", order_id)
        _write(d / "review" / "failed.json", {"reason": f"дизайнер (Claude API): {str(e)[:300]}"})
    finally:
        (d / "review" / "claim.json").unlink(missing_ok=True)
    return True


async def watch_orders(sm: async_sessionmaker[AsyncSession], settings: Settings) -> None:
    """Фоновая задача бота. По одному заказу за раз: на бесплатном сервере мало памяти для браузера."""
    key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else ""
    designer = Designer(key, settings.designer_model)
    log.info("Дизайнер на Claude API включён (%s): %s", settings.designer_model, ", ".join(sorted(kinds(settings))))
    while True:
        try:
            busy = await work_one(settings, designer, sm)
        except Exception:
            log.exception("Дизайнер: ошибка цикла")
            busy = False
        if not busy:
            await asyncio.sleep(EVERY)
