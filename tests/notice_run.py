"""Draws the pages of tests/notice_pages in one browser and prints what the cleanup made of each, as JSON lines.

Run as a program of its own (tests/test_page_notices.py): the tests themselves must not load the browser's library."""

import importlib
import json
import sys

from playwright.sync_api import sync_playwright

from rushes.cards_browser import _LINES_JS, _chromium_launch_options
from rushes.page_notices import NOTICE_JS, words

URL = "https://notes.example.org/"


def main(module: str) -> None:
    pages = importlib.import_module(module).PAGES
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**_chromium_launch_options(30_000, 9))
        context = browser.new_context(viewport={"width": 1280, "height": 720}, java_script_enabled=False, reduced_motion="reduce")
        tab, body = context.new_page(), [""]
        tab.route("**/*", lambda route: route.fulfill(body=body[0], content_type="text/html; charset=utf-8"))
        for row in pages:
            body[0] = f"<!doctype html><html lang='{row['lang']}'><body>{row['html']}</body></html>"
            tab.goto(URL)
            before = [x["text"] for x in tab.evaluate(_LINES_JS, {"most": 2000, "height": 12_000})]
            got = tab.evaluate(NOTICE_JS, words())
            after = [x["text"] for x in tab.evaluate(_LINES_JS, {"most": 2000, "height": 12_000})]
            print(json.dumps({"name": row["name"], "before": before, "after": after, **got}))
        browser.close()


if __name__ == "__main__":
    main(sys.argv[1])
