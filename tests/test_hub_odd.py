"""No answer of a hub, however odd or doubled, stops a page (#826, #827). A page draws lists by a key for each row, and a
key that is there twice ends the whole page, so ``rushes.hub`` hands out each thing once, in the kind a page expects."""

import copy
import json
import math
import random
import re

from rushes import hub, hub_kept
from rushes.contract import RushesError
from tests.hub_fake import start_hub  # noqa: F401 - the fake_hub fixture
from tests.test_hub_client import LIST, ONE, _pages, _style

REF = "example/quick-cuts"
VIDEO = {"title": "One", "url": "https://video.example.org/watch?v=1"}


def _once(rows, key):
    keys = [r[key] for r in rows]
    assert keys and len(set(keys)) == len(keys) and all(keys), keys
    return keys


def test_a_doubled_row_is_there_once(fake_hub):
    card = fake_hub.card(REF)
    row = {"version": 1, "release": "0.4.0", "extends": "talking-head", "file_sha256": "0" * 64, "published_at": fake_hub.made}
    fake_hub.answers[ONE] = (
        200,
        card
        | {
            "versions": [row, row | {"version": 2}, row, row | {"version": 2}],
            "videos": [VIDEO, VIDEO, VIDEO | {"title": "Two"}],
        },
        None,
    )
    d = hub.style(REF)
    assert _once(d["versions"], "version") == [2, 1] and _once(d["videos"], "url") == [VIDEO["url"]]
    fake_hub.answers[LIST] = (200, {"styles": [card, card, card | {"version": 7}], "more": False}, None)
    assert _once(hub.search()["styles"], "id") == [REF] and _once(hub.search(kind="camera")["styles"], "id") == [REF]
    fake_hub.answers["/hub/v1/people/example"] = (200, {"handle": "example", "styles": [card, card], "more": False}, None)
    assert _once(hub.person("example")["styles"], "id") == [REF]


def test_doubled_comments_and_ratings_are_there_once(fake_hub):
    say = lambda i, **kw: {"id": i, "handle": "sam", "author": False, "text": f"about {i}", "at": fake_hub.made} | kw  # noqa: E731
    fake_hub.answers[f"{ONE}/comments"] = (
        200,
        {"comments": [say("c1", replies=[say("c2"), say("c2"), say("c1")]), say("c1", replies=[]), say("c3", replies=[say("c2"), say("c4")])]},
        None,
    )  # fmt: skip
    got = hub.comments(REF)
    assert _once(got, "id") == ["c1", "c3"] and [[r["id"] for r in c["replies"]] for c in got] == [["c2"], ["c4"]]
    rate = lambda i, who="sam", **kw: (
        {"id": i, "handle": who, "stars": 4, "version": 1, "aspects": {}, "rated_at": fake_hub.made} | kw
    )  # noqa: E731
    votes = {"aspect": "pacing", "well": 1, "so-so": 0, "badly": 0}
    fake_hub.answers[f"{ONE}/ratings"] = (
        200,
        {"ratings": [rate("r1"), rate("r1", "kim"), rate("r2", "kim"), rate("r3"), rate("<b>", "lee"), rate(None, "max")], "aspects": [votes, votes]},
        None,
    )  # fmt: skip
    got = hub.ratings(REF)
    assert _once(got["ratings"], "id") == ["r1", "r2", "r3"]  # and none that nobody could report
    assert _once(got["aspects"], "aspect") == ["pacing"]


def test_a_style_that_slides_from_one_page_to_the_next_is_there_once(fake_hub):
    tall = lambda n: _style(n, 1080, 1920)  # noqa: E731
    _pages(fake_hub, [[tall(1), tall(2)], [tall(2), tall(3)], [tall(1), tall(3), tall(4)]])
    d = hub.search(screen="upright")
    assert _once(d["styles"], "id") == [f"example/s{n}" for n in (1, 2, 3, 4)]


def test_the_copy_on_this_computer_has_each_style_once_too(fake_hub, monkeypatch):
    whole = fake_hub.snapshot

    def doubled():
        import gzip

        doc = json.loads(gzip.decompress(whole()))
        doc["styles"] = [*doc["styles"], *doc["styles"], {"id": REF, "version": 1, "file_sha256": ["x"]}, {"file_sha256": {}}]
        return gzip.compress(json.dumps(doc).encode(), mtime=0)

    monkeypatch.setattr(fake_hub, "snapshot", doubled)
    hub.index()
    hub.keep_copy()
    fake_hub.close()
    assert _once(hub.search()["styles"], "id") == _once(hub.person("example")["styles"], "id") == [REF]
    assert hub.style(REF)["copy_of"]


def test_a_saved_style_is_there_once_under_its_own_name(fake_hub):
    card = hub.search()["styles"][0]
    hub_kept.save(card)
    f = hub_kept._file()
    doc = json.loads(f.read_text())
    doc[hub.address()]["saved"]["example/other"] = {"card": card}
    f.write_text(json.dumps(doc))
    assert _once(hub_kept.saved(), "id") == [REF]


# ---- anything at all, in every place
ODD = [None, True, False, 0, -1, 1e308, 10**30, "", "x", "\x00\u202e", "\ud800", "a" * 5000, [], {}, [[]], [None], {"a": 1}, [{}], "NaN",
       "https://nas.local/x", "9999-99-99T99:99:99Z", REF, "camera"]  # fmt: skip


def _twisted(v, dice):
    """``v`` with some of it replaced, doubled or gone."""
    if dice.random() < 0.12:
        return copy.deepcopy(dice.choice(ODD))
    if isinstance(v, dict):
        return {k: _twisted(x, dice) for k, x in v.items() if dice.random() > 0.05}
    if isinstance(v, list):
        rows = [_twisted(x, dice) for x in v for _ in range(dice.choice((1, 1, 2, 3)))]
        dice.shuffle(rows)
        return rows
    return v


def _plain(v, at=""):
    """What a page can draw: no "not a number", no control character, no half letter."""
    if isinstance(v, dict):
        for k, x in v.items():
            _plain(x, f"{at}.{k}")
    elif isinstance(v, list):
        for x in v:
            _plain(x, at)
    elif isinstance(v, float):
        assert math.isfinite(v), at
    elif isinstance(v, str):
        assert not re.search(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\ud800-\udfff]", v), at


def test_whatever_a_hub_says_a_page_can_be_drawn_from_it(fake_hub):
    card = fake_hub.card(REF) | {"facts": {"cut.max_pause": 0.4, "render.width": 1080, "render.height": 1920}}
    version = {"version": 1, "release": "0.4.0", "extends": "talking-head", "parent": "example/a@1", "changes": "x",
               "changed_settings": ["cut.max_pause"], "file_sha256": "0" * 64, "published_at": fake_hub.made}  # fmt: skip
    say = {"id": "c1", "handle": "sam", "author": False, "text": "Hello", "at": fake_hub.made}
    rate = {"id": "r1", "handle": "sam", "stars": 4, "version": 1, "aspects": {"pacing": "well"}, "good": "a", "better": "b", "kind": "camera", "rated_at": fake_hub.made}  # fmt: skip
    one = card | {"versions": [version, version | {"version": 2}], "videos": [VIDEO], "good_for": "a", "not_for": "b", "same_as": REF,
                  "preview": {"clip": None, "poster": None, "measured": {"cuts_per_min": 19}}}  # fmt: skip
    other = card | {"id": "example/other", "name": "other"}
    dice, answered = random.Random(826), 0
    for _ in range(100):
        fake_hub.answers |= {
            LIST: (200, _twisted({"styles": [card, other], "more": True, "featured": [other, card]}, dice), None),
            ONE: (200, _twisted(one, dice), None),
            f"{ONE}/comments": (200, _twisted({"comments": [say | {"replies": [say | {"id": "c2"}]}, say | {"id": "c3"}]}, dice), None),
            f"{ONE}/ratings": (200, _twisted({"ratings": [rate, rate | {"id": "r2", "handle": "kim"}], "aspects": [{"aspect": "pacing", "well": 1}]}, dice), None),
            "/hub/v1/people/example": (200, _twisted({"handle": "example", "styles": [card, other], "more": False}, dice), None),
        }  # fmt: skip
        for ask, lists in (
            (hub.front, lambda d: [(d["styles"], "id"), (d["shelves"], "id"), *((s["styles"], "id") for s in d["shelves"])]),
            (lambda: hub.search(screen="upright"), lambda d: [(d["styles"], "id")]),
            (lambda: hub.person("example"), lambda d: [(d["styles"], "id")]),
            (lambda: hub.style(REF), lambda d: [(d["versions"], "version"), (d["videos"], "url")]),
            (lambda: hub.ratings(REF), lambda d: [(d["ratings"], "id"), (d["aspects"], "aspect")]),
            (lambda: hub.comments(REF), lambda d: [(d + [r for c in d for r in c["replies"]], "id")]),
        ):
            try:
                d = ask()
            except RushesError:  # a plain error is an answer too
                continue
            answered += 1
            _plain(d)
            for rows, key in lists(d):
                assert len({r[key] for r in rows}) == len(rows), (key, rows)
                assert all(r[key] for r in rows)
    assert answered > 300


# ---- shelves
def test_shelves_by_kind_of_video_and_what_the_hub_picked(fake_hub):
    page = [_style(n, 1920, 1080) for n in range(6)] + [_style(10 + n, 1920, 1080, kind="screen") for n in range(3)]
    fake_hub.answers[LIST] = lambda h: h.say(
        200, {"styles": page, "more": False, "featured": [page[7], page[0], page[7], {"id": "x"}]}
    )
    d = hub.front()
    assert [(s["id"], [c["id"] for c in s["styles"]]) for s in d["shelves"]] == [
        ("featured", ["example/s11", "example/s0"]),
        ("camera", ["example/s1", "example/s2", "example/s3", "example/s4"]),
        ("screen", ["example/s10", "example/s12"]),
    ]
    assert [s["more"] for s in d["shelves"]] == [False, True, False]  # whether there are others to go on to
    assert [c["id"] for c in d["styles"]] == [c["id"] for c in page]  # the list itself is as it was
    fake_hub.answers[LIST] = (200, {"styles": page, "more": False}, None)
    assert [s["id"] for s in hub.front()["shelves"]] == ["camera", "screen"]  # nothing picked, no shelf for it
    assert "shelves" not in hub.search()


def test_a_kind_that_is_not_on_the_first_page_is_asked_for(fake_hub):
    def go(h):
        first = "kind=" not in h.path
        page = [_style(n, 1920, 1080) for n in range(24)] if first else []
        if "kind=vertical" in h.path:
            page = [_style(90, 1080, 1920, kind="vertical"), _style(3, 1080, 1920, kind="vertical")]
        if "kind=narrated" in h.path:
            return h.say(429, {"error": "rate_limited", "message": "slow down"})
        return h.say(200, {"styles": page, "more": first})

    fake_hub.answers[LIST] = go
    d = hub.front()
    assert [s["id"] for s in d["shelves"]] == ["camera", "vertical"]  # never an empty shelf, never an error for one of them
    assert [c["id"] for c in d["shelves"][1]["styles"]] == ["example/s90"]  # a style stands on one shelf
    asked = [p for _m, p, *_ in fake_hub.asked if "/profiles?" in p]
    assert len(asked) == 4  # the first page, and the three kinds that were not on it


def test_without_the_site_the_shelves_come_from_the_copy(fake_hub):
    fake_hub.about["example/tall"] = {"kind": "vertical"}
    fake_hub.add("example/tall@1", "[render]\nwidth = 1080\nheight = 1920\n")
    hub.search()
    fake_hub.close()
    d = hub.front()
    assert d["copy_of"] and [s["id"] for s in d["shelves"]] == ["camera", "vertical"]


# ---- a card without a sample is drawn from what the style really does
def _drawn(ref):
    cards = hub.search()["styles"]
    hub.draw(cards)
    return next(c for c in cards if c["id"] == ref)["drawn"]


def test_what_a_drawing_is_made_from(fake_hub):
    """A hub's list may say little; the copy of all styles here, whose hash is in the signed list, says the rest."""
    fake_hub.about[REF] = {"facts": {"cut.max_pause": 1.5}, "extends": "short-vertical"}
    d = _drawn(REF)  # the first time there is no copy yet: then it is made at once
    assert (d["cut.max_pause"], d["captions.size"], d["captions.style"]) == (1.5, 0.05, "clean")
    fake_hub.add(
        "example/loud@1",
        '[captions]\ncase = "upper"\nbold = false\nshow = "word"\n[brand_values]\nfont = "Archivo Black"\naccent_color = "#ff7a1a"\n',
    )
    hub._lately.clear()
    (hub._copies() / "asked").unlink()
    loud = _drawn("example/loud")
    want = {"captions.case": "upper", "captions.bold": False, "captions.show": "word", "brand_values.font": "Archivo Black", "brand_values.accent_color": "#ff7a1a"}  # fmt: skip
    assert want.items() <= loud.items()
    fake_hub.with_snapshot = False
    evil = {
        "brand_values.font": "x;}</style><script>",
        "brand_values.accent_color": "url(https://x)",
        "render.width": -5,
        "captions.size": 1e5,
    }
    fake_hub.about["example/new"] = {"facts": evil, "extends": "short-vertical"}
    fake_hub.add("example/new@1")
    new = _drawn("example/new")
    assert (new["render.width"], new["render.height"], new["captions.size"]) == (1080, 1920, 0.056)  # the built-in's own
    assert "<" not in json.dumps(new) and "url" not in json.dumps(new)


def test_half_a_letter_in_the_copy_is_no_traceback(fake_hub, monkeypatch):
    import gzip

    whole = fake_hub.snapshot

    def odd():
        doc = json.loads(gzip.decompress(whole()))
        doc["styles"][0] |= {"lock": "\ud800", "description": "a\ud800b"}
        return gzip.compress(json.dumps(doc).encode(), mtime=0)

    monkeypatch.setattr(fake_hub, "snapshot", odd)
    assert hub.front()["styles"]
    fake_hub.close()
    d = hub.front()
    assert d["copy_of"] and d["styles"][0]["id"] == REF
    _plain(d)
    _plain(hub.style(REF))


def test_what_is_picked_is_shown_also_beside_an_empty_list(fake_hub):
    fake_hub.answers[LIST] = (200, {"styles": [], "more": False, "featured": [_style(1)]}, None)
    d = hub.front()
    assert [c["id"] for c in d["styles"]] == ["example/s1"] and [s["id"] for s in d["shelves"]] == ["featured"]


def test_a_saved_list_with_half_a_letter_can_be_written_again(fake_hub):
    card = hub.search()["styles"][0]
    f = hub_kept._file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(
        json.dumps(
            {"x": "\ud800", hub.address(): {"saved": {"example/a": {"card": "\ud800"}}, "tried": {"example/b": {"version": -5}}}}
        )
    )
    hub_kept.save(card)
    hub_kept.note_tried(REF, 2)
    assert _once(hub_kept.saved(), "id") == [REF] and hub_kept.tried(REF) == 2 and hub_kept.tried("example/b") == 0


def test_a_newer_version_is_not_drawn_from_the_older_one_here(fake_hub):
    fake_hub.about[REF] = {"facts": {}}
    assert _drawn(REF)["captions.size"] == 0.05
    fake_hub.add(f"{REF}@2", "[captions]\nsize = 0.12\n")  # the copy here still has version 1
    assert _drawn(REF)["captions.size"] == 0.078  # the built-in's own, until the copy is new
