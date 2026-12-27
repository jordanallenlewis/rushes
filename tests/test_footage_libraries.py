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


def test_the_film_must_be_the_public_domain_entry_the_archive_named(monkeypatch):
    facts = ANSWERS["prelinger"]["item"]["metadata"]
    for field, value in (
        ("identifier", "different"),
        ("collection", "elsewhere"),
        ("collection", ["other-prelinger"]),
        ("licenseurl", "https://creativecommons.org/licenses/by/4.0/"),
    ):
        with monkeypatch.context() as local:
            local.setitem(facts, field, value)
            assert not search(L.OldFilms())[0].found
    monkeypatch.setitem(facts, "collection", ["movies", "prelinger"])
    assert search(L.OldFilms())[0].found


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
    (f,) = _commons(LicenseShortName="CC0", LicenseUrl=None, License="cc0", AttributionRequired="true").found
    assert f.terms["id"] == terms.CC0 and f.terms["credit"] and f.terms["url"].endswith("/zero/1.0/")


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


ODD = [float("inf"), float("-inf"), float("nan"), 1e300, 10**400, -5, "1" * 5000, "Infinity", [], {}, True]


@pytest.mark.parametrize("odd", ODD, ids=lambda x: f"{type(x).__name__}-{str(x)[:8]}" if x != 10**400 else "int-huge")
def test_an_absurd_number_costs_a_number_not_the_search(odd):
    import copy
    import json

    pages = copy.deepcopy(ANSWERS["commons"]["query"]["pages"])
    walk = next(p for p in pages if p["title"] == "File:Glacier walk.webm")["videoinfo"][0]
    walk |= {"duration": odd, "width": odd, "height": odd, "size": odd}
    for d in walk["derivatives"]:
        d["height"] = odd
    space = {**ANSWERS["nasa"]["facts"], "Composite:ImageSize": f"{'9' * 400}x{odd}", "File:FileSize": f"{'9' * 400} GB"}
    space |= {k: odd for k in space if k.endswith("Duration")}
    old = copy.deepcopy(ANSWERS["prelinger"]["item"])
    old["files"].append({"name": "odd.mp4", "width": odd, "height": odd, "size": odd, "length": odd})

    def answer(lib, url):
        if lib.id == "commons":
            return {"query": {"pages": pages}}
        got = Web().json(url, lib.hosts)
        return space if url.endswith("metadata.json") else old if "/metadata/" in url else got

    for lib, n in zip(L.LIBRARIES, (1, 2, 1), strict=True):
        got = lib.search("walk", L.VIDEO, lambda url, lib=lib: answer(lib, url))
        assert len(got.found) == n, lib.id
        for f in got.found:
            json.dumps([f.seconds, f.width, f.height, f.bytes], allow_nan=False)
            assert all(v is None or 0 < v < 1e13 for v in (f.seconds, f.width, f.height, f.bytes))


def test_a_file_of_more_than_a_gigabyte_says_its_size():
    assert L.whole("1500000000") == 1_500_000_000 == L.whole(1_500_000_000)


def test_what_an_adapter_gives_is_looked_at_too():
    from dataclasses import replace

    class Odd(L.Commons):
        def ask(self, words, kind, get):
            (f, *_) = super().ask(words, kind, get).found
            f.seconds, f.width, f.bytes = float("inf"), float("nan"), -1
            return L.Answer(
                found=[f, replace(f, kind=L.PHOTO), replace(f, library="other"), replace(f, key=""), replace(f, maker="")]
            )

    (f,) = Odd().search("walk", L.VIDEO, lambda url: ANSWERS["commons"]).found
    assert (f.seconds, f.width, f.bytes) == (None, None, None) and f.height


def test_one_damaged_entry_costs_one_entry():
    pages = [{"title": 7, "videoinfo": 3}, {"index": "x"}, "nothing", *ANSWERS["commons"]["query"]["pages"]]
    assert len(L.Commons().search("walk", L.VIDEO, lambda url: {"query": {"pages": pages}}).found) == 2


@pytest.mark.parametrize("lib", [L.Space(), L.OldFilms()], ids=lambda x: x.id)
def test_one_damaged_entry_of_the_others_costs_one_entry(lib):
    import copy

    answers = copy.deepcopy(ANSWERS)
    answers["nasa"]["search"]["collection"]["items"][:0] = [7, {}, {"data": [3]}]
    answers["prelinger"]["search"]["response"]["docs"][:0] = [7, None, {}]

    def get(url):
        if "/search?" in url or "advancedsearch" in url:
            return answers[lib.id]["search"]
        return Web().json(url, lib.hosts)

    assert len(lib.search("walk", L.VIDEO, get).found) == 1


def test_space_requests_images_for_photos():
    _, web = search(L.Space(), L.PHOTO)
    assert parse_qs(urlsplit(web.asked[0]).query)["media_type"] == ["image"]


@pytest.mark.parametrize(
    "restriction",
    [
        "Commercial use prohibited",
        "May not be used commercially",
        "Cannot be used for commercial purposes",
        "Commercial use forbidden",
        "Commercial use is not allowed",
        "Commercial use requires approval",
        "Commercial reproduction prohibited",
        "For educational use",
        "Only for personal use",
        "For editorial use",
        "Private use",
        "Use only for education",
        "Not for commercial use",
        "No commercial use",
        "Commercial use is prohibited",
        "Non-commercial only",
        "For educational use only",
        "Educational purposes only",
        "Educational only",
        "Editorial use only",
        "Personal use only",
        "For research only",
        "ALL rights reserved",
        "No derivatives",
        "No derivative works",
        "No modifications",
        "May not be edited",
        "Permission required",
        "Permission must be obtained",
        "Use with permission only",
        "May not be reproduced",
        "No resale",
        "Prior written permission is required",
        "Requires permission",
        "Do not redistribute",
        "CC BY-NC 4.0",
        "CC BY-ND",
        "CC BY-SA",
        "Rights unknown",
        "All&nbsp;rights <i>reserved</i>",
        "Not for\ncommercial use",
    ],
)
def test_restrictions_anywhere_in_one_entry_leave_its_neighbours_alone(restriction, monkeypatch):
    from copy import deepcopy

    from . import footage_fake

    answers = deepcopy(ANSWERS)
    monkeypatch.setattr(footage_fake, "ANSWERS", answers)
    for lib, place, field in (
        (L.Space(), answers["nasa"]["search"]["collection"]["items"][0]["data"][0], "description"),
        (L.Space(), answers["nasa"]["facts"], "XMP-dc:Rights"),
        (L.Commons(), answers["commons"]["query"]["pages"][1]["videoinfo"][0]["extmetadata"], "ImageDescription"),
        (L.OldFilms(), answers["prelinger"]["search"]["response"]["docs"][0], "notes"),
        (L.OldFilms(), answers["prelinger"]["item"]["metadata"], "description"),
        (L.OldFilms(), answers["prelinger"]["item"]["files"][0], "comments"),
    ):
        with monkeypatch.context() as local:
            local.setitem(place, field, {"value": ["A view. " * 35 + restriction]})
            got, _ = search(lib)
        assert [f.title for f in got.found] == (["Old"] if lib.id == "commons" else []), field
        assert got.left_out


def test_an_unclear_rights_field_is_not_a_grant():
    for rights in (
        "See the page for terms",
        "Contact the owner",
        "Custom licence",
        "Not specified",
        "Public domain",
        "CC BY 3.0",
    ):
        assert not _commons(Rights=rights).found
    assert _commons(Rights="CC BY 4.0").found
    assert not _commons(Restrictions="See the maker's conditions").found
    assert not _commons(NonFree="yes").found
    assert _commons(NonFree="false").found
    for subject in ("Commercial aircraft", "Educational films", "An editorial meeting", "Private cars", "A new edition"):
        assert _commons(ImageDescription=subject).found


def test_the_space_agency_does_not_override_different_or_unknown_terms(monkeypatch):
    for field in ("XMP-dc:Rights", "XMP-xmpRights:UsageTerms", "License", "CopyrightNotice"):
        for text in ("CC BY 4.0", "Check with the owner", "Limited", "Custom agreement", "Unknown"):
            with monkeypatch.context() as local:
                local.setitem(ANSWERS["nasa"]["facts"], field, text)
                got, _ = search(L.Space())
                assert not got.found and got.left_out


def test_space_leaves_out_a_lone_original_and_unreadable_terms():
    lib = L.Space()
    for files in (ANSWERS["nasa"]["files"][:1], ANSWERS["nasa"]["files"]):

        def get(url, files=files):
            if url.endswith("metadata.json"):
                raise net.Refused("No answer.")
            return files if url.endswith("collection.json") else ANSWERS["nasa"]["search"]

        got = lib.search("ice", L.VIDEO, get)
        assert not got.found and (got.lost or sum(got.left_out.values()) == 2)


def test_a_photo_needs_a_picture_and_a_video_needs_a_preview():
    class Missing(L.Commons):
        def ask(self, words, kind, get):
            f = super().ask(words, L.VIDEO, get).found[0]
            f.kind, f.seconds = kind, length
            f.picture = f.picture if picture else ""
            f.preview = f.preview if preview else "https://example.org/elsewhere"
            return L.Answer(found=[f])

    for kind in (L.PHOTO, L.VIDEO):
        for picture, preview in ((True, True), (True, False), (False, True), (False, False)):
            for length in (None, 0, 0.5, 4, 30):
                got = Missing().search("ice", kind, lambda url: ANSWERS["commons"])
                usable = picture if kind == L.PHOTO else preview or (picture and bool(length))
                assert bool(got.found) == usable
                if usable and kind == L.VIDEO and not preview:
                    assert got.found[0].preview == got.found[0].best


def test_an_original_too_large_to_preview_needs_a_smaller_copy(monkeypatch):
    info = ANSWERS["commons"]["query"]["pages"][1]["videoinfo"][0]
    monkeypatch.setitem(info, "size", L.PREVIEW_MOST + 1)
    assert _commons().found
    monkeypatch.setitem(info, "derivatives", [])
    assert not _commons().found
