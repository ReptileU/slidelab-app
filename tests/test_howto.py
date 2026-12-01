from slidelab.core.enums import Lang
from slidelab.telegram.flows import howto_image


def test_canva_howto_images_exist_for_every_language() -> None:
    for lang in (Lang.RU, Lang.UZ, Lang.EN, None):
        path = howto_image("canva", lang)
        assert path is not None and path.stat().st_size > 10_000
    assert howto_image("canva", Lang.UZ).name == "canva_uz.png"  # type: ignore[union-attr]
    assert howto_image("gslides", Lang.RU) is None  # нет картинки — бот пришлёт текст


def test_canva_button_only_with_link() -> None:
    from pathlib import Path
    from types import SimpleNamespace

    from slidelab.telegram.flows import Flows

    flows = Flows.__new__(Flows)
    files = [Path("Тема.pptx"), Path("Тема.pdf")]
    flows.pipeline = SimpleNamespace(delivered_files=lambda order: files)  # type: ignore[assignment]
    order = SimpleNamespace(deliver_links={})
    assert "canva" not in flows.available_formats(order) and "gslides" in flows.available_formats(order)  # type: ignore[arg-type]
    order.deliver_links = {"canva": "https://www.canva.com/design/x/remix"}
    assert "canva" in flows.available_formats(order)  # type: ignore[arg-type]
