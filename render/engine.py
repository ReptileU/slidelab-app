"""SlideLab engine (прототип): deck.json → редактируемый PPTX + PDF + отчёт проверки.

Макет выбирается по смыслу слайда. Текст подгоняется по реальным метрикам шрифта:
если не влезает даже на минимальном кегле — слайд попадает в отчёт как ошибка.
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageStat
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

import looks

W, H = 13.333, 7.5  # дюймы, 16:9
M = 0.8  # поля
FONT_DIR = Path(__file__).parent / "fonts"
FONT_FILES = {
    ("Montserrat", 400): "Montserrat-Regular.ttf",
    ("Montserrat", 500): "Montserrat-Medium.ttf",
    ("Montserrat", 700): "Montserrat-Bold.ttf",
    ("Montserrat", 800): "Montserrat-ExtraBold.ttf",
    ("Montserrat", 900): "Montserrat-Black.ttf",
    ("Unbounded", 400): "Unbounded-Regular.ttf",
    ("Unbounded", 700): "Unbounded-Bold.ttf",
    ("Unbounded", 900): "Unbounded-Black.ttf",
    ("PT Serif", 400): "PTSerif-Regular.ttf",
    ("PT Serif", 700): "PTSerif-Bold.ttf",
    ("Montserrat", 300): "Montserrat-Light.ttf",
    ("Oswald", 400): "Oswald-Regular.ttf",
    ("Oswald", 700): "Oswald-Bold.ttf",
    ("Playfair Display", 400): "PlayfairDisplay-Regular.ttf",
    ("Playfair Display", 700): "PlayfairDisplay-Bold.ttf",
    ("Manrope", 400): "Manrope-Regular.ttf",
    ("Manrope", 700): "Manrope-Bold.ttf",
    ("Rubik", 400): "Rubik-Regular.ttf",
    ("Rubik", 700): "Rubik-Bold.ttf",
    ("Lora", 400): "Lora-Regular.ttf",
    ("Lora", 700): "Lora-Bold.ttf",
    ("Comfortaa", 400): "Comfortaa-Regular.ttf",
    ("Comfortaa", 700): "Comfortaa-Bold.ttf",
    ("Caveat", 700): "Caveat-Bold.ttf",
    ("Prata", 400): "Prata-Regular.ttf",
    ("Russo One", 400): "RussoOne-Regular.ttf",
    ("Yeseva One", 400): "YesevaOne-Regular.ttf",
}
# имя семейства в PPTX для веса, который не Regular/Bold
PPTX_FACE = {300: " Light", 500: " Medium", 800: " ExtraBold", 900: " Black"}


LABELS = {
    "ru": {"source": "Источник: ", "sources": "Источники", "main": "Главное", "question": "Вопрос для обсуждения",
           "thanks": "Спасибо за внимание", "photo": "ФОТО", "simple": "Простыми словами"},
    "uz": {"source": "Manba: ", "sources": "Manbalar", "main": "Asosiysi", "question": "Muhokama uchun savol",
           "thanks": "E’tiboringiz uchun rahmat", "photo": "FOTO", "simple": "Oddiy so‘z bilan"},
    "en": {"source": "Source: ", "sources": "Sources", "main": "Key takeaway", "question": "Question for discussion",
           "thanks": "Thank you", "photo": "PHOTO", "simple": "In plain words"},
}


def weight_of(family: str, weight: int) -> int:
    """Ближайший вес, который у шрифта действительно есть."""
    have = [w for f, w in FONT_FILES if f == family]
    if not have:
        raise SystemExit(f"Нет шрифта «{family}». Есть: {', '.join(sorted({f for f, _ in FONT_FILES}))}")
    return min(have, key=lambda w: (abs(w - weight), -w))


def _lum(h: str) -> float:
    out = 0.0
    for i, k in ((1, 0.2126), (3, 0.7152), (5, 0.0722)):
        v = int(h[i:i + 2], 16) / 255
        out += k * (v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
    return out


def contrast(a: str, b: str) -> float:
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def mix(a: str, b: str, k: float) -> str:
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - k) + int(b[i:i + 2], 16) * k):02X}" for i in (1, 3, 5))


def readable(color: str, on: str, need: float = 3.6) -> str:
    """Тот же оттенок, но читаемый на этом фоне: сдвигаем к белому или чёрному, пока хватает контраста."""
    to = "#FFFFFF" if _lum(on) < 0.2 else "#000000"
    k, out = 0.0, color
    while contrast(out, on) < need and k < 1:
        k += 0.05
        out = mix(color, to, k)
    return out


def on(color: str) -> str:
    """Цвет текста поверх заливки."""
    return "#FFFFFF" if contrast("#FFFFFF", color) >= 3.6 else "#101010"


# узкие и рукописные шрифты при том же кегле выглядят мельче — даём им запас
OPTICAL = {"Oswald": 1.2, "Caveat": 1.4, "Prata": 0.95, "Russo One": 0.95, "Unbounded": 0.9, "Comfortaa": 0.95}


def rgb(hexstr: str) -> RGBColor:
    return RGBColor.from_string(hexstr.lstrip("#"))


@dataclass
class Theme:
    bg: str
    ink: str
    muted: str
    accent: str
    accent2: str
    paper: str  # фон карточек
    dark: str  # тёмный фон для акцентных слайдов
    on_dark: str
    title_font: str = "Montserrat"
    title_weight: int = 800
    body_font: str = "Montserrat"
    body_weight: int = 500
    num_font: str = "Unbounded"
    num_weight: int = 900

    @property
    def hi(self) -> str:  # второй акцент на тёмном фоне
        return readable(self.accent2, self.dark, 5.5)

    @property
    def soft(self) -> str:  # спокойный текст на тёмном фоне
        return mix(self.on_dark, self.dark, 0.12)


@dataclass
class Issue:
    slide: int
    level: str  # error | warn
    text: str


@dataclass
class Ctx:
    prs: Presentation
    theme: Theme
    assets: Path
    issues: list[Issue] = field(default_factory=list)
    n: int = 0
    words: int = 0
    look: dict = field(default_factory=lambda: dict(looks.DEFAULT_LOOK))
    lb: dict = field(default_factory=lambda: LABELS["ru"])


# ---------- метрики текста ----------
_font_cache: dict = {}


def _pil_font(family: str, weight: int, size_pt: float) -> ImageFont.FreeTypeFont:
    key = (family, weight, round(size_pt * 4))
    if key not in _font_cache:
        fname = FONT_FILES[(family, weight_of(family, weight))]
        # 1 pt = 1/72 in; измеряем в «точках × 4» для точности
        _font_cache[key] = ImageFont.truetype(str(FONT_DIR / fname), int(size_pt * 4))
    return _font_cache[key]


def line_k(family: str, weight: int) -> float:
    """Высота строки шрифта относительно кегля: у Oswald она на 20% больше, чем у Montserrat."""
    f = _pil_font(family, weight, 50)
    return sum(f.getmetrics()) / 200


def wrap_lines(text: str, family: str, weight: int, size: float, width_in: float) -> list[str]:
    f = _pil_font(family, weight, size)
    maxw = width_in * 72 * 4
    out: list[str] = []
    for para in text.split("\n"):
        words = para.split(" ")
        line = ""
        for w in words:
            cand = (line + " " + w).strip()
            if f.getlength(cand) <= maxw * 0.96 or not line:
                line = cand
            else:
                out.append(line)
                line = w
        out.append(line)
    return out


def text_height(text: str, family: str, weight: int, size: float, width_in: float, spacing: float) -> float:
    lines = wrap_lines(text, family, weight, size, width_in)
    widest = max((_pil_font(family, weight, size).getlength(x) / 288 for x in lines), default=0)
    if widest > width_in * 0.94:  # одно слово шире блока (запас на разницу рендеров)
        return 1e9
    return len(lines) * size * spacing * line_k(family, weight) / 72


def fit_size(text, family, weight, w, h, start, minimum, spacing) -> tuple[float, bool]:
    s = start
    while s >= minimum:
        if text_height(text, family, weight, s, w - 0.02, spacing) <= h:
            return s, True
        s -= 1
    return minimum, False


# ---------- примитивы ----------
def face(family: str, weight: int) -> tuple[str, bool]:
    weight = weight_of(family, weight)
    if weight in (400, 700):
        return family, weight == 700
    return family + PPTX_FACE.get(weight, ""), False


def add_text(
    ctx: Ctx,
    slide,
    x,
    y,
    w,
    h,
    text: str,
    *,
    size: float,
    min_size: float | None = None,
    family: str | None = None,
    weight: int | None = None,
    color: str | None = None,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    spacing: float = 1.15,
    caps: bool = False,
    tracking: int = 0,
    role: str = "body",
    mark: str = "",
    mark_color: str | None = None,
):
    t = ctx.theme
    family = family or t.body_font
    weight = weight or t.body_weight
    color = color or t.ink
    shown = text.upper() if caps else text
    fitted, ok = fit_size(shown, family, weight, w, h, size, min_size or size, spacing)
    if not ok:
        ctx.issues.append(Issue(ctx.n, "error", f"Текст не помещается ({role}): «{text[:40]}…»"))
    if role == "body" and fitted < 14:
        ctx.issues.append(Issue(ctx.n, "warn", f"Мелкий шрифт {fitted:.0f} pt ({role})"))
    if role in ("body", "title", "lead"):
        ctx.words += len(text.split())
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    name, bold = face(family, weight)
    for i, para in enumerate(shown.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = spacing
        i0 = para.lower().find(mark.lower()) if mark else -1
        parts = [(para, color)]
        if i0 >= 0:  # выделенное слово заголовка — цветом акцента
            i1 = i0 + len(mark)
            parts = [(para[:i0], color), (para[i0:i1], mark_color or t.accent), (para[i1:], color)]
        for chunk, col in parts:
            if not chunk and len(parts) > 1:
                continue
            r = p.add_run()
            r.text = chunk
            r.font.size = Pt(fitted)
            r.font.name = name
            r.font.bold = bold
            r.font.color.rgb = rgb(col)
            if tracking:
                r._r.get_or_add_rPr().set("spc", str(tracking))
    return box


def rect(slide, x, y, w, h, fill: str, shape=MSO_SHAPE.RECTANGLE, line: str | None = None, radius: float | None = None):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    s.fill.solid()
    s.fill.fore_color.rgb = rgb(fill)
    if line:
        s.line.color.rgb = rgb(line)
        s.line.width = Pt(1)
    else:
        s.line.fill.background()
    s.shadow.inherit = False
    _flat(s)
    if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    return s


def _flat(shape):
    """Без тени темы: LibreOffice рисует её, даже когда список эффектов пуст."""
    ref = shape._element.find(".//" + qn("a:effectRef"))
    if ref is not None:
        ref.set("idx", "0")


def line(slide, x1, y1, x2, y2, color: str, width: float = 1.5, arrow: bool = False):
    c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    c.line.color.rgb = rgb(color)
    c.line.width = Pt(width)
    _flat(c)
    if arrow:
        ln = c.line._get_or_add_ln()
        tail = ln.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"})
        ln.append(tail)
    return c


def ornament(ctx: Ctx, slide, dark: bool = False, over_photo: bool = False):
    """Орнамент облика (рамка, гирих, линейки, листья…) отдельной картинкой: её можно убрать в PowerPoint."""
    kind, t = ctx.look["decor"], ctx.theme
    if kind == "none" or (over_photo and kind not in looks.OVER_PHOTO):
        return
    q = 0 if kind in ("paper", "frame", "deco", "girih", "rules", "grid") else ctx.n % 4
    ink, base = (t.on_dark, t.dark) if dark or over_photo else (t.ink, t.bg)
    acc = readable(t.accent, base, 2.2)
    out = ctx.assets / f"_decor_{kind}_{q}_{acc[1:]}{ink[1:]}.png"
    if not out.exists():
        im = looks.decor_png(kind, q, int(ctx.look["seed"]), acc, readable(t.accent2, base, 2.2), ink, dark)
        im.save(out)
    slide.shapes.add_picture(str(out), 0, 0, Inches(W), Inches(H))


def background(ctx: Ctx, slide, color: str | None = None, decor: bool = True):
    bg = slide.background.fill
    bg.solid()
    bg.fore_color.rgb = rgb(color or ctx.theme.bg)
    if decor:
        ornament(ctx, slide, dark=color is not None and color == ctx.theme.dark)


def page_no(ctx: Ctx, slide, dark: bool = False, right: float = W - M):
    t = ctx.theme
    add_text(ctx, slide, right - 1, H - 0.62, 1, 0.3, f"{ctx.n:02d}", size=12, family=t.body_font, weight=700,
             color=t.on_dark if dark else t.muted, align=PP_ALIGN.RIGHT, role="meta")


def source(ctx: Ctx, slide, text: str, dark: bool = False, x: float = M, w: float | None = None):
    t = ctx.theme
    add_text(ctx, slide, x, H - 0.72, (w or W - 2 * M - 1.2), 0.42, ctx.lb["source"] + text, size=12, min_size=10,
             weight=500, color=t.on_dark if dark else t.muted, anchor=MSO_ANCHOR.BOTTOM, role="meta")


def kicker(ctx: Ctx, slide, x, y, w, text: str, color: str | None = None, center: bool = False):
    if not text:
        return
    t = ctx.theme
    color = color or readable(t.accent, t.bg, 3.2)
    style = ctx.look["kicker"]
    tw = _pil_font(t.body_font, 700, 13).getlength(text.upper()) / 288 + len(text) * 2 / 72
    tw = min(tw * 1.06, w - 0.4)
    x0 = x + (w - tw) / 2 if center else x
    if style == "tag":
        y -= 0.1
        rect(slide, x0 - (0.14 if center else 0), y - 0.04, tw + 0.28, 0.36, color)
        x0, color = x0 + (0 if center else 0.14), on(color)
    elif style == "line" and not center:
        line(slide, x0, y + 0.14, x0 + 0.42, y + 0.14, color, 2.5)
        x0 += 0.56
    add_text(ctx, slide, x0, y, tw + 0.12, 0.35, text, size=13, min_size=11, weight=700, color=color, caps=True,
             tracking=200, role="meta")


def title(ctx: Ctx, slide, d, x, y, w, h, *, size, min_size, color=None, base=None, anchor=MSO_ANCHOR.TOP, center=False):
    """Заголовок в характере стиля: свой шрифт, заглавные, выделенное слово (поле `mark`)."""
    t = ctx.theme
    base = base or t.bg
    size, min_size = size * OPTICAL.get(t.title_font, 1), min_size * OPTICAL.get(t.title_font, 1)
    add_text(ctx, slide, x, y, w, h, d["title"], size=size, min_size=min_size, family=t.title_font,
             weight=t.title_weight, color=color or t.ink, spacing=1.0 if line_k(t.title_font, t.title_weight) < 1.4 else 0.86,
             caps=ctx.look["caps"], role="title", anchor=anchor, mark=d.get("mark", ""),
             mark_color=readable(t.accent, base, 3.2), align=PP_ALIGN.CENTER if center else PP_ALIGN.LEFT)


# ---------- картинки ----------
def _crop(img: Image.Image, px_w: int, px_h: int, focus) -> Image.Image:
    fx, fy = focus
    tr = px_w / px_h
    if img.width / img.height > tr:
        nw = int(img.height * tr)
        left = int((img.width - nw) * fx)
        img = img.crop((left, 0, left + nw, img.height))
    else:
        nh = int(img.width / tr)
        top = int((img.height - nh) * fy)
        img = img.crop((0, top, img.width, top + nh))
    return img.resize((px_w, px_h), Image.LANCZOS)


def load_photo(ctx: Ctx, spec: dict | None, w: float, h: float) -> Image.Image:
    """Фото под рамку, в единой обработке стиля; без файла — аккуратная заглушка с описанием."""
    t = ctx.theme
    spec = spec or {}
    px_w, px_h = int(w * 160), int(h * 160)
    path = ctx.assets / spec["file"] if spec.get("file") else None
    if path and path.exists():
        img = Image.open(path)
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            flat = Image.new("RGBA", img.size, t.paper)
            flat.alpha_composite(img)
            img = flat
        img = _crop(img.convert("RGB"), px_w, px_h, spec.get("focus", (0.5, 0.5)))
        return looks.treat(img, spec.get("treat", ctx.look["photo"]), t.dark, t.accent)  # логотипам — treat: "none"
    ctx.issues.append(Issue(ctx.n, "warn", f"Нет фото: {spec.get('file') or spec.get('want', 'изображение')}"))
    mask = Image.linear_gradient("L").resize((px_w, px_h)).point(lambda v: int(v * 0.35))
    img = Image.composite(Image.new("RGB", (px_w, px_h), t.accent2), Image.new("RGB", (px_w, px_h), t.paper), mask)
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype(str(FONT_DIR / FONT_FILES[(t.body_font, weight_of(t.body_font, 700))]), 26)
    words, lines, cur = (ctx.lb["photo"] + " · " + spec.get("want", "")).split(), [], ""
    for wd in words:
        c = (cur + " " + wd).strip()
        if f.getlength(c) > px_w * 0.7 and cur:
            lines.append(cur)
            cur = wd
        else:
            cur = c
    lines.append(cur)
    for i, ln in enumerate(lines):
        d.text(((px_w - f.getlength(ln)) / 2, px_h / 2 - len(lines) * 18 + i * 36), ln, font=f, fill=t.ink)
    return img


def shade(ctx: Ctx, img: Image.Image, mode: str, strength: float) -> Image.Image:
    """Затемнение там, где лежит текст (mode: left/right/top/bottom/uniform/none)."""
    if mode == "none" or not strength:
        return img
    if _lum(ctx.theme.dark) < 0.2:  # светлое фото затемняем сильнее, иначе белый текст на нём не прочесть
        mean = ImageStat.Stat(img.convert("L")).mean[0] / 255
        strength = min(0.94, strength + max(0.0, mean - 0.35) * 0.45)
    if mode == "uniform":
        mask = Image.new("L", img.size, int(255 * strength))
    else:
        g = Image.linear_gradient("L")  # сверху 0 → снизу 255
        g = {"top": g.transpose(Image.FLIP_TOP_BOTTOM), "bottom": g,
             "left": g.rotate(-90, expand=True), "right": g.rotate(90, expand=True)}[mode].resize(img.size)
        mask = g.point(lambda v: int(255 * (0.12 + (strength - 0.12) * min(1, v / 255 * 1.35) ** 1.3)))
    return Image.composite(Image.new("RGB", img.size, ctx.theme.dark), img, mask)


def photo(ctx: Ctx, slide, x, y, w, h, spec: dict | None, *, mode: str = "none", strength: float = 0.0,
          framed: bool = False, flip: bool = False, caption: bool = False):
    """framed=True — кадр в форме стиля (арка, шестиугольник, рваный край…), иначе фото встык, без формы."""
    spec = spec or {}
    img = shade(ctx, load_photo(ctx, spec, w, h), mode, strength)
    shape = spec.get("shape", ctx.look["shape"]) if framed else "rect"
    if shape not in looks.SHAPE:
        raise SystemExit(f"image.shape: «{shape}» — бывает только {', '.join(looks.SHAPE)}")
    if shape == "circle" and w != h:  # круг не растягиваем — берём середину
        side = min(w, h)
        x, y, w, h = x + (w - side) / 2, y + (h - side) / 2, side, side
        img = _crop(img, int(side * 160), int(side * 160), (0.5, 0.5))
    img = looks.cut(img, shape, ctx.n + int(ctx.look["seed"]), flip)
    stem = f"_s{ctx.n:02d}_{int(x * 100)}_{int(y * 100)}"
    out = ctx.assets / (stem + (".png" if img.mode == "RGBA" else ".jpg"))
    if img.mode == "RGBA" and spec.get("treat", ctx.look["photo"]) in ("mono", "noir", "sepia", "duotone"):
        img = img.quantize(256, method=Image.Quantize.FASTOCTREE)  # в 4 раза легче, оттенков хватает
    img.save(out, **({} if out.suffix == ".png" else {"quality": 88}))
    pic = slide.shapes.add_picture(str(out), Inches(x), Inches(y), Inches(w), Inches(h))
    if caption and spec.get("credit"):
        add_text(ctx, slide, x, y + h + 0.06, w, 0.3, spec["credit"], size=10, min_size=8, weight=500,
                 color=ctx.theme.muted, role="meta")
    return pic


def credit(ctx: Ctx, slide, spec: dict | None, x, y, w, color: str, right: bool = False):
    if spec and spec.get("credit"):
        if color == "#FFFFFF":  # поверх фото — на полупрозрачной подложке
            tw = min(w, _pil_font(ctx.theme.body_font, ctx.theme.body_weight, 10).getlength(spec["credit"]) / 288 * 1.05)
            _set_alpha(rect(slide, (x + w - tw if right else x) - 0.08, y - 0.03, tw + 0.16, 0.25, "#000000"), 0.5)
        add_text(ctx, slide, x, y, w, 0.3, spec["credit"], size=10, min_size=8, color=color,
                 align=PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT, role="meta")


def plate(ctx: Ctx, slide, d, x, y, color: str, bar: str, over: bool = False):
    """Плашка «Выполнил(а) / Группа / Принял(а)»."""
    rows = d.get("plate") or {}
    if rows:
        if over:
            _set_alpha(rect(slide, x, y - 0.1, 3.6, 1.3, ctx.theme.dark), 0.3)
            y, x = y, x + 0.12
        rect(slide, x, y, 0.05, 1.1, bar)
        add_text(ctx, slide, x + 0.2, y, 3.4, 1.1, "\n".join(f"{k}: {v}" for k, v in rows.items()), size=14, min_size=10,
                 color=color, role="meta", anchor=MSO_ANCHOR.MIDDLE)


def card(ctx: Ctx, slide, x, y, w, h, hot: bool = False) -> tuple[str, str]:
    """Карточка в характере стиля. Возвращает цвета (текст, акцент) для содержимого."""
    t, style = ctx.theme, ctx.look["card"]
    rounded = ctx.look["shape"] in ("round", "circle")
    kind = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    fill = t.paper
    if hot:
        fill = t.accent if style == "accent" else t.dark if contrast(t.dark, t.bg) > 2 else t.accent
    s = rect(slide, x, y, w, h, fill, kind, radius=0.07 if rounded else None)
    if style == "outline" and not hot:
        s.fill.background()
        s.line.color.rgb = rgb(mix(t.accent, t.bg, 0.25))
        s.line.width = Pt(1.25)
        fill = t.bg
    ink = t.ink if not hot else (t.on_dark if fill == t.dark else on(fill))
    acc = readable(t.accent, fill, 5 if hot else 3.2)
    return ink, (ink if fill == t.accent else acc)


# ---------- шапка: заголовок, по желанию на фото ----------
BAND_H = 2.5


def header(ctx: Ctx, s, d, size: float = 42, min_size: float = 24):
    """Фон + надзаголовок + заголовок. Если у слайда есть `image` — шапка-фото во всю ширину, заголовок поверх
    затемнения. В стилях с рамкой шапка-фото встаёт внутрь рамки, а не поверх неё."""
    t = ctx.theme
    img = d.get("image")
    background(ctx, s)
    center = ctx.look["head"] == "center" and not d.get("title_w")
    if img:
        pad = 0.5 if ctx.look["decor"] in ("frame", "deco", "girih") else 0.0
        photo(ctx, s, pad, pad, W - 2 * pad, BAND_H - pad, img, mode="uniform",
              strength=float(d.get("overlay_strength", 0.62)))
        credit(ctx, s, img, W - M - 6, BAND_H - 0.36, 6, t.on_dark, right=True)
    kicker(ctx, s, M, 0.72, W - 2 * M if center else 8, d.get("kicker", ""), color=t.hi if img else None, center=center)
    title(ctx, s, d, M, 1.15, d.get("title_w", W - 2 * M), 1.2, size=size, min_size=min_size,
          color=t.on_dark if img else None, base=t.dark if img else None, center=center)


def variant(d, *allowed: str) -> str:
    v = d.get("variant", allowed[0])
    if v not in allowed:
        raise SystemExit(f"Макет {d['layout']}: variant «{v}» — бывает только {', '.join(allowed)}")
    return v


def number(ctx: Ctx, s, x, y, w, h, text: str, *, size, min_size, color, anchor=MSO_ANCHOR.TOP, align=PP_ALIGN.LEFT):
    t = ctx.theme
    size = size * OPTICAL.get(t.num_font, 1)
    add_text(ctx, s, x, y, w, h, text, size=size, min_size=min_size, family=t.num_font, weight=t.num_weight, color=color,
             spacing=0.9, role="number", anchor=anchor, align=align)


def _style_chart(ctx: Ctx, chart, colors: list[str], percent_labels: bool = False, fmt: str = '#,##0'):
    t = ctx.theme
    chart.has_title = False
    chart.has_legend = len(chart.plots[0].series) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.TOP
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(13)
    for ax in (chart.category_axis, chart.value_axis):
        ax.tick_labels.font.size = Pt(13)
        ax.tick_labels.font.color.rgb = rgb(t.muted)
        ax.tick_labels.font.name = face(t.body_font, 500)[0]
        ax.format.line.color.rgb = rgb(t.paper)
    chart.value_axis.has_major_gridlines = True
    chart.value_axis.major_gridlines.format.line.color.rgb = rgb(t.paper)
    chart.value_axis.tick_labels.number_format = fmt
    chart.value_axis.tick_labels.number_format_is_linked = False
    for i, ser in enumerate(chart.plots[0].series):
        c = colors[i % len(colors)]
        f = ser.format
        if chart.chart_type in (XL_CHART_TYPE.LINE_MARKERS, XL_CHART_TYPE.LINE):
            f.line.color.rgb = rgb(c)
            f.line.width = Pt(4)
            ser.smooth = False
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = rgb(c)
            ser.marker.size = 9
        else:
            f.fill.solid()
            f.fill.fore_color.rgb = rgb(c)


# ---------- макеты ----------
def L_cover(ctx: Ctx, s, d):
    """full — фото на весь слайд; side — фото в форме стиля справа; half — фото встык на правую половину;
    center — всё по центру; top — фото-полоса сверху, гигантский заголовок снизу; type — заголовок на всю ширину."""
    t = ctx.theme
    v = variant(d, "full", "side", "half", "center", "top", "type")
    img, sub = d.get("image") or {}, d.get("subtitle", "")
    if v in ("full", "center"):
        background(ctx, s, t.dark, decor=False)
        mid = v == "center"
        photo(ctx, s, 0, 0, W, H, img, mode="uniform" if mid else "left",
              strength=float(d.get("overlay_strength", 0.6 if mid else 0.88)))
        ornament(ctx, s, over_photo=True)
        if mid:
            kicker(ctx, s, 1.5, 1.35, W - 3, d.get("kicker", ""), color=t.hi, center=True)
            title(ctx, s, d, 1.5, 1.85, W - 3, 2.7, size=64, min_size=36, color=t.on_dark, base=t.dark,
                  anchor=MSO_ANCHOR.MIDDLE, center=True)
            add_text(ctx, s, 2.7, 4.75, W - 5.4, 1.0, sub, size=20, min_size=15, color=t.soft, role="lead",
                     align=PP_ALIGN.CENTER)
        else:
            kicker(ctx, s, M, 1.0, 8, d.get("kicker", ""), color=t.hi)
            title(ctx, s, d, M, 1.45, 8.0, 3.0, size=60, min_size=34, color=t.on_dark, base=t.dark,
                  anchor=MSO_ANCHOR.BOTTOM)
            add_text(ctx, s, M, 4.65, 6.4, 1.1, sub, size=20, min_size=15, color=t.soft, role="lead")
        plate(ctx, s, d, W - M - 3.6, H - 1.95, t.on_dark, t.hi, over=True)
        credit(ctx, s, img, M, H - 0.72, 6, t.soft)
        return
    background(ctx, s)
    acc = readable(t.accent, t.bg, 3.2)
    if v == "top":
        photo(ctx, s, 0, 0, W, 3.5, img)
        kicker(ctx, s, M, 3.85, 8, d.get("kicker", ""))
        title(ctx, s, d, M, 4.25, 8.3, 2.1, size=54, min_size=32)
        add_text(ctx, s, M, 6.4, 8.0, 0.6, sub, size=18, min_size=14, color=t.muted, role="lead")
        credit(ctx, s, img, W - M - 6, 3.15, 6, "#FFFFFF", right=True)
        plate(ctx, s, d, W - M - 3.4, 4.35, t.ink, acc)
        return
    if v == "type":
        kicker(ctx, s, M, 0.9, 9, d.get("kicker", ""))
        title(ctx, s, d, M, 1.4, W - 2 * M, 3.3, size=88, min_size=44, anchor=MSO_ANCHOR.MIDDLE)
        if img:
            photo(ctx, s, M, 4.95, 5.6, 1.75, img, framed=ctx.look["shape"] not in ("circle", "arch", "polaroid"))
        add_text(ctx, s, M + (6.0 if img else 0), 4.95, 5.6, 0.95, sub, size=18, min_size=14, color=t.muted, role="lead")
        plate(ctx, s, d, W - M - 3.4, H - 1.75 if not img else 5.75, t.ink, acc)
        return
    x, w = (7.35, W - 7.35 - 0.75) if v == "side" else (7.0, W - 7.0)
    if v == "side":
        photo(ctx, s, x, 0.75, w, H - 1.5, img, framed=True)
    else:
        photo(ctx, s, x, 0, w, H, img)
    kicker(ctx, s, M, 1.0, 5.8, d.get("kicker", ""))
    title(ctx, s, d, M, 1.45, x - M - 0.45, 2.75, size=54, min_size=30, anchor=MSO_ANCHOR.BOTTOM)
    rect(s, M, 4.42, 0.9, 0.05, acc)
    add_text(ctx, s, M, 4.6, x - M - 0.6, 0.95, sub, size=19, min_size=14, color=t.muted, role="lead")
    plate(ctx, s, d, M, 5.65, t.ink, acc)
    credit(ctx, s, img, x + 0.15, H - (0.68 if v == "side" else 0.4), w - 0.3, t.muted if v == "side" else "#FFFFFF",
           right=True)


def _side(d) -> bool:
    """mirror — фото с другой стороны."""
    return d.get("variant") == "mirror"


def L_hook(ctx: Ctx, s, d):
    t = ctx.theme
    variant(d, "default", "mirror")
    m, half = _side(d), W * 0.48
    background(ctx, s, t.dark)
    img = d.get("image")
    if img:
        photo(ctx, s, 0 if m else W - half, 0, half, H, img)
        credit(ctx, s, img, 0.2 if m else W - half + 0.2, H - 0.42, half - 0.4, "#FFFFFF")
    x, w = (half + 0.6 if m else M), W - half - M - 0.5
    kicker(ctx, s, x, 1.15, w, d.get("kicker", ""), color=t.hi)
    title(ctx, s, d, x, 1.65, w, 3.2, size=44, min_size=28, color=t.on_dark, base=t.dark)
    add_text(ctx, s, x, 5.0, w, 1.6, d.get("text", ""), size=20, min_size=16, color=t.soft, role="body")
    page_no(ctx, s, dark=True, right=W - M if m or not img else W - half - 0.4)


def L_bignum(ctx: Ctx, s, d):
    """Одна цифра + с чем сравнить + что это значит. wall — цифра во весь экран."""
    t = ctx.theme
    if variant(d, "default", "wall") == "wall":
        dark = bool(d.get("image"))
        background(ctx, s, t.dark if dark else None, decor=not dark)
        if dark:
            photo(ctx, s, 0, 0, W, H, d["image"], mode="uniform", strength=float(d.get("overlay_strength", 0.78)))
            ornament(ctx, s, over_photo=True)
        ink, acc = (t.on_dark, readable(t.accent, t.dark)) if dark else (t.ink, readable(t.accent, t.bg, 3.2))
        kicker(ctx, s, M, 0.75, 9, d.get("kicker", ""), color=t.hi if dark else None)
        number(ctx, s, M, 1.2, W - 2 * M, 3.2, d["number"], size=240, min_size=90, color=acc, anchor=MSO_ANCHOR.MIDDLE)
        add_text(ctx, s, M, 4.45, W - 2 * M, 0.5, d.get("unit", ""), size=22, min_size=16, weight=700, color=ink, role="lead")
        title(ctx, s, d, M, 5.1, 5.9, 1.4, size=28, min_size=20, color=ink, base=t.dark if dark else None)
        add_text(ctx, s, M + 6.3, 5.13, W - 2 * M - 6.3, 1.4, d.get("text", ""), size=18, min_size=15, color=ink, role="body")
        credit(ctx, s, d.get("image"), W - M - 6, 0.5, 6, t.soft, right=True)
        if d.get("source"):
            source(ctx, s, d["source"], dark=dark)
        page_no(ctx, s, dark=dark)
        return
    header(ctx, s, d)
    cmp = d.get("compare")
    num_w = W - 2 * M
    if cmp:
        k0 = 3.4 / math.sqrt(max(cmp["a_value"], cmp["b_value"]))
        num_w -= math.sqrt(cmp["a_value"]) * k0 + 0.25 + max(math.sqrt(cmp["b_value"]) * k0, 1.6) + 0.4
    number(ctx, s, M, 2.7, num_w, 2.0, d["number"], size=110, min_size=48, color=readable(t.accent, t.bg, 3.2),
           anchor=MSO_ANCHOR.MIDDLE)
    add_text(ctx, s, M, 4.75, num_w, 0.5, d.get("unit", ""), size=20, min_size=14, weight=700, role="lead")
    add_text(ctx, s, M, 5.3, min(num_w, 9.0), 1.3, d.get("text", ""), size=18, min_size=14, role="body")
    if cmp:  # сравнение — квадраты в масштабе
        y0, side = 2.75, 3.4
        k = side / math.sqrt(max(cmp["a_value"], cmp["b_value"]))
        sa, sb = math.sqrt(cmp["a_value"]) * k, math.sqrt(cmp["b_value"]) * k
        x0 = W - M - (sa + 0.25 + max(sb, 1.6))
        fill = t.accent2 if contrast(t.accent2, t.bg) > 1.8 else t.accent
        form = MSO_SHAPE.OVAL if ctx.look["shape"] in ("circle", "round") else MSO_SHAPE.RECTANGLE
        rect(s, x0, y0 + side - sa, sa, sa, fill, form)
        add_text(ctx, s, x0 + sa * 0.12, y0 + side - sa * (0.62 if form == MSO_SHAPE.OVAL else 0.96), sa * 0.76, sa * 0.3, cmp["a_label"],
                 size=16, min_size=11, weight=700, color=on(fill), role="label",
                 align=PP_ALIGN.CENTER if form == MSO_SHAPE.OVAL else PP_ALIGN.LEFT)
        bx = x0 + sa + 0.25
        rect(s, bx, y0 + side - sb, sb, sb, t.muted, form)
        add_text(ctx, s, bx, y0 + side + 0.08, 2.0, 0.6, cmp["b_label"], size=13, min_size=11, weight=700, role="label")
        add_text(ctx, s, x0, y0 + side + 0.08, sa, 0.45, cmp.get("note", ""), size=12, min_size=10, color=t.muted, role="meta")
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


# ---------- статистика: у каждого стиля своя подача цифр ----------
def _fmt(v: float, fmt: str) -> str:
    """Число по формату Excel-подобной строки: "0", "0.0", '0"%"', "#,##0"."""
    core = fmt.split('"')[0] or "0"
    digits = len(core.split(".")[1].rstrip("%")) if "." in core else 0
    out = f"{v:,.{digits}f}".replace(",", "\u00a0").replace(".", ",")
    tail = "".join(fmt.split('"')[1::2]) + ("%" if core.endswith("%") else "")
    return out + tail


def _hatch(shape, fg: str, bg: str, prst: str = "wdUpDiag"):
    """Штриховка карандашом — родная узорная заливка PowerPoint."""
    pr = shape._element.spPr
    for tag in ("a:solidFill", "a:noFill"):
        for el in pr.findall(qn(tag)):
            pr.remove(el)
    pat = pr.makeelement(qn("a:pattFill"), {"prst": prst})
    for name, col in (("a:fgClr", fg), ("a:bgClr", bg)):
        c = pat.makeelement(qn(name), {})
        c.append(c.makeelement(qn("a:srgbClr"), {"val": col.lstrip("#")}))
        pat.append(c)
    geom = pr.find(qn("a:prstGeom"))
    (geom if geom is not None else pr.find(qn("a:custGeom"))).addnext(pat)


def _poly(slide, pts, fill: str):
    b = slide.shapes.build_freeform(Inches(pts[0][0]), Inches(pts[0][1]))
    b.add_line_segments([(Inches(x), Inches(y)) for x, y in pts[1:]], close=True)
    s = b.convert_to_shape()
    s.fill.solid()
    s.fill.fore_color.rgb = rgb(fill)
    s.line.fill.background()
    _flat(s)
    return s


def draw_stat(ctx: Ctx, s, d, x, y, w, h):
    """Сравнение 2–8 величин одной формой: look.stat (или поле stat у слайда)."""
    t = ctx.theme
    kind = d.get("stat") or ctx.look["stat"]
    names, vals = d["categories"], [float(v) for v in d["series"][0][1]]
    n, top = len(vals), max(vals) or 1
    fmt, hot = d.get("fmt", "#,##0"), d.get("highlight") or [vals.index(max(vals))]
    acc, grey = readable(t.accent, t.bg, 2.6), mix(t.muted, t.bg, 0.4)
    col = [acc if i in hot else grey for i in range(n)]
    txt = [_fmt(v, fmt) for v in vals]
    unit_img = ctx.assets / d["unit_image"] if d.get("unit_image") else None
    if kind == "photo" and not (d.get("fill_image") or {}).get("file"):
        kind = "hatch"
    if kind == "icons" and not (unit_img and unit_img.exists()):
        ctx.issues.append(Issue(ctx.n, "warn", "stat icons: нет картинки предмета (unit_image) — взяты кирпичики"))
        kind = "bricks"

    if kind in ("inside", "dots"):  # строками
        rh = h / n
        lab = 0 if kind == "inside" else min(3.0, w * 0.3)
        for i in range(n):
            yy = y + i * rh
            if kind == "inside":  # толстая полоса, цифра и название внутри или сразу за ней
                bw = max(0.12, w * vals[i] / top)
                rect(s, x, yy + rh * 0.06, bw, rh * 0.88, col[i])
                need = _pil_font(t.num_font, t.num_weight, 34).getlength(txt[i]) / 288 + \
                    _pil_font(t.body_font, 700, 18).getlength(names[i]) / 288 + 0.8
                inside = bw > need
                ink = on(col[i]) if inside else t.ink
                x0, room = (x + 0.25, bw - 0.5) if inside else (x + bw + 0.2, w - bw - 0.2)
                if room < need - 0.8:  # не хватает ни там, ни там
                    x0, room, ink = x + 0.2, w - 0.2, t.ink
                nw = _pil_font(t.num_font, t.num_weight, 34 * OPTICAL.get(t.num_font, 1)).getlength(txt[i]) / 288 * 1.08 + 0.1
                number(ctx, s, x0, yy, nw, rh, txt[i], size=min(34, rh * 40), min_size=12, color=ink, anchor=MSO_ANCHOR.MIDDLE)
                add_text(ctx, s, x0 + nw + 0.15, yy, max(0.6, room - nw - 0.15), rh, names[i], size=18, min_size=11, weight=700,
                         color=ink, anchor=MSO_ANCHOR.MIDDLE, role="label")
            else:  # точка на тонкой линейке
                yc = yy + rh / 2
                add_text(ctx, s, x, yy, lab - 0.2, rh, names[i], size=18, min_size=12, anchor=MSO_ANCHOR.MIDDLE, role="label")
                span = w - lab - 1.5
                line(s, x + lab, yc, x + lab + span, yc, mix(t.muted, t.bg, 0.65), 1)
                px = x + lab + span * vals[i] / top
                line(s, x + lab, yc, px, yc, col[i], 2.5)
                r = 0.17 if i in hot else 0.11
                rect(s, px - r, yc - r, 2 * r, 2 * r, col[i], MSO_SHAPE.OVAL)
                number(ctx, s, px + 0.3, yy, 1.4, rh, txt[i], size=30, min_size=12, color=acc if i in hot else t.ink,
                       anchor=MSO_ANCHOR.MIDDLE)
        return
    if kind == "bubble":  # площадь круга = величина
        gap = 0.25
        rel = [math.sqrt(v / top) for v in vals]
        dmax = min(h - 0.65, (w - gap * (n - 1)) / sum(max(r, 0.22) for r in rel))
        cx = x + (w - sum(max(r, 0.22) * dmax for r in rel) - gap * (n - 1)) / 2
        for i in range(n):
            dia, slot = rel[i] * dmax, max(rel[i], 0.22) * dmax
            yb = y + h - 0.6
            rect(s, cx + (slot - dia) / 2, yb - dia, dia, dia, col[i], MSO_SHAPE.OVAL)
            big = dia > 1.0
            number(ctx, s, cx - 0.1, yb - dia if big else yb - dia - 0.5, slot + 0.2, dia if big else 0.48, txt[i],
                   size=min(54, max(18, dia * 17)), min_size=11, color=on(col[i]) if big else t.ink,
                   anchor=MSO_ANCHOR.MIDDLE, align=PP_ALIGN.CENTER)
            add_text(ctx, s, cx - 0.12, yb + 0.1, slot + 0.24, 0.45, names[i], size=16, min_size=10, weight=700,
                     align=PP_ALIGN.CENTER, role="label")
            cx += slot + gap
        return
    # столбиками
    slot = w / n
    bw = min(slot * {"lollipop": 0.03, "photo": 0.86, "deco": 0.62, "leaf": 0.16, "tube": 0.42}.get(kind, 0.6), 1.7)
    base, room = y + h - 0.5, h - 1.1
    line(s, x, base, x + w, base, mix(t.muted, t.bg, 0.4), 1) if kind not in ("tube", "lollipop") else None
    for i in range(n):
        bh = max(0.06, room * vals[i] / top)
        cx = x + slot * (i + 0.5)
        x0, y0, c = cx - bw / 2, base - bh, col[i]
        label_y = y0
        if kind == "photo":  # столбик — окно в одну общую фотографию
            photo(ctx, s, x0, y0, bw, bh, {**d["fill_image"], "focus": ((i + 0.5) / n, 0.6)}, mode="uniform",
                  strength=0.0 if i in hot else 0.55)
        elif kind == "hatch":
            b = rect(s, x0, y0, bw, bh, c, line=c)
            b.line.width = Pt(2)
            if i not in hot:
                _hatch(b, t.muted, t.bg)
        elif kind == "arch":
            tip = min(bh * 0.5, bw * 0.55)
            pts = [(x0, base), (x0, y0 + tip)]
            pts += [(x0 + bw / 2 * (1 - math.cos(q / 12 * math.pi / 2)), y0 + tip * (1 - math.sin(q / 12 * math.pi / 2)))
                    for q in range(1, 13)]
            pts += [(2 * cx - px, py) for px, py in reversed(pts[:-1])]
            _poly(s, pts, c)
        elif kind == "deco":  # небоскрёб уступами
            for k, f in ((0, 1.0), (1, 0.68), (2, 0.36)):
                step = min(bh * 0.16, 0.24)
                hh = bh - (2 - k) * step
                rect(s, cx - bw * f / 2, base - hh, bw * f, hh, mix(c, t.bg, 0.45 - 0.22 * k))
        elif kind == "slant":
            cutx = min(0.35, bh * 0.6)
            _poly(s, [(x0, base), (x0, y0 + cutx), (x0 + bw, y0), (x0 + bw, base)], c)
            if i in hot:
                line(s, x0 - 0.12, y0 + cutx - 0.06, x0 + bw + 0.12, y0 - 0.1, acc, 3)
        elif kind in ("bricks", "icons"):
            if kind == "bricks":
                step = room / 14
                cnt = bh / step
                for q in range(math.ceil(cnt)):  # последний кирпичик — неполный: высота столбика точная
                    hh = step * min(1, cnt - q)
                    rect(s, x0, base - q * step - hh + 0.02, bw, max(0.03, hh - 0.05), c)
            else:
                im = Image.open(unit_img)
                iw = min(bw, 0.75)
                step = iw * im.height / im.width * 0.92
                while room / step < 5:  # минимум 5 предметов в самом высоком столбике
                    iw, step = iw * 0.85, step * 0.85
                cnt = bh / step
                for q in range(math.ceil(cnt)):  # последний предмет обрезан по величине: 1,4 чашки — это 1,4 чашки
                    part = min(1, cnt - q)
                    pic = s.shapes.add_picture(str(unit_img), Inches(cx - iw / 2), Inches(base - (q + part) * step), Inches(iw))
                    if part < 1:
                        full = pic.height
                        pic.crop_top = 1 - part
                        pic.height = int(full * part)
            label_y = base - cnt * step
        elif kind == "lollipop":
            line(s, cx, base, cx, y0, c, 2)
            r = 0.16 if i in hot else 0.1
            rect(s, cx - r, y0 - r, 2 * r, 2 * r, c, MSO_SHAPE.OVAL)
            label_y = y0 - r
        elif kind == "tube":  # пробирка, заполненная до уровня
            tb = rect(s, x0, base - room, bw, room, t.paper, MSO_SHAPE.ROUNDED_RECTANGLE, line=mix(t.muted, t.bg, 0.3), radius=0.12)
            tb.line.width = Pt(1.5)
            rect(s, x0 + 0.07, base - bh, bw - 0.14, max(0.05, bh - 0.07), c)
            label_y = base - room
        elif kind == "leaf":  # стебель с листьями
            rect(s, x0, y0, bw, bh, c, MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
            for q in range(int(bh / 0.42)):
                side = 1 if q % 2 else -1
                ly, ln = base - 0.35 - q * 0.42, min(0.5, slot * 0.3)
                _poly(s, [(cx, ly), (cx + side * ln * 0.45, ly - 0.24), (cx + side * ln, ly - 0.26), (cx + side * ln * 0.62, ly - 0.04)], c)
        else:  # solid
            rect(s, x0, y0, bw, bh, c)
        number(ctx, s, cx - slot / 2 + 0.03, label_y - 0.6, slot - 0.06, 0.55, txt[i], size=30 if i in hot else 24, min_size=11,
               color=acc if i in hot else t.ink, anchor=MSO_ANCHOR.BOTTOM, align=PP_ALIGN.CENTER)
        add_text(ctx, s, cx - slot / 2 + 0.03, base + 0.08, slot - 0.06, 0.45, names[i], size=16, min_size=10, weight=700,
                 align=PP_ALIGN.CENTER, role="label")


def draw_trend(ctx: Ctx, s, d, x, y, w, h):
    """Динамика одной величины в характере стиля: ступени, штриховка, фото под линией, растущие круги…"""
    t = ctx.theme
    kind = d.get("stat") or ctx.look["stat"]
    names, vals = d["categories"], [float(v) for v in d["series"][0][1]]
    n, fmt = len(vals), d.get("fmt", "#,##0")
    acc = readable(t.accent, t.bg, 2.6)
    soft = mix(acc, t.bg, 0.68)
    base, room = y + h - 0.5, h - 1.2
    lo = min(0.0, min(vals))
    span = (max(vals) - lo) or 1
    step = kind in ("deco", "bricks")
    pad = w / n / 2
    px = [x + pad + i * (w - 2 * pad) / (n - 1) for i in range(n)]
    py = [base - room * (v - lo) / span for v in vals]
    pts = list(zip(px, py, strict=True))
    if step:
        half = (px[1] - px[0]) / 2
        path = [(p + sgn * half, q) for p, q in pts for sgn in (-1, 1)]
    elif kind in ("hatch", "leaf", "arch", "lollipop", "bubble", "tube") and n > 2:  # плавная линия через все точки
        path = []
        ext = [pts[0], *pts, pts[-1]]
        for i in range(1, n):
            p0, p1, p2, p3 = ext[i - 1:i + 3]
            for q in range(10):
                u = q / 10
                yy = 0.5 * (2 * p1[1] + (p2[1] - p0[1]) * u + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * u * u
                            + (3 * p1[1] - p0[1] - 3 * p2[1] + p3[1]) * u ** 3)
                path.append((p1[0] + (p2[0] - p1[0]) * u, min(base, max(y + 0.45, yy))))
        path.append(pts[-1])
    else:
        path = pts
    zone = [(path[0][0], base), *path, (path[-1][0], base)]
    line(s, x, base, x + w, base, mix(t.muted, t.bg, 0.4), 1)
    has_photo = bool((d.get("fill_image") or {}).get("file"))
    if kind == "photo" and has_photo:  # фото видно только под линией
        x0, y0, zw, zh = path[0][0], min(py), path[-1][0] - path[0][0], base - min(py)
        img = load_photo(ctx, d["fill_image"], zw, zh)
        m = Image.new("L", img.size, 0)
        ImageDraw.Draw(m).polygon([((a - x0) * 160, (b - y0) * 160) for a, b in zone], fill=255)
        img = img.convert("RGBA")
        img.putalpha(m)
        out = ctx.assets / f"_s{ctx.n:02d}_trend.png"
        img.save(out)
        s.shapes.add_picture(str(out), Inches(x0), Inches(y0), Inches(zw), Inches(zh))
    elif kind in ("arch", "slant", "leaf", "tube", "deco", "bricks", "hatch", "photo"):
        z = _poly(s, zone, soft)
        if kind == "hatch":
            _hatch(z, acc, t.bg, "ltUpDiag")
    if kind != "bubble":
        b = s.shapes.build_freeform(Inches(path[0][0]), Inches(path[0][1]))
        b.add_line_segments([(Inches(a), Inches(c)) for a, c in path[1:]], close=False)
        ln = b.convert_to_shape()
        ln.fill.background()
        ln.line.color.rgb = rgb(acc)
        ln.line.width = Pt({"inside": 9, "slant": 5, "dots": 1.75, "lollipop": 1.75, "hatch": 3, "bricks": 5}.get(kind, 3.5))
        _flat(ln)
    hot = d.get("highlight") or [n - 1]
    for i, (a, b) in enumerate(pts):
        big = i in hot
        r = {"inside": 0, "leaf": 0, "deco": 0, "bricks": 0, "hatch": 0.07, "dots": 0.08, "lollipop": 0.07}.get(kind, 0.1)
        if big and kind not in ("deco", "bricks"):
            r = max(r, 0.09) * 1.7
        if kind == "bubble":
            r = 0.12 + min(0.55, pad * 0.9) * math.sqrt(max(0.0, (vals[i] - lo) / span))
        if kind == "lollipop":
            line(s, a, b, a, base, mix(acc, t.bg, 0.6), 1)
        if r:
            form = MSO_SHAPE.DIAMOND if kind == "slant" else MSO_SHAPE.OVAL
            m = rect(s, a - r, b - r, 2 * r, 2 * r, acc if big or kind != "bubble" else mix(acc, t.bg, 0.45), form)
            if kind == "tube":
                m.line.color.rgb = rgb(t.bg)
                m.line.width = Pt(2.5)
        inner = kind == "bubble" and r > 0.42
        cw = px[1] - px[0]
        number(ctx, s, a - cw / 2, b - 0.25 if inner else b - r - 0.58, cw, 0.5, _fmt(vals[i], fmt), size=30 if big else 19,
               min_size=10, color=on(acc) if inner and big else t.ink if inner or not big else readable(t.accent, t.bg, 3.2),
               anchor=MSO_ANCHOR.MIDDLE if inner else MSO_ANCHOR.BOTTOM, align=PP_ALIGN.CENTER)
        add_text(ctx, s, a - cw / 2, base + 0.08, cw, 0.4, str(names[i]), size=15, min_size=10, weight=700 if big else 500,
                 color=t.ink if big else t.muted, align=PP_ALIGN.CENTER, role="label")


def _note(ctx: Ctx, s, d, place: str) -> tuple[float, float, float, float]:
    """Вывод рядом с графиком. Возвращает место, которое осталось графику: x, y, w, h."""
    t = ctx.theme
    acc = readable(t.accent, t.bg, 3.2)
    full = (M, 2.7, W - 2 * M, 3.95)
    if not d.get("text"):
        return full
    if place == "top":  # строкой под заголовком
        number(ctx, s, M, 2.42, 3.1, 0.85, d.get("callout", ""), size=40, min_size=18, color=acc, anchor=MSO_ANCHOR.MIDDLE)
        x = M + 3.3 if d.get("callout") else M
        add_text(ctx, s, x, 2.42, W - M - x, 0.85, d["text"], size=18, min_size=13, role="body", anchor=MSO_ANCHOR.MIDDLE)
        return M, 3.4, W - 2 * M, 3.3
    if place == "big":  # цифра — главный герой, график помогает
        number(ctx, s, M, 2.6, 5.3, 1.9, d.get("callout", ""), size=104, min_size=40, color=acc, anchor=MSO_ANCHOR.MIDDLE)
        add_text(ctx, s, M, 4.65, 4.7, 1.9, d["text"], size=20, min_size=14, role="body")
        return M + 5.7, 2.7, W - 2 * M - 5.7, 3.95
    side = 3.75
    left = _side(d) or place == "left"
    x = M if left else W - M - side
    if place == "plain":  # без карточки: тонкая линия и воздух
        line(s, x, 2.9, x, 6.45, acc, 1.5)
        number(ctx, s, x + 0.3, 2.85, side - 0.3, 1.0, d.get("callout", ""), size=46, min_size=20, color=acc)
        add_text(ctx, s, x + 0.3, 3.95, side - 0.3, 2.5, d["text"], size=18, min_size=14, role="body")
    else:
        ink, a2 = card(ctx, s, x, 2.8, side, 3.75)
        number(ctx, s, x + 0.25, 3.0, side - 0.5, 0.9, d.get("callout", ""), size=36, min_size=20, color=a2)
        add_text(ctx, s, x + 0.25, 3.95, side - 0.5, 2.45, d["text"], size=18, min_size=14, color=ink, role="body")
    return (M + side + 0.4 if left else M), 2.7, W - 2 * M - side - 0.4, 3.95


def L_chart(ctx: Ctx, s, d):
    """Статистика. Сравнение величин рисуется формой стиля (look.stat), динамика и доли — родным графиком PowerPoint.
    native=true — обычный график с таблицей данных, если клиент просил правку чисел."""
    t = ctx.theme
    variant(d, "default", "mirror")
    header(ctx, s, d)
    note = d.get("note") or ctx.look["note"]
    if note not in looks.NOTE:
        raise SystemExit(f"note: «{note}» — бывает только {', '.join(looks.NOTE)}")
    if d.get("stat") and d["stat"] not in looks.STAT:
        raise SystemExit(f"stat: «{d['stat']}» — бывает только {', '.join(looks.STAT)}")
    cx, cy, cw, chh = _note(ctx, s, d, note)
    vals = d["series"][0][1]
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)
    if (d.get("kind", "line") in ("bar", "hbar") and len(d["series"]) == 1 and 2 <= len(vals) <= 8 and min(vals) >= 0
            and not d.get("native") and (d.get("stat") or ctx.look["stat"]) != "solid"):
        draw_stat(ctx, s, d, cx, cy, cw, chh)
        return
    if (d.get("kind", "line") == "line" and len(d["series"]) == 1 and 3 <= len(vals) <= 10 and not d.get("native")
            and (d.get("stat") or ctx.look["stat"]) not in ("solid", "icons")):
        draw_trend(ctx, s, d, cx, cy, cw, chh)
        return
    cd = CategoryChartData()
    cd.categories = d["categories"]
    for name, vals in d["series"]:
        cd.add_series(name, vals)
    kinds = {"line": XL_CHART_TYPE.LINE_MARKERS, "bar": XL_CHART_TYPE.COLUMN_CLUSTERED, "hbar": XL_CHART_TYPE.BAR_CLUSTERED,
             "area": XL_CHART_TYPE.AREA, "pie": XL_CHART_TYPE.PIE, "doughnut": XL_CHART_TYPE.DOUGHNUT}
    if d.get("kind", "line") not in kinds:
        raise SystemExit(f"chart.kind: «{d['kind']}» — бывает только {', '.join(kinds)}")
    kind = kinds[d.get("kind", "line")]
    ch = s.shapes.add_chart(kind, Inches(cx - 0.05), Inches(cy), Inches(cw), Inches(chh), cd).chart
    acc = readable(t.accent, t.bg, 2.6)
    grey = mix(t.muted, t.bg, 0.35)
    colors = d.get("colors") or [acc, readable(t.accent2, t.bg, 2.6) if t.accent2 != t.accent else grey, grey, t.ink]
    plot = ch.plots[0]
    hot = d.get("highlight")
    if kind in (XL_CHART_TYPE.PIE, XL_CHART_TYPE.DOUGHNUT):
        ch.has_title = False
        ch.has_legend = True
        ch.legend.position = XL_LEGEND_POSITION.RIGHT
        ch.legend.include_in_layout = False
        ch.legend.font.size = Pt(15)
        ch.legend.font.color.rgb = rgb(t.ink)
        n = len(d["categories"])
        for i in range(n):
            col = (acc if i in hot else mix(grey, t.bg, 0.75 * i / n)) if hot is not None else \
                mix(acc, t.bg, 0.8 * i / n) if t.accent2 == t.accent or n > 4 else colors[i % 4]
            pt = plot.series[0].points[i]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = rgb(col)
            pt.format.line.color.rgb = rgb(t.bg)
            lab = pt.data_label
            lab.font.size, lab.font.bold = Pt(16), True
            lab.font.color.rgb = rgb(on(col))
            el = lab._dLbl  # формат («%») у подписи отдельной доли свой, общий на неё не действует
            fm = el.makeelement(qn("c:numFmt"), {"formatCode": d.get("fmt", "#,##0"), "sourceLinked": "0"})
            el.find(qn("c:idx")).addnext(fm)  # порядок полей строгий: иначе PowerPoint просит «восстановить» файл
    else:
        _style_chart(ctx, ch, colors, fmt=d.get("fmt", "#,##0"))
        if ch.has_legend:
            ch.legend.font.color.rgb = rgb(t.ink)
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.show_value = True
    dl.number_format = d.get("fmt", "#,##0")
    dl.number_format_is_linked = False
    if kind not in (XL_CHART_TYPE.PIE, XL_CHART_TYPE.DOUGHNUT):
        dl.font.size = Pt(14)
        dl.font.bold = True
        dl.font.color.rgb = rgb(t.ink)
        if kind == XL_CHART_TYPE.LINE_MARKERS:
            dl.position = XL_LABEL_POSITION.ABOVE
        elif kind == XL_CHART_TYPE.AREA:
            for ser in plot.series:
                ser.format.fill.solid()
                ser.format.fill.fore_color.rgb = rgb(mix(acc, t.bg, 0.45))
                ser.format.line.color.rgb = rgb(acc)
                ser.format.line.width = Pt(4)
        else:
            dl.position = XL_LABEL_POSITION.OUTSIDE_END
            plot.gap_width = 60
            if hot is not None:  # главная колонка — акцентом, остальные серые
                for i in range(len(d["categories"])):
                    pt = plot.series[0].points[i]
                    pt.format.fill.solid()
                    pt.format.fill.fore_color.rgb = rgb(acc if i in hot else grey)
    ch.font.name = face(t.body_font, 500)[0]


def L_flow(ctx: Ctx, s, d):
    """Процесс: шаги со стрелками. stairs — лестница вверх: рост, путь, уровни."""
    t = ctx.theme
    stairs = variant(d, "default", "stairs") == "stairs"
    header(ctx, s, d)
    steps = d["steps"]
    n = len(steps)
    gap = 0.2 if stairs else 0.5
    bw = (W - 2 * M - gap * (n - 1)) / n
    for i, st in enumerate(steps):
        x = M + i * (bw + gap)
        rise = (n - 1 - i) * 0.34 if stairs else 0
        y, h = 2.8 + rise, 3.75 - rise
        ink, acc = card(ctx, s, x, y, bw, h, hot=i == n - 1)
        number(ctx, s, x + 0.22, y + 0.2, bw - 0.44, 0.75, st["value"], size=34, min_size=18, color=acc)
        add_text(ctx, s, x + 0.22, y + 0.98, bw - 0.44, 0.62, st["label"], size=18, min_size=13, weight=700, color=ink,
                 role="title")
        add_text(ctx, s, x + 0.22, y + 1.62, bw - 0.44, h - 1.75, st["text"], size=17, min_size=13, color=ink, role="body")
        if i < n - 1 and not stairs:
            line(s, x + bw + 0.07, y + 1.85, x + bw + gap - 0.07, y + 1.85, readable(t.accent, t.bg, 2.5), 3, arrow=True)
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


def _facts(ctx: Ctx, s, facts, x, y, w, rule=True):
    t = ctx.theme
    acc = readable(t.accent, t.bg, 3.2)
    fw = (w - 0.3 * (len(facts) - 1)) / max(1, len(facts))
    for i, f in enumerate(facts):
        fx = x + i * (fw + 0.3)
        if rule:
            line(s, fx, y, fx + fw, y, acc, 2)
        number(ctx, s, fx, y + 0.13, fw, 0.72, f["value"], size=32, min_size=18, color=acc)
        add_text(ctx, s, fx, y + 0.88, fw, 0.72, f["label"], size=15, min_size=12, role="label")


def L_story(ctx: Ctx, s, d):
    """История места/человека: большое фото, рассказ и 2 факта. mirror — фото справа."""
    t = ctx.theme
    variant(d, "default", "mirror")
    m = _side(d)
    background(ctx, s)
    img = d.get("image")
    if ctx.look["shape"] == "rect" and ctx.look["decor"] not in ("frame", "deco", "girih", "rules"):
        photo(ctx, s, W - 5.6 if m else 0, 0, 5.6, H, img)
        credit(ctx, s, img, W - 5.3 if m else 0.3, H - 0.42, 5, "#FFFFFF")
    else:
        photo(ctx, s, W - 5.55 if m else 0.75, 0.75, 4.8, H - 1.6, img, framed=True, flip=not m)
        credit(ctx, s, img, W - 5.55 if m else 0.75, H - 0.8, 4.8, t.muted)
    x = M if m else 6.15
    w = W - 5.6 - M - 0.55
    kicker(ctx, s, x, 0.75, w, d.get("kicker", ""))
    title(ctx, s, d, x, 1.15, w, 1.55, size=32, min_size=22)
    add_text(ctx, s, x, 2.85, w, 1.9, d["text"], size=18, min_size=14, role="body")
    _facts(ctx, s, d.get("facts", []), x, 4.9, w)
    if d.get("source"):
        source(ctx, s, d["source"], x=x, w=w - 0.9)
    page_no(ctx, s, dark=False) if not m or ctx.look["shape"] != "rect" else None


def L_split(ctx: Ctx, s, d):
    """Объяснение: текст с одной стороны, фото в форме стиля — с другой (mirror — фото слева)."""
    variant(d, "default", "mirror")
    m = _side(d)
    background(ctx, s)
    pw = W - 7.3 - 0.6
    photo(ctx, s, 0.6 if m else 7.3, 0.8, pw, 5.7, d.get("image"), framed=True, flip=m, caption=True)
    x = 0.6 + pw + 0.5 if m else M
    w = W - M - x if m else 6.0
    kicker(ctx, s, x, 0.75, w, d.get("kicker", ""))
    title(ctx, s, d, x, 1.15, w, 1.8, size=34, min_size=22)
    add_text(ctx, s, x, 3.1, w, 1.9 if d.get("facts") else 3.4, d["text"], size=18, min_size=14, role="body")
    if d.get("facts"):
        _facts(ctx, s, d["facts"], x, 5.05, w, rule=False)
    if d.get("source"):
        source(ctx, s, d["source"], x=x, w=w - (0.9 if m else 0))
    page_no(ctx, s)


def L_three(ctx: Ctx, s, d):
    """Три цифры с объяснением. default — на тёмном или на фото; cards — карточки; rows — строками."""
    t = ctx.theme
    v = variant(d, "default", "cards", "rows")
    items = d["items"]
    if v != "default":
        header(ctx, s, d)
        acc = readable(t.accent, t.bg, 3.2)
        if v == "rows":
            rh = 3.95 / len(items)
            for i, it in enumerate(items):
                y = 2.7 + i * rh
                line(s, M, y, W - M, y, mix(t.muted, t.bg, 0.5), 1)
                number(ctx, s, M, y, 3.6, rh, it["value"], size=54, min_size=24, color=acc, anchor=MSO_ANCHOR.MIDDLE)
                add_text(ctx, s, M + 3.9, y, 2.9, rh, it["label"], size=20, min_size=14, weight=700, role="title",
                         anchor=MSO_ANCHOR.MIDDLE)
                add_text(ctx, s, M + 7.0, y, W - 2 * M - 7.0, rh, it["text"], size=17, min_size=13, role="body",
                         anchor=MSO_ANCHOR.MIDDLE)
        else:
            cw = (W - 2 * M - 0.35 * (len(items) - 1)) / len(items)
            for i, it in enumerate(items):
                x = M + i * (cw + 0.35)
                ink, a2 = card(ctx, s, x, 2.8, cw, 3.75, hot=bool(it.get("hot")))
                number(ctx, s, x + 0.28, 3.05, cw - 0.56, 1.0, it["value"], size=46, min_size=22, color=a2)
                add_text(ctx, s, x + 0.28, 4.1, cw - 0.56, 0.6, it["label"], size=18, min_size=13, weight=700, color=ink,
                         role="title")
                add_text(ctx, s, x + 0.28, 4.75, cw - 0.56, 1.65, it["text"], size=17, min_size=13, color=ink, role="body")
        if d.get("source"):
            source(ctx, s, d["source"])
        page_no(ctx, s)
        return
    background(ctx, s, t.dark, decor=not d.get("image"))
    if d.get("image"):
        photo(ctx, s, 0, 0, W, H, d["image"], mode="uniform", strength=0.8)
        ornament(ctx, s, over_photo=True)
        credit(ctx, s, d["image"], W - M - 6, 0.45, 6, t.soft, right=True)
    kicker(ctx, s, M, 0.75, 8, d.get("kicker", ""), color=t.hi)
    title(ctx, s, d, M, 1.15, W - 2 * M, 1.5, size=36, min_size=26, color=t.on_dark, base=t.dark)
    cw = (W - 2 * M - 0.3 * (len(items) - 1)) / len(items)
    for i, it in enumerate(items):
        x = M + i * (cw + 0.3)
        line(s, x, 3.15, x + cw, 3.15, t.hi, 2)
        number(ctx, s, x, 3.35, cw, 1.05, it["value"], size=46, min_size=24, color=t.hi)
        add_text(ctx, s, x, 4.45, cw, 0.55, it["label"], size=18, min_size=14, weight=700, color=t.on_dark, role="title")
        add_text(ctx, s, x, 5.05, cw, 1.5, it["text"], size=17, min_size=13, color=t.soft, role="body")
    if d.get("source"):
        source(ctx, s, d["source"], dark=True)
    page_no(ctx, s, dark=True)


def L_timeline(ctx: Ctx, s, d):
    """Хронология по горизонтали; vertical — строками сверху вниз, справа можно фото."""
    t = ctx.theme
    ev = d["events"]
    acc = readable(t.accent, t.bg, 3.2)
    if variant(d, "default", "vertical") == "vertical":
        img = d.get("image")
        background(ctx, s)
        full = 7.6 if img else W - 2 * M
        if img:
            photo(ctx, s, 8.85, 0.8, W - 8.85 - 0.6, 5.7, img, framed=True, caption=True)
        kicker(ctx, s, M, 0.72, full, d.get("kicker", ""))
        title(ctx, s, d, M, 1.12, full, 1.3, size=32, min_size=22)
        rh = 4.1 / len(ev)
        line(s, M + 1.95, 2.7, M + 1.95, 2.7 + 4.1 - rh * 0.4, t.muted, 1.5)
        for i, e in enumerate(ev):
            y = 2.6 + i * rh
            hot = e.get("hot")
            number(ctx, s, M, y, 1.75, 0.5, e["year"], size=24, min_size=13, color=acc if hot else t.ink)
            dot = 0.24 if hot else 0.16
            rect(s, M + 1.95 - dot / 2, y + 0.22 - dot / 2, dot, dot, acc if hot else t.ink, MSO_SHAPE.OVAL)
            add_text(ctx, s, M + 2.25, y + 0.03, full - 2.25, rh - 0.06, e["label"] + ". " + e["text"], size=17, min_size=13,
                     role="body", mark=e["label"] + ".", mark_color=acc)
        if d.get("source"):
            source(ctx, s, d["source"], w=full)
        page_no(ctx, s)
        return
    header(ctx, s, d)
    y = 3.55
    line(s, M, y, W - M, y, t.muted, 2)
    cw = (W - 2 * M) / len(ev)
    for i, e in enumerate(ev):
        x = M + i * cw
        hot = e.get("hot")
        dot = 0.32 if hot else 0.22
        rect(s, x + 0.05, y - dot / 2, dot, dot, acc if hot else t.ink, MSO_SHAPE.OVAL)
        number(ctx, s, x, 2.75, cw - 0.2, 0.62, e["year"], size=28, min_size=14, color=acc if hot else t.ink)
        add_text(ctx, s, x, 3.9, cw - 0.25, 0.62, e["label"], size=17, min_size=12, weight=700, role="title")
        add_text(ctx, s, x, 4.55, cw - 0.25, 2.0, e["text"], size=16, min_size=12, color=t.ink, role="body")
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


def L_chapter(ctx: Ctx, s, d):
    """Глава: огромный номер, название, одна фраза о том, что будет дальше."""
    t = ctx.theme
    img = d.get("image")
    background(ctx, s, t.dark, decor=not img)
    if img:
        photo(ctx, s, 0, 0, W, H, img, mode="left", strength=0.9)
        ornament(ctx, s, over_photo=True)
        credit(ctx, s, img, W - M - 6, H - 0.42, 6, t.soft, right=True)
    number(ctx, s, M, 0.9, 5.0, 2.7, d["number"], size=170, min_size=80, color=t.hi, anchor=MSO_ANCHOR.MIDDLE)
    title(ctx, s, d, M, 3.75, 8.4, 1.75, size=48, min_size=30, color=t.on_dark, base=t.dark)
    add_text(ctx, s, M, 5.6, 7.2, 1.0, d.get("text", ""), size=20, min_size=15, color=t.soft, role="body")


def L_term(ctx: Ctx, s, d):
    """Понятие: термин крупно, определение, карточка «простыми словами» с примером из жизни."""
    t = ctx.theme
    img = d.get("image")
    background(ctx, s)
    w = 6.9 if img else W - 2 * M
    if img:
        photo(ctx, s, 8.2, 0.8, W - 8.2 - 0.6, 5.7, img, framed=True, caption=True)
    kicker(ctx, s, M, 0.75, w, d.get("kicker", ""))
    title(ctx, s, d, M, 1.2, w, 1.35, size=60, min_size=30, color=readable(t.accent, t.bg, 3.2), anchor=MSO_ANCHOR.MIDDLE)
    add_text(ctx, s, M, 2.7, w, 1.45, d["text"], size=22, min_size=16, role="body")
    ink, acc = card(ctx, s, M, 4.35, w, 2.15)
    add_text(ctx, s, M + 0.3, 4.55, w - 0.6, 0.35, ctx.lb["simple"], size=14, weight=700, color=acc, role="meta")
    add_text(ctx, s, M + 0.3, 4.95, w - 0.6, 1.4, d["example"], size=18, min_size=14, color=ink, role="body")
    if d.get("source"):
        source(ctx, s, d["source"], w=w)
    page_no(ctx, s)


def L_compare(ctx: Ctx, s, d):
    """А и Б: одинаковые строки у обеих сторон, победитель выделен (`hot`)."""
    header(ctx, s, {**d, "image": None})
    gap = 0.4
    cw = (W - 2 * M - gap) / 2
    for i, side in enumerate((d["a"], d["b"])):
        x = M + i * (cw + gap)
        ink, acc = card(ctx, s, x, 2.7, cw, 3.9, hot=bool(side.get("hot")))
        tx, tw = x + 0.3, cw - 0.6
        if side.get("image"):
            photo(ctx, s, x + cw - 2.15, 2.9, 1.95, 1.95, side["image"], framed=True)
            credit(ctx, s, side["image"], x + 0.3, 6.28, cw - 0.6, ink, right=True)
            tw -= 2.05
        add_text(ctx, s, tx, 2.9, tw, 0.55, side["name"], size=22, min_size=15, weight=700, color=ink, role="title")
        number(ctx, s, tx, 3.5, tw, 1.0, side.get("value", ""), size=44, min_size=20, color=acc)
        add_text(ctx, s, tx, 4.95 if side.get("image") else 4.6, cw - 0.6, 1.35 if side.get("image") else 1.8,
                 "\n".join("— " + p for p in side.get("points", [])), size=17, min_size=13, color=ink, role="body")
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


def L_before_after(ctx: Ctx, s, d):
    """Было / стало: два фото одного места или предмета рядом, под ними — что изменилось."""
    t = ctx.theme
    header(ctx, s, {**d, "image": None})
    cw = (W - 2 * M - 0.3) / 2
    for i, side in enumerate((d["before"], d["after"])):
        x = M + i * (cw + 0.3)
        photo(ctx, s, x, 2.55, cw, 2.95, side["image"])
        fill = t.muted if i == 0 else t.accent
        lw = _pil_font(t.num_font, t.num_weight, 22).getlength(side["label"]) / 288 + 0.4
        rect(s, x, 2.55, lw, 0.55, fill)
        number(ctx, s, x, 2.55, lw, 0.55, side["label"], size=22, min_size=12, color=on(fill), anchor=MSO_ANCHOR.MIDDLE,
               align=PP_ALIGN.CENTER)
        credit(ctx, s, side["image"], x + 0.1, 5.2, cw - 0.2, "#FFFFFF", right=True)
        add_text(ctx, s, x, 5.62, cw, 1.0, side.get("text", ""), size=17, min_size=13, role="body")
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


def L_causes(ctx: Ctx, s, d):
    """Причины → следствие: слева 2–4 причины, стрелки сходятся к результату справа."""
    t = ctx.theme
    header(ctx, s, d)
    items = d["causes"]
    n = len(items)
    h = (3.85 - 0.18 * (n - 1)) / n
    rx, rw = 8.7, W - 8.7 - M
    vw = 1.5 if any(c.get("value") for c in items) else 0.5
    for i, c in enumerate(items):
        y = 2.75 + i * (h + 0.18)
        ink, acc = card(ctx, s, M, y, 6.7, h)
        number(ctx, s, M + 0.22, y, vw, h, c.get("value") or str(i + 1), size=32, min_size=14, color=acc,
               anchor=MSO_ANCHOR.MIDDLE)
        add_text(ctx, s, M + 0.35 + vw, y + 0.06, 6.15 - vw, h - 0.12, c["label"] + ". " + c["text"], size=17, min_size=13, color=ink,
                 role="body", anchor=MSO_ANCHOR.MIDDLE, mark=c["label"] + ".", mark_color=acc)
        line(s, M + 6.8, y + h / 2, rx - 0.1, 2.75 + 1.92 + (i - (n - 1) / 2) * 0.3, readable(t.accent, t.bg, 2.5), 2.5,
             arrow=True)
    r = d["result"]
    ink, acc = card(ctx, s, rx, 2.75, rw, 3.85, hot=True)
    number(ctx, s, rx + 0.28, 2.95, rw - 0.56, 1.05, r.get("value", ""), size=44, min_size=20, color=acc)
    add_text(ctx, s, rx + 0.28, 4.05, rw - 0.56, 0.7, r["label"], size=20, min_size=14, weight=700, color=ink, role="title")
    add_text(ctx, s, rx + 0.28, 4.8, rw - 0.56, 1.65, r["text"], size=17, min_size=13, color=ink, role="body")
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


def L_quote(ctx: Ctx, s, d):
    """Настоящая цитата с источником: текст крупно, портрет автора в форме стиля."""
    t = ctx.theme
    img = d.get("image")
    background(ctx, s)
    if img:
        photo(ctx, s, 0.75, 1.0, 4.2, 5.2, img, framed=True, flip=True, caption=True)
    x = 5.6 if img else 1.6
    w = W - x - (M if img else 1.6)
    acc = readable(t.accent, t.bg, 3.2)
    number(ctx, s, x, 0.75, 1.5, 1.1, "“" if ctx.lb is LABELS["en"] else "«", size=90, min_size=40, color=acc)
    add_text(ctx, s, x, 1.95, w, 2.9, d["title"], size=34, min_size=20, family=t.title_font, weight=t.title_weight,
             role="title", anchor=MSO_ANCHOR.MIDDLE, mark=d.get("mark", ""), mark_color=acc)
    rect(s, x, 5.08, 0.7, 0.05, acc)
    add_text(ctx, s, x, 5.25, w, 0.4, d["author"], size=18, min_size=14, weight=700, role="label")
    add_text(ctx, s, x, 5.67, w, 0.75, d.get("text", ""), size=16, min_size=13, color=t.muted, role="label")
    if d.get("source"):
        source(ctx, s, d["source"], x=x, w=w - 0.9)
    page_no(ctx, s)


def L_table(ctx: Ctx, s, d):
    """Таблица до 5 колонок и 7 строк — редактируемая; `highlight` — номера строк, которые важны."""
    t = ctx.theme
    header(ctx, s, d)
    head, rows = d["head"], d["rows"]
    if len(head) > 5 or len(rows) > 7:
        ctx.issues.append(Issue(ctx.n, "error", "Таблица больше 5 колонок или 7 строк — разделите или покажите графиком"))
    rh = min(0.72, 3.95 / (len(rows) + 1))
    tb = s.shapes.add_table(len(rows) + 1, len(head), Inches(M), Inches(2.7), Inches(W - 2 * M), Inches(rh * (len(rows) + 1)))
    tbl = tb.table
    tb._element.graphic.graphicData.tbl[0][0].text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # без стиля Office
    ws = d.get("widths") or [1.6] + [1] * (len(head) - 1)
    hot = d.get("highlight", [])
    size = 16 if len(rows) <= 5 else 14
    for c, k in enumerate(ws):
        tbl.columns[c].width = Inches((W - 2 * M) * k / sum(ws))
    for r, vals in enumerate([head, *rows]):
        tbl.rows[r].height = Inches(rh)
        lit = r - 1 in hot
        fill = t.accent if lit else t.dark if r == 0 and contrast(t.dark, t.bg) > 2 else t.paper if r == 0 or r % 2 == 0 else t.bg
        ink = on(fill) if lit else t.on_dark if fill == t.dark else t.ink
        for c, val in enumerate(vals):
            cell = tbl.cell(r, c)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(fill)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.margin_left = cell.margin_right = Inches(0.15)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.LEFT if c == 0 else PP_ALIGN.CENTER
            run = p.add_run()
            run.text = str(val)
            bold = r == 0 or c == 0 or lit
            run.font.size, (run.font.name, run.font.bold) = Pt(size), face(t.body_font, 700 if bold else 400)
            run.font.color.rgb = rgb(ink)
            cw = (W - 2 * M) * ws[c] / sum(ws) - 0.3
            if text_height(str(val), t.body_font, 700 if bold else 400, size, cw, 1.0) > rh - 0.04:
                ctx.issues.append(Issue(ctx.n, "error", f"Текст не помещается (таблица): «{str(val)[:40]}»"))
            ctx.words += len(str(val).split())
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


def L_picto(ctx: Ctx, s, d):
    """«7 из 10»: человечки или кружки, закрашенные акцентом. Доля, которую видно без чтения."""
    t = ctx.theme
    header(ctx, s, d)
    total, filled = int(d["total"]), int(d["filled"])
    people = variant(d, "people", "dots") == "people"
    cols = total if total <= 10 else 10 if total <= 50 else 20
    rows = math.ceil(total / cols)
    aw, ah = 7.0, 3.6
    ratio = 2.1 if people else 1.0
    cell = min(aw / cols, ah / rows / ratio)
    x0, y0 = M, 2.8 + (ah - cell * ratio * rows) / 2
    acc, grey = readable(t.accent, t.bg, 2.6), mix(t.muted, t.bg, 0.6)
    for i in range(total):
        x, y = x0 + (i % cols) * cell, y0 + (i // cols) * cell * ratio
        col = acc if i < filled else grey
        if people:
            hd = cell * 0.46
            rect(s, x + (cell * 0.86 - hd) / 2, y, hd, hd, col, MSO_SHAPE.OVAL)
            rect(s, x + cell * 0.08, y + hd * 1.12, cell * 0.7, cell * ratio * 0.62, col, MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.4)
        else:
            rect(s, x + cell * 0.09, y + cell * 0.09, cell * 0.82, cell * 0.82, col, MSO_SHAPE.OVAL)
    x = M + aw + 0.5
    w = W - M - x
    number(ctx, s, x, 2.75, w, 1.35, d.get("number") or f"{filled}/{total}", size=80, min_size=36,
           color=readable(t.accent, t.bg, 3.2), anchor=MSO_ANCHOR.MIDDLE)
    add_text(ctx, s, x, 4.15, w, 0.7, d.get("unit", ""), size=18, min_size=13, weight=700, role="lead")
    add_text(ctx, s, x, 4.9, w, 1.65, d.get("text", ""), size=17, min_size=13, role="body")
    if d.get("source"):
        source(ctx, s, d["source"])
    page_no(ctx, s)


def L_end(ctx: Ctx, s, d):
    """Финал. default — слева; center — по центру (для стилей с рамкой)."""
    t = ctx.theme
    center = variant(d, "default", "center") == "center"
    img = d.get("image")
    background(ctx, s, t.dark, decor=not img)
    if img:
        photo(ctx, s, 0, 0, W, H, img, mode="uniform" if center else "left", strength=0.8 if center else 0.92)
        ornament(ctx, s, over_photo=True)
        credit(ctx, s, img, W - M - 6, H - 0.7, 6, "#FFFFFF", right=True)
    x, w = (1.6, W - 3.2) if center else (M, 9.3)
    al = PP_ALIGN.CENTER if center else PP_ALIGN.LEFT
    kicker(ctx, s, x, 1.0, w, d.get("kicker", ctx.lb["main"]), color=t.hi, center=center)
    title(ctx, s, d, x, 1.5, w, 2.6, size=44, min_size=28, color=t.on_dark, base=t.dark, center=center)
    if not center:
        rect(s, x, 4.55, 0.07, 1.35, t.hi)
        x, w = x + 0.35, w - 0.35
    add_text(ctx, s, x, 4.5, w, 0.4, ctx.lb["question"], size=14, weight=700, color=t.hi, role="meta", align=al)
    add_text(ctx, s, x, 4.95, w, 1.0, d["question"], size=22, min_size=17, color=t.on_dark, role="body", align=al)
    add_text(ctx, s, M, H - 0.8, W - 2 * M if center else 5, 0.4, ctx.lb["thanks"], size=13, color=t.soft, role="meta", align=al)


def L_sources(ctx: Ctx, s, d):
    t = ctx.theme
    background(ctx, s)
    title(ctx, s, {"title": d.get("title", ctx.lb["sources"])}, M, 0.8, W - 2 * M, 0.75, size=32, min_size=24)
    colw = (W - 2 * M - 0.5) / 2
    add_text(ctx, s, M, 1.75, colw, 4.9, "\n".join(d["texts"]), size=14, min_size=10, spacing=1.25, role="meta")
    add_text(ctx, s, M + colw + 0.5, 1.75, colw, 4.9, "\n".join(d.get("images", [])), size=14, min_size=9,
             spacing=1.25, color=t.muted, role="meta")
    page_no(ctx, s)


def L_photo(ctx: Ctx, s, d):
    """Картинка + данные: фото на весь слайд (или в рамке), поверх — подписи к предметам, столбики на горизонте,
    стрелки. Все подписи — текст PowerPoint, их можно править."""
    t = ctx.theme
    background(ctx, s, t.dark, decor=False)
    spec = d.get("image") or {}
    bx, by, bw, bh = d.get("image_box", [0, 0, W, H])
    photo(ctx, s, bx, by, bw, bh, spec, mode=d.get("overlay", "left"), strength=d.get("overlay_strength", 0.8))
    ornament(ctx, s, over_photo=True)
    ink = d.get("ink", t.on_dark)
    hi = d.get("hi", t.hi)
    tx, ty, tw = d.get("title_box", [M, 0.7, 6.4])
    if d.get("kicker"):
        kicker(ctx, s, tx, ty, tw, d["kicker"], color=hi)
    title(ctx, s, d, tx, ty + 0.42, tw, d.get("title_h", 1.9), size=d.get("title_size", 36), min_size=24, color=ink,
          base=t.dark)
    if d.get("text"):
        txy = d.get("text_box", [tx, ty + 0.42 + d.get("title_h", 1.9) + 0.1, tw, 1.6])
        add_text(ctx, s, *txy, d["text"], size=d.get("text_size", 18), min_size=14, color=ink, role="body")
    X = lambda f: bx + f * bw  # координаты аннотаций — доли картинки
    Y = lambda f: by + f * bh
    # подписи к предметам: точка на предмете → линия → цифра и пояснение
    for a in d.get("pins", []):
        px, py = X(a["x"]), Y(a["y"])
        lx, ly = X(a.get("tx", a["x"])), Y(a.get("ty", a["y"]))
        lw = a.get("w", 2.6)
        right = a.get("align", "left") == "right"
        if a.get("dot", True):
            if (lx, ly) != (px, py):
                line(s, px, py, lx, ly, a.get("color", ink), 1.25)
            rect(s, px - 0.07, py - 0.07, 0.14, 0.14, a.get("color", hi), MSO_SHAPE.OVAL)
        x0 = lx - lw if right else lx
        al = PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT
        y0 = ly - 0.62 if a.get("above", True) else ly + 0.08
        if a.get("value"):
            add_text(ctx, s, x0 + (0 if right else 0.1) - (0.1 if right else 0), y0, lw, 0.6, a["value"],
                     size=a.get("size", 28), min_size=16, family=t.num_font, weight=t.num_weight,
                     color=a.get("color", hi), align=al, role="number", anchor=MSO_ANCHOR.BOTTOM)
        if a.get("label"):
            add_text(ctx, s, x0 + (0 if right else 0.1) - (0.1 if right else 0), y0 + 0.66, lw, a.get("lh", 0.7),
                     a["label"], size=a.get("lsize", 14), min_size=11, weight=700, color=ink, align=al, role="label")
    # столбики, которые стоят на линии горизонта/земли картинки
    b = d.get("bars")
    if b:
        items = b["items"]
        x0, x1, base, top = X(b["x0"]), X(b["x1"]), Y(b["base"]), Y(b["top"])
        n = len(items)
        slot = (x1 - x0) / n
        bw_ = slot * b.get("width", 0.55)
        vmax = max(it["value"] for it in items)
        for i, it in enumerate(items):
            hgt = (base - top) * it["value"] / vmax
            cx = x0 + i * slot + (slot - bw_) / 2
            col = t.accent if it.get("hot") else b.get("color", "#FFFFFF")
            r_ = rect(s, cx, base - hgt, bw_, hgt, col)
            _set_alpha(r_, 0 if it.get("hot") else b.get("alpha", 0.25))
            add_text(ctx, s, cx - 0.3, base - hgt - 0.55, bw_ + 0.6, 0.5, it["fmt"], size=b.get("vsize", 22),
                     min_size=14, family=t.num_font, weight=t.num_weight,
                     color=b.get("hot_label", "#FFFFFF") if it.get("hot") else ink, align=PP_ALIGN.CENTER, role="number",
                     anchor=MSO_ANCHOR.BOTTOM)
            add_text(ctx, s, cx - 0.3, base + 0.08, bw_ + 0.6, 0.4, it["label"], size=14, weight=700, color=ink,
                     align=PP_ALIGN.CENTER, role="label")
        if b.get("caption"):
            add_text(ctx, s, x0, base + 0.5, x1 - x0, 0.4, b["caption"], size=12, color=ink, role="meta",
                     align=PP_ALIGN.CENTER)
    for ar in d.get("arrows", []):
        line(s, X(ar["x1"]), Y(ar["y1"]), X(ar["x2"]), Y(ar["y2"]), ar.get("color", hi), ar.get("width", 3), arrow=True)
        if ar.get("label"):
            add_text(ctx, s, X(ar["lx"]), Y(ar["ly"]), ar.get("w", 3.0), 0.9, ar["label"], size=ar.get("size", 16),
                     min_size=12, weight=700, color=ar.get("tcolor", ink), role="label",
                     align=PP_ALIGN.RIGHT if ar.get("align") == "right" else PP_ALIGN.LEFT)
    plate(ctx, s, d, *d.get("plate_xy", [W - M - 3.6, H - 1.95]), ink, hi, over=True)
    cred = spec.get("credit")
    if cred:
        add_text(ctx, s, bx + 0.2, by + bh - 0.28, bw - 0.4, 0.25, cred, size=9, min_size=8, color=ink,
                 align=PP_ALIGN.RIGHT, role="meta")
    if d.get("source"):
        source(ctx, s, d["source"], dark=True, w=d.get("source_w"))
    if d.get("page", True):
        page_no(ctx, s, dark=True)


def _set_alpha(shape, transparency: float):
    """Полупрозрачная заливка, которую понимают и PowerPoint, и LibreOffice."""
    if not transparency:
        return
    sf = shape.fill._xPr.find(qn("a:solidFill"))
    clr = sf[0]
    for old in clr.findall(qn("a:alpha")):
        clr.remove(old)
    a = clr.makeelement(qn("a:alpha"), {"val": str(int((1 - transparency) * 100000))})
    clr.append(a)


def add_icons(ctx: Ctx, slide, icons: list[dict]):
    """Логотипы и флаги: маленькие картинки поверх слайда (x, y, h в дюймах).
    white=true перекрашивает чёрный логотип в белый для тёмного фона; pill=true ставит под ним светлую плашку."""
    for ic in icons:
        src = ctx.assets / ic["file"]
        if not src.exists():
            ctx.issues.append(Issue(ctx.n, "warn", f"Нет логотипа: {ic['file']}"))
            continue
        im = Image.open(src).convert("RGBA")
        if ic.get("white"):
            alpha = im.getchannel("A")
            im = Image.new("RGBA", im.size, (255, 255, 255, 255))
            im.putalpha(alpha)
        h = ic.get("h", 0.5)
        w = h * im.width / im.height
        x, y = ic["x"], ic["y"]
        if ic.get("align") == "right":
            x -= w
        if ic.get("pill"):
            pad = h * 0.3
            rect(slide, x - pad, y - pad * 0.7, w + 2 * pad, h + 1.4 * pad, ic.get("pill_color", "#FFFFFF"),
                 MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.3)
        out = ctx.assets / f"_icon_{ctx.n:02d}_{src.stem}{'_w' if ic.get('white') else ''}.png"
        im.save(out)
        slide.shapes.add_picture(str(out), Inches(x), Inches(y), Inches(w), Inches(h))


LAYOUTS = {
    "cover": L_cover, "hook": L_hook, "bignum": L_bignum, "chart": L_chart, "flow": L_flow, "story": L_story,
    "three": L_three, "timeline": L_timeline, "split": L_split, "end": L_end, "sources": L_sources,
    "photo": L_photo, "chapter": L_chapter, "term": L_term, "compare": L_compare, "before_after": L_before_after,
    "causes": L_causes, "quote": L_quote, "table": L_table, "picto": L_picto,
}
WORD_LIMIT = {"cover": 40, "hook": 45, "bignum": 70, "chart": 80, "flow": 110, "story": 110, "three": 110,
              "timeline": 120, "split": 110, "end": 50, "sources": 999, "photo": 90, "chapter": 35, "term": 80,
              "compare": 110, "before_after": 90, "causes": 110, "quote": 60, "table": 120, "picto": 70}
NEED_SOURCE = {"bignum", "chart", "three", "compare", "table", "picto", "quote"}
HAS_VISUAL = {"chart", "flow", "timeline", "compare", "before_after", "causes", "table", "picto", "sources", "cover"}
TONES = ("base", "light", "dark", "accent")


def tone(t: Theme, name: str) -> Theme:
    """Один слайд в другом тоне той же палитры: светлый разворот в тёмной презентации, слайд цвета акцента."""
    if name == "base":
        return t
    fonts = {k: getattr(t, k) for k in ("title_font", "title_weight", "body_font", "body_weight", "num_font", "num_weight")}
    if name == "accent":
        ink = on(t.accent)
        return Theme(bg=t.accent, ink=ink, muted=mix(ink, t.accent, 0.2), accent=ink, accent2=ink,
                     paper=mix(t.accent, ink, 0.1), dark=t.accent, on_dark=ink, **fonts)
    a, b = (t.bg, t.ink) if _lum(t.bg) > _lum(t.ink) else (t.ink, t.bg)  # a — светлый, b — тёмный
    if name == "dark":
        a, b = t.on_dark if _lum(t.on_dark) > _lum(t.dark) else a, t.dark if _lum(t.dark) < 0.2 else b
        return Theme(bg=b, ink=a, muted=mix(a, b, 0.35), accent=readable(t.accent, b), accent2=readable(t.accent2, b),
                     paper=mix(b, a, 0.12), dark=b, on_dark=a, **fonts)
    return Theme(bg=a, ink=b, muted=mix(b, a, 0.3), accent=t.accent, accent2=t.accent2, paper=mix(a, b, 0.08),
                 dark=b if name != "light" else t.dark, on_dark=t.on_dark, **fonts)


def check_deck(ctx: Ctx, deck: dict) -> None:
    """Проверки по всей презентации: палитра, разнообразие, источники, число слайдов."""
    t, slides, out = ctx.theme, deck["slides"], ctx.issues
    for a, b, need, what in ((t.ink, t.bg, 7, "текст на фоне"), (t.muted, t.bg, 4.5, "второстепенный текст на фоне"),
                             (t.ink, t.paper, 6, "текст на карточке"), (t.on_dark, t.dark, 7, "текст на тёмном")):
        if contrast(a, b) < need:
            out.append(Issue(0, "error" if contrast(a, b) < 3 else "warn",
                             f"Слабый контраст: {what} {contrast(a, b):.1f}:1, нужно {need}:1"))
    body = [s for s in slides if s["layout"] not in ("cover", "sources", "end")]
    kinds = [s["layout"] for s in body]
    if len(body) >= 6:
        if len(set(kinds)) < min(6, len(body) * 0.6):
            out.append(Issue(0, "warn", f"Мало разных макетов: {len(set(kinds))} на {len(body)} слайдов"))
        top = max(set(kinds), key=kinds.count)
        if kinds.count(top) > max(2, len(body) * 0.3):
            out.append(Issue(0, "warn", f"Макет {top} стоит {kinds.count(top)} раз — больше трети презентации"))
        if not any(s.get("variant") or s.get("tone") for s in slides):
            out.append(Issue(0, "warn", "Ни одного variant и tone: композиция получится стандартной"))
    for i, s in enumerate(slides, 1):
        if s["layout"] in NEED_SOURCE and not s.get("source"):
            out.append(Issue(i, "warn", f"Нет источника (поле source) у слайда {s['layout']}"))
        if s["layout"] not in HAS_VISUAL and not s.get("image"):
            out.append(Issue(i, "warn", "На слайде нет ни фото, ни графики"))
    if sum(s["layout"] == "chart" and s.get("kind", "line") in ("bar", "hbar") for s in slides) > 2:
        out.append(Issue(0, "warn", "Больше двух столбчатых графиков — часть цифр покажите иначе: picto, three, bignum, другой stat"))
    used: dict[str, int] = {}
    for s in slides:
        for spec in (s.get("image"), *((s.get(k) or {}).get("image") for k in ("a", "b", "before", "after"))):
            if spec and spec.get("file"):
                used[spec["file"]] = used.get(spec["file"], 0) + 1
    for f, n in used.items():
        if n > 2:
            out.append(Issue(0, "warn", f"Одно фото на {n} слайдах: {f}"))
    want = deck.get("count")
    if want and not want[0] <= len(slides) <= want[1] + 1:  # +1 — слайд источников
        out.append(Issue(0, "error", f"Слайдов {len(slides)}, а заказано {want[0]}–{want[1]}"))


def build(deck_path: Path, out_pptx: Path) -> list[Issue]:
    deck = json.loads(deck_path.read_text(encoding="utf-8"))
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(W), Inches(H)
    palette, look, notes = looks.resolve(deck["theme"])
    base = Theme(**palette)
    base.title_weight = weight_of(base.title_font, base.title_weight)
    base.num_weight = weight_of(base.num_font, base.num_weight)
    lang = deck.get("lang", "ru")
    if lang not in LABELS:
        raise SystemExit(f"lang: «{lang}» — бывает только {', '.join(LABELS)}")
    ctx = Ctx(prs, base, deck_path.parent / "assets", look=look, lb=LABELS[lang])
    ctx.issues += [Issue(0, "warn", x) for x in notes]
    ctx.assets.mkdir(exist_ok=True)
    for old in ctx.assets.glob("_decor_*.png"):
        old.unlink()
    check_deck(ctx, deck)
    blank = prs.slide_layouts[6]
    for i, sd in enumerate(deck["slides"], 1):
        ctx.n, ctx.words = i, 0
        if sd["layout"] not in LAYOUTS:
            raise SystemExit(f"Слайд {i}: нет макета «{sd['layout']}». Есть: {', '.join(LAYOUTS)}")
        if sd.get("tone", "base") not in TONES:
            raise SystemExit(f"Слайд {i}: tone «{sd['tone']}» — бывает только {', '.join(TONES)}")
        ctx.theme = tone(base, sd.get("tone", "base"))
        s = prs.slides.add_slide(blank)
        LAYOUTS[sd["layout"]](ctx, s, sd)
        if sd.get("icons"):
            add_icons(ctx, s, sd["icons"])
        if sd.get("notes"):
            s.notes_slide.notes_text_frame.text = sd["notes"]
        if ctx.words > WORD_LIMIT[sd["layout"]]:
            ctx.issues.append(Issue(i, "warn", f"Много текста: {ctx.words} слов (норма {WORD_LIMIT[sd['layout']]})"))
        if sd["layout"] != "photo" and i >= 3 and sd["layout"] == deck["slides"][i - 2]["layout"] == deck["slides"][i - 3]["layout"]:
            ctx.issues.append(Issue(i, "warn", "Три одинаковых макета подряд"))
    prs.core_properties.title = deck.get("title", "")
    prs.core_properties.author = "SlideLab"
    prs.save(out_pptx)
    return ctx.issues


if __name__ == "__main__":
    deck = Path(sys.argv[1])
    out = deck.with_suffix(".pptx")
    issues = build(deck, out)
    for it in issues:
        print(f"[{it.level}] слайд {it.slide}: {it.text}")
    print("OK", out)
