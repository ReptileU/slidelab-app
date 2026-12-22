"""Облик презентации: обработка фото, форма кадра, орнамент фона и паспорта готовых стилей.

Палитра и шрифт — ещё не стиль. Презентации отличаются друг от друга тем, КАК показаны фото (ч/б, сепия, дуотон),
какой формы кадр (арка, шестиугольник, рваный край), что происходит на фоне (газетные линейки, ар-деко рамка, гирих,
листья) и как набран заголовок. Всё это — поле theme.look в deck.json; для готовых стилей витрины — styles.json.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

STYLES: dict = json.loads((Path(__file__).parent / "styles.json").read_text(encoding="utf-8"))

PHOTO = ("none", "mono", "noir", "sepia", "duotone", "warm", "cool", "soft")
SHAPE = ("rect", "round", "circle", "arch", "hex", "torn", "polaroid")
DECOR = ("none", "frame", "deco", "girih", "rules", "slash", "grid", "blobs", "leaves", "paper", "dots", "rings", "waves")
KICKER = ("text", "tag", "line")
HEAD = ("left", "center")
STAT = ("solid", "inside", "dots", "bubble", "photo", "hatch", "arch", "deco", "slant", "bricks", "icons", "lollipop",
        "tube", "leaf")
NOTE = ("card", "plain", "left", "top", "big")
CARD = ("fill", "outline", "accent")
DEFAULT_LOOK = {"photo": "none", "shape": "rect", "decor": "none", "kicker": "text", "head": "left", "card": "fill",
                "caps": False, "stat": "solid", "note": "card", "seed": 1}
OVER_PHOTO = {"frame", "deco", "girih", "rules", "slash"}  # эти орнаменты уместны и поверх фото на весь слайд

DW, DH = 1920, 1080


def _c(hexstr: str) -> tuple[int, int, int]:
    h = hexstr.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def resolve(theme: dict) -> tuple[dict, dict, list[str]]:
    """theme из deck.json → (палитра и шрифты, облик, замечания).

    theme.style — ключ готового стиля: шрифты, фото, орнамент и форму берём из паспорта (это и есть стиль),
    палитру — одну из палитр паспорта (theme.palette = 0..n) либо свою в его духе.
    """
    theme = dict(theme)
    notes: list[str] = []
    look = dict(DEFAULT_LOOK, **(theme.pop("look", None) or {}))
    key = theme.pop("style", None)
    index = int(theme.pop("palette", 0) or 0)
    if key:
        if key not in STYLES:
            raise SystemExit(f"Нет готового стиля «{key}». Есть: {', '.join(STYLES)}")
        st = STYLES[key]
        for name, want in st["look"].items():
            if name in look and look[name] not in (DEFAULT_LOOK.get(name), want):
                notes.append(f"стиль «{st['name']}»: look.{name}={look[name]} заменено на {want} — иначе это уже не он")
            look[name] = want
        for name, want in st["fonts"].items():
            if theme.get(name) not in (None, want):
                notes.append(f"стиль «{st['name']}»: {name}={theme[name]} заменено на {want}")
            theme[name] = want
        theme = {**st["palettes"][index % len(st["palettes"])], **theme}
    for name, allowed in (("photo", PHOTO), ("shape", SHAPE), ("decor", DECOR), ("kicker", KICKER), ("head", HEAD),
                          ("card", CARD), ("stat", STAT), ("note", NOTE)):
        if look[name] not in allowed:
            raise SystemExit(f"look.{name}: «{look[name]}» — бывает только {', '.join(allowed)}")
    return theme, look, notes


# ---------- фото ----------
def treat(img: Image.Image, mode: str, dark: str, accent: str) -> Image.Image:
    """Единая обработка всех фото: десять снимков из разных мест выглядят одной съёмкой."""
    if mode == "none":
        return img
    if mode in ("mono", "noir"):
        g = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
        g = ImageEnhance.Contrast(g).enhance(1.12 if mode == "mono" else 1.35)
        if mode == "noir":
            g = ImageEnhance.Brightness(g).enhance(0.82)
        return g.convert("RGB")
    if mode == "sepia":
        g = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
        return ImageOps.colorize(g, "#2a1a0e", "#f6e6c8", mid="#a07a4c")
    if mode == "duotone":
        g = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
        r, gr, b = _c(accent)
        light = tuple(int(v + (255 - v) * 0.72) for v in (r, gr, b))
        return ImageOps.colorize(g, _c(dark), light, mid=(r, gr, b))
    if mode == "soft":
        return Image.blend(ImageEnhance.Color(img).enhance(0.72), Image.new("RGB", img.size, "#ffffff"), 0.08)
    tint = Image.new("RGB", img.size, "#ff9a3c" if mode == "warm" else "#2f7fd6")
    return Image.blend(ImageEnhance.Contrast(img).enhance(1.05), ImageChops.soft_light(img, tint), 0.6)


def cut(img: Image.Image, shape: str, seed: int = 1, flip: bool = False) -> Image.Image:
    """Кадр нужной формы (RGBA). flip — форма смотрит в другую сторону (фото слева, а не справа)."""
    w, h = img.size
    if shape == "rect":
        return img
    k = 2
    m = Image.new("L", (w * k, h * k), 0)
    d = ImageDraw.Draw(m)
    W2, H2 = w * k, h * k
    if shape == "round":
        d.rounded_rectangle([0, 0, W2 - 1, H2 - 1], radius=int(min(W2, H2) * 0.07), fill=255)
    elif shape == "circle":
        s = min(W2, H2)
        d.ellipse([(W2 - s) // 2, (H2 - s) // 2, (W2 + s) // 2 - 1, (H2 + s) // 2 - 1], fill=255)
    elif shape == "arch":  # стрельчатая арка айвана
        spring = min(H2 * 0.42, W2 * 0.62)
        pts = [(0, H2), (0, spring)]
        for i in range(1, 41):
            a = i / 40
            pts.append((W2 / 2 * (1 - math.cos(a * math.pi / 2)) ** 0.92, spring * (1 - math.sin(a * math.pi / 2) ** 1.25)))
        pts += [(W2 - x, y) for x, y in reversed(pts)]
        d.polygon(pts, fill=255)
    elif shape == "hex":  # скошенные углы: индустриальный кадр
        c = min(W2, H2) * 0.2
        d.polygon([(c, 0), (W2, 0), (W2, H2 - c), (W2 - c, H2), (0, H2), (0, c)], fill=255)
    elif shape == "torn":
        rnd = random.Random(seed * 97 + w)
        step = 14 * k
        amp = 9 * k

        def edge(n: float) -> list[float]:
            v, out = 0.0, []
            for _ in range(int(n // step) + 2):
                v = max(0.0, min(amp, v + rnd.uniform(-5, 5) * k))
                out.append(v)
            return out

        top, bot, lf, rt = edge(W2), edge(W2), edge(H2), edge(H2)
        pts = [(i * step, v) for i, v in enumerate(top) if i * step < W2]
        pts += [(W2 - v, i * step) for i, v in enumerate(rt) if i * step < H2]
        pts += [(W2 - i * step, H2 - v) for i, v in enumerate(bot) if i * step < W2]
        pts += [(v, H2 - i * step) for i, v in enumerate(lf) if i * step < H2]
        d.polygon(pts, fill=255)
    elif shape == "polaroid":
        b = int(min(w, h) * 0.045)
        card = Image.new("RGB", (w, h), "#fbf8f0")
        card.paste(ImageOps.fit(img, (w - 2 * b, h - 4 * b)), (b, b))
        big = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        small = card.resize((int(w * 0.93), int(h * 0.93)), Image.LANCZOS).convert("RGBA")
        turned = small.rotate(-2.4 if flip else 2.4, expand=True, resample=Image.BICUBIC)
        shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        pos = ((w - turned.width) // 2, (h - turned.height) // 2)
        shadow.paste((0, 0, 0, 90), (pos[0] + 6, pos[1] + 9), turned.getchannel("A"))
        big.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(9)))
        big.paste(turned, pos, turned)
        return big
    if flip:
        m = ImageOps.mirror(m)
    out = img.convert("RGBA")
    out.putalpha(m.resize((w, h), Image.LANCZOS))
    return out


# ---------- орнамент фона ----------
def decor_png(kind: str, n: int, seed: int, accent: str, accent2: str, ink: str, dark: bool) -> Image.Image | None:
    """Прозрачный слой орнамента 1920×1080. n — номер слайда: углы и формы чередуются, чтобы слайды не были копиями."""
    if kind == "none":
        return None
    k = 2
    im = Image.new("RGBA", (DW * k, DH * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    a, b, i = _c(accent), _c(accent2), _c(ink)
    rnd = random.Random(seed * 1000 + (n % 4))
    W, H = DW * k, DH * k

    def L(pts, col, w):
        d.line([(x * k, y * k) for x, y in pts], fill=col, width=int(w * k), joint="curve")

    if kind == "frame":
        L([(38, 38), (DW - 38, 38), (DW - 38, DH - 38), (38, DH - 38), (38, 38)], (*a, 190), 2)
    elif kind == "deco":
        for off, w, al in ((30, 3, 230), (42, 1.2, 170)):
            c = 46
            L([(off + c, off), (DW - off - c, off), (DW - off, off + c), (DW - off, DH - off - c), (DW - off - c, DH - off),
               (off + c, DH - off), (off, DH - off - c), (off, off + c), (off + c, off)], (*a, al), w)
        for cx, cy, s0 in ((0, 0, 0), (DW, 0, 90), (DW, DH, 180), (0, DH, 270)):
            for r in (54, 74, 94):
                d.arc([(cx - r) * k, (cy - r) * k, (cx + r) * k, (cy + r) * k], s0, s0 + 90, fill=(*a, 150), width=2 * k)
    elif kind == "girih":
        L([(34, 34), (DW - 34, 34), (DW - 34, DH - 34), (34, DH - 34), (34, 34)], (*a, 170), 1.6)
        # звёзды идут вдоль края и не заходят туда, где надзаголовок и источник
        for cx, cy, sx, sy in ((34, 34, 1, 1), (DW - 34, 34, -1, 1), (DW - 34, DH - 34, -1, -1), (34, DH - 34, 1, -1)):
            row = [(q, 0) for q in range(6 if sy > 0 else 1)] + [(0, q) for q in range(1, 5)]
            for gx, gy in row:
                x, y, r = cx + sx * (30 + gx * 58), cy + sy * (30 + gy * 58), 28
                for rot in (0, 45):  # восьмиконечная звезда = два квадрата
                    p = [(x + r * math.cos(math.radians(rot + 45 + q * 90)), y + r * math.sin(math.radians(rot + 45 + q * 90)))
                         for q in range(5)]
                    L(p, (*a, 190 - 28 * (gx + gy)), 1.6)
    elif kind == "rules":  # газетные линейки
        L([(80, 34), (DW - 80, 34)], (*i, 230), 5)
        L([(80, 44), (DW - 80, 44)], (*i, 200), 1.5)
        L([(80, DH - 34), (DW - 80, DH - 34)], (*i, 200), 1.5)
    elif kind == "slash":
        right = n % 2 == 0
        for q in range(7):
            x = (DW - 40 - q * 26) if right else 40 + q * 26
            L([(x, 0), (x - 34, 34)], (*a, 230 - q * 26), 9)
        y = DH - 18
        L([(80, y), (300, y), (322, y - 12)] if right else [(DW - 80, y), (DW - 300, y), (DW - 322, y - 12)], (*a, 230), 3)
    elif kind == "grid":
        for x in range(0, DW, 60):
            L([(x, 0), (x, DH)], (*i, 15), 1)
        for y in range(0, DH, 60):
            L([(0, y), (DW, y)], (*i, 15), 1)
    elif kind == "blobs":
        def blob(cx, cy, r, col):
            ph = [rnd.uniform(0, 6.28) for _ in range(3)]
            pts = []
            for q in range(180):
                t = q / 180 * 2 * math.pi
                rr = r * (1 + 0.16 * math.sin(2 * t + ph[0]) + 0.09 * math.sin(3 * t + ph[1]) + 0.05 * math.sin(5 * t + ph[2]))
                pts.append(((cx + rr * math.cos(t)) * k, (cy + rr * math.sin(t)) * k))
            d.polygon(pts, fill=col)
        if n % 2:  # у края с текстом — только краешек, справа сверху места больше
            blob(DW + 40, -50, 235, (*a, 235))
            blob(-80, DH + 80, 185, (*b, 235))
        else:
            blob(-85, -85, 190, (*b, 235))
            blob(DW + 80, DH + 85, 190, (*a, 235))
    elif kind == "leaves":
        def branch(x, y, ang, size):
            px, py = x, y
            for q in range(9):
                t = q / 8
                ang2 = ang + 0.5 * math.sin(t * 2.2)
                nx, ny = px + size * 0.13 * math.cos(ang2), py + size * 0.13 * math.sin(ang2)
                L([(px, py), (nx, ny)], (*a, 150), 2.2)
                for side in (1, -1):
                    la, ll = ang2 + side * 0.85, size * (0.2 - 0.08 * t)
                    tip = (nx + ll * math.cos(la), ny + ll * math.sin(la))
                    mid = ((nx + tip[0]) / 2, (ny + tip[1]) / 2)
                    o = ll * 0.2
                    q1 = (mid[0] - o * math.sin(la), mid[1] + o * math.cos(la))
                    q2 = (mid[0] + o * math.sin(la), mid[1] - o * math.cos(la))
                    d.polygon([(p[0] * k, p[1] * k) for p in ((nx, ny), q1, tip, q2)], fill=(*a, 105))
                px, py = nx, ny
        if n % 2:
            branch(DW + 10, -20, 2.75, 270)
            branch(-12, DH - 190, -1.75, 170)
        else:
            branch(DW + 14, DH - 160, -1.95, 190)
            branch(DW - 330, -14, 0.12, 230)
    elif kind == "paper":
        noise = Image.effect_noise((DW // 2, DH // 2), 46).resize((W, H), Image.BICUBIC)
        fib = Image.effect_noise((DW // 12, DH), 60).resize((W, H), Image.BICUBIC)
        tex = Image.blend(noise, fib, 0.35).point(lambda v: max(0, 128 - v) // 2)
        im = Image.merge("RGBA", [Image.new("L", (W, H), v) for v in (70, 45, 20)] + [tex])
        edge = Image.new("L", (W, H), 0)
        ImageDraw.Draw(edge).rectangle([60 * k, 60 * k, W - 60 * k, H - 60 * k], fill=255)
        edge = edge.resize((240, 135)).filter(ImageFilter.GaussianBlur(9)).resize((W, H), Image.BICUBIC)
        im.alpha_composite(Image.merge("RGBA", [Image.new("L", (W, H), v) for v in (60, 34, 12)]
                                       + [edge.point(lambda v: (255 - v) // 5)]))
    elif kind == "dots":  # полутон: точки растут к углу
        ox, oy = [(DW, 0), (DW, DH)][n % 2]
        for x in range(0, DW, 26):
            for y in range(0, DH, 26):
                r = 11 * max(0.0, 1 - math.hypot(x - ox, y - oy) / 560)
                if r > 1:
                    d.ellipse([(x - r) * k, (y - r) * k, (x + r) * k, (y + r) * k], fill=(*a, 215))
    elif kind == "rings":
        ox, oy = [(DW, 0), (DW, DH)][n % 2]
        for q in range(1, 9):
            r = 90 * q
            d.ellipse([(ox - r) * k, (oy - r) * k, (ox + r) * k, (oy + r) * k], outline=(*a, max(20, 150 - q * 16)), width=2 * k)
        ang = 2.3 if n % 2 == 0 else -2.3
        px, py = ox + 360 * math.cos(ang), oy + 360 * math.sin(ang)
        d.ellipse([(px - 13) * k, (py - 13) * k, (px + 13) * k, (py + 13) * k], fill=(*b, 255))
    elif kind == "waves":
        for q in range(6):
            base = DH - 8 - q * 8
            L([(x, base + 7 * math.sin(x / 130 + q * 0.8 + n)) for x in range(0, DW + 20, 14)],
              (*(a if q % 2 else b), 190 - q * 26), 2.4)
    return im.resize((DW, DH), Image.LANCZOS)


# ---------- уникальность ----------
def _hue(hexstr: str) -> tuple[float, float]:
    import colorsys

    r, g, b = (v / 255 for v in _c(hexstr))
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return h * 360, s * v


def fingerprint(deck: dict) -> dict:
    """Короткий «отпечаток» дизайна — без темы и текстов клиента."""
    theme, look, _ = resolve(deck["theme"])
    slides = deck["slides"]
    return {
        "style": deck["theme"].get("style"),
        "bg": theme["bg"], "accent": theme["accent"], "accent2": theme["accent2"],
        "font": theme.get("title_font", "Montserrat"),
        "look": [look[x] for x in ("photo", "shape", "decor", "kicker", "head", "stat")],
        "cover": [slides[0]["layout"], slides[0].get("overlay"), (slides[0].get("title_box") or [None])[0]],
        "layouts": [s["layout"] + (":" + s["variant"] if s.get("variant") else "") for s in slides],
    }


def compare(new: dict, old: dict) -> list[str]:
    """Чем новая презентация слишком похожа на прошлую. Пусто — похожи не больше, чем нужно."""
    import difflib

    same: list[str] = []
    (h1, c1), (h2, c2) = _hue(new["accent"]), _hue(old["accent"])
    gap = min(abs(h1 - h2), 360 - abs(h1 - h2))
    close = (gap < 22 and c1 > 0.15 and c2 > 0.15) or (c1 <= 0.15 and c2 <= 0.15)
    ready = new.get("style") and new.get("style") == old.get("style")
    if ready:
        if new["accent"].lower() == old["accent"].lower() and new["bg"].lower() == old["bg"].lower():
            same.append("та же палитра — возьмите другую палитру этого стиля")
    else:
        if close:
            same.append("тот же главный цвет")
        if new["font"] == old["font"]:
            same.append(f"тот же шрифт заголовков ({new['font']})")
        if new["look"] == old["look"]:
            same.append("тот же облик (фото, кадр, орнамент, графики)")
    if not ready and new["look"][-1] == old["look"][-1]:
        same.append(f"та же подача статистики ({new['look'][-1]})")
    if len(new["layouts"]) > 3 and len(old["layouts"]) > 3:
        ratio = difflib.SequenceMatcher(None, new["layouts"], old["layouts"]).ratio()
        if ratio > 0.62:
            same.append(f"порядок макетов совпадает на {ratio:.0%}")
    if ready:
        return same
    return same if len(same) >= 2 else []
