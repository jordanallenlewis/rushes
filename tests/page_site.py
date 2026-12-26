"""A small site for the tests of ``rushes.pages``: answered in place of the network, never fetched."""

import socket

from rushes import cards as C

ARTICLE = "https://notes.example.org/tides"
_WORDS = "The harbour wall keeps the water out for six hours and lets it in again before the evening boats come home. "
PAGE = f"""<!doctype html><html><head><title>Tides of the bay</title><link rel="stylesheet" href="/style.css"></head><body>
<div id="cookie-banner" class="layer"><p>We use cookies to improve your visit.</p><button>Accept all</button></div>
<header><b>Bay Notes</b></header><main><h1>Tides of the bay</h1><p>{_WORDS * 3}</p>
<p class="key">Low water is at half past four.</p><p>{_WORDS * 12}</p><img src="/chart.png" width="600" height="200"></main></body></html>"""
STYLE = """body{margin:0;font:20px/1.6 sans-serif;background:#fff;color:#111}main{max-width:760px;margin:40px auto}
.layer{position:fixed;left:0;right:0;bottom:0;padding:30px;background:#c00;color:#fff}
@media (prefers-color-scheme: dark){body{background:#101418;color:#eee}}"""


def resolver(host, port, **_):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


class Site:
    """``fetcher`` for ``rushes.pages.look``. ``pages``: address -> (status, headers, body); ``asked``: what was fetched."""

    def __init__(self, pages: dict | None = None):
        self.asked: list[str] = []
        self.pages = {
            ARTICLE: (200, {"content-type": "text/html"}, PAGE.encode()),
            "https://notes.example.org/style.css": (200, {"content-type": "text/css"}, STYLE.encode()),
            **(pages or {}),
        }

    def __call__(self, url, **given):
        self.asked.append(url)
        got = self.pages.get(url)
        if got is None:
            return C._FetchedResponse(404, {"content-type": "text/plain"}, b"no")
        return C._FetchedResponse(*got)
