"""The showcase hub: our best examples and every place that shows them stay in step."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("showcase_check", ROOT / "scripts" / "showcase_check.py")
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)

HUB = """[example.hero]
what = "hero"
rev = {rev}
file = "a.webp"
watch = ["ui"]
spokes = {{ "README.md" = {readme}, "site" = 1 }}
"""


def test_this_repository_shows_the_best_examples():
    bad, _ = sc.check(ROOT)
    assert bad == []


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "docs/assets").mkdir(parents=True)
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui/app.ts").write_text("1")
    (tmp_path / "a.webp").write_bytes(b"old")
    (tmp_path / "README.md").write_text("![hero](a.webp)")
    hub(tmp_path)
    assert sc.main(["--seen", "hero"], tmp_path) == 0
    return tmp_path


def hub(root, rev=1, readme=1):
    (root / sc.HUB).write_text(HUB.format(rev=rev, readme=readme))


def test_a_new_file_needs_a_new_rev_and_every_place_to_follow(repo):
    (repo / "a.webp").write_bytes(b"better")
    assert "raise its rev" in sc.check(repo)[0][0]
    hub(repo, rev=2)
    assert sc.main(["--seen", "hero"], repo) == 1
    assert sc.check(repo)[0] == ["hero: README.md shows rev 1, the best is rev 2"]
    hub(repo, rev=2, readme=2)
    assert sc.check(repo) == ([], [])
    assert "website shows rev 1" in sc.check(repo, {"hero": 1})[0][0]
    assert sc.check(repo, {"hero": 2})[0] == []


def test_a_comment_or_plain_mention_is_not_a_reference(repo):
    for text in ("<!-- a.webp -->\nno picture here", "we mention a.webp in passing", "<img alt='x'>"):
        (repo / "README.md").write_text(text)
        assert sc.check(repo)[0] == ["hero: README.md does not show a.webp"], text
    for text in ("![hero](a.webp)", '<img src="docs/a.webp" width="8">', "| `a.webp` | the hero |", "[x](<a.webp>)"):
        (repo / "README.md").write_text(text)
        assert sc.check(repo)[0] == [], text


def test_a_changed_subject_asks_for_a_look_without_failing_the_build(repo):
    (repo / "ui/app.ts").write_text("2")
    bad, look = sc.check(repo)
    assert bad == [] and "ui changed" in look[0]
    assert sc.main([], repo) == 0


def test_a_place_that_does_not_show_the_file_fails(repo):
    (repo / "README.md").write_text("nothing")
    assert sc.check(repo)[0] == ["hero: README.md does not show a.webp"]
