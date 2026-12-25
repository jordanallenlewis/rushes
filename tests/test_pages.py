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


def _browser() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            pw.chromium.launch().close()
        return sys.platform.startswith("linux")
    except Exception:  # noqa: BLE001
        return False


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
    return Site({ARTICLE: (status, {"content-type": kind, **more}, body)})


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
    fastest = max(abs(b - a) * 30 * s for v in (cx, cy) for a, b, s in zip(v, v[1:], scale))
    assert fastest <= P.SPEED * 1.01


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
