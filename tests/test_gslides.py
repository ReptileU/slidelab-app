"""Google Slides для клиента: загрузка PPTX в Диск студии, доступ по ссылке, ссылка «Создать копию»."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from slidelab.config import Settings
from slidelab.core.services import gslides
from slidelab.core.services.gslides import GoogleError, GoogleSlides


def settings(tmp_path: Path, **kw: Any) -> Settings:
    base: dict[str, Any] = {
        "google_client_id": "cid",
        "google_client_secret": SecretStr("sec"),
        "google_refresh_token": SecretStr("rt"),
    }
    return Settings(_env_file=None, bot_token="1:x", data_dir=tmp_path, **{**base, **kw})  # type: ignore[call-arg]


class FakeGoogle:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.fail_permission = False

    async def __call__(self, method: str, url: str, *, headers: dict[str, str] | None = None, data: Any = None):  # type: ignore[no-untyped-def]
        self.calls.append((method, url, data))
        if url == gslides.TOKEN_URL:
            assert data["refresh_token"] == "rt"
            return 200, {"access_token": "at", "expires_in": 3600}
        assert headers and headers["Authorization"] == "Bearer at"
        if url.startswith(gslides.DRIVE + "?"):
            body = json.loads(data)
            assert body["mimeType"] == gslides.FOLDER_MIME
            return 200, {"id": "folder1"}
        if url.startswith(gslides.DRIVE + "/folder1"):
            return 200, {"id": "folder1"}
        if url == gslides.UPLOAD:
            return 200, {"id": "deck1"}
        if url.endswith("/permissions"):
            if self.fail_permission:
                return 403, {"error": "forbidden"}
            assert json.loads(data) == {"type": "anyone", "role": "reader", "allowFileDiscovery": False}
            return 200, {"id": "anyoneWithLink"}
        raise AssertionError(url)


async def test_copy_link_creates_folder_once(tmp_path: Path) -> None:
    pptx = tmp_path / "GTA 6.pptx"
    pptx.write_bytes(b"PK fake pptx")
    fake = FakeGoogle()
    g = GoogleSlides(settings(tmp_path), http=fake)
    assert gslides.enabled(g.s)
    url = await g.copy_link(pptx, "GTA 6 — SlideLab #4")
    assert url == "https://docs.google.com/presentation/d/deck1/copy"
    assert json.loads((tmp_path / "google_folder.json").read_text())["id"] == "folder1"

    # второй раз: токен из памяти, папка — проверяется, а не создаётся заново
    fake.calls.clear()
    await GoogleSlides(settings(tmp_path), http=fake).copy_link(pptx, "x")
    assert not any(m == "POST" and u.startswith(gslides.DRIVE + "?") for m, u, _ in fake.calls)


async def test_errors_and_disabled(tmp_path: Path) -> None:
    pptx = tmp_path / "a.pptx"
    pptx.write_bytes(b"x")
    fake = FakeGoogle()
    fake.fail_permission = True
    with pytest.raises(GoogleError):
        await GoogleSlides(settings(tmp_path), http=fake).copy_link(pptx, "a")
    assert not gslides.enabled(settings(tmp_path, google_refresh_token=None))
