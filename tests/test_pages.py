"""A real page shown when it is named (rushes.pages): opening, keeping, cutting and moving it."""

import io
import json
import sys

import pytest
from PIL import Image, ImageChops, ImageDraw

from rushes import cards as C
from rushes import pages as P
from rushes.contract import RushesError

from .page_site import ARTICLE, Site, resolver

KEY = "Low water is at half past four"
BAND = (0.1, 0.79, 0.8, 0.13)


def _browser() -> bool:  # asked in a process of its own: this one must not load the browser's library (tests/test_cards.py)
    return sys.platform.startswith("linux") and bool(C.browser_info().get("chromium_exists"))


browser = pytest.mark.skipif(not _browser(), reason="needs the browser of rushes[cards], on Linux")


@pytest.mark.parametrize(
    ("raw", "word"),
    [
        ("http://ann:pw@example.org/", "sign-in"),
        ("https://example.org/?access_token=abc", "sign-in or a key"),
        ("https://example.org/?X-Amz-Signature=abc", "sign-in or a key"),
        ("http://localhost/", "private network"),
        ("http://printer.local/", "private network"),
        ("http://10.0.0.8/", "private network"),
        ("http://2130706433/", "private network"),
        ("http://[::1]/", "private network"),
        ("https://example.org:8443/", "usual ports"),
        ("ftp://example.org/", "not the address"),
        ("file:///etc/hosts", "not the address"),
        ("tides of the bay", "not the address"),
        ("", "not the address"),
    ],
)
def test_addresses_that_are_refused(raw, word):
    with pytest.raises(P.PageError, match=word):
        P.address_of(raw)


def test_an_address_is_kept_as_it_is_opened():
    assert P.address_of(" example.org/a?id=3&" + "utm" + "_source=mail#top ") == "https://example.org/a?id=3"
    assert P.address_of("http://example.org") == "http://example.org/"


def _private(host, port, **_):
    return [(2, 1, 6, "", ("192.168.1.4", port))]


def _site(status=200, kind="text/html", body=b"<p>x</p>", **more):
    return Site({ARTICLE: (status, {"content-type": f"{kind}; charset=utf-8", **more}, body)})


@pytest.mark.parametrize(
    ("site", "resolve", "word"),
    [
        (_site(401), resolver, "asks for a sign-in"),
        (_site(403), resolver, "does not let Rushes"),
        (_site(404), resolver, "no page at this address"),
        (_site(500), resolver, "answers with an error"),
        (_site(kind="application/pdf"), resolver, "a file, not a page"),
        (_site(body=b" "), resolver, "empty"),
        (_site(302, location="http://10.0.0.1/"), resolver, "private network"),
        (_site(302, location=ARTICLE), resolver, "in circles"),
        (_site(body=b"x" * (C.MAX_RESPONSE_BYTES + 1)), resolver, "too large"),
        (_site(302, location="/in?access_token=x"), resolver, "sign-in or a key"),
        (_site(**{"content-encoding": "gzip"}), resolver, "a form Rushes does not read"),
        (_site(), _private, "private network"),
    ],
)
def test_a_page_that_cannot_be_read_gives_one_sentence_and_a_way(tmp_path, monkeypatch, site, resolve, word):
    monkeypatch.setattr(P, "reachable", lambda: {"ok": True})
    with pytest.raises(P.PageError, match=word) as e:
        P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolve)
    assert e.value.message.count(".") == 1 or e.value.message.endswith(".")
    assert "screenshot of your own" in e.value.fix and not list((tmp_path / P.KEPT).glob("*"))


def test_another_system_says_so_and_takes_a_screenshot(tmp_path, monkeypatch):
    monkeypatch.setattr(P.sys, "platform", "win32")
    with pytest.raises(P.PageError, match="on Linux only") as e:
        P.look(tmp_path, ARTICLE)
    assert "screenshot of your own" in e.value.fix
    doc = P.own(tmp_path, _screenshot(), address="example.org/tides")
    shot = P.take_shot(tmp_path, doc["id"], (1280, 720), area=[100, 100, 640, 360])
    assert (shot["kind"], shot["address"], shot["line"]) == ("screenshot", "https://example.org/tides", None)
    assert P.shots(tmp_path) == {shot["file"]: shot}


def _screenshot(size=(2000, 1500)) -> bytes:
    im = Image.new("RGB", size, "white")
    ImageDraw.Draw(im).rectangle((200, 200, 900, 260), fill="black")
    im.save(out := io.BytesIO(), "PNG")
    return out.getvalue()


@pytest.mark.parametrize("data", [b"no picture", b"", b"<svg xmlns='http://www.w3.org/2000/svg'/>"])
def test_a_file_that_is_no_picture_is_refused(tmp_path, data):
    with pytest.raises(P.PageError, match="not a picture"):
        P.own(tmp_path, data)


def test_a_small_screenshot_says_that_it_is_not_sharp(tmp_path):
    doc = P.own(tmp_path, _screenshot((800, 600)))
    assert P.take_shot(tmp_path, doc["id"], (1920, 1080))["sharp"] is False


# ------------------------------------------------------------------------------------------------- with a real browser
@browser
def test_the_real_page_dark_or_light_without_its_cookie_notice(tmp_path):
    seen = {}
    for look in P.LOOKS:
        doc = P.look(tmp_path, ARTICLE, look=look, fetcher=Site(), resolver=resolver)
        assert doc["title"] == "Tides of the bay" and doc["address"] == ARTICLE and doc["notices"] == 1
        assert KEY + "." in [x["text"] for x in doc["lines"]] and not any("cookies" in x["text"] for x in doc["lines"])
        with Image.open(tmp_path / P.KEPT / doc["id"] / "page.jpg") as im:
            seen[look] = im.convert("RGB").getpixel((5, im.height - 5))
    assert max(seen["dark"]) < 60 and min(seen["light"]) > 240  # and no red of the notice at the lower edge


@browser
def test_a_page_named_like_a_notice_keeps_its_own_text(tmp_path):
    body = b"<html><body class='cookie-page'><main id='consent-guide'><h1>What a cookie is</h1><p>Accept that a cookie is a small file.</p></main></body></html>"
    doc = P.look(tmp_path, ARTICLE, fetcher=_site(body=body), resolver=resolver)
    assert doc["notices"] == 0 and "What a cookie is" in [x["text"] for x in doc["lines"]]


@browser
@pytest.mark.parametrize("size", [(1920, 1080), (3840, 2160), (1080, 1920)])
def test_a_shot_is_sharp_and_fetches_nothing(tmp_path, size, monkeypatch):
    doc = P.look(tmp_path, ARTICLE, look="light", size=size, fetcher=Site(), resolver=resolver)
    monkeypatch.setattr(C, "_fetch_once", lambda *a, **k: pytest.fail("the network was asked"))
    monkeypatch.setattr(C, "_resolve_with_deadline", lambda *a, **k: pytest.fail("a name was looked up"))
    line = P.find_line(doc, "low water is at half past")
    shot = P.take_shot(tmp_path, doc["id"], size, line=line)
    assert shot["sharp"] and shot["area"][2] >= size[0] * 0.98
    assert (shot["address"], shot["day"], shot["line"]["text"]) == (ARTICLE, doc["day"], doc["lines"][line]["text"])
    beside = json.loads((tmp_path / P.FOLDER / (shot["file"] + ".json")).read_text())
    assert beside["address"] == ARTICLE and beside["day"] == doc["day"]
    with Image.open(tmp_path / P.FOLDER / shot["file"]) as im:
        assert im.size == (shot["width"], shot["height"])
        x, y, w, h = shot["line"]["box"]
        ink = im.convert("L").crop((int(x), int(y), int(x + w), int(y + h)))
        assert ink.getextrema()[0] < 60  # the letters are where the line says
        ground = im.convert("L").crop((int(x), int(y - h * 0.4), int(x + w), int(y - h * 0.1)))
        assert ground.getextrema()[0] > 200


@browser
def test_a_piece_that_is_refused_is_left_out_and_the_page_stays(tmp_path):
    body = (
        b"<html><body><h1>Harbour lights</h1><img src='http://10.0.0.1/x.png'><p>Twelve lamps burn all night.</p></body></html>"
    )
    site = _site(body=body)
    doc = P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver)
    assert doc["missing"] == 1 and [x["text"] for x in doc["lines"]] == ["Harbour lights", "Twelve lamps burn all night."]
    assert site.asked == [ARTICLE]


@browser
@pytest.mark.parametrize(
    ("body", "word"),
    [
        (
            b"<html><body><div id=app></div><script>document.body.textContent = 'made by a program'</script></body></html>",
            "empty",
        ),
        (b"<html><body><h1>Welcome</h1><form><input type=password></form></body></html>", "sign-in"),
    ],
)
def test_a_page_with_nothing_to_show(tmp_path, body, word):
    with pytest.raises(P.PageError, match=word):
        P.look(tmp_path, ARTICLE, fetcher=_site(body=body), resolver=resolver)


@browser
def test_a_page_that_moved_is_drawn_from_where_it_is(tmp_path):
    new = "https://notes.example.org/bay/tides"
    site = Site()
    site.pages[new] = site.pages[ARTICLE]
    site.pages[ARTICLE] = (301, {"location": "/bay/tides", "content-type": "text/html"}, b"")
    doc = P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver)
    assert doc["address"] == ARTICLE and doc["landed"] == new and site.asked.count(new) == 1
    asked = len(site.asked)
    assert P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver) == doc and len(site.asked) == asked  # kept today
    P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver, fresh=True)
    assert len(site.asked) > asked


# ------------------------------------------------------------------------------------------------------ in the video
def _shot(tmp_path, look="light", line=(1300, 1000, 900, 80)):
    ground, ink = ("white", "black") if look == "light" else ((16, 20, 24), (235, 235, 235))
    im = Image.new("RGB", (3200, 1800), ground)
    draw = ImageDraw.Draw(im)
    x, y, w, h = line
    for k in range(9):
        draw.rectangle((x + k * w / 9, y + h * 0.2, x + k * w / 9 + w / 14, y + h * 0.8), fill=ink)
    im.save(path := tmp_path / "page-x-00000000.png")
    area = [min(max(0, x + w / 2 - 800), 1600), min(max(0, y + h / 2 - 450), 900), 1600.0, 900.0]
    return path, {"width": 3200, "height": 1800, "area": area, "line": {"text": "x", "box": list(line)}}


@pytest.mark.parametrize("line", [(1300, 1000, 900, 80), (100, 1700, 900, 80), (2200, 10, 900, 60)])
@pytest.mark.parametrize("out", [(640, 360), (360, 640), (480, 480)])
def test_the_move_is_calm_and_ends_clear_of_the_captions(tmp_path, line, out):
    _, shot = _shot(tmp_path, line=line)
    if out[0] <= out[1]:
        x = line[0] + line[2] / 2
        w = 1800 * out[0] / out[1] * 0.6
        shot["area"] = [min(max(0, x - w / 2), 3200 - w), shot["area"][1], w, w * out[1] / out[0]]
        shot["line"]["box"][2] = min(line[2], w * 0.8)
        shot["line"]["box"][0] = shot["area"][0] + w * 0.1
    how = P.plan(shot, 180, 30, out, BAND)
    settled, box = how["focus"]["settled"][0], how["page"]["line"]
    assert settled["clear_of_band"] and box[1] + box[3] <= BAND[1] and box[2] > 0.2 and box[0] >= 0 and box[0] + box[2] <= 1
    scale, cx, cy = P.sample(P.F.segments(how["focus"]["moves"]), 180)
    still = how["page"]["still"]
    assert still < 120 and len(set(zip(scale[still:], cx[still:], cy[still:]))) == 1  # it comes to rest
    # sideways, up and down and closer, all at once, in frame widths a second: a fixed number, whatever the module says
    move = [P.F._peak(g, 30) for g in P.F.segments(how["focus"]["moves"]) if g.f1 <= still]
    assert P.SPEED <= 0.6 and all(v <= 0.6 for v in move)


@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920), (1080, 1080)])
def test_every_choice_stays_sharp_and_its_line_clear(tmp_path, size, monkeypatch):
    """Lines low and high on short and long pages, small and whole parts: never closer than drawn, never under captions."""
    import random

    seen = []
    monkeypatch.setattr(P, "_again", lambda doc, folder, image, scale, clip, line: _blank(image, scale, clip, seen))
    rng = random.Random(4)
    for k in range(60):
        w, h = P.window_of(size)[0], rng.choice([P.window_of(size)[1], 2400, 9000])
        lw = rng.uniform(40, w * 0.8)
        line = [rng.uniform(0, w - lw), rng.choice([2, rng.uniform(0, h - 30), h - 26]), lw, 22.0]
        doc = {"id": f"{k:016x}", "kind": "page", "address": ARTICLE, "landed": ARTICLE, "day": "2026-01-01", "look": "dark", "title": "x",
               "width": w, "height": h, "window": [w, 720], "lines": [{"text": "x", "box": line}], "notices": 0, "missing": 0}  # fmt: skip
        monkeypatch.setattr(P, "need", lambda take, key, doc=doc: doc)
        area = rng.choice([None, P.area_of(doc, size, area=[line[0], line[1] - rng.uniform(0, 400), w, 100])])
        if area and not (
            area[0] <= line[0] and line[0] + lw <= area[0] + area[2] and area[1] <= line[1] and line[1] + 22 <= area[1] + area[3]
        ):
            area = None
        shot = P.take_shot(tmp_path, doc["id"], size, line=0, area=area)
        for band in (BAND, None, (0.1, 0.02, 0.8, 0.15)):
            how = P.plan(shot, 150, 30, size, band)
            rows, box = P.F.usable_rows(band), how["page"]["line"]
            assert how["page"]["end"][2] >= size[0] * 0.98 and how["page"]["end"][2] >= shot["area"][2] * 0.99
            assert how["focus"]["settled"][0]["clear_of_band"] and rows[0] - 1e-3 <= box[1] and box[1] + box[3] <= rows[1] + 1e-3
            assert box[2] == pytest.approx(shot["line"]["box"][2] / how["page"]["end"][2], abs=2e-3)  # all of the line shows


def _blank(image, scale, clip, seen):
    Image.new("L", (round(clip["width"] * scale), round(clip["height"] * scale))).save(image, "PNG", compress_level=1)


def test_a_short_shot_opens_on_the_part(tmp_path):
    _, shot = _shot(tmp_path)
    how = P.plan(shot, 40, 30, (640, 360), BAND)
    assert how["page"]["still"] == 0 and how["focus"]["settled"][0]["scale"] > 1.2


@pytest.mark.parametrize("look", P.LOOKS)
def test_the_marker_stays_on_the_line(tmp_path, look):
    path, shot = _shot(tmp_path, look)
    how = P.plan(shot, 150, 30, (640, 360), BAND)
    got = [Image.frombytes("RGB", (640, 360), f) for f in P.frames(path, how, 150, (640, 360))]
    assert len(got) == 150
    begin = how["page"]["mark"][0]
    changed = ImageChops.difference(got[begin - 1], got[-1]).getbbox()
    x, y, w, h = (v * s for v, s in zip(how["page"]["line"], (640, 360, 640, 360)))
    assert (
        changed[0] >= x - h * 0.4
        and changed[1] >= y - h * 0.3
        and changed[2] <= x + w + h * 0.4 + 1
        and changed[3] <= y + h * 1.3 + 1
    )
    assert changed[2] - changed[0] > w * 0.9
    widths = [(ImageChops.difference(got[begin - 1], f).getbbox() or (0, 0, 0, 0))[2] for f in got[begin:]]
    assert widths == sorted(widths)  # it is drawn from left to right and stays
    letter, ground = (int(x + w / 60), int(y + h / 2)), (int(x + w / 11), int(y + h / 2))
    light = [got[-1].convert("L").getpixel(p) for p in (letter, ground)]
    assert abs(light[0] - light[1]) > 100  # what is marked is still easy to read


def test_without_a_line_nothing_is_marked(tmp_path):
    path, shot = _shot(tmp_path)
    how = P.plan(shot | {"line": None}, 90, 30, (640, 360), None)
    last = list(P.frames(path, how, 90, (640, 360)))
    assert how["page"]["mark"] is None and last[-1] == last[how["page"]["still"]]


@pytest.mark.parametrize("out", [(640, 360), (180, 320), (240, 240)])
@pytest.mark.parametrize("band", [None, BAND, (0.1, 0.02, 0.8, 0.15)])
def test_only_the_chosen_pixels_show_throughout_the_move(tmp_path, out, band):
    for count in (60, 180):
        w, h = (v * 6 // 5 for v in out)
        x, y = (1920 - w) // 2, (1080 - h) // 2
        im = Image.new("RGB", (1920, 1080), "red")
        im.paste("white", (x, y, x + w, y + h))
        im.paste("black", (950, 530, 970, 550))
        im.save(data := io.BytesIO(), "PNG")
        doc = P.own(tmp_path, data.getvalue())
        shot = P.take_shot(tmp_path, doc["id"], out, area=[x, y, w, h])
        how = P.plan(shot, count, 30, out, band)
        for raw in P.frames(tmp_path / P.FOLDER / shot["file"], how, count, out):
            red, green, _ = Image.frombytes("RGB", out, raw).split()
            assert not ImageChops.difference(red, green).getbbox()
        assert green.getextrema() == (0, 255)


def test_the_whole_selection_fits_during_the_move(tmp_path):
    doc = P.own(tmp_path, _screenshot((1920, 1080)))
    out = (640, 360)
    for area in ([560, 140, 800, 800], [0, 0, 800, 600], [1320, 280, 600, 800], [10.2, 33.6, 1000, 800]):
        shot = P.take_shot(tmp_path, doc["id"], out, area=area)
        x, y, w, h = shot["area"]
        assert shot["sharp"]
        for band in (None, BAND, (0.1, 0.02, 0.8, 0.15)):
            how = P.plan(shot, 60, 30, out, band)
            vx, vy, vw, vh = how["page"]["view"]
            top, bottom = P.F.usable_rows(band)
            for scale, cx, cy in zip(*P.sample(P.F.segments(how["focus"]["moves"]), 60)):
                left = vx + (cx - 0.5 / scale) * vw
                right = left + vw / scale
                above = vy + (cy + (top - 0.5) / scale) * vh
                below = above + (bottom - top) * vh / scale
                assert left - 1e-8 <= x and x + w <= right + 1e-8
                assert above - 1e-8 <= y and y + h <= below + 1e-8


def test_a_page_needs_at_least_one_row_clear_of_the_captions():
    shot = {"width": 800, "height": 600, "area": [0, 0, 800, 600]}
    with pytest.raises(P.PageError, match="The captions leave no room for the page."):
        P.plan(shot, 60, 30, (640, 360), (0, 0, 1, 1))


def test_a_selection_without_a_whole_pixel_changes_nothing(tmp_path):
    doc = P.own(tmp_path, _screenshot())
    for area in ([10.1, 50, 0.8, 400], [2500, 10, 500, 500]):
        with pytest.raises(RushesError, match="Choose"):
            P.take_shot(tmp_path, doc["id"], (640, 360), area=area)
        assert not P.shots(tmp_path)


def test_a_line_is_found_by_its_words():
    doc = {"lines": [{"text": t} for t in ("Prices", "Prices from May", "Low water, 4:30")]}
    assert P.find_line(doc, "low water") == 2 and P.find_line(doc, "prices") == 0
    with pytest.raises(RushesError, match="no line"):
        P.find_line(doc, "high water")


def test_only_shots_are_found_in_the_folder(tmp_path):
    (tmp_path / P.FOLDER).mkdir()
    (tmp_path / P.FOLDER / "page-x-00000000.png").write_bytes(b"x")
    assert P.shots(tmp_path) == {} and P.file_of(tmp_path, "../secret.png") is None and P.kept(tmp_path, "../../x") is None


def test_what_is_kept_is_no_run_of_the_project(tmp_path):
    from rushes.projects import list_projects

    P.take_shot(tmp_path, P.own(tmp_path, _screenshot())["id"], (1920, 1080))
    assert list_projects(tmp_path) == []


def test_a_part_stays_on_the_page_and_is_never_too_small():
    # the page in the studio moves the part the same way: ui/tests/unit/storyboard.test.ts has the same numbers
    doc = {"width": 1280, "height": 5000, "lines": []}
    assert P.area_of(doc, (1920, 1080), area=[1200, 4900, 10, 10]) == [768, 4712, 512, 288]
    assert P.area_of(doc, (1920, 1080), area=[-50, -50, 5000, 100]) == [0, 0, 1280, 720]
    for bad in ([1, 2, 3], [0, 0, 0, 0], [0, 0, float("nan"), 5]):
        with pytest.raises(RushesError):
            P.area_of(doc, (1920, 1080), area=bad)


# ------------------------------------------------------------------------------------- faults found by trying to break it
def _look(tmp_path, body, **more):
    return P.look(
        tmp_path,
        ARTICLE,
        look="light",
        fetcher=_site(body=f"<html><body>{body}</body></html>".encode()),
        resolver=resolver,
        **more,
    )


def _said(doc):
    return [x["text"] for x in doc["lines"]]


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<div class='cookie-recipe'><h2>Cookie recipe</h2><p>Bake them. Allow the cookies to cool.</p></div>",
        "<div style='position:sticky;top:0'>Crumb and Co Cookies Cakes</div><p>Our shop.</p>",
        "<div class='has-cookie-banner'><p>The page itself.</p></div>",
    ],
)
def test_what_only_speaks_of_cookies_stays(tmp_path, body):
    doc = _look(tmp_path, body)
    assert doc["notices"] == 0 and len(_said(doc)) == body.count("<p>") + body.count("<h2>") + ("sticky" in body)


@browser
def test_only_the_notice_goes_and_the_dark_layer_with_it(tmp_path):
    banner = "<div class='cookie-banner'><p>We use cookies.</p><button>Accept</button></div>"
    layer = "<div style='position:fixed;inset:0;background:rgba(0,0,0,.8)'></div>"
    doc = _look(tmp_path, f"<div class='has-cookie-banner'><p>The page itself.</p>{banner}</div>{layer}")
    assert _said(doc) == ["The page itself."] and doc["notices"] == 1
    with Image.open(tmp_path / P.KEPT / doc["id"] / "page.jpg") as im:
        assert min(im.convert("RGB").getpixel((im.width - 5, im.height - 5))) > 240


@browser
def test_text_nobody_can_see_is_no_line(tmp_path):
    shut = "<div style='max-height:0;overflow:hidden'><p>Hidden answer one two.</p></div>"
    skip = "<a style='position:absolute;width:1px;height:1px;overflow:hidden'>Skip to content</a>"
    scrolled = "<div style='height:30px;overflow:auto'><p style='margin:0;height:30px'>First row.</p><p style='margin:0'>Row below.</p></div>"
    assert _said(_look(tmp_path, f"<h1>Tide</h1>{skip}{shut}<p>Seen below here.</p>{scrolled}")) == [
        "Tide",
        "Seen below here.",
        "First row.",
    ]


@browser
def test_lines_of_other_scripts_and_inside_words(tmp_path):
    long = "潮の満ち引きは月の引力によって起こる現象である。" * 8
    doc = _look(
        tmp_path,
        f"<p dir=rtl>שלום עולם טוב</p><p>H<sub>2</sub>O and re<b>al</b>ly <i>good</i> tea</p><p style='width:400px'>{long}</p>",
    )
    said = _said(doc)
    assert said[0] == "שלום עולם טוב" and P.find_line(doc, "שלום עולם") == 0
    assert said[1] == "H2O and really good tea"
    assert "".join(said[2:]) == long and len(said) > 5
    assert all(x["box"][2] <= 420 and x["box"][3] < 40 for x in doc["lines"][2:])


@browser
def test_a_page_opened_again_gives_a_shot_of_the_new_page(tmp_path):
    old = _look(tmp_path, "<h1>Coins</h1><p>Ten coins today</p>")
    a = P.take_shot(tmp_path, old["id"], (1280, 720), line=1)
    new = _look(tmp_path, "<h1>Coins</h1><p>Six coins today</p>", fresh=True)
    b = P.take_shot(tmp_path, new["id"], (1280, 720), line=1)
    assert a["file"] != b["file"] and b["line"]["text"] == "Six coins today" and len(P.shots(tmp_path)) == 2


@browser
def test_slow_pictures_do_not_lose_the_page(tmp_path):
    import time

    page = _site(
        body=b"<html><body><h1>Quick words</h1>" + b"".join(b"<img src='/%d.png'>" % k for k in range(6)) + b"</body></html>"
    )

    def slow(url, **given):
        if url.endswith(".png"):
            time.sleep(max(0, given["deadline"] - time.monotonic()))
            raise RuntimeError("request wall-clock deadline exceeded")
        return page(url, **given)

    begun = time.monotonic()
    doc = P.look(tmp_path, ARTICLE, fetcher=slow, resolver=resolver)
    assert _said(doc) == ["Quick words"] and doc["missing"] == 6 and time.monotonic() - begun < 25


@browser
def test_a_page_that_forwards_at_once_is_followed(tmp_path):
    site = _site(body=b"<html><head><meta http-equiv='refresh' content='0; url=/other'></head><body>x</body></html>")
    site.pages["https://notes.example.org/other"] = (
        200,
        {"content-type": "text/html"},
        b"<html><body><h1>Here it is</h1></body></html>",
    )
    doc = P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver)
    assert _said(doc) == ["Here it is"] and doc["landed"].endswith("/other")
    site.pages[ARTICLE] = (200, {"content-type": "text/html"}, b"<meta http-equiv=refresh content='0;url=http://10.0.0.1/'>")
    with pytest.raises(P.PageError, match="private network"):
        P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver, fresh=True)


@pytest.mark.parametrize(
    "key",
    [
        "api-key",
        "access-key",
        "access_key",
        "accesskey",
        "private_key",
        "subscription-key",
        "AWSAccessKeyId",
        "ticket",
        "pass",
        "code",
        "sid",
    ],
)
def test_every_spelling_of_a_key_is_refused(key):
    for address in (f"https://example.org/a?{key}=x1", f"https://example.org/a;{key}=x1"):
        with pytest.raises(P.PageError, match="sign-in or a key"):
            P.address_of(address)


@pytest.mark.parametrize(
    "address", ["https://example.org/keyboards?q=monkey&page=2", "https://example.org/a?design=x&author=ann"]
)
def test_words_that_look_like_a_key_are_none(address):
    assert P.address_of(address) == address


@pytest.mark.parametrize(
    "beside", ['{"schema":"rushes.page/1","area":[0,0,1,1],"width":10,"height":10}', "[]", '{"schema":"rushes.page/1"}']
)
def test_a_damaged_shot_is_left_alone(tmp_path, beside):
    (tmp_path / P.FOLDER).mkdir()
    (tmp_path / P.FOLDER / "page-x-00000000.png").write_bytes(_screenshot())
    (tmp_path / P.FOLDER / "page-x-00000000.png.json").write_text(beside)
    assert P.shots(tmp_path) == {}


@pytest.mark.parametrize("damage", ["own.png", "look.json", "{}", "[]"])
def test_a_damaged_page_is_not_used(tmp_path, damage):
    doc = P.own(tmp_path, _screenshot())
    folder = tmp_path / P.KEPT / doc["id"]
    (folder / "look.json").write_text(damage) if damage[0] in "{[" else (folder / damage).unlink()
    with pytest.raises(P.PageError, match="not kept any more"):
        P.take_shot(tmp_path, doc["id"], (1280, 720))
    assert P.take_shot(tmp_path, P.own(tmp_path, _screenshot())["id"], (1280, 720))  # given again, it is whole again


@browser
@pytest.mark.parametrize("change", [{"kind": "film"}, {"kind": ""}, {"look": "purple"}])
def test_a_kept_page_of_an_unknown_kind_is_not_used(tmp_path, change):
    """A project from a later Rushes, or a damaged one, gives one sentence."""
    doc = P.own(tmp_path, _screenshot())
    folder = tmp_path / P.KEPT / doc["id"]
    at = folder / "look.json"
    at.write_text(json.dumps(json.loads(at.read_text(encoding="utf-8")) | change), encoding="utf-8")
    (folder / "sent.json").write_text("{}")  # what a page has and a screenshot has not
    assert P.kept(tmp_path, doc["id"]) is None
    with pytest.raises(P.PageError, match="not kept any more"):
        P.take_shot(tmp_path, doc["id"], (1920, 1080))


def test_a_page_without_what_was_sent_is_opened_again(tmp_path):
    doc = _look(tmp_path, "<h1>Tide</h1>")
    (tmp_path / P.KEPT / doc["id"] / "sent.json").unlink()
    assert P.take_shot(tmp_path, _look(tmp_path, "<h1>Tide</h1>")["id"], (1280, 720), line=0)


def test_screenshots_of_every_kind(tmp_path):
    with pytest.raises(P.PageError, match="usable size"):
        P.own(tmp_path, _screenshot((300, 70_000)))
    with pytest.raises(P.PageError, match="no picture"):
        P.own(tmp_path, tmp_path / "none.png")
    assert not list((tmp_path / P.KEPT).glob(".*.new"))
    deep = Image.new("I;16", (400, 300), 0x8000)
    deep.save(out := io.BytesIO(), "PNG")
    doc = P.own(tmp_path, out.getvalue())
    with Image.open(tmp_path / P.KEPT / doc["id"] / "own.png") as im:
        assert abs(im.getpixel((9, 9))[0] - 128) < 3
    assert P.own(tmp_path, out.getvalue(), look="light")["look"] == "light"


@browser
@pytest.mark.parametrize(
    ("body", "word"),
    [
        ("<noscript>You need to enable JavaScript to run this app.</noscript>", "stays empty"),
        ("<h1>Just a moment...</h1><p>Checking your browser before you go on.</p>", "does not let"),
        ("<h1>Sign in</h1><form><input type=email><button>Next</button></form>", "sign-in"),
    ],
)
def test_a_page_that_only_stands_in_the_way(tmp_path, body, word):
    with pytest.raises(P.PageError, match=word):
        _look(tmp_path, body)


@browser
def test_a_list_named_cookies_stays_and_a_notice_with_a_heading_goes(tmp_path):
    aside = "<p>Shop</p><aside class='cookie-recipes'>Cookies with nuts. <button>Accept</button> <button>OK</button></aside>"
    assert _look(tmp_path, aside)["notices"] == 0
    layer = "<p>Shop</p><div style='position:fixed;inset:0;background:#fff'><h1>Your privacy</h1>We use cookies.<button>Reject all</button></div>"
    doc = _look(tmp_path, layer, fresh=True)
    assert doc["notices"] == 1 and _said(doc) == ["Shop"]


def test_the_page_itself_counts_towards_the_limit(tmp_path):
    archive = P._Archive(tmp_path)
    archive.keep(ARTICLE, 200, {}, b"x" * 1000)
    budget = C._CardByteBudget(5000)
    for k in range(2):
        assert archive({"id": k, "url": ARTICLE}, root=tmp_path, budget=budget)["ok"]
    assert budget.total == 1000  # once


# ------------------------------------------------------------------------------------------------ the second round
@browser
def test_a_shell_that_holds_the_page_and_a_notice_keeps_the_page(tmp_path):
    shell = "<div style='position:fixed;inset:0;overflow:auto'><h2>Tides of the bay</h2><p>The water is out for six hours and comes in again.</p><p>Boats leave at noon and return in the evening light.</p>{}</div>"
    doc = _look(tmp_path, shell.format("<div class='cookie-banner'>We use cookies <button>Accept</button></div>"))
    assert doc["notices"] == 1 and _said(doc)[0] == "Tides of the bay" and len(_said(doc)) == 3
    shop = "<div style='position:sticky;top:0'><a>Cookies</a> <a>Accepted cards</a></div><p>Our shop.</p>"
    assert _look(tmp_path, shop, fresh=True)["notices"] == 0


@browser
def test_the_usual_buttons_of_a_notice_are_known(tmp_path):
    words = [
        "I agree",
        "I accept",
        "Yes, I agree",
        "Alle akzeptieren",
        "Annehmen",
        "Tout accepter",
        "Continue",
        "Essential cookies only",
        "OK",
        "Close",
        "Dismiss",
    ]
    # one page with all of them, each in a box of its own
    boxes = "".join(
        f"<div style='position:fixed;bottom:{k * 40}px'>We use cookies on this site <button>{w}</button></div>"
        for k, w in enumerate(words)
    )
    doc = _look(tmp_path, f"<p>The page.</p>{boxes}")
    assert doc["notices"] == len(words) and _said(doc) == ["The page."]


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<title>Blog index</title><h1>Blog index</h1><form><input type=text></form><p>All we wrote.</p>",
        "<h1>Design in the harbour</h1><form><input></form>",
        "<h1>Contact forms without JavaScript</h1><p>Two kilobytes are enough for a form that everybody can send, old or new.</p>",
        "<p>The harbour wall keeps the water out for six hours, and then lets it in again.</p><noscript>Please enable JavaScript to see the comments.</noscript>",
        "<h1>Just a moment</h1><p>The tide stands still between two breaths, the boats lie on their sides and wait for the sea to come back.</p>",
        "<!-- <meta http-equiv=refresh content='0;url=/other'> --><h1>Harbour lamps</h1>",
    ],
)
def test_a_short_page_is_still_a_page(tmp_path, body):
    assert _said(_look(tmp_path, body))


@browser
def test_boxes_side_by_side_are_not_one_word(tmp_path):
    box = "<span style='display:inline-block;width:60px'>Left</span><span style='display:inline-block'>Right</span>"
    assert " ".join(_said(_look(tmp_path, box))) == "Left Right"


def test_a_phrase_inside_a_line_without_spaces_is_found():
    doc = {"lines": [{"text": "潮汐は海の水位が変わる現象です。"}, {"text": "二行目"}]}
    assert P.find_line(doc, "海の水位") == 0


@browser
@pytest.mark.parametrize("damage", ["body", "sent", "look"])
def test_a_page_kept_in_pieces_is_opened_again(tmp_path, damage):
    folder = tmp_path / P.KEPT / _look(tmp_path, "<h1>Tide</h1>")["id"]
    if damage == "body":
        (folder / "000.body").unlink()
    elif damage == "sent":
        (folder / "sent.json").write_text("{}")
    else:
        doc = json.loads((folder / "look.json").read_text())
        del doc["window"]
        (folder / "look.json").write_text(json.dumps(doc))
    assert P.take_shot(tmp_path, _look(tmp_path, "<h1>Tide</h1>")["id"], (1280, 720), line=0)


def test_a_shot_in_a_video_of_another_shape_still_shows_its_line():
    shot = {"width": 1920, "height": 1080, "area": [0, 0, 1920, 1080], "line": {"text": "x", "box": [60, 500, 400, 30]}}
    how = P.plan(shot, 120, 30, (1080, 1920), BAND)
    assert how["page"]["line"][2] == pytest.approx(400 / how["page"]["end"][2], abs=2e-3)


# ------------------------------------------------------------------------------------------------- the third round
@browser
def test_a_notice_goes_whole_and_what_only_links_to_cookies_stays(tmp_path):
    policy = "We use cookies and similar means to improve this site, to see how it is used and to show what may interest you."
    group = "<div id='cookie-buttons'><button>Cookies Settings</button><button>Reject All</button><button>Accept All Cookies</button></div>"
    parted = f"<p>The page.</p><div id='low-bar' style='position:fixed;bottom:0'><p>{policy}</p>{group}</div>"
    doc = _look(tmp_path, parted)
    assert _said(doc) == ["The page."] and doc["notices"] == 1
    drawn = "<svg width=600 height=300><rect width=600 height=300 fill='#046'/></svg>"
    shell = f"<div style='position:fixed;inset:0'><h2>Tides of the bay</h2>{drawn}<div class='cookie-banner'>We use cookies <button>Accept</button></div></div>"
    assert _said(_look(tmp_path, shell, fresh=True)) == ["Tides of the bay"]
    shop = "<div style='position:sticky;top:0'><a>Cookies</a> <a>Cakes</a> <a>Essential oils</a></div>"
    contents = "<div style='position:sticky;top:0'>On this page <a>How we use cookies</a> <a>Strictly necessary cookies</a></div><p>Text.</p>"
    assert _look(tmp_path, shop + contents, fresh=True)["notices"] == 0


@browser
@pytest.mark.parametrize(
    ("headers", "body"),
    [
        ({"refresh": "0;url=/other?access_token=abc"}, b"<h1>Harbour lamps</h1>"),
        ({}, b"<meta http-equiv='&#114;efresh' content='0;url=/other?access_token=abc'><h1>Harbour lamps</h1>"),
        ({}, b"<meta content='4;url=/other?access_token=abc' http-equiv=refresh><h1>Harbour lamps</h1>"),
    ],
)
def test_no_page_leads_the_browser_on_by_itself(tmp_path, headers, body):
    site = _site(body=body, **headers)
    try:
        assert _said(P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver)) == ["Harbour lamps"]
    except P.PageError as e:
        assert "sign-in or a key" in e.message
    assert site.asked == [ARTICLE]


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<h1>Contact forms without JavaScript</h1><p>Two kilobytes.</p>",
        "<p>The water is out for six hours.</p><noscript>Please enable JavaScript to see the comments.</noscript>",
        "<h1>Just a moment</h1><p>The tide stands still between breaths.</p>",
    ],
)
def test_a_very_short_page_is_still_a_page(tmp_path, body):
    assert _said(_look(tmp_path, body))


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<div class='page cookie-banner-visible'><h1>Tides</h1><p>{0}</p>{1}</div>",
        "<div class='cookies-not-set'><p>{0}</p>{1}</div>",
        "<div style='position:fixed;inset:0;overflow:auto'><h2>Tides</h2><p>{0}</p><a>Cookie policy</a> {1}</div>",
        "<div class='cookie-policy'><h2>How we use cookies</h2><p>{0}</p><a>Reject cookies in the browser</a></div>{1}",
        "<div style='position:sticky;top:0'>On this page <a>How we use cookies</a> <a>Refuse cookies</a></div><p>{0}</p>{1}",
    ],
)
def test_the_box_around_the_page_is_never_the_notice(tmp_path, body):
    text = "The water is out for six hours and comes in again before the boats return in the evening."
    notice = "<div class='cookie-banner'>We use cookies to improve this site. <button>Accept</button></div>"
    doc = _look(tmp_path, body.format(text, notice))
    assert text in _said(doc) and doc["notices"] == 1 and "We use cookies to improve this site. Accept" not in _said(doc)


# --------------------------------------------------------------------------------- faults an independent review found
def test_a_screenshot_goes_without_an_address_that_was_refused(tmp_path):
    for address in ("http://192.168.1.4/", "https://example.org/?token=abc", "tides of the bay"):
        doc = P.own(tmp_path, _screenshot(), address=address)
        assert doc["address"] == "" and "address was not kept" in doc["note"] and doc["title"] == "Your screenshot"
        assert "192.168" not in (tmp_path / P.KEPT / doc["id"] / "look.json").read_text()
    assert P.own(tmp_path, _screenshot())["note"] == ""  # the same picture, and no address was given
    assert P.own(tmp_path, _screenshot(), address=ARTICLE)["note"] == ""


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<div class='cookie-policy'><h1>Cookie policy</h1><p>We use cookies to keep you signed in.</p><button>Accept all</button></div><footer>Bay Notes, 2026</footer>",
        "<div class='cookie-policy'><h2>Cookie policy</h2><p>We use cookies to keep you signed in.</p><button>Accept all</button></div><footer>Bay Notes, 2026</footer>",
        "<div class='cookie-policy'><p>We use cookies to keep you signed in.</p><button>Accept all</button></div><footer>Bay Notes, 2026</footer>",
        "<div class='cookie-policy'><p>We use cookies. {long}</p><button>Accept all</button></div><p>Written by the harbour office.</p>",
        "<div style='position:fixed;inset:0;overflow:auto'><h1>Cookie policy</h1><p>We use cookies to keep you signed in.</p><button>Accept all</button></div><p>Home</p>",
        "<div style='position:fixed;inset:0;overflow:auto'><p>We use cookies. {long}</p><button>Accept all</button></div><p>Home</p>",
        "<div style='position:sticky;top:0'><h1>How we use cookies</h1><p>We use cookies on this site.</p><button>Accept all</button></div><p>Home</p>",
    ],
)
def test_a_page_about_cookies_is_never_taken_for_its_notice(tmp_path, body):
    doc = _look(tmp_path, body.replace("{long}", "They keep the place where you stopped reading in the tide tables. " * 12))
    assert any("We use cookies" in x for x in _said(doc)) and doc["notices"] == 0
    assert doc["notice_left"]  # it cannot be told from a notice for sure, so the person is told


NOTICES = {
    "nl": ("Wij gebruiken cookies om deze site te verbeteren.", "Alles accepteren"),
    "no": ("Vi bruker informasjonskapsler for å gjøre siden bedre.", "Godta alle"),
    "pl": ("Używamy plików cookie, aby ulepszać tę stronę.", "Akceptuję"),
    "ja": ("当サイトではクッキーを使用しています。", "同意する"),
    "sv": ("Vi använder kakor för att förbättra sidan.", "Godkänn alla"),
    "da": ("Vi bruger cookies for at forbedre siden.", "Tillad alle"),
    "fi": ("Käytämme evästeitä sivuston parantamiseen.", "Hyväksy kaikki"),
    "cs": ("Používáme soubory cookie ke zlepšení stránek.", "Přijmout vše"),
    "pt": ("Usamos cookies para melhorar este site.", "Aceitar tudo"),
    "es": ("Usamos cookies para mejorar el sitio.", "Aceptar todo"),
    "it": ("Utilizziamo i cookie per migliorare il sito.", "Accetta tutti"),
    "tr": ("Bu sitede çerezleri kullanıyoruz.", "Tümünü kabul et"),
    "ru": ("Мы используем файлы cookie, чтобы улучшить сайт.", "Принять все"),
    "zh": ("本网站使用 Cookie 来改善体验。", "接受全部"),
    "ko": ("이 사이트는 쿠키를 사용합니다.", "모두 동의"),
}


@browser
@pytest.mark.parametrize("language", NOTICES)
def test_notices_in_other_languages_are_taken_off(tmp_path, language):
    text, button = NOTICES[language]
    doc = _look(tmp_path, f"<p>The page.</p><div style='position:fixed;bottom:0'><p>{text}</p><button>{button}</button></div>")
    assert _said(doc) == ["The page."] and doc["notices"] == 1 and not doc["notice_left"]


@browser
def test_a_sticky_notice_without_a_name_goes(tmp_path):
    bar = "<div style='position:sticky;bottom:0'>We use cookies on this site. <button>Accept</button></div>"
    doc = _look(tmp_path, f"<h1>Tide</h1><p>The page.</p>{bar}")
    assert _said(doc) == ["Tide", "The page."] and doc["notices"] == 1 and not doc["notice_left"]


@browser
@pytest.mark.parametrize(
    "notice",
    [
        "<div style='position:fixed;bottom:0'>Notum við cookies á þessum vef. <button>Samþykkja</button></div>",
        "<div>We use cookies on this site. <button>Accept all</button></div>",
        "<iframe title='Cookie consent' style='position:fixed;bottom:0;width:600px;height:200px'></iframe>",
        "<div style='position:fixed;bottom:0'><template shadowrootmode=open>We use cookies. <button>Accept</button></template></div>",
    ],
)
def test_a_notice_that_may_remain_is_said(tmp_path, notice):
    doc = _look(tmp_path, f"<h1>Tide</h1><p>The page.</p>{notice}")
    assert doc["notice_left"] and "The page." in _said(doc)


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<h1>Tide</h1><p>The page.</p>",
        "<div style='position:sticky;top:0'><a>Cookies</a> <a>Cakes</a> <button>Cart</button></div><h1>Crumb and Co</h1><p>All we bake.</p>",
        "<h1>What a cookie is</h1><p>We use cookies in this story.</p><p>Long after that the boats came home.</p><button>Subscribe</button>",
        "<h1>Tide</h1><p>The page.</p><footer><a>Cookie settings</a> <button>Contact</button></footer>",
    ],
)
def test_nothing_is_said_of_a_notice_where_there_is_none(tmp_path, body):
    doc = _look(tmp_path, body)
    assert doc["notices"] == 0 and not doc["notice_left"]


@pytest.mark.parametrize("way", ["path", "name", "link", "folder"])
def test_no_file_from_outside_is_drawn_into_a_shot(tmp_path, way):
    """A project somebody sent: what it calls the answer of a page is a file of this computer."""
    secret = tmp_path / "secret.txt"
    secret.write_text("a secret of this computer")
    key, take = "ab" * 8, tmp_path / "take"
    folder = take / P.KEPT / key
    folder.mkdir(parents=True)
    body = {"path": str(secret), "name": "../../../../secret.txt", "link": "000.body", "folder": "000.body"}[way]
    if way == "link":
        (folder / "000.body").symlink_to(secret)
    elif way == "folder":
        (folder / "000.body").write_text("x")
    doc = {"id": key, "kind": "page", "address": ARTICLE, "landed": ARTICLE, "day": "2026-01-01", "look": "dark", "title": "x", "width": 1280,
           "height": 720, "window": [1280, 720], "lines": [], "notices": 0, "missing": 0}  # fmt: skip
    (folder / "look.json").write_text(json.dumps(doc))
    (folder / "page.jpg").write_bytes(b"x")
    (folder / "sent.json").write_text(json.dumps({ARTICLE: {"status": 200, "headers": {}, "body": body}}))
    if way == "folder":
        (take / P.KEPT).rename(tmp_path / "elsewhere")
        (take / P.KEPT).symlink_to(tmp_path / "elsewhere")
    assert P.kept(take, key) is None
    with pytest.raises(P.PageError if way == "folder" else ValueError):
        P._refuse_links(take) if way == "folder" else P._Archive(folder, only=True)


def test_a_linked_screenshot_is_not_used(tmp_path):
    doc = P.own(tmp_path, _screenshot())
    folder = tmp_path / P.KEPT / doc["id"]
    (folder / "own.png").rename(tmp_path / "private.png")
    (folder / "own.png").symlink_to(tmp_path / "private.png")
    assert P.kept(tmp_path, doc["id"]) is None


def test_a_linked_folder_is_neither_written_nor_cleared(tmp_path):
    take, other = tmp_path / "take", tmp_path / "other"
    (take / "_rushes").mkdir(parents=True)
    for k in range(P.KEEP_LOOKS + 3):
        (other / f"mine-{k}").mkdir(parents=True)
    (take / P.KEPT).symlink_to(other)
    with pytest.raises(P.PageError, match="link"):
        P.own(take, _screenshot())
    assert len(list(other.iterdir())) == P.KEEP_LOOKS + 3
    (take / P.KEPT).unlink()
    (take / P.FOLDER).symlink_to(other)
    with pytest.raises(P.PageError, match="link"):
        P.take_shot(take, P.own(take, _screenshot())["id"], (1280, 720))
    assert len(list(other.iterdir())) == P.KEEP_LOOKS + 3


def test_only_kept_pages_are_cleared_away(tmp_path):
    (tmp_path / P.KEPT / "notes of mine").mkdir(parents=True)
    for k in range(P.KEEP_LOOKS + 1):
        (tmp_path / P.KEPT / f"{k:016x}").mkdir()
    P.own(tmp_path, _screenshot())
    assert (tmp_path / P.KEPT / "notes of mine").is_dir() and len(list((tmp_path / P.KEPT).iterdir())) == P.KEEP_LOOKS + 1


@pytest.mark.parametrize(
    "change",
    [
        {"address": "http://[bad"},
        {"title": "half \ud83d"},
        {"area": [0, 0, float("nan"), 1]},
        {"area": ["a", 0, 1, 1]},
        {"line": {"text": 3, "box": [0, 0, 1, 1]}},
        {"line": {"text": "x", "box": [0, 0, None, 1]}},
        {"from": {"id": 7}},
        {"from": 5},
        {"width": "wide"},
        "deep",
    ],
)
def test_a_shot_with_damaged_values_is_left_alone(tmp_path, change):
    shot = P.take_shot(tmp_path, P.own(tmp_path, _screenshot(), address=ARTICLE)["id"], (1280, 720))
    beside = tmp_path / P.FOLDER / (shot["file"] + ".json")
    assert list(P.shots(tmp_path)) == [shot["file"]]
    beside.write_text("[" * 200_000 if change == "deep" else json.dumps(json.loads(beside.read_text()) | change))
    assert P.shots(tmp_path) == {}


def test_a_kept_page_nested_too_deep_is_not_used(tmp_path):
    doc = P.own(tmp_path, _screenshot())
    (tmp_path / P.KEPT / doc["id"] / "look.json").write_text("[" * 200_000)
    assert P.kept(tmp_path, doc["id"]) is None


@pytest.mark.parametrize("bad", [10**400, 1e308, float("inf"), True, "1"])
def test_a_part_with_a_number_nobody_means_is_refused(bad):
    doc = {"width": 1280, "height": 5000, "lines": []}
    for k in range(4):
        area = [0, 0, 100, 100]
        area[k] = bad
        with pytest.raises(RushesError, match="a part of the page is"):
            P.area_of(doc, (1920, 1080), area=area)


def test_an_address_holds_no_control_characters():
    for raw in (
        "https://example.org/\x1b[2J",
        "https://example.org/a\u202eb",
        "https://example.org/\ud83d",
        "https://example.org/\x9b",
    ):
        with pytest.raises(P.PageError, match="not the address"):
            P.address_of(raw)


@browser
def test_a_page_leaves_no_control_characters_and_no_half_ones(tmp_path):
    emoji = "😀"
    doc = _look(
        tmp_path,
        f"<title>Tide\x1b[31m red</title><p>Low\x1b]0;x\x07 water\u202e now</p><p style='font:5px monospace'>{'a' * 399}{emoji}</p>",
    )
    texts = [doc["title"], *_said(doc)]
    assert texts[0].startswith("Tide") and not any(ord(c) < 32 or c in "\x9b\u202e" for t in texts for c in t)
    assert texts[-1] == "a" * 399 + emoji
    (tmp_path / P.KEPT / doc["id"] / "look.json").read_text(encoding="utf-8")


LAW = "By going on you agree to the terms of use and to how we keep your data. " * 14


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<title>Sign in</title><h1>Sign in</h1><form><input type=email autocomplete=username><input type=password></form><p>{law}</p>",
        "<h1>Sign in to Bay Notes</h1><form><input type=email autocomplete=username><button>Next</button></form><p>{law}</p>",
        "<title>Iniciar sesión</title><h1>Iniciar sesión</h1><form><input type=email><button>Siguiente</button></form>",
        "<h1>Inicia sesión</h1><form><input type=text><button>Siguiente</button></form>",
        "<h1>Connexion</h1><form><input type=email><button>Suivant</button></form>",
        "<h1>ログイン</h1><form><input type=email><button>次へ</button></form>",
        "<h1>Zaloguj się</h1><form><input type=email><button>Dalej</button></form>",
        "<h1>Inicia sesión</h1><form><input type=email name=correo><button>Siguiente</button></form><p>{law}</p>",
        "<title>Connexion</title><h1>Connexion</h1><form><input type=email><button>Suivant</button></form><p>{law}</p>",
        "<h1>Sign in</h1><form><input type=email name=email><button>Next</button></form><p>{law}</p><p>{law}</p><p>{law}</p>",
        "<h1>Sign in</h1><form><input type=email><input type=checkbox><input type=checkbox><input type=submit></form><p>{law}</p>",
    ],
)
def test_a_form_to_sign_in_is_no_page(tmp_path, body):
    with pytest.raises(P.PageError, match="asks for a sign-in"):
        _look(tmp_path, body.replace("{law}", LAW))


@browser
@pytest.mark.parametrize(
    "body",
    [
        "<h1>Tides of the bay</h1><form><input type=text><input type=password></form><p>{law}</p>",
        "<h1>How to sign in without a password</h1><p>{law}</p><form><input type=email><button>Get our letter</button></form>",
        "<h1>How to sign in without a password</h1><p>{law}</p><form><input type=email autocomplete=email></form>",
        "<h1>Boats for sale</h1><h2>Log in</h2><form><input name=username><input type=password></form><p>{law}</p>",
        "<article><h1>Boats for sale</h1><p>{law}</p><aside><h2>Sign in</h2><form><input type=password></form></aside></article>",
        "<h1>Sign in sheets for the harbour</h1><p>{law}</p><form><input type=email><button>Get our letter</button></form>",
        "<h1>Connexion des bateaux</h1><p>{law}</p><form><input type=email></form>",
        "<h1>Sign in with passkeys</h1><p>{law}</p><p>{law}</p><p>{law}</p><form><input type=email><button>Get our letter</button></form>",
        "<h1>Anmeldung</h1><p>{law}</p><form><input name=kind><input name=alter><input type=email><input name=kurs></form>",
    ],
)
def test_a_page_with_a_small_form_on_it_is_a_page(tmp_path, body):
    assert len(_said(_look(tmp_path, body.replace("{law}", LAW)))) > 2


@browser
def test_a_very_long_page_says_that_its_end_is_missing(tmp_path):
    doc = _look(tmp_path, "<h1>Tide tables of the bay</h1><div style='height:13000px'></div><p>The end.</p>")
    assert doc["cut_off"] and doc["height"] == P.PAGE_MOST and _said(doc) == ["Tide tables of the bay"]
    assert not _look(tmp_path, "<h1>Tide</h1><p>The end.</p>", fresh=True)["cut_off"]


@browser
def test_a_shot_never_asks_for_a_piece_that_did_not_arrive(tmp_path, monkeypatch):
    site = _site(body=b"<html><body><h1>Harbour lights</h1><img src='/late.png'><p>Twelve lamps.</p></body></html>")

    def fails(url, **given):
        if url.endswith(".png"):
            raise RuntimeError("the server broke off")
        return site(url, **given)

    doc = P.look(tmp_path, ARTICLE, fetcher=fails, resolver=resolver)
    assert doc["missing"] == 1
    asked = []
    monkeypatch.setattr(C, "_serve_browser_fetch", lambda message, **k: asked.append(message["url"]) or {"ok": False})
    monkeypatch.setattr(C, "_fetch_once", lambda url, **k: asked.append(url))
    P.take_shot(tmp_path, doc["id"], (1280, 720), line=1)
    assert asked == []


@browser
def test_a_page_that_leads_on_later_stays_the_page(tmp_path):
    """Its pictures take longer than its own refresh: the browser would be on another page by then."""
    import time

    site = _site(
        body=b"<meta http-equiv=refresh content='4;url=/other'><h1>Harbour lamps</h1><img src='/1.png'><img src='/2.png'>"
    )
    site.pages["https://notes.example.org/other"] = (200, {"content-type": "text/html"}, b"<h1>Another page</h1>")

    def slow(url, **given):
        if url.endswith(".png"):
            time.sleep(3)
        return site(url, **given)

    assert _said(P.look(tmp_path, ARTICLE, fetcher=slow, resolver=resolver)) == ["Harbour lamps"]
    assert "https://notes.example.org/other" not in site.asked


# ------------------------------------------------------------------------------ faults found by trying to break the repair
@browser
def test_the_shot_shows_the_pictures_and_lines_of_the_first_look(tmp_path):
    """A denser screen would ask for other pictures than those that were kept: they went missing and the lines moved."""

    def png(colour):
        Image.new("RGB", (300, 200), colour).save(out := io.BytesIO(), "PNG")
        return 200, {"content-type": "image/png"}, out.getvalue()

    rows = "".join(f"<p>Paragraph {k} of the story.</p>" for k in range(1, 6))
    body = f"<style>@media(min-resolution:3dppx){{h1{{height:300px}}}}</style><body><h1>Tide</h1><img srcset='/s.png 1x, /m.png 2x, /l.png 5x'>{rows}</body>"
    site = _site(body=body.encode())
    for name, colour in (("s", "red"), ("m", "green"), ("l", "blue")):
        site.pages[f"https://notes.example.org/{name}.png"] = png(colour)
    doc = P.look(tmp_path, ARTICLE, look="light", fetcher=site, resolver=resolver)
    line = P.find_line(doc, "Paragraph 3 of the story")
    shot = P.take_shot(tmp_path, doc["id"], (3840, 2160), line=line, area=[0, 0, 640, 360])
    with Image.open(tmp_path / P.FOLDER / shot["file"]) as im, Image.open(tmp_path / P.KEPT / doc["id"] / "page.jpg") as first:
        assert im.getpixel((shot["width"] // 64, shot["width"] * 90 // 1280))[1] > 100  # green, as in the first look
        same = first.crop((0, 0, first.width, round(first.width * im.height / im.width)))
        a, b = (x.convert("L").resize((320, 180), Image.Resampling.BOX) for x in (im, same))
        assert ImageChops.difference(a, b).getextrema()[1] < 60  # every line where it was


@browser
@pytest.mark.parametrize(
    "part",
    [
        "<section class='consent-form'><h2>Taking part in the study</h2><p>You give your consent to take part.</p><button>I agree to take part</button></section>",
        "<section class='consent-form'><h2>The tide study</h2><p>You give your consent. We keep your personal data for two years.</p><button>I agree</button></section>",
        "<div id='parent-consent'><p>We ask for consent for the trip with our partner school.</p><button>Continue</button></div>",
        "<div class='cookie-tip'><p>Store the oat cookies in a tin for a week.</p><button>Got it</button></div>",
        "<section id='session-cookies'><p>The server sets cookies with one header.</p><button>Close</button></section>",
        "<div id='informed-consent'><p>Everybody signs a consent form before the trip.</p><button>Continue</button></div>",
        "<div role='dialog'><p>Parents give consent for the boat trip here.</p><button>Accept</button></div>",
        "<div class='cmp-teaser'><h3>Privacy settings in the new app</h3><button>Continue</button></div>",
        "<header style='position:fixed;top:0'><a>Our cookies</a> <a>Cakes</a><button aria-label='Close' style='display:none'></button></header>",
        "<div style='position:sticky;top:0'>Our cookies, box of twelve 9.00 <button>Continue</button></div>",
        "<div style='position:sticky;top:0'>We bake cookies every day <button>Continue</button></div>",
    ],
)
def test_a_part_that_only_sounds_like_a_notice_stays(tmp_path, part):
    doc = _look(tmp_path, f"<h1>Harbour school</h1><p>What we do all year round.</p>{part}")
    assert doc["notices"] == 0


@browser
@pytest.mark.parametrize(
    "bar",
    [
        "We use cookies to improve this site. <a href=#>Got it!</a>",
        "By using this site you agree to our use of cookies.",
        "We use cookies. <a href=#>Got it</a>",
        "This site uses cookies. <a>OK</a>",
        "We use cookies on this site. <span class=btn>Accept</span>",
        "We use cookies to improve this site. <span class=btn>Accept</span>",
        "<nav><a>Purpose</a></nav>We use cookies to improve this site. <button>Accept</button>",
        "We use cookies to improve this site. " + "Harbour partner number one. " * 180 + "<button>Accept</button>",
        "We and our partners store and access information on your device. <button>Accept all</button>",
        "אנו משתמשים בעוגיות כדי לשפר את האתר ואת החוויה שלך <button>אישור</button>",
        "Koristimo kolačiće za bolje iskustvo na ovoj stranici. <button>Prihvaćam</button>",
    ],
)
def test_a_bar_that_is_not_taken_off_is_said(tmp_path, bar):
    doc = _look(tmp_path, f"<h1>Tide</h1><p>The page.</p><div style='position:fixed;bottom:0'>{bar}</div>")
    assert doc["notice_left"] or doc["notices"]


def test_taking_the_tracking_off_leaves_the_rest_as_it_was():
    track = "utm" + "_source=x"
    for query in ("q=caf%E9", "topic/12", "a=1&a=&b", "q=a+b%20c"):
        assert P.address_of(f"https://example.org/f?{query}&{track}") == f"https://example.org/f?{query}"
    assert P.address_of(f"https://example.org/f?{track}") == "https://example.org/f"


@pytest.mark.parametrize(
    "change",
    [
        {"line": {"text": "x", "box": [0, -1e6, 5, 5]}},
        {"area": [0, 0, 0, 0]},
        {"area": [0, 0, 1e5, 10]},
        {"width": 10, "height": 10, "area": [0, 0, 10, 10]},
    ],
)
def test_a_shot_whose_boxes_are_not_on_it_is_left_alone(tmp_path, change):
    shot = P.take_shot(tmp_path, P.own(tmp_path, _screenshot())["id"], (1280, 720))
    beside = tmp_path / P.FOLDER / (shot["file"] + ".json")
    beside.write_text(json.dumps(json.loads(beside.read_text()) | change))
    assert P.shots(tmp_path) == {}


@browser
def test_a_search_box_makes_no_sign_in(tmp_path):
    body = "<h1>How to sign in at the pier</h1><form><input name=q></form><p>Ask the harbour master.</p>"
    assert len(_said(_look(tmp_path, body))) == 2


# ----------------------------------------------------------------------------- what a second look at the repair found
@browser
def test_a_line_with_a_mark_for_its_direction_can_be_shown(tmp_path):
    doc = _look(tmp_path, "<h1>Tide</h1><p>Low \u2066water\u2069 at four</p>")
    assert P.take_shot(tmp_path, doc["id"], (1280, 720), line=1)["line"]["text"] == "Low water at four"


@browser
def test_a_line_that_sticks_out_a_little_is_found_again(tmp_path):
    doc = _look(tmp_path, "<h1>Tide</h1><p style='position:absolute;margin:0;right:-0.9px;top:90px'>Low water at four</p>")
    x, _, w, _ = doc["lines"][1]["box"]
    assert x + w > doc["width"]
    shot = P.take_shot(tmp_path, doc["id"], (3840, 2160), line=1)
    assert list(P.shots(tmp_path)) == [shot["file"]]


@browser
def test_a_page_that_is_drawn_another_way_than_before_is_no_shot(tmp_path):
    doc = _look(tmp_path, "<h1>Tide</h1><p>Low water at four</p>")
    body = tmp_path / P.KEPT / doc["id"] / "000.body"
    body.write_bytes(body.read_bytes().replace(b"<h1>", b"<h1 style='height:300px'>"))
    with pytest.raises(P.PageError):
        P.take_shot(tmp_path, doc["id"], (1280, 720), line=1)
    assert P.shots(tmp_path) == {}


def test_the_browser_goes_to_one_page_only(monkeypatch, tmp_path):
    """Whenever a page sends its reader on, later than ``_forwards`` looks: the second page is not asked for."""
    from types import SimpleNamespace

    from rushes import cards_browser as B

    (tmp_path / "x").write_bytes(b"x")
    asked, routes = [], []
    monkeypatch.setattr(
        B, "_send_fetch", lambda r: asked.append(r.url) or {"ok": True, "status": 200, "headers": {}, "body": str(tmp_path / "x")}
    )
    page = SimpleNamespace(main_frame="main", route=lambda _, guard: routes.append(guard), route_web_socket=lambda *a: None)

    def go(url):
        request = SimpleNamespace(url=url, frame="main", is_navigation_request=lambda: True)
        done = []
        routes[0](SimpleNamespace(abort=lambda why: done.append(why), fulfill=lambda **k: done.append("shown")), request)
        return done

    page.goto = lambda target, **k: go(target)
    B._guarded_goto(page, ARTICLE, 1000, page_only=True)
    assert go("https://notes.example.org/other") == ["aborted"] and asked == [ARTICLE]


@browser
def test_a_later_refresh_of_the_header_is_not_kept(tmp_path):
    site = _site(body=b"<h1>Harbour lamps</h1>", refresh="9;url=/other")
    doc = P.look(tmp_path, ARTICLE, fetcher=site, resolver=resolver)
    assert "/other" not in (tmp_path / P.KEPT / doc["id"] / "sent.json").read_text()


def test_every_link_in_place_of_a_page_is_refused(tmp_path, monkeypatch):
    doc = P.own(tmp_path, _screenshot())
    shot = P.take_shot(tmp_path, doc["id"], (1280, 720))

    def linked(path):
        aside = path.with_name(path.name + ".aside")
        path.rename(aside)
        path.symlink_to(aside)
        return lambda: (path.unlink(), aside.rename(path))

    for name in (shot["file"], shot["file"] + ".json"):
        back = linked(tmp_path / P.FOLDER / name)
        assert P.shots(tmp_path) == {}
        back()
    for path in (tmp_path / P.KEPT / doc["id"], tmp_path / P.KEPT / doc["id"] / "look.json"):
        back = linked(path)
        assert P.kept(tmp_path, doc["id"]) is None
        back()
    assert P.kept(tmp_path, doc["id"]) and P.shots(tmp_path)
    monkeypatch.setattr(P, "reachable", lambda: {"ok": True})
    for folder in (P.KEPT, P.FOLDER):
        back = linked(tmp_path / folder)
        with pytest.raises(P.PageError, match="link"):
            P.take_shot(tmp_path, doc["id"], (1280, 720))
        with pytest.raises(P.PageError, match="link"):
            P.look(tmp_path, ARTICLE, fetcher=Site(), resolver=resolver)
        back()


@browser
@pytest.mark.parametrize("wide", [0, 1330, 3000])
def test_a_line_of_a_page_from_right_to_left_is_where_it_says(tmp_path, wide):
    child = f"<div style='width:{wide}px;height:5px'></div>" if wide else ""
    page = f"<html dir=rtl><body><h1>Tide</h1>{child}<p style='margin-top:60px'>Low water at four</p></body></html>"
    doc = P.look(tmp_path, ARTICLE, look="light", fetcher=_site(body=page.encode()), resolver=resolver)
    line = P.find_line(doc, "Low water at four")
    shot = P.take_shot(tmp_path, doc["id"], (1920, 1080), line=line)
    for path, (x, y, w, h) in (
        (tmp_path / P.FOLDER / shot["file"], shot["line"]["box"]),
        (tmp_path / P.KEPT / doc["id"] / "page.jpg", [v * 1.5 for v in doc["lines"][line]["box"]]),
    ):
        with Image.open(path) as im:
            row = im.convert("L").crop((0, int(y), im.width, int(y + h)))
            ink = row.point(lambda v: 255 if v < 100 else 0).getbbox()
        assert abs(ink[0] - x) < 8 and abs(ink[2] - x - w) < 8


@browser
def test_a_very_large_video_gets_its_picture(tmp_path):
    doc = _look(tmp_path, "<h1>Tide</h1><p>Low water at four</p>")
    shot = P.take_shot(tmp_path, doc["id"], (7680, 4320), line=1)
    assert list(P.shots(tmp_path)) == [shot["file"]] and shot["width"] * shot["height"] <= 90_000_000


@browser
def test_many_words_of_partners_do_not_hold_the_page_up(tmp_path):
    import time

    begun = time.monotonic()
    assert _look(tmp_path, "<h1>Tide</h1>" + "<p>One partner of the harbour.</p>" * 4000)["notices"] == 0
    assert time.monotonic() - begun < 12
