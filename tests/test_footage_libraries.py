"""The adapters of the public libraries (#1100), on answers kept in tests/data/footage/answers.json."""

from urllib.parse import parse_qs, urlsplit

import pytest

from rushes.footage import libraries as L
from rushes.footage import net, terms

from .footage_fake import ANSWERS, Web


def search(lib, kind=L.VIDEO, words="old glacier"):
    web = Web()
    return lib.search(words, kind, lambda url: web.json(url, lib.hosts)), web


@pytest.mark.parametrize("lib", L.LIBRARIES, ids=lambda x: x.id)
def test_every_row_can_be_used(lib):
    got, _ = search(lib)
    assert got.found and len(got.found) <= L.ROWS
    for f in got.found:
        assert f.library == lib.id and f.title and f.maker and f.key and terms.allowed(f.terms)
        assert f.kind in lib.kinds and f.page.startswith("https://")
        for url in filter(None, (f.best, f.picture, f.preview, f.captions)):
            net.checked(url, lib.hosts)  # else it could never be brought in
        assert "<" not in f.title + f.maker and f.seconds and f.width and f.height and f.bytes


@pytest.mark.parametrize("lib", L.LIBRARIES, ids=lambda x: x.id)
def test_only_the_words_are_sent(lib):
    _, web = search(lib)
    first, *rest = web.asked
    sent = " ".join(v for vs in parse_qs(urlsplit(first).query).values() for v in vs)
    assert "old" in sent and "glacier" in sent
    assert not any("glacier" in urlsplit(u).query for u in rest)


def test_the_space_agency():
    got, _ = search(L.Space())
    (f,) = got.found
    assert f.best.endswith("ice%20one~orig.mp4") and f.preview.endswith("~mobile.mp4") and f.captions.endswith(".vtt")
    assert (f.seconds, f.width, f.height, f.bytes) == (28.53, 1280, 720, 38_000_000)
    assert f.maker == "NASA, A. Maker" and f.terms["credit"] and "endorse" in f.terms["note"]
    assert got.left_out == {"others hold rights in it": 1}


def test_the_media_archive():
    got, _ = search(L.Commons())
    walk, old = got.found
    assert walk.title == "Glacier walk" and walk.maker == "Jane Doe" and walk.people and not old.people
    assert walk.preview.endswith(".360p.webm") and walk.sha1 == "ab" * 20 and walk.terms["id"] == "CC-BY-4.0"
    assert old.terms["id"] == "public-domain"
    assert got.left_out == {"its terms would bind your whole video": 1, "nobody says whom to credit": 1}
    with pytest.raises(net.Refused, match="busy"):
        L.Commons().search("x", L.VIDEO, lambda url: {"error": {"code": "cirrussearch-too-busy-error"}})


def test_the_old_films():
    got, web = search(L.OldFilms())
    (f,) = got.found
    assert f.best.endswith("/Conqueri1937/Conqueri1937.mpeg") and f.preview.endswith(".mp4") and f.seconds == 528.56
    q = parse_qs(urlsplit(web.asked[0]).query)["q"][0]
    assert q.startswith("(old AND glacier) AND ") and "collection:prelinger" in q and "publicdomain" in q
    item = ANSWERS["prelinger"]["item"]
    paid = {**item, "metadata": {**item["metadata"], "licenseurl": "https://creativecommons.org/licenses/by-nc/4.0/"}}
    got = L.OldFilms().search("x", L.VIDEO, lambda u: ANSWERS["prelinger"]["search"] if "search" in u else paid)
    assert not got.found and got.left_out == {"its terms forbid paid use": 1}


@pytest.mark.parametrize(
    ("text", "n"), [("28.53 s", 28.53), ("0:01:25", 85), ("08:48", 528), ("640", 640), ("x", None), (None, None)]
)
def test_numbers(text, n):
    assert L.number(text) == n
