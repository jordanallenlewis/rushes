"""The no_os_chrome gate (#475): a web app's own side navigation and bottom tab bar, in a full-screen recording of
that app, are not OS chrome. A busy edge strip with no words in it (a dock), a clock or browser text still is."""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from rushes.screen import chrome_present, frame_gates

W, H = 1280, 720
NAV = ["Home", "Orders", "Customers", "Reports", "Settings", "Billing", "Team", "Inbox", "Projects", "Tasks"]
TABS = ["Feed", "Search", "Saved", "Alerts", "Account", "More", "Shop", "Team"]


def _patch(im: Image.Image, box: tuple[int, int, int, int], seed: int) -> None:
    """A high-detail patch: a stand-in for an icon with its label."""
    x0, y0, x1, y1 = box
    rng = np.random.default_rng(seed)
    im.paste(Image.fromarray(rng.integers(0, 256, (y1 - y0, x1 - x0, 3), dtype=np.uint8)), (x0, y0))


def web_app(labels: bool = True) -> tuple[Image.Image, list[dict]]:
    """A full-screen web app: a dark left nav and a bottom tab bar, each item an icon with a label, over page text."""
    im = Image.new("RGB", (W, H), (250, 250, 252))
    d = ImageDraw.Draw(im)
    nav, tab = round(W * 0.07), round(H * 0.09)
    d.rectangle((0, 0, nav, H - 1), fill=(30, 34, 44))
    d.rectangle((nav, H - tab, W - 1, H - 1), fill=(30, 34, 44))
    words: list[dict] = []
    for i, y in enumerate(range(30, H - tab - 30, 40)):
        _patch(im, (12, y, nav - 12, y + 30), i)
        words.append({"text": NAV[i % len(NAV)], "box": [12, y + 18, nav - 24, 12], "confidence": 90})
    for i, x in enumerate(range(nav + 30, W - 90, 90)):
        _patch(im, (x, H - tab + 6, x + 60, H - 6), 100 + i)
        words.append({"text": TABS[i % len(TABS)], "box": [x, H - tab + 44, 60, 12], "confidence": 90})
    for y in range(60, H - tab - 40, 24):
        d.rectangle((nav + 60, y, W - 80, y + 12), fill=(60, 60, 70))
    words.append({"text": "Revenue", "box": [nav + 60, 60, 120, 14], "confidence": 90})
    return im, words if labels else [w for w in words if w["text"] == "Revenue"]


def test_the_frame_has_busy_edge_strips():
    """The fixture is the reported case: without words the left and bottom strips read as UI strips."""
    im, words = web_app(labels=False)
    bad, reasons = chrome_present(im, words, reject_system_readouts=False)
    assert bad and {"left UI strip", "bottom UI strip"} <= set(reasons)


def test_a_web_apps_own_navigation_is_not_os_chrome():
    im, words = web_app()
    gates, info = frame_gates([im], [words])
    assert gates["no_os_chrome"], info["chrome_hits"]


def test_os_chrome_in_the_strip_is_still_flagged():
    im, words = web_app()
    clock = {"text": "10:42", "box": [W - 80, H - 40, 50, 14], "confidence": 90}
    gates, info = frame_gates([im], [words + [clock]])
    assert not gates["no_os_chrome"] and any("clock" in r for r in info["chrome_hits"][0])
    browser = {"text": "https://app.example.com", "box": [200, 10, 300, 16], "confidence": 90}
    assert not frame_gates([im], [words + [browser]])[0]["no_os_chrome"]


def _bar(texts: list[str], x: int = 60) -> list[dict]:
    return [{"text": t, "box": [x + 60 * i, 8, 44, 14], "confidence": 90} for i, t in enumerate(texts)]


def test_a_desktop_programs_own_menu_bar_is_not_os_chrome():
    """A recorded 3D or office program: "File Edit Window Help" and tabs that contain such a word are its own."""
    im, words = web_app()
    menu = _bar(["File", "Edit", "Render", "Window", "Help", "Layout", "UVEditing", "Viewport"])
    gates, info = frame_gates([im], [words + menu])
    assert gates["no_os_chrome"], info["chrome_hits"]


def test_a_system_menu_bar_or_a_browser_still_is():
    im, words = web_app()
    for more in (["10:42"], ["History", "Bookmarks"], ["app.example.com", "www.example.com"]):
        gates, info = frame_gates([im], [words + _bar(["File", "Edit", "View", "Window", "Help", *more])])
        assert not gates["no_os_chrome"]
        assert any(r.endswith("File") for r in info["chrome_hits"][0])
