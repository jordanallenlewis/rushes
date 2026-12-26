"""The storyboard in the one history: what its edits, an approval and its withdrawal make again, and their undo (#850)."""

import json

import pytest

from rushes import edit_effects as fx
from rushes import edit_history, edit_log, kept
from rushes.pipeline import load_stages, load_state, stage_enabled
from rushes.storyboard import approve, bind, pins

from .test_storyboard_approve import approve_cli, board, ctx_of, go, started  # noqa: F401 - a fixture


def note(run, say, op, **entries):
    """An edit the way the storyboard page sends it."""
    from rushes.serve import storyboard as page

    body = {"operations": [{"op": op, "say": say, "set": [{"entry": k.replace("__", "/"), "to": v} for k, v in entries.items()]}]}
    return page.edit(page.Boards(), run.take, run.out, "talking-head", body)


def entries(run):
    return edit_log.snapshot(run.take)


def parts(run):
    return approve.current(run.take, run.out, "talking-head")[0]["beats"]


def did(names, ctx):
    """The steps that worked: one that is switched off is started as well and does nothing."""
    return {n for n in names if stage_enabled(ctx, load_stages()[n])}


def master(run):
    return (run.out / "out/master.mp4").read_bytes()


@pytest.fixture
def approved_run(sample_run, capsys, started, monkeypatch, share_run):  # noqa: F811
    """The sample with a storyboard, finished before it, then approved and finished again."""
    monkeypatch.setattr(kept, "FREE_GB", 0)  # how full the disk of the test machine is says nothing here

    def make():
        before = {n: r.get("key") for n, r in load_state(ctx_of(sample_run))["stages"].items()}
        board(sample_run, capsys)
        assert approve_cli(sample_run) == 0
        rc, doc = go(sample_run, capsys)
        assert rc == 0, doc
        return before

    sample_run.before = share_run("approved-storyboard", sample_run, make)
    started.clear()
    return sample_run


@pytest.mark.e2e
def test_undoing_a_storyboard_edit_makes_nothing_again(approved_run, capsys, started):  # noqa: F811
    run = approved_run
    ctx, first, last = ctx_of(run), master(run), parts(run)[-1]
    was = entries(run)
    note(run, "Leave out the last part", "o1", **{f"beats/{last['id']}/keep": {"keep": False}})
    # a change that waits for a new approval says so, and what it will make
    told = fx.waiting(ctx, entries(run))
    assert told["approve"] and told["say"].endswith("Once the storyboard is approved.") and "cut" in told["stages"]
    assert approve_cli(run) == 0
    told = fx.waiting(ctx, entries(run))
    assert not told["approve"]
    assert go(run, capsys)[0] == 0
    assert did(started, ctx) and did(started, ctx) <= set(told["stages"])
    assert fx.waiting(ctx, entries(run)) is None
    second = master(run)
    assert second != first
    started.clear()

    got = edit_history.act(run.take, "undo", by="person")
    assert got["changed"] and entries(run) == {k: v for k, v in entries(run).items() if not k.startswith("beats/")}
    told = fx.waiting(ctx, entries(run))
    assert told["kept"] and told["approve"] and told["seconds"] == 0.0, "the earlier result is still here"
    assert approve_cli(run) == 0
    assert go(run, capsys)[0] == 0
    assert started == [] and master(run) == first
    assert {k: v for k, v in entries(run).items() if not k.startswith("storyboard/")} == was

    edit_history.act(run.take, "redo", by="person")
    assert approve_cli(run) == 0 and go(run, capsys)[0] == 0
    assert started == [] and master(run) == second


@pytest.mark.e2e
def test_a_withdrawn_approval_brings_back_the_video_from_before_it(approved_run, capsys, started):  # noqa: F811
    run = approved_run
    ctx, first = ctx_of(run), master(run)
    assert approve_cli(run, "withdraw") == 0
    # somebody who is asked waits for a new approval; what waits is the same video, so nothing is announced
    assert go(run, capsys)[0] != 0 and started == []
    assert master(run) == first
    told = fx.waiting(ctx_of(run, "review.storyboard=off"), entries(run))
    assert told["kept"] and not told["approve"]
    assert go(run, capsys, ask="off")[0] == 0
    assert started == [] and not (run.out / "work/pins").exists()
    assert {n: r.get("key") for n, r in load_state(ctx)["stages"].items()} == run.before
    assert approve_cli(run) == 0
    assert go(run, capsys, ask="off")[0] == 0
    assert started == [] and master(run) == first


@pytest.mark.e2e
def test_undoing_the_sound_and_the_camera_makes_nothing_again(approved_run, capsys, started):  # noqa: F811
    run = approved_run
    ctx, first, key = ctx_of(run), master(run), parts(run)[0]["id"]
    note(run, "No music", "s1", sound={"music": "none"}, strategy__sound={"choice": "none", "by": "person", "entries": ["sound"]})
    note(run, "Move in on the first part", "c1", **{f"beats/{key}/camera": {"camera": "push-in"}})
    told = fx.waiting(ctx, entries(run))
    assert {"audio", "moves"} <= set(told["stages"]) and "cut" not in told["stages"]
    assert approve_cli(run) == 0 and go(run, capsys)[0] == 0
    assert {"audio", "moves"} <= did(started, ctx) <= set(told["stages"])
    started.clear()
    # the answer alone, with the camera decided after it
    got = edit_history.act(run.take, "undo", op="s1", by="person")
    assert got["changed"] and not got["ask"] and "sound" not in entries(run) and f"beats/{key}/camera" in entries(run)
    assert "moves" not in fx.waiting(ctx, entries(run))["stages"]
    edit_history.act(run.take, "undo", op="c1", by="person")
    assert approve_cli(run) == 0 and go(run, capsys)[0] == 0
    assert started == [] and master(run) == first


@pytest.mark.e2e
def test_a_kept_result_belongs_to_its_pins_profile_and_version(approved_run, capsys, monkeypatch):
    run = approved_run
    ctx = ctx_of(run)
    stages = load_stages()
    st = stages["moves"]
    kept.before_writing(ctx, st)
    made = load_state(ctx)["stages"]["moves"]["key"]
    assert kept._found(ctx, st, kept._finished(ctx, st)[1])["key"] == made
    asks, own = approve.asked(ctx), pins.on_disk(ctx.work)
    pins.write(ctx.work, {**own, "moves": [{"key": "x/camera", "id": "x", "words": [], "spans": [[0.0, 1.0]]}]})
    assert kept._found(ctx, st, kept._finished(ctx, st)[1]) is None, "other pins"
    pins.write(ctx.work, own)
    assert kept._found(ctx, st, kept._finished(ctx, st)[1]) is not None
    other = ctx_of(run, "moves.min_cut_step=0.2")
    assert kept._found(other, st, kept._finished(other, st)[1]) is None, "another profile"
    now = entries(run)
    assert kept.still_there(ctx, edit_log.document(now), ctx.profile.values, asks)
    monkeypatch.setattr(st, "version", st.version + 1)
    assert kept._found(ctx, st, kept._finished(ctx, st)[1]) is None, "another version"
    monkeypatch.setattr(kept, "_code", lambda: "another Rushes")
    assert not kept.still_there(ctx, edit_log.document(now), ctx.profile.values, asks), "nothing is promised for it either"


@pytest.mark.e2e
def test_part_of_a_run_promises_nothing_for_the_rest(sample_run, capsys):
    """After ``--to`` the video is still the one from before: nothing may say that it shows the edit."""
    ctx = ctx_of(sample_run)
    assert go(sample_run, capsys, ask=None)[0] == 0
    doc = {"schema": "rushes.edits/2", "captions": [{"t": 0.0, "text": "Other words"}]}
    (sample_run.take / "edits.json").write_text(json.dumps(doc))
    assert go(sample_run, capsys, "--to", "captions", ask=None)[0] == 0
    told = fx.waiting(ctx, entries(sample_run))
    assert told and "render" in told["stages"] and not told["kept"]


# --------------------------------------------------------------------------------------------------- one history
def test_one_history_says_who_made_each_change(sample_run, capsys):
    run = sample_run
    board(run, capsys)
    first, *_, last = parts(run)
    note(
        run,
        "What the video says: the first point",
        "a1",
        **{
            f"beats/{last['id']}/keep": {"keep": True},
            "strategy/point": {"choice": last["id"], "by": "person", "entries": [f"beats/{last['id']}/keep"]},
        },
    )
    note(run, "Play it first", "e1", **{f"order/{last['id']}": {"rank": 0.1}})
    note(run, "Another title", "t1", title="Something else")
    edit_log.write(run.take, [edit_history.row("agent", say="Cut a sentence", set=[{"entry": "cut/1", "to": 1}])])
    edit_log.write(
        run.take, [edit_history.row("person", say="Caption: Hi", set=[{"entry": "captions/1", "to": {"t": 1, "text": "Hi"}}])]
    )
    seen = edit_history.view(edit_log.load(run.take))
    assert [(c["say"].split(":")[0], c["by"]) for c in seen["changes"]] == [
        ("What the video says", "person"), ("Play it first", "person"), ("Another title", "person"),
        ("Cut a sentence", "agent"), ("Caption", "person"),
    ]  # fmt: skip
    # the answer among later changes: what stands on it is named, and offered as one step
    got = edit_history.act(run.take, "undo", op="a1", by="person")
    assert not got["changed"] and [a["op"] for a in got["ask"]] == ["e1"] and "needs a part of the video" in got["ask"][0]["why"]
    got = edit_history.act(run.take, "undo", op="a1", by="person", agreed=["e1"])
    assert got["changed"]
    left = entries(run)
    assert left["title"] == "Something else" and left["cut/1"] == 1 and "captions/1" in left
    assert not any(k.startswith(("strategy/", "beats/", "order/")) for k in left)
    edit_history.act(run.take, "redo", by="person")
    assert entries(run)[f"order/{last['id']}"] == {"rank": 0.1}


def test_the_note_of_the_version_is_no_change_of_its_own():
    pin = edit_history.row("person", set=[{"entry": "storyboard/talking-head", "to": {"rev": "0a0a0a0a"}}])
    edit = edit_history.row("person", say="Another title", set=[{"entry": "title", "to": "New"}])
    seen = edit_history.view({"start": {}, "operations": [pin, edit]})
    assert [c["op"] for c in seen["changes"]] == [edit["op"]] and seen["undo"] == edit["op"]
    seen = edit_history.view({"start": {}, "operations": [pin, edit, edit_history.row("person", undo=edit["op"])]})
    assert seen["undo"] is None and seen["redo"]


def test_an_undo_never_leaves_a_storyboard_nobody_can_play(sample_run, capsys):
    from rushes.contract import RushesError
    from rushes.serve import history as page

    run = sample_run
    board(run, capsys)
    doc = approve.current(run.take, run.out, "talking-head")[0]
    first, *others = [b["id"] for b in [*doc["beats"], *doc["left_out"]] if b["keep"]]
    if not others:
        pytest.skip("the sketch has one part")
    note(run, "Leave out the first", "x1", **{f"beats/{first}/keep": {"keep": False}})
    note(run, "Bring it back", "x2", **{f"beats/{first}/keep": {"keep": True}})
    note(run, "Leave out the others", "x3", **{f"beats/{k}/keep": {"keep": False} for k in others})
    log = (run.take / edit_log.LOG).read_bytes()
    with pytest.raises(RushesError, match="At least one part"):
        page.step(run.take, run.out, "talking-head", [], {"action": "undo", "op": "x2", "agreed": []})
    assert (run.take / edit_log.LOG).read_bytes() == log


def test_opening_a_project_from_before_changes_nothing(sample_run, capsys):
    """A log, an approval and edits of the version before: read, never written."""
    from rushes.serve import history as page

    run = sample_run
    board(run, capsys)
    edit_log.record(
        run.take,
        [
            {
                "schema": edit_log.SCHEMA,
                "op": "old",
                "by": "person",
                "at": "2026-01-01T00:00:00Z",
                "say": "A title",
                "set": [{"entry": "title", "to": "Old"}],
            }
        ],
    )
    assert approve_cli(run) == 0
    files = [run.take / edit_log.LOG, run.out / approve.FILE, run.out / "state.json"]
    was = [p.read_bytes() for p in files]
    seen = page.show(run.take, run.out, "talking-head", [])
    assert [c["say"] for c in seen["changes"]] == ["A title"]
    assert [p.read_bytes() for p in files] == was and not (run.take / "edits.json").exists()


# ------------------------------------------------------------------------------------------- a stretch changed by hand
def recorded(take, pack, *drags):
    """Each drag applied the way Review does it: the document it makes, and the rows it is in the history."""
    from rushes import feedback

    for drag in drags:
        doc = {"schema": "rushes.feedback/1", "decisions": [drag]}
        before = edit_log.document(edit_log.sync(take)["entries"])
        res = feedback.apply(pack, doc, json.loads(json.dumps(before)), scoped=True)
        rows = feedback._history_rows(before, res["edits"], res, doc, pack, {}, [])
        edit_log.write(take, rows)
        yield rows


def test_one_drag_is_one_change(tmp_path):
    """It takes from one list, puts into the other and splits what was there, and goes back as one."""
    from .test_pieces_without_words import _pack

    before = {"schema": "rushes.edits/2", "cut_spans": ["main:1000-2000", "main:5500-7000"], "keep_spans": ["main:14000-15000"]}
    (tmp_path / "edits.json").write_text(json.dumps(before))
    pack = _pack()
    drag = {"id": pack["cuts"][0]["id"], "action": "change", "edges": {"src0": 1.5, "src1": 5.0}}
    ((row,),) = recorded(tmp_path, pack, drag)
    after = json.loads((tmp_path / "edits.json").read_text())
    assert after["cut_spans"] == ["main:1000-1500", "main:5000-5500", "main:5500-7000"]
    assert len(row["set"]) >= 3 and [c["op"] for c in edit_history.view(edit_log.load(tmp_path))["changes"]] == [row["op"]]
    edit_history.act(tmp_path, "undo", by="person")
    assert json.loads((tmp_path / "edits.json").read_text()) == before
    edit_history.act(tmp_path, "redo", by="person")
    assert json.loads((tmp_path / "edits.json").read_text()) == after


def test_a_drag_on_a_stretch_another_drag_made_goes_with_it(tmp_path):
    """The end at 5, then at 4: without the first alone a loose second between 5 and 6 would come back."""
    from .test_pieces_without_words import _pack

    pack = _pack()
    cut = {"id": pack["cuts"][0]["id"], "action": "change"}
    (one,), (two,) = recorded(
        tmp_path, pack, cut | {"edges": {"src0": 2.0, "src1": 5.0}}, cut | {"edges": {"src0": 2.0, "src1": 4.0}}
    )
    got = edit_history.act(tmp_path, "undo", op=one["op"], by="person")
    assert not got["changed"] and [a["op"] for a in got["ask"]] == [two["op"]]
    edit_history.act(tmp_path, "undo", op=one["op"], by="person", agreed=[two["op"]])
    assert not any(k.startswith(("cut_spans", "keep_spans")) for k in edit_log.snapshot(tmp_path))


def test_undoing_a_change_by_hand_gives_the_approved_cut_back(tmp_path):
    from rushes.stages.cut import build_edl

    from .test_storyboard_bind import SILENT, cut_of, rows_of, spans

    ctx, first, _ = cut_of(tmp_path, SILENT, lines=["mm"], duration=10.0)
    assert spans(first) == [(6.0, 8.0), (3.0, 5.0)]
    hand = edit_history.row(
        "person", say="Leave a stretch out", set=[{"entry": "cut_spans/main:6000-7000", "to": "main:6000-7000"}]
    )
    edit_log.write(ctx.take, [hand])
    assert spans(build_edl(ctx)) == [(7.0, 8.0), (3.0, 5.0)] and rows_of(ctx)[0]["state"] == "adjusted", "the hand wins"
    edit_history.act(ctx.take, "undo", op=hand["op"], by="person")
    assert build_edl(ctx)["pieces"] == first["pieces"] and all(r["state"] == "followed" for r in rows_of(ctx))


# ------------------------------------------------------------------------------------------------------- the table
EXAMPLES = {
    "beats": lambda b: {f"beats/{b[0]['id']}/keep": {"keep": False}},
    "camera": lambda b: {f"beats/{b[0]['id']}/camera": {"camera": "push-in"}},
    "seen": lambda b: {f"beats/{b[0]['id']}/seen": {"seen": {"kind": "clip", "file": "take.mp4", "from": 0.0, "hold": 1.0}}},
    "large": lambda b: {f"beats/{b[0]['id']}/type@500": {"type": {"size": 1.1}}},
    "order": lambda b: {f"order/{b[-1]['id']}": {"rank": 0.01}},
    "title": lambda b: {"title": "Another title"},
    "sound": lambda b: {"sound": {"music": "none", "place": "up"}},
    "strategy": lambda b: {"strategy/point": {"choice": "x", "by": "person"}},
    "brief": lambda b: {"brief": "For friends"},
    "offers": lambda b: {"offers/0123abcd": {"left": True}},
}


def test_the_table_of_the_storyboard_is_what_it_asks(sample_run, capsys):
    """Every storyboard edit against the pins it changes, with the steps that read them."""
    run = sample_run
    board(run, capsys)
    ctx = ctx_of(run, "review.storyboard=ask")
    rows = {r["edit"]: r for r in fx.table(ctx.profile)}
    was, waits = approve.wanted(ctx, entries(run))
    assert was and waits
    assert {*was} - {"qa"} <= {*bind.STEPS} and {*EXAMPLES} == {*fx.STORYBOARD} - {"approval", "storyboard"}
    for name, change in EXAMPLES.items():
        asks, _ = approve.wanted(ctx, entries(run) | change(parts(run)))
        got = fx.pinned(load_stages(), was, asks)
        assert got <= set(rows[name]["direct"]), name
        assert bool(got) == bool(rows[name]["direct"]), name
        assert set(rows[name]["after"]) == fx.after(ctx.profile, load_stages(), set(rows[name]["direct"])) - set(
            rows[name]["direct"]
        )
    assert fx.pinned(load_stages(), {}, was) <= set(rows["approval"]["direct"]) == {*bind.STEPS, "matte", "scan", "qa"}
    assert approve.wanted(ctx_of(run, "review.storyboard=off"), entries(run)) == ({}, False)


@pytest.mark.e2e
def test_undo_names_the_generated_picture_that_shows_again(approved_run, capsys, started):  # noqa: F811
    """Picture A, then B, then undo and redo, each approved and run: the record, the package page and the video agree."""
    import subprocess

    from rushes.storyboard import made

    run, key = approved_run, parts(approved_run)[0]["id"]
    given = {
        "kind": "clip",
        "part": key,
        "look": "Calm.",
        "service": "local:pictures",
        "model": "small",
        "version": "1",
        "doubts": [],
        "key": "",
    }

    def picture(words, hue, seed):
        n, path = made.new_place(run.take, words, ".mp4")
        src = ["-f", "lavfi", "-i", f"testsrc2=s=640x360:r=30:d=2,hue=h={hue}"]
        subprocess.run(["ffmpeg", "-v", "error", *src, "-pix_fmt", "yuv420p", str(path)], check=True)
        return made.keep(run.take, n, {**given, "file": path.name, "request": words, "prompt": f"{words}. Calm.", "seed": seed})[
            "file"
        ]

    def show(name, op):
        seen = {"kind": "clip", "file": name, "from": 0.0, "hold": 1.0, "shows": "x"}
        note(run, "Show it", op, **{f"beats/{key}/seen": {"seen": seen}})

    def finished():
        assert approve_cli(run) == 0
        rc, doc = go(run, capsys)
        assert rc == 0, doc["error"]
        rows = json.loads((run.out / "work/decisions.json").read_text())["decisions"]
        meta = json.loads((run.out / "out/meta.json").read_text())
        spans = json.loads((run.out / "work/broll.json").read_text())["spans"]
        said = [[(r["asset"], r["request"], r["seed"]) for r in rows if r.get("of") == "storyboard"]]
        said.append([(r["file"], r["request"], r["seed"]) for r in meta["generated"].get("details", [])])
        assert meta["status"]["containsSyntheticMedia"] is True and "a generated clip" in meta["generated"]["text"]
        said.append([(s["insert"], s["generated"]["request"], s["generated"]["seed"]) for s in spans])
        return said

    a, b = picture("A pine forest", 90, 7), picture("A harbour", 200, 8)
    show(a, "a1")
    assert finished() == [[(a, "A pine forest", 7)]] * 3
    show(b, "b1")
    assert finished() == [[(b, "A harbour", 8)]] * 3
    started.clear()
    edit_history.act(run.take, "undo", by="person")
    assert finished() == [[(a, "A pine forest", 7)]] * 3 and "broll" not in started
    edit_history.act(run.take, "redo", by="person")
    assert finished() == [[(b, "A harbour", 8)]] * 3 and "broll" not in started
