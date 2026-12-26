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
        f"{MAIN}<div style='position:fixed;bottom:0'>{BAR}<b>0555 010 188</b></div>",
        f"{MAIN}<div style='position:fixed;bottom:0'>{BAR}<button>€ 12</button></div>",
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


TRAPS = [  # drawn by a tester who tried to have a page's own words taken away, or a notice passed over
    "New: web analytics without cookies. <button>Learn more</button>",
    "Browsers now block third-party cookies by default. <button>Learn more</button>",
    "Workshop: the end of third-party cookies, and what comes next. <button>More info</button>",
    "Orders placed after Friday will ship in January, and this site uses cookies. <a href='#'>Dismiss</a>",
    "The café is closed until Monday – we use cookies to remember your basket. <button>OK</button>",
    "<p>We use cookies.</p><p>The service to the island may be late because of heavy traffic.</p><button>OK</button>",
    "<p>Your browser is out of date and this shop will stop working in May.</p><p>We use cookies.</p><button>OK</button>",
    "We use cookies. Last week personal data of some customers was stolen. <button>OK</button>",
    "We use cookies. We have moved to improve our service on the island. <button>OK</button>",
    "Vi använder kakor. Trafiken på bron är avstängd till måndag. <button>OK</button>",
    "Wir verwenden Cookies. Wir verarbeiten nur Holz aus der Region. <button>OK</button>",
    "Używamy plików cookie. Reklamacje przyjmujemy tylko w kasie. <button>OK</button>",
    "<p>We use cookies.</p><p>The minister lost her case on privacy in court</p><button>OK</button>",
    "Wir verwenden Cookies. Statistik und Analyse: Vortrag im Rathaus heute Abend <button>OK</button>",
    "We use cookies and we are closed on Monday. <button>OK</button>",
    "Diese Website verwendet Cookies und ist am Sonntag nicht erreichbar. <button>OK</button>",
    "Ce site utilise des cookies et sera fermé dimanche. <button>OK</button>",
    "Wir verwenden Cookies. Sie können Ihr Abo jederzeit in den Einstellungen kündigen. <button>OK</button>",
    "Utilizamos cookies. Puede cambiar sus preferencias de entrega en cualquier momento. <button>OK</button>",
    "We use cookies. Analytics, advertising and social media from one team in Leeds. <button>OK</button>",
    "We use cookies. You need the consent of a parent to order. <button>OK</button>",
    "By ordering you agree to our delivery terms and to cookies. <button>Agree</button>",
    "We use cookies. <a href='/n'>Housing policy: ministers at odds over rents</a> <button>OK</button>",
    "Notre nouveau traceur GPS vous aide à retrouver votre chien. <button>En savoir plus</button>",
    "Scout cookies help girls learn to lead. <button>Find cookies</button>",
    "A sütihez csak házi vajat használunk. <button>Tovább</button>",
    "Permission is needed to walk on the track between the lake and the hut. <a href='#x'>Close</a>",
    "With your consent we track the courier and tell you when your parcel is near. <button>Allow</button>",
    "You cannot sign in because cookies are blocked in your browser. <button>Learn more</button>",
]


@browser
@pytest.mark.parametrize("words", TRAPS)
def test_other_words_about_cookies_stay(tmp_path, words):
    doc = _look(tmp_path, f"{MAIN}<div style='position:fixed;bottom:0'>{words}</div>")
    assert doc["notices"] == 0 and len(_said(doc)) >= 3


@browser
@pytest.mark.parametrize(
    "row",
    [
        "<button>Settings</button> <button>More</button>",
        "<a href='#'>Performance</a> <a href='#'>Marketing</a>",
        "<a href='/t'>Terms</a> <a href='/p'>Privacy</a>",
    ],
)
def test_a_row_of_buttons_beside_the_strip_stays(tmp_path, row):
    """Short words that a notice uses, too, are the page's own where the strip has its answer already."""
    doc = _look(tmp_path, f"{MAIN}<div style='position:fixed;bottom:0'><div>{BAR}</div><div>{row}</div></div>")
    assert doc["notices"] == 1 and len(_said(doc)) == 3 and not _has(doc, "We use cookies")


@browser
def test_a_notice_is_not_cut_in_two(tmp_path):
    """Its words do not go while its buttons stay."""
    parts = "<h3>Hungry?</h3><div>We use cookies on this site. <button>OK</button></div><button>Accept all</button>"
    doc = _look(tmp_path, f"{MAIN}<div style='position:fixed;bottom:0'>{parts}</div>")
    assert doc["notices"] == 0 and doc["notice_left"] and _has(doc, "We use cookies")


@browser
@pytest.mark.parametrize("style", ["", "position:fixed;bottom:0"])
def test_a_foot_with_the_links_of_the_page_stays(tmp_path, style):
    links = "<a href='/p'>Privacy policy</a> <a href='/l'>Legal notice</a>"
    doc = _look(tmp_path, f"{MAIN}<footer style='{style}'><div>{BAR} {links}</div></footer>")
    assert doc["notices"] == 0 and doc["notice_left"] and _has(doc, "Legal notice")


@browser
def test_the_links_in_the_foot_of_a_page_stay(tmp_path):
    line = "This site uses cookies. <a href='/privacy'>Privacy</a> <a href='/terms'>Terms of sale</a> <button>Cookie settings</button>"
    doc = _look(tmp_path, f"{MAIN}<footer><div>{line}</div><p>Harbour Boots</p></footer>")
    assert doc["notices"] == 0 and doc["notice_left"] and _has(doc, "Terms of sale")


@browser
@pytest.mark.parametrize(
    "notice",
    [
        "Diese Webseite nutzt Website-Tracking-Technologien von Dritten. Ich kann meine Einwilligung jederzeit widerrufen. <button>Ablehnen</button> <button>Alles akzeptieren</button>",
        "We use cookies to remember your favourite recipes. <button>Accept all</button> <button>Reject all</button>",
        "Accept cookies and read for free, or subscribe for €3 a month. <button>Accept</button> <button>Subscribe</button>",
        "Nous respectons votre vie privée et mesurons l'audience. <button>Tout accepter</button> <button>Tout refuser</button>",
        "نحن نقدر خصوصيتك. <button>أوافق</button> <button>رفض</button>",
        "Is it OK if we use cookies? <button>Yes</button> <button>No</button>",
        "Utilitzem galetes per millorar el web. <button>D'acord</button>",
        "Cookies help us count readers. <a href='#y'>OK</a>",
        "<h3>Hungry?</h3><div><p>We use cookies.</p><a href='/c'>Learn more</a></div><button>Got it</button>",
        "<form><input type=hidden name=matches>We use cookies.<button>Accept</button></form>",
    ],
)
def test_no_notice_stays_in_silence(tmp_path, notice):
    doc = _look(tmp_path, f"{MAIN}<div style='position:fixed;bottom:0'>{notice}</div>")
    assert _has(doc, "Boots for wet days") and (doc["notice_left"] or doc["notices"] == 1 and len(_said(doc)) == 2)


@browser
def test_a_notice_in_a_very_long_page_does_not_hold_it_up(tmp_path):
    long = "<div>" * 12 + "<p>The harbour wall keeps the water out for six hours.</p>" * 6000
    doc = _look(tmp_path, f"{long}<div class='cookie-banner'>{BAR}</div>")
    assert doc["notices"] == 1 and _has(doc, "harbour wall")
    deep = "<div>" * 1500 + "We use cookies <button>OK</button>" + "</div>" * 1500
    assert _has(_look(tmp_path, MAIN + deep, fresh=True), "Boots for wet days")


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
def test_a_page_whose_window_scrolls_is_whole(tmp_path):
    style = "<style>body{margin:0;height:100vh;overflow:auto}</style>"
    doc = _look(tmp_path, style + MAIN + "<div style='height:3000px'></div><p>The end of the page.</p>")
    assert not doc["cut_off"] and _has(doc, "The end of the page.")


@browser
def test_a_small_box_that_scrolls_is_not_the_page(tmp_path):
    side = "<div style='height:100vh;width:260px;overflow:auto'><p>Men</p><div style='height:3000px'></div></div>"
    code = "<pre style='height:400px;overflow:auto'>one<div style='height:3000px'></div></pre>"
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
@pytest.mark.parametrize(("part", "taken"), [("first", 19), ("second", 15), ("third", 12)])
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
