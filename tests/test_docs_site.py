"""The documentation builds as a website, with every link inside it leading somewhere (scripts/docs_site.py)."""

import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import docs_site  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    out = tmp_path_factory.mktemp("site") / "out"
    assert docs_site.main(["--out", str(out), "--url", "https://docs.example.com/rushes/"]) == 0
    return out


def test_every_page_is_there(site):
    for name in docs_site.pages(ROOT):
        assert (site / docs_site.address(name)).is_file(), name


def test_the_menu_reaches_every_guide_and_marks_the_page(site):
    text = (site / "how-to/draft.html").read_text("utf-8")
    menu = text[text.index("<nav") : text.index("</nav>")]
    for p in (ROOT / "docs/how-to").glob("*.md"):
        if p.name != "README.md":
            assert f'href="{p.stem}.html"' in menu, p.name
    assert menu.count('aria-current="page"') == 1 and 'href="draft.html" aria-current="page"' in menu


def test_links_out_of_docs_go_to_the_repository(site):
    text = (site / "index.html").read_text("utf-8")
    assert f'href="{docs_site.REPO}/blob/main/CHANGELOG.md"' in text
    assert ".md" not in " ".join(re.findall(r'href="([^":]+)"', text))  # no link to a page that is not on the site


def test_the_search_knows_the_headings(site):
    entries = json.loads((site / "search.json").read_text("utf-8"))
    assert ["how-to/install.html", "how-to/draft.html"] == [
        w for w in ("how-to/install.html", "how-to/draft.html") if any(e[0] == w for e in entries)
    ]
    assert all(len(e) == 4 for e in entries) and not any(e[0].startswith("design/") for e in entries)


def test_the_sitemap_has_the_address(site):
    assert "<loc>https://docs.example.com/rushes/how-to/draft.html</loc>" in (site / "sitemap.xml").read_text("utf-8")


def test_the_stage_graph_is_drawn(site):
    text = (site / "explanation/pipeline-order.html").read_text("utf-8")
    svg = text[text.index('<svg class="flow"') : text.index("</svg>")]
    assert svg.count("<rect") == 28 and "render waits for bokeh and captions and sfx" in svg and "flowchart" not in text


def test_a_dead_link_stops_the_build():
    pages = {"a.html": '<a href="b.html#x"></a><a href="c.html"></a>', "b.html": '<h2 id="y"></h2>'}
    assert docs_site.broken(pages, set()) == ["a.html: b.html#x: no such heading", "a.html: c.html is not on the site"]


def test_a_folder_with_other_files_is_left_alone(tmp_path):
    (tmp_path / "mine.txt").write_text("mine")
    with pytest.raises(SystemExit):
        docs_site.main(["--out", str(tmp_path)])
    assert (tmp_path / "mine.txt").is_file()


def test_a_failed_build_leaves_the_last_site(tmp_path, monkeypatch):
    out = tmp_path / "out"
    assert docs_site.main(["--out", str(out)]) == 0
    (out / "old.txt").write_text("from the build before")
    monkeypatch.setattr(docs_site, "broken", lambda *_: ["a.html: gone.html is not on the site"])
    assert docs_site.main(["--out", str(out)]) == 1
    assert (out / "old.txt").is_file() and (out / "index.html").is_file()
    monkeypatch.undo()
    assert docs_site.main(["--out", str(out)]) == 0
    assert not (out / "old.txt").exists() and [p.name for p in tmp_path.iterdir()] == ["out"]


def test_another_folder_with_a_search_json_is_left_alone(tmp_path):
    (tmp_path / "search.json").write_text("[]")
    with pytest.raises(SystemExit):
        docs_site.main(["--out", str(tmp_path)])
    assert (tmp_path / "search.json").is_file()


def test_the_search_finds_words_deep_in_a_section(site):
    entries = json.loads((site / "search.json").read_text("utf-8"))
    for word in ("RUSHES_CACHE", "rushes[asr", "warmth"):
        assert any(word in e[3] for e in entries), word
