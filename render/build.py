#!/usr/bin/env python3
"""Сборка заказа SlideLab на своём движке — одна команда для задачи-дизайнера.

    python3 render/build.py <папка с deck.json> [--name "Тема"] [--cover] [--history recent.json]

В папке: deck.json и assets/ (фото, на которые ссылается deck.json).
Результат — в <папка>/out/:
    --cover  →  «<Тема> — обложка.png» (первый слайд, 1600 px)
    иначе    →  «<Тема>.pptx» (редактируемый), «<Тема>.pdf» и preview.png (лист со всеми слайдами — посмотреть глазами)
Код возврата 2, если движок нашёл ошибки (текст не влез) — их надо исправить в deck.json и собрать заново.

--history — список прошлых дизайнов (инструмент recent_designs коннектора SlideLab): движок предупредит, если новая
презентация слишком похожа на одну из них. Отпечаток этой — out/design.json, его кладут в save_work → design.

Шрифты из render/fonts ставятся в ~/.fonts при первом запуске — без них LibreOffice
подменит шрифты в PDF.
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import engine  # noqa: E402
import looks  # noqa: E402


def ensure_fonts() -> None:
    dst = Path.home() / ".fonts"
    dst.mkdir(exist_ok=True)
    fresh = False
    for f in (HERE / "fonts").glob("*.[ot]tf"):
        if not (dst / f.name).exists():
            shutil.copy(f, dst / f.name)
            fresh = True
    if fresh:
        subprocess.run(["fc-cache", "-f"], capture_output=True)


def soffice() -> str:
    for name in ("soffice", "libreoffice"):
        if path := shutil.which(name):
            return path
    sys.exit("Нет LibreOffice (soffice): установите — apt-get install -y libreoffice-impress")


def to_pdf(pptx: Path, out: Path) -> Path:
    subprocess.run([soffice(), "--headless", "--convert-to", "pdf", str(pptx), "--outdir", str(out)],
                   check=True, capture_output=True, timeout=300)
    return out / (pptx.stem + ".pdf")


def png(pdf: Path, prefix: Path, width: int, first: int | None = None, last: int | None = None) -> list[Path]:
    cmd = ["pdftoppm", "-png", "-scale-to-x", str(width), "-scale-to-y", "-1"]
    if first:
        cmd += ["-f", str(first)]
    if last:
        cmd += ["-l", str(last)]
    subprocess.run([*cmd, str(pdf), str(prefix)], check=True, capture_output=True, timeout=300)
    return sorted(prefix.parent.glob(prefix.name + "*.png"))


def sheet(images: list[Path], out: Path) -> None:
    from PIL import Image

    ims = [Image.open(p) for p in images]
    w, h = ims[0].size
    cols = 3
    rows = (len(ims) + cols - 1) // cols
    canvas = Image.new("RGB", (w * cols + 10 * (cols - 1), h * rows + 10 * (rows - 1)), "white")
    for i, im in enumerate(ims):
        canvas.paste(im, ((i % cols) * (w + 10), (i // cols) * (h + 10)))
    canvas.save(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("--name", default=None, help="имя файлов (обычно тема заказа)")
    ap.add_argument("--cover", action="store_true", help="только обложка PNG")
    ap.add_argument("--history", type=Path, help="recent.json — отпечатки прошлых презентаций")
    a = ap.parse_args()

    folder = a.folder.resolve()
    deck = folder / "deck.json"
    out = folder / "out"
    if out.exists():
        shutil.rmtree(out)
    out.mkdir()
    tmp = out / "tmp"
    tmp.mkdir()
    ensure_fonts()

    issues = engine.build(deck, tmp / "deck.pptx")
    for it in issues:
        print(f"[{it.level}] {f'слайд {it.slide}' if it.slide else 'вся презентация'}: {it.text}")
    data = json.loads(deck.read_text(encoding="utf-8"))
    design = looks.fingerprint(data)
    if a.history:
        for old in json.loads(a.history.read_text(encoding="utf-8")):
            if same := looks.compare(design, old.get("design") or old):
                print(f"[repeat] похоже на заказ #{old.get('id', '?')}: {'; '.join(same)}")
    errors = [it for it in issues if it.level == "error" and (not a.cover or it.slide == 1)]

    name = (a.name or data.get("title") or "Презентация").strip()
    name = "".join(c for c in name if c not in '\\/:*?"<>|').strip() or "Презентация"
    pdf = to_pdf(tmp / "deck.pptx", tmp)
    if a.cover:
        first = png(pdf, tmp / "cover", 1600, 1, 1)[0]
        shutil.move(first, out / f"{name} — обложка.png")
    else:
        shutil.copy(tmp / "deck.pptx", out / f"{name}.pptx")
        shutil.copy(pdf, out / f"{name}.pdf")
        sheet(png(pdf, tmp / "s", 640), out / "preview.png")
    (out / "design.json").write_text(json.dumps(design, ensure_ascii=False), encoding="utf-8")
    shutil.rmtree(tmp)
    for f in sorted(out.iterdir()):
        print("ГОТОВО", f)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
