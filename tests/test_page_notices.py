"""Taking a cookie notice off the picture of a page takes nothing else away (rushes.pages, ``_NOTICE_JS``)."""

import importlib
import json
import subprocess
import sys

import pytest
from PIL import Image

from rushes import pages as P

from .test_pages import _look, _said, browser

MAIN = "<main><h1>Boots for wet days</h1><p>We make them on the quay, one pair at a time, from leather that likes the sea.</p></main>"
BAR = "<p>We use cookies to improve this site.</p><button>Accept all</button>"
SHOP = """<div style="position:sticky;top:0"><div><p>We use cookies to give you the best shopping experience.</p><button>Accept</button></div>
<a>Harbour Boots</a><ul><li>Men<li>Sale</ul><button>Cart 0</button></div>"""


def _has(doc, text):
    return any(text in x for x in _said(doc))


@browser
@pytest.mark.parametrize(
    ("body", "gone", "stays"),
    [
        (SHOP + MAIN, "best shopping", ["Harbour Boots", "Men", "Sale", "Cart 0"]),
        (  # the bar in the foot of the page is taken, not the foot
            f"{MAIN}<footer><div style='position:fixed;bottom:0'>{BAR}</div><a>Privacy policy</a> <a>Terms</a></footer>",
            "We use cookies",
            ["Privacy policy", "Terms"],
        ),
        (
            f"{MAIN}<div><div style='position:fixed;bottom:0'>{BAR}</div><p>Our partner in Bergen sails with us every spring.</p></div>",
            "We use cookies",
            ["Our partner in Bergen"],
        ),
        (
            f"{MAIN}<header style='position:fixed;top:0'><b>Harbour Boots</b><div>{BAR}</div><a>Your personal data</a></header>",
            "We use cookies",
            ["Harbour Boots", "Your personal data"],
        ),
    ],
)
def test_only_the_strip_goes_and_what_stands_beside_it_stays(tmp_path, body, gone, stays):
    doc = _look(tmp_path, body)
    assert doc["notices"] == 1 and not _has(doc, gone)
    assert [x for x in [*stays, "Boots for wet days"] if not _has(doc, x)] == []


ARTICLE = "<article><h1>How to write a cookie banner</h1><p>Say what you do in one sentence.</p>{}<p>Then give both answers the same weight.</p></article>"


@browser
@pytest.mark.parametrize(
    "body",
    [
        f"{MAIN}<details open class='privacy-dialog-faq'><summary>Why do I stay signed in?</summary><p>We use cookies to keep you signed in.</p><button>Got it</button></details>",
        f"<div style='position:sticky;top:0'>On this page<ul><li>How we use cookies<li>How long we keep them</ul><button>Close</button></div>{MAIN}",
        ARTICLE.format(f"<div class='cookie-banner demo'>{BAR}</div>"),
        ARTICLE.replace("article>", "div>").format(f"<div class='cookie-banner demo'>{BAR}</div>"),
        ARTICLE.format(f"<div role=dialog aria-modal=true>{BAR}</div>"),
        ARTICLE.format(f"<div style='position:sticky;top:0'>{BAR}</div>"),
        ARTICLE.format(f"<div style='transform:scale(1);height:200px'><div style='position:fixed;bottom:0'>{BAR}</div></div>"),
        f"{MAIN}<div style='position:fixed;bottom:0'><p>The autumn sale ends on Sunday.</p>{BAR}</div>",
        f"{MAIN}<div style='position:fixed;bottom:0'>{BAR}<input type=email><button>Send me the letter</button></div>",
        f"{MAIN}<dialog open><h2>The tide study</h2><p>You give your consent. We keep your personal data for two years.</p><button>I agree</button></dialog>",
    ],
)
def test_what_may_be_the_page_itself_stays_whole(tmp_path, body):
    before = body.count("We use cookies")
    doc = _look(tmp_path, body)
    assert doc["notices"] == 0
    assert _has(doc, "We use cookies") == bool(before)
    if BAR in body:  # it could not be told for sure, so the person hears of it
        assert doc["notice_left"]


@browser
def test_the_ground_of_the_page_is_no_layer_of_the_notice(tmp_path):
    """Only an empty layer that lies over the words goes with the notice."""
    ground = "<div style='position:fixed;inset:0;z-index:-1;background:#0a5'></div>"
    layer = "<div style='position:fixed;inset:0;background:#c00'></div>"
    doc = _look(tmp_path, f"{ground}{MAIN}{layer}<div style='position:fixed;bottom:0'>{BAR}</div>")
    with Image.open(tmp_path / P.KEPT / doc["id"] / "page.jpg") as im:
        r, g, _ = im.convert("RGB").getpixel((im.width - 5, im.height - 5))
    assert doc["notices"] == 1 and g > 140 and r < 40


@browser
@pytest.mark.parametrize(
    "bar",
    [
        "Ce site utilise des traceurs pour mesurer son audience. <button>Tout accepter</button>",
        "Nous déposons des traceurs. <button>Continuer sans accepter</button>",
        "نستخدم ملفات الارتباط. <button>موافق</button>",
        "يستخدم هذا الموقع الكوكيز. <button>قبول</button>",
    ],
)
def test_a_french_and_an_arabic_notice_are_not_passed_over_in_silence(tmp_path, bar):
    doc = _look(tmp_path, f"{MAIN}<div style='position:fixed;bottom:0'>{bar}</div>")
    assert doc["notices"] == 1 or doc["notice_left"]


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<div style='height:100vh;overflow:auto'>{}</div>",
        "<style>html{{overflow:hidden}}body{{margin:0;height:100vh;overflow:auto}}</style>{}",
        "<style>body{{margin:0;overflow:hidden}}</style><div style='position:fixed;inset:0;overflow-y:scroll'>{}</div>",
    ],
)
def test_a_page_that_scrolls_in_a_box_says_that_its_end_is_missing(tmp_path, body):
    doc = _look(tmp_path, body.format(MAIN + "<div style='height:3000px'></div><p>The end of the page.</p>"))
    assert doc["cut_off"] or _has(doc, "The end of the page.")


@browser
def test_a_small_box_that_scrolls_is_not_the_page(tmp_path):
    side = "<div style='height:100vh;width:260px;overflow:auto'><p>Men</p><div style='height:3000px'></div></div>"
    code = "<pre style='height:200px;overflow:auto'>one<div style='height:3000px'></div></pre>"
    assert not _look(tmp_path, MAIN + side + code)["cut_off"]


@browser
@pytest.mark.parametrize("html", ["hidden", "auto"])
def test_a_page_that_scrolls_in_its_body_is_drawn_to_its_end(tmp_path, html):
    style = f"<style>html{{overflow:{html};height:100%}}body{{margin:0;height:100%;overflow:auto}}</style>"
    end = "<div style='height:2000px'></div><p>The end of the page.</p><div style='height:200px;background:#c00'></div>"
    doc = _look(tmp_path, style + MAIN + end)
    with Image.open(tmp_path / P.KEPT / doc["id"] / "page.jpg") as im:
        r, g, _ = im.convert("RGB").getpixel((im.width // 2, im.height - 60))
    assert _has(doc, "The end of the page.") and r > 180 and g < 40 and not doc["cut_off"]


def _drawn(module):
    """Every drawn page of ``tests/notice_pages`` with what the cleanup made of it (tests/notice_run.py)."""
    pages = importlib.import_module(module).PAGES
    ran = subprocess.run([sys.executable, "-m", "tests.notice_run", module], capture_output=True, timeout=120, check=True)
    return list(zip(pages, map(json.loads, ran.stdout.decode().splitlines()), strict=True))


@browser
@pytest.mark.parametrize(("part", "taken"), [("first", 21), ("second", 18), ("third", 17)])
def test_drawn_pages(part, taken):
    """No words of a page are lost, no notice stays in silence, and at least so many are taken off."""
    lost, silent, went = {}, {}, 0
    for page, got in _drawn(f"tests.notice_pages.{part}"):
        before, after = "".join("".join(got["before"]).split()), "".join("".join(got["after"]).split())
        keep, notice = (["".join(x.split()) for x in page[k]] for k in ("keep", "gone"))  # a line may end in it
        if gone := [x for x in keep if x in before and x not in after]:
            lost[page["name"]] = gone
        there = [x for x in notice if x in after or x not in before]  # a part of its own (shadow) shows no lines
        if there and not got["left"]:
            silent[page["name"]] = there
        went += bool(notice) and not page["unsure"] and not there
    assert lost == {}
    assert set(silent) <= QUIET
    assert went >= taken


# A bar about a new privacy policy, which names no cookies: Rushes says nothing of it.
QUIET = {"policy-update-bar"}
