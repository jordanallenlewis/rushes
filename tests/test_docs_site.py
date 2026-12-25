"""The documentation builds as a website, with every link inside it leading somewhere (scripts/docs_site.py)."""

import html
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
    assert all(len(e) == 4 for e in entries) and not any(e[0].startswith("design/") for e in entries)
    found = {e[0]: e[2] for e in entries}
    for name in docs_site.pages(ROOT):
        if name.startswith("docs/design/"):
            continue
        where = docs_site.address(name)
        assert where in found, name
        for _, slug, words in re.findall(
            r'<h([2-6]) id="([^"]+)">(.*?)<a class="anchor"', (site / where).read_text("utf-8"), re.S
        ):
            shown = html.unescape(re.sub(r"<[^>]+>", "", words))
            assert found.get(f"{where}#{slug}") == shown and shown, f"{where}#{slug}"
    assert found["how-to/captions.html#move-them"] == "Move them"


def luminance(colour: str) -> float:
    colour = "".join(c * 2 for c in colour) if len(colour) == 3 else colour
    parts = [int(colour[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    dark, light = sorted((luminance(a), luminance(b)))
    return (light + 0.05) / (dark + 0.05)


def rules(css: str, theme: str) -> list[tuple[str, str]]:
    """(selector, declarations) of the style as a browser with this colour scheme applies them, in order."""
    out, at = [], 0
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    while m := re.compile(r"\s*([^{}]+)\{").match(css, at):
        head, depth, end = m[1].strip(), 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        inside, at = css[m.end() : end - 1], end
        if not head.startswith("@"):
            out.append((head, inside))
        elif head == f"@media (prefers-color-scheme: {theme})":
            out += rules(inside, theme)
    assert not css[at:].strip()
    return out


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_code_is_readable(site, theme):
    """Every kind of word that the pages colour, on the ground it stands on: 4.5 to 1, as for any small text."""
    style = rules((site / "site.css").read_text("utf-8"), theme)
    named = {k: v for sel, x in style if sel == ":root" for k, v in re.findall(r"--(\w+): #(\w+)", x)}
    used = {
        c
        for p in site.rglob("*.html")
        for block in re.findall(r'<div class="code">.*?</div>', p.read_text("utf-8"), re.S)
        for cs in re.findall(r'<span class="([^"]+)"', block)
        for c in cs.split()
    } - {"w"}  # spaces
    assert {"n", "p", "nt", "s2", "c1"} <= used
    weak = {}
    for kind in used:
        ink, ground = named["text"], named["panel"]
        for sel, x in style:
            if f".code .{kind}" in re.split(r"\s*,\s*", sel):
                ink = m[1] if (m := re.search(r"(?<![-\w])color: #(\w+)", x)) else ink
                ground = m[1] if (m := re.search(r"background(?:-color)?: #(\w+)", x)) else ground
        if contrast(ink, ground) < 4.5:
            weak[kind] = f"#{ink} on #{ground}: {contrast(ink, ground):.2f}"
    assert weak == {}
    for sel, x in style:  # code without a colour of its own takes the ink of the page
        if re.search(r"\bcode\b|\bpre\b", sel) and not re.search(r"\.code \.", sel):
            assert not re.search(r"(?<![-\w])color:|background[-\w]*:(?!\s*var\(--(bg|panel|mark)\))", x), sel
    for ink in ("text", "muted", "link"):
        for ground in ("bg", "panel", "mark"):
            assert contrast(named[ink], named[ground]) >= 4.5, (ink, ground)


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
