"""Поиск настоящих фото для слайдов — Wikimedia Commons (бесплатно, с автором и лицензией)."""

import asyncio
import base64
import html
import logging
import re
from dataclasses import dataclass
from typing import Any

import aiohttp

log = logging.getLogger(__name__)

API = "https://commons.wikimedia.org/w/api.php"
UA = "SlideLabDesigner/1.0 (https://t.me/SlideLabBot; presentations for students)"
WIDTH = 1920  # размер, в котором фото встанет на слайд
PREVIEW = 330  # миниатюра (Wikimedia отдаёт только стандартные ширины: 250, 330, 500…)


@dataclass
class Photo:
    url: str
    title: str
    credit: str
    width: int
    height: int
    preview: str


def media_type(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _clean(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


class PhotoSearch:
    def __init__(self, session_factory: Any = None) -> None:
        self._factory = session_factory or (lambda: aiohttp.ClientSession(headers={"User-Agent": UA}))

    async def search(self, query: str, count: int = 6) -> list[Photo]:
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": "6",
            "gsrlimit": str(min(max(count * 2, 4), 20)),
            "prop": "imageinfo",
            "iiprop": "url|size|extmetadata|mime",
            "iiurlwidth": str(WIDTH),
        }
        async with self._factory() as http, http.get(API, params=params, timeout=aiohttp.ClientTimeout(20)) as r:
            data = await r.json(content_type=None)
        pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 0))
        found: list[Photo] = []
        for p in pages:
            info = (p.get("imageinfo") or [{}])[0]
            if info.get("mime") not in ("image/jpeg", "image/png", "image/webp") or info.get("width", 0) < 800:
                continue
            meta = info.get("extmetadata") or {}
            artist = _clean((meta.get("Artist") or {}).get("value", "")) or "автор неизвестен"
            lic = _clean((meta.get("LicenseShortName") or {}).get("value", ""))
            url = info.get("thumburl") or info.get("url")
            preview = re.sub(r"/\d+px-", f"/{PREVIEW}px-", url) if "/thumb/" in url else url
            found.append(
                Photo(
                    url=url,
                    title=_clean(p.get("title", "")).removeprefix("File:"),
                    credit=f"Фото: {artist[:80]}{', ' + lic if lic else ''} / Wikimedia Commons",
                    width=int(info.get("thumbwidth") or info.get("width") or 0),
                    height=int(info.get("thumbheight") or info.get("height") or 0),
                    preview=preview,
                )
            )
            if len(found) >= count:
                break
        return found

    async def previews(self, photos: list[Photo]) -> list[tuple[str, str] | None]:
        """Миниатюры (base64, тип) — чтобы дизайнер видел, что выбирает."""

        async def one(http: aiohttp.ClientSession, url: str) -> tuple[str, str] | None:
            try:
                async with http.get(url, timeout=aiohttp.ClientTimeout(15)) as r:
                    if r.status != 200:
                        return None
                    data = await r.read()
            except Exception:
                return None
            media = media_type(data)
            return (base64.b64encode(data).decode(), media) if media else None

        async with self._factory() as http:
            return list(await asyncio.gather(*(one(http, p.preview) for p in photos)))
