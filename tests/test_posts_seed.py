"""Переезд: статусы постов переносятся один раз и не затирают новые."""

from pathlib import Path

from slidelab.cloud import seed_posts_state
from slidelab.config import Settings


def test_seed_once(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, bot_token="42:x", content_dir=tmp_path / "c", data_dir=tmp_path / "d")  # type: ignore[call-arg]
    posts = tmp_path / "c" / "posts"
    posts.mkdir(parents=True)
    assert not seed_posts_state(settings)
    (posts / "state.seed.json").write_text('{"a": 1}', encoding="utf-8")
    assert seed_posts_state(settings)
    (posts / "state.json").write_text('{"a": 2}', encoding="utf-8")
    assert not seed_posts_state(settings)
    assert (posts / "state.json").read_text(encoding="utf-8") == '{"a": 2}'
