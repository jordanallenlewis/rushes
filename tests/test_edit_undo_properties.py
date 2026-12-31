"""Any changes and undos, in any order, give the edit the changes that remain would give (#850).

The truth here is worked out without the code under test: which changes remain by the plain meaning of an undo, and what
they make by a plain dictionary. Recording only those in a fresh project gives the same files as well."""

import functools
import json
from copy import deepcopy
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import cache, edit_log
from rushes import edit_effects as fx
from rushes import edit_history as eh
from rushes.artifacts import _schema
from rushes.pipeline import cache_key, load_stages
from rushes.storyboard.edits import SECTIONS

DOC = {"schema": "rushes.edits/2"}
SLOW = [HealthCheck.too_slow, HealthCheck.function_scoped_fixture, HealthCheck.data_too_large]
N = st.integers(0, 2)
BOX = {"rush": "main", "t1": 9.0, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}


def listed(section, value):
    """A row of a list in edits.json, with the name the log gives it."""
    return next(iter(edit_log._entries({section: [value]}).items()))


# one strategy for each kind of edit: (entry, value). A small space, so that changes meet each other
EDITS = {
    "cut": N.map(lambda n: (f"cut/{n}", n)),
    "keep": N.map(lambda n: (f"keep/{n}", n)),
    "keep_trims": N.map(lambda n: (f"keep_trims/trim:main:{n}000-{n}200", f"trim:main:{n}000-{n}200")),
    "cut_words": N.map(lambda n: (f"cut_words/word:main:{n}000-{n}200", f"word:main:{n}000-{n}200")),
    "cut_spans": N.map(lambda n: (f"cut_spans/main:{n}000-{n + 1}500", f"main:{n}000-{n + 1}500")),
    "keep_spans": N.map(lambda n: (f"keep_spans/main:{n}000-{n + 1}500", f"main:{n}000-{n + 1}500")),
    "chapters": st.builds(lambda n, s: (f"chapters/{n}", {"id": n, "title": s}), N, st.sampled_from("AB")),
    "redact": N.map(lambda n: listed("redact", BOX | {"t0": float(n)})),
    "overlays": st.builds(lambda n, s: listed("overlays", {"sid": n, "kind": s}), N, st.sampled_from(["callout", "lower-third"])),
    "thumbnail": st.sampled_from("xy").map(lambda s: ("thumbnail", {"text": s})),
    "shorts": st.builds(lambda n, k: (f"shorts/{n}", {"from": n, "to": n + k}), N, st.integers(1, 2)),
    "captions": st.builds(lambda n, s: (f"captions/{n}", {"t": n, "text": s}), N, st.sampled_from("ab")),
    "scenes": N.map(lambda n: (f"scenes/{n}", {"t": n, "hide": True})),
    "type": N.map(lambda n: (f"type/{n}", {"t": n, "off": True})),
    "moves": N.map(lambda n: listed("moves", {"kind": "push-in", "t": n, "hide": True})),
    "graphics": N.map(lambda n: listed("graphics", {"kind": "callout", "t": n, "hide": True})),
    "profile": st.builds(lambda k, v: (f"profile/{k}", v), st.sampled_from(["captions.srt", "captions.burn"]), st.booleans()),
    "broll": N.map(lambda n: listed("broll", {"insert": "map", "t": n, "hide": True})),
    "cards": N.map(lambda n: listed("cards", {"url": "https://example.com/a", "t": n, "hide": True})),
    "layout": N.map(lambda n: listed("layout", {"t": n, "hide": True})),
    "cold_open": N.map(lambda n: ("cold_open", n)),
    "takes": N.map(lambda n: (f"takes/{n + 1}", {"line": n + 1, "t": 2.0})),
    # the storyboard's own, which edits.json does not hold
    "beats": st.builds(lambda n, v: (f"beats/p{n}/{v[0]}", v[1]), N, st.sampled_from([
        ("keep", {"keep": False}), ("keep", {"keep": True}), ("start", {"t0": 1.5}), ("end", {"t1": 3.0}),
        ("camera", {"camera": "push-in"}), ("seen", {"seen": {"kind": "filmed"}}), ("type@1500", {"type": {"size": 0.9}}),
    ])),
    "order": st.builds(lambda n, r: (f"order/p{n}", {"rank": r}), N, N),
    "title": st.sampled_from("AB").map(lambda s: ("title", s)),
    "storyboard": st.sampled_from("12").map(lambda s: ("storyboard/p", {"rev": s})),
    "brief": st.sampled_from("AB").map(lambda s: ("brief", s)),
    "strategy": st.sampled_from("ab").map(lambda s: ("strategy/point", {"choice": s, "by": "person"})),
    "offers": st.sampled_from("ab").map(lambda s: (f"offers/{s}", {"left": True})),
    "sound": st.sampled_from(["calm", "none"]).map(lambda s: ("sound", {"music": s})),
}  # fmt: skip


def test_every_kind_of_edit_is_tried_here():
    assert set(EDITS) == (set(_schema("edits")["properties"]) - {"schema"}) | set(SECTIONS)


@pytest.mark.parametrize("section", EDITS)
@settings(max_examples=5, deadline=None, suppress_health_check=SLOW)
@given(data=st.data())
def test_every_kind_of_edit_is_recorded_and_undone(tmp_path_factory, section, data):
    take = tmp_path_factory.mktemp("take")
    entry, value = data.draw(EDITS[section])
    new = eh.row("person", say="A change", set=[{"entry": entry, "to": value}])
    assert edit_log.write(take, [new])[0]["entries"] == {entry: value}
    assert eh.act(take, "undo", by="person")["after"] == {}
    assert eh.act(take, "redo", by="person")["after"] == {entry: value}


ANY = st.sampled_from(sorted(EDITS)).flatmap(EDITS.__getitem__)
FEW = st.one_of(EDITS["captions"], EDITS["keep"], EDITS["thumbnail"], EDITS["beats"])  # these meet each other often
ONE = st.one_of(FEW, FEW, ANY)
CHANGE = st.fixed_dictionaries(
    {
        "set": st.lists(st.tuples(ONE, st.booleans()), min_size=1, max_size=3, unique_by=lambda c: c[0][0]),
        "needs": st.lists(ONE.map(lambda c: c[0]), max_size=1),
        "by": st.sampled_from(["person", "agent"]),
    }
)
START = st.lists(ONE, max_size=4, unique_by=lambda c: c[0]).map(
    lambda c: edit_log.file_part(dict(c))
)  # what a project has before the first change
STEP = st.one_of(
    st.tuples(st.just("change"), CHANGE),
    st.tuples(st.just("change"), CHANGE),
    st.tuples(st.just("hand"), ONE),
    st.tuples(st.just("undo"), st.integers(0, 40), st.booleans()),
    st.tuples(st.just("undo"), st.integers(0, 40), st.booleans()),
    st.tuples(st.just("redo"), st.integers(0, 40), st.just(None)),
    st.tuples(st.just("back"), st.integers(0, 40), st.just(None)),
    st.tuples(st.just("last"), st.just(None), st.just(None)),
)


def read(take: Path) -> dict:
    f = take / "edits.json"
    return json.loads(f.read_text()) if f.exists() else dict(DOC)


def project(folder: Path, start: dict) -> Path:
    folder.mkdir(exist_ok=True)
    if doc := edit_log.file_part(start):
        (folder / "edits.json").write_text(json.dumps(edit_log.document(doc)))
    edit_log.load(folder)
    return folder


def in_force(rows: list[dict], n: int) -> bool:
    """Whether row ``n`` counts: no later row that counts itself takes it back."""
    op = rows[n]["op"]
    return not any(op in edit_log.undoes(r) and in_force(rows, k) for k, r in enumerate(rows) if k > n)


def remaining(rows: list[dict]) -> list[dict]:
    return [r for n, r in enumerate(rows) if "set" in r and in_force(rows, n)]


def made_by(start: dict, changes: list[dict]) -> dict:
    """The entries, by a plain dictionary: each change that has what it needs, in order."""
    entries = dict(start)
    for r in changes:
        if all(k in entries for k in r.get("needs", [])):
            for c in r["set"]:
                if "drop" in c:
                    entries.pop(c["entry"], None)
                else:
                    entries[c["entry"]] = c["to"]
    return entries


def play(take: Path, moves: list) -> None:
    """Take the steps a person or an agent takes, by the same calls the studio and the commands make."""
    for kind, what, *more in moves:
        rows = edit_log.load(take)["operations"]
        changes = [r["op"] for r in rows if "set" in r]
        if kind == "change":
            sets = [{"entry": k, "drop": True} if drop else {"entry": k, "to": v} for (k, v), drop in what["set"]]
            edit_log.write(take, [eh.row(what["by"], say="A change", set=sets, needs=what["needs"])])
        elif kind == "hand":
            entry, value = what
            doc = edit_log.document(edit_log._entries(read(take)) | edit_log.file_part({entry: value}))
            (take / "edits.json").write_text(json.dumps(doc))
        elif kind == "last":
            alone_or_with_it(take, eh.latest(rows)[0], False)
        elif changes and kind == "undo":
            alone_or_with_it(take, changes[what % len(changes)], more[0])
        elif changes and kind == "redo":
            put_back(take, changes[what % len(changes)])
        elif changes:
            eh.act(take, kind, op=changes[what % len(changes)], by="person")


def put_back(take: Path, op: str) -> None:
    """The named change counts again, and no other one came or went."""
    before = {r["op"] for r in remaining(edit_log.load(take)["operations"])}
    got = eh.act(take, "redo", op=op, by="person")
    after = {r["op"] for r in remaining(edit_log.load(take)["operations"])}
    assert got["changed"] == (op not in before) and after == before | {op}


def alone_or_with_it(take: Path, op: str | None, alone: bool) -> None:
    before = {r["op"] for r in remaining(edit_log.load(take)["operations"])}
    got = eh.act(take, "undo", op=op, by="person", alone=alone)
    if got["ask"]:
        assert not alone and not got["changed"], "a question changes nothing; undoing only this one asks nothing"
        got = eh.act(take, "undo", op=op, by="person", agreed=[a["op"] for a in got["ask"]])
    elif got["changed"]:
        after = {r["op"] for r in remaining(edit_log.load(take)["operations"])}
        assert before - after == {op}, "exactly this change went, every later one is still there"


CHANGES = st.lists(st.tuples(st.just("change"), CHANGE), min_size=2, max_size=6)


@settings(max_examples=150, deadline=None, suppress_health_check=SLOW)
@given(start=START, first=CHANGES, then=st.lists(STEP, min_size=2, max_size=10))
def test_the_edit_is_what_the_remaining_changes_make(tmp_path_factory, start, first, then):
    folder = tmp_path_factory.mktemp("both")
    take = project(folder / "played", start)
    play(take, [*first, *then])
    rows = edit_log.load(take)["operations"]
    want = made_by(start, remaining(rows))
    assert edit_log.snapshot(take) == want
    assert edit_log._entries(read(take)) == edit_log.file_part(want)
    left = [r | {"by": "person"} if r["by"] == "file" else r for r in remaining(rows)]
    fresh = project(folder / "fresh", start)
    for r in left:
        edit_log.write(fresh, [r])
    assert edit_log.settle(take)
    assert edit_log.snapshot(take) == edit_log.snapshot(fresh)
    assert edit_log._entries(read(take)) == edit_log._entries(read(fresh))
    assert [c["op"] for c in eh.view(edit_log.load(take))["changes"] if c["state"] != "undone"] == [r["op"] for r in left]


@settings(max_examples=60, deadline=None, suppress_health_check=SLOW)
@given(start=START, changes=st.lists(CHANGE, min_size=1, max_size=6), data=st.data())
def test_undone_in_any_order_is_the_start(tmp_path_factory, start, changes, data):
    take = project(tmp_path_factory.mktemp("both") / "take", start)
    first, entries = read(take), edit_log.snapshot(take)
    play(take, [("change", c) for c in changes])
    ops = [r["op"] for r in edit_log.load(take)["operations"]]
    for op in data.draw(st.permutations(ops)):
        assert eh.act(take, "undo", op=op, by="person", alone=True)["changed"]
    assert edit_log.snapshot(take) == entries
    assert edit_log._entries(read(take)) == edit_log._entries(first)


# ----------------------------------------------------------------------- several things at one place, and their order
TWIN = {
    "overlays": lambda n: {"sid": 3, "kind": "callout", "params": {"text": f"text {n}"}},
    "shorts": lambda n: {"from": 3, "to": 4 + n},
}
WHO = st.sampled_from(["hand", "writer"])
AT = st.integers(0, 9)
TWIN_STEP = st.one_of(
    st.tuples(st.just("add"), WHO, AT),
    st.tuples(st.just("add"), WHO, AT),
    st.tuples(st.just("take out"), WHO, AT),
    st.tuples(st.just("other"), WHO, AT),
    st.tuples(st.just("undo"), WHO, AT),
    st.tuples(st.just("undo"), WHO, AT),
    st.tuples(st.just("redo"), WHO, AT),
    st.tuples(st.just("back"), WHO, AT),
)


@pytest.mark.parametrize("section", TWIN)
@settings(max_examples=80, deadline=None, suppress_health_check=SLOW)
@given(moves=st.lists(TWIN_STEP, min_size=3, max_size=14))
def test_two_of_a_kind_at_one_place_are_never_mixed_up(tmp_path_factory, section, moves):
    """Each thing is in the file exactly while the change that put it there counts and none that took it out does, whoever
    wrote the file and wherever in the list it stands."""
    take = tmp_path_factory.mktemp("take")
    made, gone = {}, {}  # change -> the thing it put in, or took out
    text = functools.partial(json.dumps, sort_keys=True)
    for n, (kind, who, at) in enumerate(moves):
        doc, ops = read(take), [r["op"] for r in edit_log.load(take)["operations"] if "set" in r]
        there = doc.get(section, [])
        if kind in ("add", "take out", "other"):
            if kind == "add":
                thing = TWIN[section](n)
                now = doc | {section: [*there[: at % (len(there) + 1)], thing, *there[at % (len(there) + 1) :]]}
            elif kind == "take out" and there:
                thing = there[at % len(there)]
                now = doc | {section: [x for x in there if x != thing]}
            else:
                thing, now = None, doc | {"cut": [*doc.get("cut", []), 100 + n]}
            if who == "hand":
                (take / "edits.json").write_text(json.dumps(now))
            else:
                edit_log.write(take, eh.steps(take, doc, now, [], "person", []))
            op = edit_log.load(take)["operations"][-1]["op"]
            assert op not in ops, "one change"
            if thing is not None:
                (made if kind == "add" else gone)[op] = text(thing)
        elif ops and kind == "undo":
            alone_or_with_it(take, ops[at % len(ops)], True)
        elif ops and kind == "redo":
            put_back(take, ops[at % len(ops)])
        elif ops:
            eh.act(take, "back", op=ops[at % len(ops)], by="person")
        on = {r["op"] for r in remaining(edit_log.load(take)["operations"])}
        want = {t for op, t in made.items() if op in on} - {t for op, t in gone.items() if op in on}
        assert sorted(map(text, read(take).get(section, []))) == sorted(want)


@settings(max_examples=80, deadline=None, suppress_health_check=SLOW)
@given(orders=st.lists(st.tuples(WHO, st.permutations(range(4)), st.integers(1, 4)), min_size=2, max_size=6), to=AT, back=AT)
def test_going_back_gives_the_same_list_in_the_same_order(tmp_path_factory, orders, to, back):
    take = tmp_path_factory.mktemp("take")
    seen = {}
    for who, order, many in orders:
        doc = DOC | {"shorts": [{"from": n, "to": 9} for n in order[:many]], "captions": [{"t": n, "hide": True} for n in order]}
        was = edit_log.load(take)["operations"]
        if who == "hand":
            (take / "edits.json").write_text(json.dumps(doc))
        else:
            edit_log.write(take, eh.steps(take, read(take), doc, [], "person", []))
        rows = edit_log.load(take)["operations"]
        assert (len(rows) > len(was)) == (bool(seen) is False or doc != list(seen.values())[-1])
        seen[rows[-1]["op"]] = doc
    for at in (to, back):
        op = list(seen)[at % len(seen)]
        eh.act(take, "back", op=op, by="person")
        assert read(take) == seen[op]
        assert eh.compare(edit_log.load(take), op, None) == []


# ------------------------------------------------------------------------------------------------ what is made again
def keys(ctx) -> dict[str, str]:
    skip = {"ingest", "analyze"}  # they need a recording, and read no edits
    fresh = type(ctx)(take=ctx.take, outdir=ctx.outdir, profile=deepcopy(ctx.profile))  # with this video's own settings
    return {n: cache_key(fresh, s, "engine") for n, s in load_stages().items() if n not in skip}


@pytest.fixture
def one_code(monkeypatch):
    """The code stays as it is while a test runs: it is read once."""
    monkeypatch.setattr(cache, "code_fingerprint", functools.cache(cache.code_fingerprint))


# one kind of edit at a time, each read by other steps, then steps back and forth over them
READ = st.sampled_from(sorted({"cut", "captions", "thumbnail", "moves", "broll", "shorts", "redact", "graphics", "scenes", "type", "profile"})).flatmap(EDITS.__getitem__).map(lambda c: {"set": [(c, False)], "needs": [], "by": "person"})  # fmt: skip
BACK = st.one_of(
    st.tuples(st.just("undo"), st.integers(0, 5), st.booleans()),
    st.tuples(st.just("redo"), st.integers(0, 5), st.just(None)),
    st.tuples(st.just("last"), st.just(None), st.just(None)),
)


@settings(max_examples=20, deadline=None, suppress_health_check=SLOW)
@given(
    first=st.lists(st.tuples(st.just("change"), READ), min_size=2, max_size=3),
    moves=st.lists(st.one_of(st.tuples(st.just("change"), READ), BACK, BACK), min_size=2, max_size=4),
)
def test_only_the_steps_a_change_touches_are_made_again(ctx_factory, one_code, first, moves):
    """After each step the stages whose own key moved are those that read what is different, no more and no fewer. A
    setting set to what it was moves no key, so for a setting the readers are the most there can be."""
    ctx = ctx_factory(
        **{"retakes.script": "script.txt", "cards.enabled": True, "scenes.enabled": True, "graphics.type": {"where": "all"}}
    )
    for f in ("edits.json", "edit-log.ndjson"):
        (ctx.take / f).unlink(missing_ok=True)
    (ctx.take / "script.txt").write_text("One line.\n")
    seen = {"{}": keys(ctx)}
    stages = load_stages()
    play(ctx.take, first)
    for move in moves:
        was, had = read(ctx.take), keys(ctx)
        play(ctx.take, [move])
        now, have = read(ctx.take), keys(ctx)
        changed = {n for n in have if have[n] != had[n]}
        entries = {c["entry"] for c in fx._changed(was, now)}
        sections = {k.partition("/")[0] for k in entries} - {"profile"}
        flips = {"redact"} if bool(was.get("redact")) != bool(now.get("redact")) else set()
        values = {k.partition("/")[2] for k in entries if k.startswith("profile/")}
        assert fx.readers(stages, sections, flips, set()) <= changed <= fx.readers(stages, sections, flips, values), (was, now)
        decided = {k: v for k, v in now.items() if k != "schema" and v not in ([], {})}
        same = seen.setdefault(json.dumps(decided, sort_keys=True), have)
        assert same == have, "the same edit finds the same results, whatever way led to it"
