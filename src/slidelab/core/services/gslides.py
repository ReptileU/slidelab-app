"""Google Slides для клиента: своя редактируемая копия презентации по одной ссылке.

Бот загружает PPTX в Google Диск аккаунта студии (отдельный аккаунт «SlideLab», чтобы клиенты не видели
личное имя владельца), Google сам превращает его в Google Slides. Доступ — «все, у кого есть ссылка:
просмотр», а клиенту уходит ссылка …/copy: Google сразу предлагает «Создать копию» в его Диске.
Оригинал клиенты не меняют.

Доступ бота — scope drive.file: он видит только файлы и папку, которые создал сам, а не весь Диск.
Ключи — GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REFRESH_TOKEN (инструкция — docs/google-slides.md).
"""

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Protocol

import aiohttp

from slidelab.config import Settings

log = logging.getLogger(__name__)

TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id"
FOLDER_NAME = "SlideLab — для клиентов"
FOLDER_MIME = "application/vnd.google-apps.folder"
SLIDES_MIME = "application/vnd.google-apps.presentation"
PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


class GoogleError(Exception):
    pass


class Http(Protocol):
    async def __call__(
        self, method: str, url: str, *, headers: dict[str, str] | None = None, data: Any = None
    ) -> tuple[int, Any]: ...


async def aiohttp_call(
    method: str, url: str, *, headers: dict[str, str] | None = None, data: Any = None
) -> tuple[int, Any]:
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120)) as s,
        s.request(method, url, headers=headers, data=data) as r,
    ):
        text = await r.text()
        try:
            return r.status, json.loads(text) if text else {}
        except ValueError:
            return r.status, {"raw": text[:300]}


def enabled(settings: Settings) -> bool:
    return bool(settings.google_client_id and settings.google_client_secret and settings.google_refresh_token)


class GoogleSlides:
    def __init__(self, settings: Settings, http: Http = aiohttp_call) -> None:
        self.s = settings
        self.http = http
        self._token: tuple[str, float] | None = None
        self._folder_file = settings.data_dir / "google_folder.json"

    async def _access(self) -> str:
        if self._token and self._token[1] > time.time() + 60:
            return self._token[0]
        assert self.s.google_client_secret and self.s.google_refresh_token
        form = {
            "client_id": self.s.google_client_id or "",
            "client_secret": self.s.google_client_secret.get_secret_value(),
            "refresh_token": self.s.google_refresh_token.get_secret_value(),
            "grant_type": "refresh_token",
        }
        status, data = await self.http("POST", TOKEN_URL, data=form)
        if status != 200 or "access_token" not in data:
            raise GoogleError(f"Google не выдал доступ ({status}): {data.get('error', data)}")
        self._token = (data["access_token"], time.time() + int(data.get("expires_in", 3600)))
        return self._token[0]

    async def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {await self._access()}"}

    async def _folder(self) -> str:
        """Папка «SlideLab — для клиентов»: создаётся один раз, id хранится в data/google_folder.json."""
        try:
            saved = json.loads(self._folder_file.read_text(encoding="utf-8"))["id"]
            status, _ = await self.http("GET", f"{DRIVE}/{saved}?fields=id,trashed", headers=await self._auth())
            if status == 200:
                return str(saved)
        except (OSError, ValueError, KeyError):
            pass
        body = json.dumps({"name": FOLDER_NAME, "mimeType": FOLDER_MIME})
        headers = {**await self._auth(), "Content-Type": "application/json"}
        status, data = await self.http("POST", f"{DRIVE}?fields=id", headers=headers, data=body)
        if status not in (200, 201) or "id" not in data:
            raise GoogleError(f"Не создалась папка ({status}): {data}")
        self._folder_file.parent.mkdir(parents=True, exist_ok=True)
        self._folder_file.write_text(json.dumps({"id": data["id"]}), encoding="utf-8")
        return str(data["id"])

    async def copy_link(self, pptx: Path, title: str) -> str:
        """PPTX → Google Slides в папке студии → доступ по ссылке → ссылка «Создать копию»."""
        meta = {"name": title, "mimeType": SLIDES_MIME, "parents": [await self._folder()]}
        form = aiohttp.FormData()
        form.add_field("metadata", json.dumps(meta, ensure_ascii=False), content_type="application/json; charset=UTF-8")
        blob = await asyncio.to_thread(pptx.read_bytes)
        form.add_field("file", blob, content_type=PPTX_MIME, filename=pptx.name)
        status, data = await self.http("POST", UPLOAD, headers=await self._auth(), data=form)
        if status not in (200, 201) or "id" not in data:
            raise GoogleError(f"Google не принял PPTX ({status}): {data}")
        file_id = str(data["id"])
        perm = json.dumps({"type": "anyone", "role": "reader", "allowFileDiscovery": False})
        headers = {**await self._auth(), "Content-Type": "application/json"}
        status, data = await self.http("POST", f"{DRIVE}/{file_id}/permissions", headers=headers, data=perm)
        if status not in (200, 201):
            raise GoogleError(f"Не открылся доступ по ссылке ({status}): {data}")
        return f"https://docs.google.com/presentation/d/{file_id}/copy"
