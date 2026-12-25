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


def _commons(**facts):
    """The media archive's answer with one walk whose facts are ``facts`` (``None``: left out)."""
    import copy

    answer = copy.deepcopy(ANSWERS["commons"])
    walk = next(p for p in answer["query"]["pages"] if p["title"] == "File:Glacier walk.webm")
    answer["query"]["pages"] = [walk]
    info = walk["videoinfo"][0]
    for key, value in facts.items():
        if key in ("descriptionurl", "url", "thumburl"):
            info[key] = value
        elif value is None:
            info["extmetadata"].pop(key, None)
        else:
            info["extmetadata"][key] = {"value": value}
    return L.Commons().search("walk", L.VIDEO, lambda url: answer)


@pytest.mark.parametrize(
    "page",
    [
        "", "http://commons.wikimedia.org/wiki/File:X", "https://example.org/wiki/File:X", "javascript:alert(1)",
        "https://commons.wikimedia.org/wiki/File:X\nBuy this", "https://commons.wikimedia.org.example.org/File:X",
    ],
)  # fmt: skip
def test_a_page_somewhere_else_is_no_source(page):
    got = _commons(descriptionurl=page)
    assert not got.found and got.left_out == {"nobody says where it is from": 1}


def test_an_address_elsewhere_is_never_kept():
    assert _commons(url="https://example.org/film.webm").left_out == {"its file is somewhere else": 1}
    (f,) = _commons(thumburl="https://example.org/p.jpg").found
    assert f.picture == ""


@pytest.mark.parametrize(
    "facts",
    [
        {"License": "cc-by-nc-4.0"},
        {"UsageTerms": "Creative Commons Attribution-NonCommercial 4.0"},
        {"LicenseUrl": "https://creativecommons.org/licenses/by-nd/4.0"},
        {"UsageTerms": "Creative Commons Attribution-Share Alike 4.0"},
    ],
)
def test_every_sign_of_the_archive_is_read(facts):
    assert not _commons(**facts).found


def test_free_terms_that_still_ask_for_a_name():
    facts = {"LicenseShortName": "Public domain", "LicenseUrl": None, "License": "pd", "AttributionRequired": "true"}
    (f,) = _commons(**facts).found
    assert f.terms["credit"] and f.maker == "Jane Doe"
    assert not _commons(**facts, Artist=None, Attribution=None).found


def test_a_name_too_long_to_keep_whole_is_not_offered():
    assert _commons(Attribution="Jane Doe " * 80).left_out == {"its credit is too long to show": 1}
    (f,) = _commons(Attribution="Jane Doe and others " * 12).found
    assert "…" not in f.maker and len(f.maker) > 200


def test_a_broken_character_costs_nothing():
    answer = ANSWERS["commons"]["query"]["pages"]
    import copy

    pages = copy.deepcopy(answer)
    pages[0]["title"] = "File:Bro\ud800ken.webm"
    got = L.Commons().search("walk", L.VIDEO, lambda url: {"query": {"pages": pages}})
    for f in got.found:
        (f.title + f.key + f.page).encode()


def test_the_space_agency_is_named_wherever_its_pictures_are_kept():
    facts = {"LicenseShortName": "Public domain", "LicenseUrl": None, "License": "pd", "AttributionRequired": "false"}
    (f,) = _commons(**facts, Artist="NASA/Goddard Space Flight Center").found
    assert f.terms == L.Space.TERMS
    (f,) = _commons(**facts, Artist="Jane Doe").found
    assert not f.terms["credit"]


@pytest.mark.parametrize(
    "made",
    [
        {"photographer": "Alex Smith/Getty Images"}, {"photographer": "AP Photo/Jane Doe"}, {"photographer": "Jane Doe/University of X"},
        {"secondary_creator": "European Space Agency"}, {"secondary_creator": "Japan Aerospace Exploration Agency"},
        {"photographer": "EUMETSAT"}, {"photographer": "Alex Smith for The New York Times"},
        {"photographer": "National Geographic"}, {"photographer": "Blue Origin"}, {"description": "Image credit: Jane Doe"},
    ],
)  # fmt: skip
def test_what_others_made_is_not_the_agencys(made):
    import copy

    space = copy.deepcopy(ANSWERS["nasa"]["search"])
    space["collection"]["items"][0]["data"][0].update(made)
    web = Web()
    got = L.Space().search("x", L.VIDEO, lambda u: space if "search" in u else web.json(u, L.Space.hosts))
    assert not got.found and got.left_out == {"others hold rights in it": 2}


def test_the_agencys_own_people_and_centres_are_its_own():
    import copy

    for made in (
        {"photographer": "NASA/Ben Smith"},
        {"photographer": "NASA/JPL-Caltech/University of Arizona"},
        {"description": "Credit: NASA"},
    ):
        space = copy.deepcopy(ANSWERS["nasa"]["search"])
        space["collection"]["items"][0]["data"][0].update(made)
        web = Web()
        assert L.Space().search("x", L.VIDEO, lambda u, s=space, w=web: s if "search" in u else w.json(u, L.Space.hosts)).found
