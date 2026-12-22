# ruff: noqa: E501
"""Движок презентаций (render/): стили, макеты и проверка на похожесть. LibreOffice не нужен — только PPTX."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from slidelab.core.seed_showcase import STYLES as SHOWCASE

RENDER = Path(__file__).parents[1] / "render"
sys.path.insert(0, str(RENDER))

import engine  # noqa: E402
import looks  # noqa: E402

S = "проверочные данные"
SLIDES: list[dict[str, Any]] = [
    {"layout": "cover", "title": "Кофе: путь зерна", "mark": "зерна", "plate": {"Группа": "ЭК-21"}},
    {"layout": "hook", "variant": "mirror", "title": "Почему чашка дорогая?", "text": "Ответ в дороге."},
    {"layout": "chapter", "number": "01", "title": "Дорога"},
    {"layout": "term", "title": "Обжарка", "text": "Нагрев зерна.", "example": "Как корочка у хлеба."},
    {"layout": "chart", "kind": "bar", "title": "Лидер один", "categories": ["А", "Б", "В"], "series": [["x", [66, 29, 9]]],
     "callout": "66", "text": "Больше всех.", "source": S},
    {"layout": "chart", "kind": "line", "title": "Рост втрое", "categories": ["1", "2", "3", "4"],
     "series": [["x", [1, 2, 2, 5]]], "source": S},
    {"layout": "chart", "kind": "pie", "fmt": '0"%"', "title": "Доли", "categories": ["А", "Б"],
     "series": [["x", [70, 30]]], "highlight": [1], "source": S},
    {"layout": "causes", "title": "Три причины", "causes": [{"label": "А", "text": "раз"}, {"label": "Б", "text": "два"}],
     "result": {"value": "×2", "label": "Итог", "text": "Дороже."}},
    {"layout": "compare", "title": "Два сорта", "a": {"name": "А", "value": "1", "points": ["раз"], "hot": True},
     "b": {"name": "Б", "value": "2", "points": ["два"]}, "source": S},
    {"layout": "before_after", "title": "Было и стало", "before": {"label": "1960", "image": {}},
     "after": {"label": "2026", "image": {}}},
    {"layout": "table", "title": "Таблица", "head": ["Имя", "Год"], "rows": [["А", 1], ["Б", 2]], "highlight": [0], "source": S},
    {"layout": "picto", "title": "Семь из десяти", "total": 10, "filled": 7, "source": S},
    {"layout": "quote", "title": "Короткая цитата", "author": "Автор", "source": S},
    {"layout": "timeline", "variant": "vertical", "title": "Годы", "events": [{"year": "1900", "label": "А", "text": "раз"}] * 3},
    {"layout": "three", "variant": "rows", "tone": "accent", "title": "Три цифры",
     "items": [{"value": "1", "label": "а", "text": "раз"}] * 3, "source": S},
    {"layout": "flow", "variant": "stairs", "title": "Шаги", "steps": [{"value": "1", "label": "А", "text": "раз"}] * 4},
    {"layout": "bignum", "variant": "wall", "tone": "light", "title": "Много", "number": "2 млн", "source": S},
    {"layout": "end", "title": "Вывод", "question": "Согласны?"},
    {"layout": "sources", "texts": ["1. Источник"]},
]  # fmt: skip
OWN = {"bg": "#F4EDE4", "ink": "#2B1A12", "muted": "#6E5A4A", "accent": "#A63D2F", "accent2": "#2F6F73",
       "paper": "#E9DCCB", "dark": "#24140D", "on_dark": "#F4EDE4"}  # fmt: skip


def make(tmp_path: Path, theme: dict[str, Any], **extra: Any) -> tuple[list[engine.Issue], Path]:
    deck = tmp_path / "deck.json"
    deck.write_text(json.dumps({"title": "Кофе", "theme": theme, "slides": SLIDES, **extra}), encoding="utf-8")
    return engine.build(deck, tmp_path / "o.pptx"), tmp_path / "o.pptx"


def test_every_showcase_style_has_passport() -> None:
    assert {s["key"] for s in SHOWCASE} == set(looks.STYLES)
    names = {s["key"]: s["texts"]["ru"]["name"] for s in SHOWCASE}
    assert {k: v["name"] for k, v in looks.STYLES.items()} == names
    # статистика у каждого стиля подаётся по-своему
    assert len({v["look"]["stat"] for v in looks.STYLES.values()}) == len(looks.STYLES)


@pytest.mark.parametrize("key", sorted(looks.STYLES))
def test_all_layouts_in_every_style(tmp_path: Path, key: str) -> None:
    issues, _ = make(tmp_path, {"style": key})
    assert [i for i in issues if i.level == "error"] == []
    assert not [i for i in issues if "контраст" in i.text]


@pytest.mark.parametrize("n", range(3))
def test_palettes_are_readable(n: int) -> None:
    for key in looks.STYLES:
        theme, _, _ = looks.resolve({"style": key, "palette": n})
        t = engine.Theme(**theme)
        assert engine.contrast(t.ink, t.bg) >= 7 and engine.contrast(t.muted, t.bg) >= 4.5, (key, n)


def test_labels_follow_language(tmp_path: Path) -> None:
    from pptx import Presentation

    _, out = make(tmp_path, OWN, lang="uz")
    text = "\n".join(
        sh.text_frame.text for sl in Presentation(str(out)).slides for sh in sl.shapes if sh.has_text_frame
    )
    assert "Manba: " in text and "Источник: " not in text


def test_ready_style_keeps_its_character() -> None:
    """В готовом стиле нельзя подменить шрифт и обработку фото — только палитру из паспорта."""
    theme, look, notes = looks.resolve({"style": "neon", "title_font": "Unbounded", "look": {"photo": "warm"}})
    assert theme["title_font"] == "Oswald" and look["photo"] == "mono" and len(notes) == 2


def test_similarity_check() -> None:
    a = looks.fingerprint({"theme": OWN, "slides": SLIDES})
    assert looks.compare(a, a)  # копия — замечания
    other = {**OWN, "accent": "#1F6FD1", "title_font": "Oswald", "look": {"photo": "mono", "stat": "inside"}}
    assert looks.compare(looks.fingerprint({"theme": other, "slides": SLIDES[::-1]}), a) == []
    one = looks.fingerprint({"theme": {"style": "corp"}, "slides": SLIDES})
    two = looks.fingerprint({"theme": {"style": "corp", "palette": 1}, "slides": SLIDES[::-1]})
    assert looks.compare(one, one) and looks.compare(two, one) == []
