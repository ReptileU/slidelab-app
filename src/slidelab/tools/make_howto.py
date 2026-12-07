"""Картинки-инструкции «Как открыть презентацию в Canva» (ru/uz/en) → src/slidelab/assets/howto/.

    uv run python -m slidelab.tools.make_howto

Рисуется кодом в стиле бота (чёрный фон, белый текст, один акцент), без логотипов Canva и Telegram.
"""

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[3]
FONTS = ROOT / "render" / "fonts"
OUT = Path(__file__).resolve().parent.parent / "assets" / "howto"
W, H = 1080, 1350
BG, CARD, INK, MUTED, ACCENT, ACCENT2 = "#000000", "#141414", "#FFFFFF", "#8E8E93", "#7D2AE8", "#00C4CC"

TEXTS: dict[str, dict[str, Any]] = {
    "ru": {
        "title": "Как открыть\nв Canva",
        "steps": [
            (
                "Сохраните PPTX",
                "Нажмите на файл в чате ›\niPhone: «Поделиться» › «Сохранить в Файлы»\nAndroid: «Сохранить в Загрузки»",
            ),
            ("Откройте Canva", "Приложение Canva › кнопка «+»"),
            ("Импортируйте файл", "«Импортировать файл» › выберите\nсохранённый PPTX"),
            ("Готово", "Все тексты, фото и цвета\nредактируются прямо в Canva"),
        ],
        "foot": "На компьютере: перетащите PPTX на canva.com",
        "file": "Презентация.pptx",
        "save": "Сохранить в Файлы",
        "import": "Импортировать файл",
    },
    "uz": {
        "title": "Canva’da\nqanday ochish",
        "steps": [
            (
                "PPTX’ni saqlang",
                "Chatdagi faylni bosing ›\niPhone: «Ulashish» › «Fayllarga saqlash»\nAndroid: «Yuklanmalarga saqlash»",
            ),
            ("Canva’ni oching", "Canva ilovasi › «+» tugmasi"),
            ("Faylni import qiling", "«Faylni import qilish» › saqlangan\nPPTX’ni tanlang"),
            ("Tayyor", "Barcha matn, rasm va ranglar\nCanva’da tahrirlanadi"),
        ],
        "foot": "Kompyuterda: PPTX’ni canva.com’ga sudrab tashlang",
        "file": "Taqdimot.pptx",
        "save": "Fayllarga saqlash",
        "import": "Faylni import qilish",
    },
    "en": {
        "title": "How to open\nin Canva",
        "steps": [
            (
                "Save the PPTX",
                "Tap the file in the chat ›\niPhone: «Share» › «Save to Files»\nAndroid: «Save to Downloads»",
            ),
            ("Open Canva", "Canva app › the «+» button"),
            ("Import the file", "«Import file» › pick the saved PPTX"),
            ("Done", "All text, photos and colours\nare editable right in Canva"),
        ],
        "foot": "On a computer: drag the PPTX onto canva.com",
        "file": "Presentation.pptx",
        "save": "Save to Files",
        "import": "Import file",
    },
}


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


def mini(d: ImageDraw.ImageDraw, i: int, x: int, y: int, t: dict[str, Any]) -> None:
    """Маленькая схема шага справа от текста (200×150)."""
    small = font("Montserrat-Bold.ttf", 15)
    if i == 0:  # файл в чате + кнопка «сохранить»
        d.rounded_rectangle((x, y + 10, x + 200, y + 70), 16, fill="#2B2B2E")
        d.ellipse((x + 12, y + 20, x + 52, y + 60), fill="#3478F6")
        d.polygon([(x + 32, y + 50), (x + 22, y + 36), (x + 42, y + 36)], fill=INK)
        d.text((x + 60, y + 30), t["file"], font=font("Montserrat-Bold.ttf", 14), fill=INK)
        d.rounded_rectangle((x - 10, y + 90, x + 210, y + 135), 12, fill=INK)
        d.text((x + 100, y + 112), t["save"], font=small, fill=BG, anchor="mm")
    elif i == 1:  # кнопка «+»
        d.ellipse((x + 60, y + 15, x + 180, y + 135), fill=ACCENT)
        d.rectangle((x + 114, y + 45, x + 126, y + 105), fill=INK)
        d.rectangle((x + 90, y + 69, x + 150, y + 81), fill=INK)
    elif i == 2:  # пункт меню «Импортировать файл»
        d.rounded_rectangle((x - 20, y + 20, x + 215, y + 130), 16, fill="#2B2B2E")
        d.rounded_rectangle((x - 8, y + 45, x + 203, y + 105), 12, fill=ACCENT2)
        d.text((x + 98, y + 75), t["import"], font=small, fill=BG, anchor="mm")
    else:  # слайд с галочкой
        d.rounded_rectangle((x + 10, y + 25, x + 200, y + 132), 10, fill="#2B2B2E")
        d.rectangle((x + 28, y + 45, x + 120, y + 57), fill=INK)
        d.rectangle((x + 28, y + 68, x + 160, y + 76), fill=MUTED)
        d.rectangle((x + 28, y + 86, x + 140, y + 94), fill=MUTED)
        d.ellipse((x + 150, y + 82, x + 196, y + 128), fill=ACCENT2)
        d.line([(x + 162, y + 105), (x + 171, y + 115), (x + 186, y + 95)], fill=BG, width=6)


def draw(lang: str) -> Image.Image:
    t = TEXTS[lang]
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.multiline_text((70, 70), t["title"], font=font("Unbounded-Bold.ttf", 66), fill=INK, spacing=12)
    y = 330
    for i, (head, body) in enumerate(t["steps"]):
        d.rounded_rectangle((50, y, W - 50, y + 210), 32, fill=CARD)
        d.ellipse((80, y + 30, 140, y + 90), fill=ACCENT if i % 2 == 0 else ACCENT2)
        d.text((110, y + 60), str(i + 1), font=font("Unbounded-Bold.ttf", 30), fill=INK, anchor="mm")
        d.text((165, y + 34), head, font=font("Montserrat-ExtraBold.ttf", 36), fill=INK)
        d.multiline_text((165, y + 88), body, font=font("Montserrat-Medium.ttf", 23), fill=MUTED, spacing=8)
        mini(d, i, W - 280, y + 30, t)
        y += 230
    d.text((W // 2, H - 60), t["foot"], font=font("Montserrat-Medium.ttf", 24), fill=MUTED, anchor="mm")
    return im


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for lang in TEXTS:
        draw(lang).save(OUT / f"canva_{lang}.png", optimize=True)
        print(OUT / f"canva_{lang}.png")


if __name__ == "__main__":
    main()
