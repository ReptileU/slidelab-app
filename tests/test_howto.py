from slidelab.core.enums import Lang
from slidelab.telegram.flows import howto_image


def test_canva_howto_images_exist_for_every_language() -> None:
    for lang in (Lang.RU, Lang.UZ, Lang.EN, None):
        path = howto_image("canva", lang)
        assert path is not None and path.stat().st_size > 10_000
    assert howto_image("canva", Lang.UZ).name == "canva_uz.png"  # type: ignore[union-attr]
    assert howto_image("gslides", Lang.RU) is None  # нет картинки — бот пришлёт текст
