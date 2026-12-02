"""HTML-слайды → PNG (просмотр), PDF (точная копия) и PPTX (тексты редактируются, остальное — подложка).

Слайд — HTML 1920×1080. Элементы с data-t становятся текстовыми полями PowerPoint на тех же местах,
всё остальное (фото, фигуры, SVG, эффекты) — картинка-подложка слайда. Перенесено из render/html2pptx.py.
"""

import asyncio
import hashlib
import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import aiohttp
from PIL import Image
from playwright.async_api import Browser, Page, async_playwright
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Pt
from pypdf import PdfWriter

log = logging.getLogger(__name__)

PX = 1920, 1080
EMU_PER_PX = 12192000 / 1920  # ширина слайда 13,333 дюйма
FACE = {500: " Medium", 600: " SemiBold", 800: " ExtraBold", 900: " Black"}
FONTS = Path(__file__).parent / "fonts"
FONT_FACES = [
    ("Montserrat", 400, "Montserrat-Regular.ttf"),
    ("Montserrat", 500, "Montserrat-Medium.ttf"),
    ("Montserrat", 700, "Montserrat-Bold.ttf"),
    ("Montserrat", 800, "Montserrat-ExtraBold.ttf"),
    ("Montserrat", 900, "Montserrat-Black.ttf"),
    ("Unbounded", 400, "Unbounded-Regular.ttf"),
    ("Unbounded", 700, "Unbounded-Bold.ttf"),
    ("Unbounded", 900, "Unbounded-Black.ttf"),
    ("PT Serif", 400, "PTSerif-Regular.ttf"),
    ("PT Serif", 700, "PTSerif-Bold.ttf"),
    ("Press Start 2P", 400, "PressStart2P-Regular.ttf"),
]

JS_COLLECT = """
() => [...document.querySelectorAll('[data-t]')].map(el => {
  const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
  return {text: el.innerText, x: r.left, y: r.top, w: r.width, h: r.height,
    family: cs.fontFamily.split(',')[0].replace(/["']/g,'').trim(), size: parseFloat(cs.fontSize),
    weight: parseInt(cs.fontWeight), color: cs.color, align: cs.textAlign, lh: cs.lineHeight,
    ls: cs.letterSpacing, upper: cs.textTransform === 'uppercase', italic: cs.fontStyle === 'italic',
    valign: el.dataset.valign || 'top', role: el.dataset.t || 'text'};
})
"""

JS_CHECK = """
() => { const bad = []; const els = [...document.querySelectorAll('[data-t]')];
  const R = els.map(el => { const r = document.createRange(); r.selectNodeContents(el);
    const b = r.getBoundingClientRect(); return {el, b}; });
  R.forEach(({el, b}) => {
    if (el.scrollWidth > el.clientWidth + 2) bad.push('не влезает по ширине: ' + el.innerText.slice(0, 40));
    if (b.width && (b.right > 1920 - 16 || b.bottom > 1080 - 8 || b.left < 16 || b.top < 8))
      bad.push('у края или за краем: ' + el.innerText.slice(0, 40));
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (fs < 22 && el.dataset.t !== 'meta') bad.push('мелко ' + fs + 'px: ' + el.innerText.slice(0, 30));
  });
  for (let i = 0; i < R.length; i++) for (let j = i + 1; j < R.length; j++) {
    if (R[i].el.contains(R[j].el) || R[j].el.contains(R[i].el)) continue;
    const a = R[i].b, c = R[j].b;
    const ox = Math.min(a.right, c.right) - Math.max(a.left, c.left), oy = Math.min(a.bottom, c.bottom) - Math.max(a.top, c.top);
    if (ox > 4 && oy > 4) bad.push('наезжают: «' + R[i].el.innerText.slice(0, 25) + '» и «' + R[j].el.innerText.slice(0, 25) + '»');
  }
  if (document.documentElement.scrollHeight > 1090 || document.documentElement.scrollWidth > 1930)
    bad.push('страница больше 1920×1080 — что-то вылезает');
  for (const img of document.images) if (!img.complete || !img.naturalWidth) bad.push('картинка не загрузилась: ' + img.src.slice(0, 90));
  return bad; }
"""


@dataclass
class Rendered:
    pngs: list[Path] = field(default_factory=list)
    issues: dict[int, list[str]] = field(default_factory=dict)  # номер слайда → замечания
    pdf: Path | None = None
    pptx: Path | None = None


def fonts_css() -> str:
    return "\n".join(
        f"@font-face{{font-family:'{fam}';font-weight:{w};font-style:normal;src:url('{(FONTS / f).as_uri()}')}}"
        for fam, w, f in FONT_FACES
    )


def prepare(html: str, base: Path) -> str:
    """Подключаем наши шрифты и базовый адрес (чтобы работали пути files/… к материалам клиента)."""
    head = f'<base href="{base.as_uri()}/"><style>{fonts_css()}</style>'
    low = html.lower()
    i = low.find("<head>")
    if i >= 0:
        return html[: i + 6] + head + html[i + 6 :]
    i = low.find("<html")
    if i >= 0:
        j = html.find(">", i) + 1
        return html[:j] + "<head>" + head + "</head>" + html[j:]
    return "<!doctype html><html><head>" + head + "</head><body>" + html + "</body></html>"


def css_rgb(c: str) -> tuple[str, float]:
    if "(" not in c:
        return "000000", 1.0
    nums = [float(v) for v in c[c.index("(") + 1 : c.index(")")].replace("/", ",").replace(" ", ",").split(",") if v]
    alpha = nums[3] if len(nums) > 3 else 1.0
    return "".join(f"{max(0, min(255, int(v))):02X}" for v in nums[:3]), alpha


def face(family: str, weight: int) -> tuple[str, bool]:
    if family in ("Press Start 2P",):
        return family, False
    if 650 <= weight < 750:
        return family, True
    if weight < 450:
        return family, False
    return family + FACE.get(round(weight / 100) * 100, ""), False


IMG_URL = re.compile(r"""(src\s*=\s*["']|url\(\s*["']?)(https?://[^"')\s]+)""", re.IGNORECASE)
UA = "SlideLabDesigner/1.0 (https://t.me/SlideLabBot; presentations for students)"


async def localize_images(html: str, folder: Path) -> tuple[str, list[str]]:
    """Картинки по ссылкам скачиваем сами и подставляем файлы: браузер не ждёт сеть, битые ссылки видны сразу."""
    urls = {m.group(2) for m in IMG_URL.finditer(html)}
    if not urls:
        return html, []
    folder.mkdir(parents=True, exist_ok=True)
    local: dict[str, str] = {}
    missing: list[str] = []
    async with aiohttp.ClientSession(headers={"User-Agent": UA}) as http:

        async def one(url: str) -> None:
            ext = Path(url.split("?")[0]).suffix.lower()
            target = folder / (hashlib.sha1(url.encode()).hexdigest()[:16] + (ext if len(ext) <= 5 else ""))
            if not target.exists():
                try:
                    async with http.get(url, timeout=aiohttp.ClientTimeout(30)) as r:
                        data = await r.read()
                        if r.status != 200 or not data:
                            raise ValueError(r.status)
                    target.write_bytes(data)
                except Exception:
                    missing.append(url)
                    return
            local[url] = target.as_uri()

        await asyncio.gather(*(one(u) for u in urls))
    return IMG_URL.sub(lambda m: m.group(1) + local.get(m.group(2), m.group(2)), html), missing


class Renderer:
    """Один браузер на заказ: открыли, отрендерили все слайды, закрыли (на бесплатном сервере мало памяти)."""

    async def render(
        self, slides: dict[int, str], base: Path, out: Path, *, title: str = "", notes: dict[int, str] | None = None
    ) -> Rendered:
        out.mkdir(parents=True, exist_ok=True)
        res = Rendered()
        collected: list[tuple[int, list[dict[str, object]]]] = []
        pdfs: list[bytes] = []
        async with async_playwright() as p:
            browser: Browser = await p.chromium.launch(args=["--disable-dev-shm-usage"])
            try:
                page = await browser.new_page(viewport={"width": PX[0], "height": PX[1]})
                for n in sorted(slides):
                    html, missing = await localize_images(slides[n], out / "img")
                    texts, bad, pdf = await self._one(page, n, prepare(html, base), out)
                    res.pngs.append(out / f"s{n:02d}.png")
                    bad += [f"картинка не скачалась: {u[:90]}" for u in missing]
                    if bad:
                        res.issues[n] = bad
                    collected.append((n, texts))
                    pdfs.append(pdf)
            finally:
                await browser.close()

        writer = PdfWriter()
        for data in pdfs:
            writer.append(io.BytesIO(data))
        res.pdf = out / "deck.pdf"
        with res.pdf.open("wb") as f:
            writer.write(f)

        res.pptx = out / "deck.pptx"
        self._pptx(collected, out, res.pptx, title, notes or {})
        return res

    async def _one(self, page: Page, n: int, html: str, out: Path) -> tuple[list[dict[str, object]], list[str], bytes]:
        tmp = out / f"_s{n:02d}.html"
        tmp.write_text(html, encoding="utf-8")
        try:
            await page.goto(tmp.as_uri(), wait_until="networkidle", timeout=45_000)
        except Exception:
            log.warning("Слайд %s: не дождались загрузки всех картинок", n)
        await page.evaluate("document.fonts.ready")
        await page.wait_for_timeout(200)
        bad: list[str] = await page.evaluate(JS_CHECK)
        texts: list[dict[str, object]] = await page.evaluate(JS_COLLECT)
        await page.screenshot(path=str(out / f"s{n:02d}.png"))
        pdf = await page.pdf(width="1920px", height="1080px", print_background=True)
        await page.add_style_tag(content="[data-t]{visibility:hidden!important}")
        await page.screenshot(path=str(out / f"bg{n:02d}.jpg"), type="jpeg", quality=88)
        tmp.unlink(missing_ok=True)
        return texts, bad, pdf

    @staticmethod
    def _pptx(
        collected: list[tuple[int, list[dict[str, object]]]], out: Path, target: Path, title: str, notes: dict[int, str]
    ) -> None:
        prs = Presentation()
        prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
        for n, texts in collected:
            s = prs.slides.add_slide(prs.slide_layouts[6])
            s.shapes.add_picture(str(out / f"bg{n:02d}.jpg"), 0, 0, prs.slide_width, prs.slide_height)
            for t in texts:
                text = str(t["text"])
                if not text.strip():
                    continue
                x, y, w, h = (float(t[k]) for k in ("x", "y", "w", "h"))  # type: ignore[arg-type]
                size = float(t["size"])  # type: ignore[arg-type]
                pad = 6  # PowerPoint переносит строки чуть раньше браузера
                box = s.shapes.add_textbox(
                    Emu(int((x - 1) * EMU_PER_PX)),
                    Emu(int(y * EMU_PER_PX)),
                    Emu(int((w + pad) * EMU_PER_PX)),
                    Emu(int(max(h, 1) * EMU_PER_PX)),
                )
                tf = box.text_frame
                tf.word_wrap = True
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                tf.vertical_anchor = {"middle": MSO_ANCHOR.MIDDLE, "bottom": MSO_ANCHOR.BOTTOM}.get(
                    str(t["valign"]), MSO_ANCHOR.TOP
                )
                name, bold = face(str(t["family"]), int(t["weight"] or 400))  # type: ignore[call-overload]
                col, _alpha = css_rgb(str(t["color"]))
                lh = str(t["lh"])
                spacing = float(lh[:-2]) / size if lh.endswith("px") and size else 1.2
                if t["upper"]:
                    text = text.upper()
                for j, line in enumerate(text.split("\n")):
                    para = tf.paragraphs[0] if j == 0 else tf.add_paragraph()
                    para.alignment = {"center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT, "end": PP_ALIGN.RIGHT}.get(
                        str(t["align"]), PP_ALIGN.LEFT
                    )
                    para.line_spacing = round(spacing, 2)
                    r = para.add_run()
                    r.text = line
                    r.font.size = Pt(size * 0.5)
                    r.font.name = name
                    r.font.bold = bold
                    r.font.italic = bool(t["italic"])
                    r.font.color.rgb = RGBColor.from_string(col)  # type: ignore[no-untyped-call]
                    ls = str(t["ls"])
                    if ls not in ("normal", "0px") and ls.endswith("px"):
                        r._r.get_or_add_rPr().set("spc", str(int(float(ls[:-2]) * 50)))
            if notes.get(n):
                s.notes_slide.notes_text_frame.text = notes[n]
        prs.core_properties.title = title
        prs.core_properties.author = "SlideLab"
        prs.save(str(target))


def contact_sheet(pngs: list[Path], target: Path, cols: int = 3, w: int = 640) -> Path:
    """Все слайды одной картинкой — чтобы посмотреть презентацию целиком."""
    h = w * 9 // 16
    ims = [Image.open(p).convert("RGB").resize((w, h)) for p in pngs]
    rows = (len(ims) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (w + 10) + 10, rows * (h + 10) + 10), "white")
    for k, im in enumerate(ims):
        sheet.paste(im, (10 + (k % cols) * (w + 10), 10 + (k // cols) * (h + 10)))
    sheet.save(target, quality=85)
    return target
