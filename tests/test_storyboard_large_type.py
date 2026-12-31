"""The spoken words as large type in the storyboard, and the step that follows it (#1047)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from rushes.artifacts import read_artifact
from rushes.stages import spokentype as st
from rushes.storyboard import approve, bind, check, edits, large_type, pins, read

from .conftest import answer, became
from .test_spokentype_stage import FPS, ONE, SENTENCE, run  # noqa: F401 - run is a fixture

WORDS = [{"w": w, "t0": 0.5 + 0.22 * i, "t1": 0.7 + 0.22 * i} for i, w in enumerate(SENTENCE.split())]
BEAT = {"id": "b1", "keep": True, "rank": 1.0, "why": "", "at": {"file": "cam.mp4", "t0": 0.5, "t1": WORDS[-1]["t1"]}}
BEAT |= {"heard": {"text": SENTENCE, "trims": []}, "seen": {"kind": "speaker"}, "next": None}
DOC = {"title": "", "beats": [BEAT], "left_out": [], "spelling": [], "music": None, "thumbnail": None, "chapters": []}


@pytest.fixture
def board(run, monkeypatch):  # noqa: F811
    """A take with its light copy: ``go(entries, **graphics.type)`` -> (ctx, what the storyboard shows, what was said)."""

    def go(entries=None, faces=ONE, **keys):  # noqa: ANN001
        ctx, _ = run(faces=faces, **keys)
        rushes = ctx.take / "_rushes"
        row = read.look_at_file(ctx.take / "cam.mp4", ctx.take, rushes / "hashes.json", rushes / read.LOOK_DIR)
        for piece in read.pieces_of(row):
            read.light_copy(row, piece, 2)
        files = {"cam.mp4": {"key": row["dir"].rsplit("/", 1)[-1], "width": 640, "height": 360, "light": [True], "voice": True}}
        seen = [(round(k / 5, 2), [list(b) for b in faces]) for k in range(21)]
        monkeypatch.setattr(large_type, "faces", lambda *_: seen)
        said = edits.words_of(DOC, {"cam.mp4": WORDS})
        got = large_type.make(ctx.take, ctx.outdir, ctx.profile, DOC, said, entries or {}, files)
        return ctx, got, large_type.attach(said, got)

    return go


def follow(ctx, said, entries=None) -> tuple[dict, list[dict]]:  # noqa: ANN001
    """Approve what the storyboard shows and run the step again: (work/type.json, what it says it did)."""
    parts = approve.parts_of(DOC, entries or {}, said)
    approved = {"parts": parts, "heard": {"cam.mp4": [[w["w"], w["t0"], w["t1"]] for w in WORDS]}, "chapters": [], "spelling": []}
    approved |= {"title": "", "music": None}
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    rows = bind.fit(approved, read_artifact(ctx.w("words.json"), "words"), ingest)
    pins.write(ctx.work, {"spokentype": bind.pins_of(approved, rows, ingest)["spokentype"]})
    st.spokentype(ctx)
    return read_artifact(ctx.w("type.json"), "type"), read_artifact(ctx.w("followed/spokentype.json"), "followed")["rows"]


def test_off_is_nothing(tmp_path):
    profile = SimpleNamespace(get=lambda key, default=None: default)
    said = {"b1": {"words": []}}
    got = large_type.Maker().view(tmp_path, tmp_path, profile, DOC, said, {}, {})
    assert got == (None, said) and not list(tmp_path.iterdir())
    assert "type" not in approve.parts_of(DOC, {}, edits.words_of(DOC, {"cam.mp4": WORDS}))[0]


def test_the_render_stands_where_the_storyboard_did(board):
    ctx, got, said = board()
    shown = got["parts"]["b1"]
    assert shown and got["style"]["fonts"] == "editorial"
    doc, rows = follow(ctx, said)
    assert {became(r) for r in rows} == {"followed"} and len(rows) == len(shown) + 1
    assert [" ".join(w["text"] for w in g["words"]) for g in doc["groups"]] == [g["text"] for g in shown]
    for g, s in zip(doc["groups"], shown):
        assert g["box"] == pytest.approx(s["box"], abs=2e-3)
        assert [w["size"] for w in g["words"]] == pytest.approx([w["size"] for w in s["words"]], abs=1e-4)
        assert [w["line"] for w in g["words"]] == [n for n, k in enumerate(s["lines"]) for _ in range(k)]
        start = s["t"] - 0.0  # one piece from the start of the recording: both clocks agree
        assert g["f0"] / FPS == pytest.approx(start, abs=0.04)
        assert [w["f"] / FPS - start for w in g["words"]] == pytest.approx([w["d"] for w in s["words"]], abs=0.08)


def test_a_place_taken_in_the_full_picture_is_left_and_said(board, monkeypatch):
    ctx, got, said = board()
    x, y, w, h = got["parts"]["b1"][0]["box"]
    real = st.look

    def crowded(*a):  # noqa: ANN002
        maps = real(*a)
        n, mh, mw = maps.people.shape
        maps.people[:, int(y * mh) : int((y + h / 2) * mh), int(x * mw) : int((x + w) * mw)] = 255
        return maps

    monkeypatch.setattr(st, "look", crowded)
    doc, rows = follow(ctx, said)
    approved, _, _ = _approved(approve.parts_of(DOC, {}, said), ctx)
    assert {became(r) for r in rows} == {"followed"} and not check.missing(ctx, "spokentype", approved), "no fault"
    assert all(g["box"][1] != pytest.approx(y, abs=1e-3) for g in doc["groups"] if g["w0"] == 0)


def test_a_change_by_hand_shows_in_both(board):
    entry = {"beats/b1/type@500": {"type": {"text": "Something else entirely", "place": [0.3, 0.7], "size": 0.8, "words": 4}}}
    ctx, got, said = board(entry)
    first = got["parts"]["b1"][0]
    assert first["text"] == "Something else entirely" and first["place"] == pytest.approx([0.3, 0.7], abs=0.01)
    assert first["edit"]["size"] == 0.8
    doc, rows = follow(ctx, said, entry)
    assert " ".join(w["text"] for w in doc["groups"][0]["words"]) == "Something else entirely"
    assert doc["groups"][0]["box"] == pytest.approx(first["box"], abs=2e-3)
    assert became(next(r for r in rows if r["key"].startswith("b1/type:"))) == "followed"


def test_a_block_turned_off_is_in_neither(board):
    _, before, _ = board()
    n = len(before["parts"]["b1"])
    entry = {"beats/b1/type@500": {"type": {"off": True}}}
    ctx, got, said = board(entry)
    assert len(got["parts"]["b1"]) == n - 1
    doc, _ = follow(ctx, said, entry)
    assert len(doc["groups"]) == n - 1 and all(g["w0"] > 0 for g in doc["groups"])


def test_the_page_may_only_send_what_the_step_understands():
    said = edits.words_of(DOC, {"cam.mp4": WORDS})
    good = {"set": [{"entry": "beats/b1/type@500", "to": {"type": {"text": "Hello", "lines": [1], "off": True}}}]}
    edits.check(DOC, said, good)
    edits.check(DOC, said, {"set": [{"entry": "beats/b1/type@500"}]})
    for bad in ({"type": {"place": [2, 0]}}, {"type": {"font": "x"}}, {"type": {}}, {"text": "x"}, {"type": {"size": True}}):
        with pytest.raises(Exception, match="large words"):
            edits.check(DOC, said, {"set": [{"entry": "beats/b1/type@500", "to": bad}]})


def test_the_blocks_are_kept_for_the_state_they_belong_to(board):
    ctx, got, said = board()
    files = {"cam.mp4": {"key": "x", "light": [True]}}
    kept = json.loads((ctx.outdir / "work" / "storyboard" / large_type.FILE).read_text(encoding="utf-8"))
    assert large_type.kept(ctx.outdir, kept["state"]) == kept and large_type.kept(ctx.outdir, "other") is None
    a = large_type.state_of(DOC, said, {}, files)[0]
    assert a != large_type.state_of(DOC, said, {"beats/b1/type@500": {"type": {"off": True}}}, files)[0]
    assert a != large_type.state_of(DOC, said, {"beats/b1/start": {"t0": 1.2}}, files)[0]


def test_without_a_face_finder_nothing_is_asked_of_the_step(board, monkeypatch):
    ctx, _, said = board()
    (ctx.outdir / "work" / "storyboard" / large_type.FILE).unlink()
    monkeypatch.setattr(large_type, "faces", lambda *_: None)
    files = {
        "cam.mp4": {
            "key": next((ctx.take / "_rushes" / read.LOOK_DIR).iterdir()).name,
            "width": 640,
            "height": 360,
            "light": [True],
        }
    }
    monkeypatch.setattr("rushes.serve.storyboard.Boards.files", lambda *_: files)
    got = large_type.placed(ctx.take, ctx.outdir, ctx.profile, DOC, "", {}, said)
    assert "type" not in got["b1"]
    assert "spokentype" not in bind.pins_of(*_approved(approve.parts_of(DOC, {}, got), ctx))


def _approved(parts, ctx):
    approved = {"parts": parts, "heard": {"cam.mp4": [[w["w"], w["t0"], w["t1"]] for w in WORDS]}, "chapters": [], "spelling": []}
    ingest = read_artifact(ctx.w("ingest.json"), "ingest")
    approved |= {"title": "", "music": None}
    return approved, bind.fit(approved, read_artifact(ctx.w("words.json"), "words"), ingest), ingest


def test_a_change_is_recorded_the_way_the_page_sends_it(tmp_path):
    """Through the history itself, not only this module's own check."""
    from rushes import edit_history, edit_log

    row = edit_history.row("person", say="Smaller", set=[{"entry": "beats/b1/type@500", "to": {"type": {"size": 0.91}}}])
    edit_log.write(tmp_path, [row])
    assert large_type.edits_of(edit_log.snapshot(tmp_path), "b1")


def test_a_sentence_that_opened_with_a_hesitation_starts_with_a_capital():
    """As the captions and the finished video write it."""
    words = [["That's it.", 0.0, 0.5], ["Um,", 0.6, 0.9], ["and", 1.0, 1.2], ["so", 1.2, 1.4], ["we", 1.4, 1.6], ["go.", 1.6, 2]]
    got = large_type.sentences(words, [[0.0, 2.0]], {})
    assert [w.text for w in got[-1].words] == ["And", "so", "we", "go."]


def test_a_drawn_scene_has_the_picture_to_itself(board, monkeypatch):
    """The same choice as in the finished video: the captions say what is said under the drawing."""
    from rushes.storyboard import drawn

    ctx, got, _ = board()
    assert got["parts"]["b1"]
    shown = [{"part": "b1", "at": 0.5, "dur": 0.4, "score": {}}]
    monkeypatch.setattr(drawn, "scenes_of", lambda *_: shown)
    _, got, said = board()
    assert got["parts"]["b1"] == []
    assert follow(ctx, said)[0]["groups"] == []


def test_a_scene_drawn_by_hand_places_the_words_anew():
    said = edits.words_of(DOC, {"cam.mp4": WORDS})
    by_hand = {"scenes/0.5": {"t": 0.5, "hide": True}}
    assert large_type.state_of(DOC, said, {}, {})[0] != large_type.state_of(DOC, said, by_hand, {})[0]


@pytest.mark.parametrize(("key", "value"), [("captions.mode", "off"), ("captions.burn", False)])
def test_caption_visibility_changes_placement_cache(key, value):
    from rushes import profiles  # noqa: PLC0415

    said = edits.words_of(DOC, {"cam.mp4": WORDS})
    assert large_type.state_of(DOC, said, {}, {})[0] != large_type.state_of(DOC, said, {f"profile/{key}": value}, {})[0]
    style = profiles.load("talking-head")
    before = large_type.look_of(style)
    style.values[key] = value
    assert large_type.look_of(style) != before


def test_a_copy_that_was_stopped_is_no_damaged_recording(run, monkeypatch, tmp_path):  # noqa: F811
    """ffmpeg closes a short but valid file when it is told to end; one kept from before that says so is made again."""
    from subprocess import CompletedProcess

    ctx, _ = run(faces=ONE)
    rushes = ctx.take / "_rushes"
    row = read.look_at_file(ctx.take / "cam.mp4", ctx.take, rushes / "hashes.json", rushes / read.LOOK_DIR)
    piece = read.pieces_of(row)[0]
    real = read.in_the_background

    def short(code):
        def go(cmd, hurry=False):
            at = cmd.index("-t")
            real([*cmd[:at], "-t", "1.0", *cmd[at + 2 :]], hurry)
            return CompletedProcess(cmd, code, b"", b"")

        return go

    note = read.Path(row["dir"]) / "light" / "000.json"
    monkeypatch.setattr(read, "in_the_background", short(255))
    with pytest.raises(read.Stopped):
        read.light_copy(row, piece, 2)
    with pytest.raises(KeyboardInterrupt):  # a storyboard being made stops with it, and calls nothing damaged
        read.Reader(ctx).read()
    assert not note.exists()
    monkeypatch.setattr(read, "in_the_background", short(0))
    assert read.light_copy(row, piece, 2)["bad"]  # this one ends early by itself: damaged
    old = json.loads(note.read_text())
    del old["ended"]  # as an older Rushes kept it
    note.write_text(json.dumps(old))
    monkeypatch.setattr(read, "in_the_background", real)
    assert read.light_copy(row, piece, 2)["bad"] == []


@pytest.mark.parametrize(("yaw", "side"), [(-0.3, -1), (0.3, 1)])
def test_the_sketch_puts_the_words_where_the_speaker_looks(board, monkeypatch, yaw, side):
    """As the finished video does (#1047): the approved side is the one the page showed."""
    real = large_type.make

    def looking(*a):  # noqa: ANN002, ANN202
        monkeypatch.setattr(large_type, "faces", lambda *_: [(round(k / 5, 2), [list(b) for b in ONE], yaw) for k in range(21)])
        return real(*a)

    monkeypatch.setattr(large_type, "make", looking)
    _, got, _ = board()
    assert {g["side"] for g in got["parts"]["b1"]} == {side}


def test_the_look_of_a_face_is_kept_with_the_light_copies(tmp_path):
    from rushes.engines.face import FaceRes

    (tmp_path / "light").mkdir()
    rows = tmp_path / "rows.jsonl"
    rows.write_text(json.dumps({"t": 0.2, "boxes": [[0.4, 0.2, 0.1, 0.2, 0.9]], "yaw": -0.31}) + "\n")
    asked = []

    def run_(req, _ctx):  # noqa: ANN001, ANN202
        asked.append(req)
        return FaceRes(path=rows)

    ctx = SimpleNamespace(engines=SimpleNamespace(select=lambda _kind: SimpleNamespace(run=run_)))
    want = [(0.2, [[0.4, 0.2, 0.1, 0.2]], -0.31)]
    assert large_type.faces(ctx, tmp_path, 1) == want and large_type.faces(ctx, tmp_path, 1) == want and len(asked) == 1


def test_a_block_moved_in_time_plays_later_in_the_sketch_too(board):
    """Its words come together, as in the finished video; the entry stays on the word it starts with."""
    entry = {"beats/b1/type@500": {"type": {"shift": -0.2}}}
    ctx, got, said = board(entry)
    first = got["parts"]["b1"][0]
    assert first["t"] == pytest.approx(0.5) and first["late"] == pytest.approx(-0.08, abs=0.04)  # its part starts there
    doc, _ = follow(ctx, said, entry)
    assert doc["groups"][0]["f0"] / FPS == pytest.approx(0.5 + first["late"], abs=0.05)


def test_an_edited_block_moves_after_rejection_or_keeps_its_words_in_captions(board):
    from rushes.profiles import load
    from rushes.stages.captions import captions

    text = "The train leaves at one."
    entry = {"beats/b1/type@500": {"type": {"text": text, "words": 5}}}
    ctx, _, said = board(entry, faces=())
    doc, _ = follow(ctx, said, entry)
    first = doc["groups"][0]
    assert first.get("edited")
    bad = {**first, "fault": "face"}
    ctx.w("qa-heal.json").write_text(json.dumps({"type": [bad]}))
    moved, rows = follow(ctx, said, entry)
    g = moved["groups"][0]
    assert " ".join(w["text"] for w in g["words"]) == text and g["box"] != first["box"]
    assert became(next(r for r in rows if r["key"].startswith("b1/type:"))) == "followed"
    ctx.w("qa-heal.json").write_text(json.dumps({"type": [{**bad, "box": [0, 0, 1, 1]}]}))
    left, rows = follow(ctx, said, entry)
    assert not left["groups"] and "caption" in left["skipped"][0]["why"]
    ctx.stage = "captions"
    ctx.profile = load(
        "talking-head", hardware="cpu", overrides=["graphics.type.where=all", "render.width=640", "render.height=360"]
    )
    captions(ctx)
    shown = read_artifact(ctx.w("words_out.json"), "words_out")
    assert " ".join(w[2] for w in shown).startswith(text)
    for ext in ("srt", "vtt"):
        assert text in ctx.o(f"captions.{ext}").read_text(encoding="utf-8")


def test_the_approval_answer_is_restored_with_the_words(ctx_factory, monkeypatch):
    from rushes import kept, pipeline

    ctx = ctx_factory()
    stage = pipeline.load_stages()["spokentype"]
    monkeypatch.setattr(kept, "FREE_GB", 0)
    st._empty(ctx, "off", "off")
    ask = {"id": "part", "key": "part/type0"}
    pins.record(ctx, stage.name, [ask])
    pipeline._record_produced(ctx, stage.name, "first", {}, stage)
    pipeline.mark(ctx, stage.name, "done", key="first")
    kept.before_writing(ctx, stage)
    pins.record(ctx, stage.name, [ask], {ask["key"]: "missing"})
    assert kept.bring_one(ctx, stage, "first")
    assert read_artifact(ctx.w("followed/spokentype.json"), "followed")["rows"] == [answer(ask)]


@pytest.mark.parametrize(
    "edit",
    [
        {"off": True},
        {"text": "New words"},
        {"shift": 0.1},
        {"size": 0.9},
        {"words": 5},
        {"big": 1},
        {"lines": [2, 2, 3]},
        {"place": [0.3, 0.7]},
    ],
)
def test_review_changes_only_the_named_large_words(board, edit):
    ctx, _, said = board()
    (ctx.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "type": [{"t": 0.5, **edit}]}))
    doc, rows = follow(ctx, said)
    approved, assignments, ingest = _approved(approve.parts_of(DOC, {}, said), ctx)
    assert not check.missing(ctx, "spokentype", approved)
    docs = {n: read_artifact(ctx.w(f"{n}.json"), n) for n in ("words", "edl", "ingest", "type")}
    docs |= {"edits": dict(ctx.edits()), "run": ctx.outdir}
    cut = [answer(a) for a in bind.pins_of(approved, assignments, ingest)["cut"]]
    result = check.match(approved, docs, {"cut": cut, "spokentype": rows}, None, {})
    assert not result["faults"] and result["states"][rows[1]["key"]] == ("off" if edit.get("off") else "done")
    stale = docs | {"edits": {"type": [{"t": 0.5, "text": "Not made"}]}}
    assert check.match(approved, stale, {"cut": cut, "spokentype": rows}, None, {})["faults"] == 1
    assert [d["key"] for d in result["differences"]] == [rows[1]["key"]]
    if "words" in edit:
        assert doc["groups"][0]["w1"] + 1 == edit["words"]
    if edit.get("text"):
        docs["type"]["groups"][0]["words"][0]["text"] = "Other"
        assert check.match(approved, docs, {"cut": cut, "spokentype": rows}, None, {})["faults"] == 1
    if edit.get("off"):
        assert not any(g["w0"] == 0 for g in doc["groups"])
        (ctx.take / "edits.json").unlink()
        assert check.missing(ctx, "spokentype", approved)


@pytest.mark.parametrize("loss", ["scene", "clip", "empty clip", "overlay", "master", "words", "moment"])
def test_large_words_need_their_own_drawing(board, loss):
    from rushes.artifacts import write_artifact

    ctx, _, said = board()
    doc, rows = follow(ctx, said)
    approved, assignments, ingest = _approved(approve.parts_of(DOC, {}, said), ctx)
    docs = {n: read_artifact(ctx.w(f"{n}.json"), n) for n in ("words", "edl", "ingest")}
    docs |= {"edits": {}, "run": ctx.outdir, "type": doc, "master": {"overlay_ids": [s["id"] for s in doc["scenes"]]}}
    cut = [answer(a) for a in bind.pins_of(approved, assignments, ingest)["cut"]]
    judge = lambda: check.match(approved, docs, {"cut": cut, "spokentype": rows}, None, {})["faults"]  # noqa: E731
    assert not check.missing(ctx, "spokentype", approved) and not judge()
    clip = ctx.outdir / doc["scenes"][0]["clip"]
    if loss == "scene":
        doc["scenes"] = []
    elif loss == "clip":
        clip.unlink()
    elif loss == "empty clip":
        clip.write_bytes(b"")
    elif loss == "overlay":
        ctx.w("overlays/spokentype.json").unlink()
    elif loss == "master":
        docs["master"]["overlay_ids"] = []
    elif loss == "words":
        doc["groups"][0]["words"][0]["text"] = "Other"
    else:
        doc["groups"][0]["f0"] += 45
    write_artifact(ctx.w("type.json"), "type", doc)
    assert judge()
    if loss != "master":  # the finished video comes later than this step
        assert "the large words" in check.missing(ctx, "spokentype", approved)[0]


def test_repeated_opening_has_its_own_large_words(board):
    from rushes.artifacts import write_artifact
    from rushes.stages.cut import timeline

    ctx, _, said = board()
    (body,) = approve.parts_of(DOC, {}, said)
    opening = body | {"again": True, "id": "open"}
    approved, rows, ingest = _approved([opening, body], ctx)
    asks = bind.pins_of(approved, rows, ingest)["spokentype"]
    pins.write(ctx.work, {"spokentype": asks})
    edl = read_artifact(ctx.w("edl.json"), "edl")
    edl["pieces"].insert(0, edl["pieces"][0] | {"cold_open": True})
    edl["runtime"] = timeline(edl["pieces"], FPS)
    write_artifact(ctx.w("edl.json"), "edl", edl)
    st.spokentype(ctx)
    assert not check.missing(ctx, "spokentype", approved)
    doc = read_artifact(ctx.w("type.json"), "type")
    assert [g["id"] for g in doc["groups"]] == [a["key"] for a in asks[1:]]
    (ctx.take / "edits.json").write_text(
        json.dumps({"schema": "rushes.edits/2", "type": [{"t": 0.5, "ask": asks[1]["key"], "off": True}]})
    )
    st.spokentype(ctx)
    assert not check.missing(ctx, "spokentype", approved)
    doc = read_artifact(ctx.w("type.json"), "type")
    assert [g["id"] for g in doc["groups"]] == [a["key"] for a in asks[2:]]
    doc["groups"].pop()
    write_artifact(ctx.w("type.json"), "type", doc)
    assert check.missing(ctx, "spokentype", approved)


def test_large_word_history_identifies_a_repeated_opening():
    from rushes.edit_log import key_of

    keys = {key_of("type", {"t": 0.5, "ask": f"{name}/type0"}) for name in ("open", "b1")}
    assert len(keys) == 2
    assert key_of("type", {"t": 0.5}) == "0.5"
