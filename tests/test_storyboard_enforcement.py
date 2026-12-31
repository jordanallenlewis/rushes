"""An approved item must be assigned, made and checked (#1326)."""

import json

import pytest

from rushes import overlays
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.stages import graphics
from rushes.storyboard import approve, bind, check, follow, pins

from .conftest import answer, has_ffmpeg
from .test_graphics import _ctx, fake_graphics  # noqa: F401
from .test_storyboard_bind import ING, approved, part


@pytest.mark.parametrize("item", ["plugin", "picture"])
def test_empty_span_cannot_lose_an_item(item):
    scene = part(2, 41, 45)
    if item == "plugin":
        scene["plugin"] = {"name": "Cinetic", "id": "graphics/cinetic", "t": 41, "anchors": []}
    else:
        scene["seen"] = {"kind": "clip", "file": "river.mp4", "otherwise": scene["seen"]}
    board = approved([scene], [])
    rows = bind.fit(board, [], ING)
    assert not rows[0]["spans"]
    with pytest.raises(RushesError, match="Part 2.*" + ("Cinetic" if item == "plugin" else "river.mp4")):
        bind.pins_of(board, rows)


def test_what_was_not_made_waited(ctx_factory):
    ctx = ctx_factory()
    pins.record(ctx, "graphics", [{"key": k, "id": "a"} for k in ("only", "a/card0", "a/card1")], {}, {"a/card1"})
    rows = read_artifact(ctx.w("followed/graphics.json"), "followed")["rows"]
    assert [r["why"] for r in rows] == ["", pins.WAITED, ""]


@pytest.fixture
def opening(ctx_factory):
    ctx = ctx_factory(**{"thumbnails.width": 640, "thumbnails.height": 360})
    scene = part(1, 0, 4, cards=[{"kind": "title-card", "text": "A river"}])
    board = approved([scene], [])
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    wanted = bind.pins_of(board, bind.fit(board, [], ING))
    pins.write(ctx.work, wanted)
    said = {k: [answer(a) for a in rows] for k, rows in wanted.items()}
    pieces = [{"src0": 0, "src1": 4, "f0": 0, "f1": 120}]
    docs = {"words": [], "ingest": ING, "edl": {"pieces": pieces, "fps": 30}}
    path = ctx.w("title.mov")
    path.write_bytes(b"clip")
    docs["graphics"] = {
        "cues": [
            dict(
                id="g1",
                ask=wanted["graphics"][-1]["key"],
                params={"title": "A river"},
                clip=str(path),
                f0=0,
                f1=60,
                box=dict(x=0, y=0, w=1, h=1),
            )
        ]
    }
    docs["run"] = ctx.outdir
    ctx.stage = "graphics"
    overlays.register(ctx, "g1", "graphic", 0, 2, (0, 0, 1, 1), path, 0)
    ctx.stage = None
    return ctx, board, docs, said


def test_missing_assignment_is_not_an_empty_request(opening):
    ctx, _, _, _ = opening
    pins.path(ctx.work, "graphics").unlink()
    assert pins.asks(ctx, "moves") == []
    with pytest.raises(RushesError, match="Part 1.*A river"):
        pins.asks(ctx, "graphics")


@pytest.mark.parametrize("said_as", ["why", "note"])
def test_reason_is_not_consent(opening, said_as):
    _, board, docs, said = opening
    said["graphics"][-1][said_as] = "the drawing tool stopped"
    docs["graphics"] = {"cues": []}
    result = check.match(board, docs, said, None, {})
    assert result["faults"] == 1 and result["as_approved"] == 0
    assert ("the drawing tool stopped" if said_as == "why" else "missing or repeated") in result["text"]


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_unreadable_title_is_not_verified(opening, monkeypatch):
    ctx, board, docs, said = opening
    path = ctx.w("title.mov")
    path.write_bytes(b"broken")
    docs["graphics"] = {
        "cues": [
            {"id": "g1", "ask": said["graphics"][-1]["key"], "params": {"title": "A river"}, "clip": str(path), "f0": 0, "f1": 60}
        ]
    }
    docs["master"] = {"overlay_ids": ["g1"]}
    film = check.Film(ctx.o("master.mp4"), 30, 0, (320, 180))
    monkeypatch.setattr(film, "frame", lambda f: None)
    result = check.match(board, docs, said, film, {})
    assert result["faults"] and 'the card "A river" could not be read' in result["text"]


def test_duplicate_or_missing_assignment(opening):
    _, board, _, _ = opening
    rows = bind.fit(board, [], ING)
    with pytest.raises(RushesError, match="Part 1"):
        bind.pins_of(board, [])
    board["parts"] *= 2
    with pytest.raises(RushesError, match="Part 1"):
        bind.pins_of(board, rows * 2)


def test_qa_rejects_a_lost_span_even_if_the_cut_gave_a_reason(opening):
    _, board, docs, said = opening
    docs["ingest"] = ING | {"duration": 0}
    said["cut"][0].update(why="no time")
    said["graphics"].pop()
    result = check.match(board, docs, said, None, {})
    assert result["faults"] and "A river" in result["text"]


@pytest.mark.parametrize("mode", ["ask", "auto"])
def test_stop_at_producer(ctx_factory, fake_graphics, monkeypatch, mode):  # noqa: F811
    from rushes.pipeline import load_stages, load_state, run_stage

    ctx = _ctx(ctx_factory, **{"review.storyboard": mode})
    board = approved([part(1, 0, 60, cards=[{"kind": "title-card", "text": "A river"}])], [])
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    ctx._shared["storyboard"] = approve.open_run(ctx)
    monkeypatch.setattr(graphics, "_cards", lambda c: {"engine": None, "reason": "tool unavailable", "cues": [], "skipped": []})
    assert not run_stage(ctx, load_stages()["graphics"])
    row = load_state(ctx)["stages"]["graphics"]
    assert row["status"] == ("held" if mode == "ask" else "failed")
    assert all(word in row["error"] for word in ("Part 1", "A river", "unavailable"))
    assert "or" in row["fix"]
    assert ctx._shared["storyboard"].hold(ctx, "render")


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_only_the_missing_card_is_tried_again(ctx_factory, fake_graphics, monkeypatch):  # noqa: F811
    from rushes.engines.ports import EngineError

    ctx = _ctx(ctx_factory)
    cards = [{"kind": "title-card", "text": "A river"}, {"kind": "callout", "text": "42", "t": 30.0}]
    board = approved([part(1, 0, 60, cards=cards)], [])
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ing)))
    tried, run = [], fake_graphics.run

    def attempt(req, engine_ctx):
        tried.append(req.params["title"])
        if len(tried) == 2:
            raise EngineError("failed", "The drawing stopped.")
        return run(req, engine_ctx)

    monkeypatch.setattr(fake_graphics, "run", attempt)
    ctx.stage = "graphics"
    graphics.graphics(ctx)
    assert tried == ["A river", "42", "42"]
    assert len(read_artifact(ctx.w("graphics.json"), "graphics")["cues"]) == 2


@pytest.mark.parametrize("owner", ["graphics", "moves", "package"])
def test_an_assignment_cannot_be_repeated_under_another_part(opening, owner):
    ctx, board, docs, said = opening
    docs["pins"] = asks = pins.on_disk(ctx.work)
    assert check.match(board, docs, said, None, {})["faults"] == 0
    asks.setdefault(owner, []).append(asks["graphics"][-1].copy())
    result = check.match(board, docs, said, None, {})
    assert result["faults"] == 1 and "A river" in result["text"] and "assigned twice" in result["text"]


@pytest.mark.parametrize(("offset", "chosen"), [(0.5, 2), (0.0, 0.0)])
def test_a_reviewed_thumbnail_uses_the_chosen_frame(opening, monkeypatch, offset, chosen):
    from PIL import Image

    from rushes.made_facts import sha256_of

    ctx, board, _, _ = opening
    board["thumbnail"] = {"time": 1, "file": "take.mp4", "idea": "A river"}
    path = ctx.o("thumbnail_1.jpg")
    Image.new("RGB", (640, 360)).save(path)
    ctx.stage = "thumbnails"
    more = {"thumbnail": {"size": [640, 360], "role": "cam"}}
    said = answer({"key": "thumbnail"}, **more["thumbnail"])
    pins.record(ctx, "thumbnails", [{"key": "thumbnail"}], more=more)
    monkeypatch.setattr(check, "read_artifact", lambda path, _: {"rushes": {"cam": {"offset": offset}}, "rows": [said]})
    ctx.w("analysis.json").touch()
    for frame, moment, expected in [
        (None, 1 + offset, "followed"), (chosen, 1 + offset, "fault"), (chosen, chosen + offset, "adjusted"),
    ]:  # fmt: skip
        item = {"source_t": moment, "file": str(path), "sha256": sha256_of(path)}
        docs = {"thumbnails": [item], "edits": {"thumbnail": {"frame": frame}} if frame is not None else {}, "run": ctx.outdir}
        look = check._Look(follow.Clock([], [], 1), docs, None, {}, {"parts": []}, {"cut": []}, "")
        assert check._compare(look, "thumbnails", {"key": "thumbnail", "id": "", "at": 1}, [said], False)[0] == expected


def test_thumbnail_needs_the_real_jpeg(opening):
    from PIL import Image

    from rushes.made_facts import sha256_of

    ctx, board, _, _ = opening
    board["thumbnail"] = {"time": 1, "file": "take.mp4", "idea": "A river"}
    asks = bind.pins_of(board, bind.fit(board, [], ING), ING)
    pins.write(ctx.work, asks)
    size = tuple(int(ctx.p("thumbnails." + k)) for k in ("width", "height"))
    path = ctx.o("thumbnail_1.jpg")
    Image.new("RGB", size).save(path)
    item = dict(
        source_t=1,
        file=str(path),
        sha256=sha256_of(path),
        brief="x",
        creative=dict(tier="x", model=None, attempts=[], flags=[]),
        compositor={},
        gates={},
        needs_a_look=False,
        needs_a_look_reasons=[],
    )
    write_artifact(ctx.o("thumbnails.json"), "thumbnails", [item])
    pins.record(ctx, "thumbnails", asks["thumbnails"], more={"thumbnail": {"size": size}})
    assert not check.missing(ctx, "thumbnails", board)
    path.unlink()
    for failure in ("absent", "corrupt", "wrong size", "changed"):
        if failure == "corrupt":
            path.write_bytes(b"broken")
        if failure in ("wrong size", "changed"):
            Image.new("RGB", (20, 10) if failure == "wrong size" else size, "blue").save(path)
        if failure in ("corrupt", "wrong size"):
            item["sha256"] = sha256_of(path)
            write_artifact(ctx.o("thumbnails.json"), "thumbnails", [item])
        assert check.missing(ctx, "thumbnails", board), failure


def test_no_card_requested_needs_no_drawing_result(opening):
    _, board, docs, said = opening
    board["parts"][0]["cards"] = []
    doc = {"cut": said["cut"]}
    result = check.match(board, docs, doc, None, {})
    assert result["items"] == 2 and result["faults"] == 0
    docs["broll"] = {"spans": [{"insert": "extra.mp4"}]}
    result = check.match(board, docs, doc, None, {})
    assert result["faults"] == 1 and "extra.mp4" in result["text"]


def test_count_includes_pending_publication(opening):
    _, board, docs, said = opening
    board["thumbnail"] = {"time": 1, "file": "take.mp4", "idea": "A river"}
    result = check.match(board, docs, said, None, {})
    assert result["items"] == 4 and result["faults"] == 0
    assert result["states"]["title"] == result["states"]["thumbnail"] == "pending"


def healthy_skips(board, docs, said):
    """Every subset of producers without an approved output can be disabled independently."""
    from itertools import combinations

    optional = ["scan", *(owner for owner, items in bind.items(board).items() if not items)]
    for n in range(len(optional) + 1):
        for skip in combinations(optional, n):
            result = check.match(board, docs, said, None, {}, skipped=set(skip))
            assert not result["faults"], (skip, result["text"])


def test_only_skipping_the_owner_disables_the_result(opening):
    _, board, docs, said = opening
    board["title"] = ""
    board["parts"][0]["cards"] = []
    healthy_skips(board, docs, said)
    assert check.match(board, docs, said, None, {}, skipped={"cut"})["faults"]


def test_failed_generation_is_not_a_bed(opening):
    _, board, docs, said = opening
    board["music"] = {"track": "", "mood": "auto", "where": "all"}
    said["audio"] = [answer({"key": "music"})]
    rep = docs["audio"] = {"generated_music": {"generated": False}}
    assert check.match(board, docs, said, None, {})["faults"] == 1
    assert follow.sound(board, rep, "unused.wav")
    rep["steps"] = ["music bed local"]
    assert not check.match(board, docs, said, None, {})["faults"]


def test_spelling_at_every_kept_occurrence(ctx_factory):
    from .test_storyboard_bind import full

    spec = [("rushed", 1, 1.3), ("rushed", 2, 2.3)]
    words = full(spec)
    ctx = _ctx(ctx_factory, words=words, runtime=4)
    board = approved([part(1, 0, 4)], spec) | {"spelling": [{"heard": "rushed", "write": "Rushes"}]}
    asks = bind.pins_of(board, bind.fit(board, words, ING), ING)
    pins.write(ctx.work, asks)
    said = {k: [answer(a) for a in rows] for k, rows in asks.items()}
    pins.record(ctx, "captions", asks["captions"])
    docs = {"words": words, "ingest": ING, "edl": read_artifact(ctx.w("edl.json"), "edl")}
    for replacement in ("Rushes", "Other", "rushed", ""):
        out = docs["words_out"] = [[1, 1.3, "Rushes"], *([[2, 2.3, replacement]] if replacement else [])]
        write_artifact(ctx.w("words_out.json"), "words_out", out)
        assert bool(check.missing(ctx, "captions", board)) == (replacement != "Rushes"), replacement
        assert check.match(board, docs, said, None, {})["faults"] == (replacement != "Rushes")
    assert len(asks["captions"]) == 2
    docs["edits"] = {"cut": [1]}
    docs["sentences"] = [dict(id=1, w0=1, w1=1)]
    docs["edl"]["pieces"][0].update(src1=1.5, out1=1.5, f1=45)
    assert check.match(board, docs, said, None, {})["faults"] == 0


def test_a_plain_card_needs_the_overlay_and_its_letters(opening, monkeypatch):
    import numpy as np

    _, board, docs, said = opening
    cue = docs["graphics"]["cues"][0]
    docs["ingest"] = ING | {"main": cue["clip"]}
    board["parts"][0]["file"] = "title.mov"
    cue["f1"] = 120
    card = np.full((40, 100, 4), 255, dtype=np.float32)
    card[:, :, :3] = 30
    card[10:15, 5:95, :3] = 220
    monkeypatch.setattr(check, "_still", lambda *args: card)
    film = check.Film(None, 30, 0, (100, 40))
    frame = card[:, :, :3].copy()
    monkeypatch.setattr(film, "frame", lambda f: frame)
    docs["master"] = {"overlay_ids": [cue["id"]]}

    def judge():
        return check.match(board, docs, said, film, {})["faults"]

    assert not judge()
    docs["master"]["overlay_ids"].clear()
    assert judge()
    docs["master"]["overlay_ids"].append(cue["id"])
    frame[:] = 30
    assert judge()


@pytest.mark.parametrize(
    "edit",
    [
        {"params": {"title": "Revised"}},
        {"time": 2, "params": {"title": "Revised"}},
        {"hide": True},
        {"time": 2},
        {"hold": 1},
        {"place": "top-left"},
    ],
)
def test_only_the_reviewed_card_changes(opening, edit):
    _, board, docs, said = opening
    board["parts"][0]["cards"][0].update(kind="callout", t=1)
    cue = docs["graphics"]["cues"][0]
    cue["ask"] = said["graphics"][-1]["key"] = bind.pins_of(board, bind.fit(board, [], ING))["graphics"][-1]["key"]
    start = edit.get("time", 1)
    cue.update(
        kind="stat-card",
        anchor={"t": 1},
        out0=start,
        f0=30 * start,
        f1=30 * (start + edit.get("hold", 2)),
        params=edit.get("params", cue["params"]),
    )
    docs["edits"] = {"graphics": [{"kind": "stat-card", "t": 1, **edit}]}
    if "time" in edit or "hide" in edit:
        said["graphics"][-1]["why"] = "hidden by edits.json" if "hide" in edit else ""
    if "hide" in edit:
        docs["graphics"] = {"cues": [], "skipped": [{"ask": cue["ask"], "reason": "hidden by edits.json"}]}

    def judge():
        return check.match(board, docs, said, None, {})["faults"]

    healthy_skips(board, docs, said)
    if "hide" in edit:
        docs["edits"].clear()
    else:
        cue["out0"] = 3
    assert judge()


def test_a_card_may_wait_until_the_text_under_it_is_gone(opening):
    _, board, docs, said = opening
    board["parts"][0]["cards"][0].update(kind="callout", t=1)
    cue = docs["graphics"]["cues"][0]
    cue["ask"] = said["graphics"][-1]["key"] = bind.pins_of(board, bind.fit(board, [], ING))["graphics"][-1]["key"]
    cue.update(kind="stat-card", out0=2, f0=60, f1=100)
    assert "from its word" in check.match(board, docs, said, None, {})["text"]
    cue["text_trimmed"] = True
    healthy_skips(board, docs, said)
    cue.update(out0=0, f0=0)  # never earlier than its word
    assert check.match(board, docs, said, None, {})["faults"] == 1


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("failures", [1, 2])
def test_bad_probe_retries_then_stops(ctx_factory, fake_graphics, monkeypatch, failures):  # noqa: F811
    from rushes.engines.graphics import conform

    ctx = _ctx(ctx_factory)
    board = approved(
        [part(1, 0, 60, cards=[{"kind": "title-card", "text": "First"}, {"kind": "callout", "t": 20, "text": "Second"}])], []
    )
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ING)))
    calls, run = [], fake_graphics.run

    def attempt(req, engine_ctx):
        calls.append(req.params["title"])
        if len(calls) <= failures:
            bad = ctx.w("bad.mov")
            bad.write_bytes(b"broken")
            conform(bad, 30, 30)
        return run(req, engine_ctx)

    monkeypatch.setattr(fake_graphics, "run", attempt)
    ctx.stage = "graphics"
    graphics.graphics(ctx)
    assert calls == (["First", "First", "Second"] if failures == 1 else ["First", "First"])
    assert bool(check.missing(ctx, "graphics", board)) == (failures == 2)


def test_qa_tracks_the_evidence(opening):
    from rushes.stages import qa

    ctx, _, _, _ = opening
    clip = ctx.w("broll/a.mov")
    clip.parent.mkdir(exist_ok=True)
    ctx.stage = "broll"
    overlays.register(ctx, "broll-0000", "broll", 0, 1, (0, 0, 1, 1), clip, 0)
    files = {ctx.w("type.json"), clip}
    for path in files:
        path.write_bytes(b"present")
    before = set(qa._inputs(ctx))
    for path in files:
        path.unlink()
    assert before - set(qa._inputs(ctx)) == files


@pytest.mark.parametrize("kind", ["bars", "map"])
def test_approved_table_must_be_drawn(ctx_factory, kind, monkeypatch):
    from rushes.scenes import numbers
    from rushes.stages import scenes

    from .number_scenes import case, folder, row
    from .test_storyboard_bind import full

    spoken, data = case(kind)
    spec = [(w.text, w.t0, w.t1) for w in spoken]
    ctx = _ctx(ctx_factory, words=full(spec), runtime=30, **{"render.width": 320, "render.height": 180, "scenes.enabled": False})
    data["sha256"] = numbers.read(folder(ctx.take), data).sha256
    request = row(spoken, data, file="take.mp4")
    board = approved([part(1, 0, 30, numbers=[request])], spec)
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    asks = bind.pins_of(board, bind.fit(board, full(spec), ING), ING)
    pins.write(ctx.work, asks)
    if kind == "bars":  # the other case must work from the approval alone
        (ctx.take / "edits.json").write_text(json.dumps({"scenes": [request]}), encoding="utf-8")
    ctx.stage = "scenes"

    attempts = []

    def bad(*args, **kwargs):
        attempts.append(1)
        raise OSError("no picture")

    with monkeypatch.context() as m:
        m.setattr(scenes, "_draw", bad)
        scenes.scenes(ctx)
    problem = approve.Gate(ctx, "ask").after(ctx, "scenes")
    assert problem and data["file"] in problem.message and len(attempts) == 2
    docs = {n: read_artifact(ctx.w(n + ".json"), n) for n in ("ingest", "words", "edl", "scenes")}
    docs["run"] = ctx.outdir
    said = {"cut": [answer(asks["cut"][0])]}
    assert check.match(board, docs, said, None, {})["faults"] == 1
    if not has_ffmpeg():
        pytest.skip("needs ffmpeg to draw")
    scenes.scenes(ctx)
    docs["scenes"] = read_artifact(ctx.w("scenes.json"), "scenes")
    assert not check.missing(ctx, "scenes", board), docs["scenes"]["skipped"]
    said["scenes"] = read_artifact(ctx.w("followed/scenes.json"), "followed")["rows"]
    assert not check.match(board, docs, said, None, {})["faults"]
    (scene,) = docs["scenes"]["scenes"]
    scene["table"]["sha256"] = "0" * 64
    assert check.match(board, docs, said, None, {})["faults"] == 1
    (ctx.outdir / scene["clip"]).unlink()
    assert check.missing(ctx, "scenes", board)


def test_reapproval_waits_for_the_new_assignment(opening):
    from rushes.pipeline import load_state, run_file_fp

    ctx, board, _, said = opening
    path = pins.path(ctx.work, "package")
    ctx.w("edl.json").touch()

    def finished():
        return {
            "stages": {
                "package": {"status": "done", "inputs": {"work/pins/package.json": run_file_fp(ctx.outdir, {}, path, "package")}}
            }
        }

    def summary(record):
        write_artifact(ctx.outdir / "state.json", "state", load_state(ctx) | record)
        report = {"differences": [], "faults": 0}
        check.add_named(report, ctx.outdir, {})
        return report["states"]["title"]

    state = finished()
    pins.record(ctx, "package", said["package"])  # its rows name what was asked
    write_artifact(
        ctx.o("meta.json"), "meta", {"video": "x", "snippet": {"title": board["title"]}, "status": {"privacyStatus": "private"}}
    )
    assert summary(state) == "done"
    board["title"] = "An island"
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    assert summary(state) == "pending"
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ING)))
    assert summary(state) == "pending"
    assert summary(finished()) == "missing"


def test_one_of_two_cards_at_the_same_word(ctx_factory):
    ctx = _ctx(ctx_factory)
    cards = [{"kind": "callout", "t": 1, "text": s} for s in ("First", "Second")]
    board = approved([part(1, 0, 10, cards=cards)], [])
    asks = bind.pins_of(board, bind.fit(board, [], ING))
    pins.write(ctx.work, asks)
    first, second = asks["graphics"][-2:]
    off = {"t": 1, "kind": "stat-card", "hide": True, "ask": second["key"]}
    (ctx.take / "edits.json").write_text(json.dumps({"graphics": [off]}), encoding="utf-8")
    cues, skipped = graphics._cues(ctx)
    assert [c["ask"] for c in cues] == [first["key"]]
    assert [c["ask"] for c in skipped] == [second["key"]]
    doc = {"cues": cues, "skipped": skipped}
    graphics._follow_board(ctx, doc)
    rows = read_artifact(ctx.w("followed/graphics.json"), "followed")["rows"]
    docs = {
        "graphics": doc,
        "edits": dict(ctx.edits()),
        "ingest": ING,
        "edl": read_artifact(ctx.w("edl.json"), "edl"),
        "run": ctx.outdir,
    }
    clip = ctx.w("card.mov")
    clip.write_bytes(b"clip")
    cues[0]["clip"] = str(clip)
    ctx.stage = "graphics"
    overlays.register(ctx, cues[0]["id"], "graphic", 1, 2, (0, 0, 1, 1), clip, 0)

    def judge():
        return check.match(board, docs, {"cut": [answer(asks["cut"][0])], "graphics": rows}, None, {})

    result = judge()
    assert result["faults"] == 0 and result["states"][second["key"]] == "off", result["text"]
    cues.clear()
    assert judge()["faults"] == 1


def test_exhausted_card_retry_stops_at_that_card(ctx_factory, fake_graphics, monkeypatch):  # noqa: F811
    from rushes.engines.ports import EngineError

    ctx = _ctx(ctx_factory)
    cards = [{"kind": "callout", "t": i * 5, "text": f"Title {i}"} for i in range(6)]
    board = approved([part(1, 0, 30, cards=cards)], [])
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ING)))
    calls = []

    def attempt(req, engine_ctx):
        calls.append(req.params["title"])
        raise EngineError("failed", "Drawing failed.")

    monkeypatch.setattr(fake_graphics, "run", attempt)
    ctx.stage = "graphics"
    graphics.graphics(ctx)
    assert calls == ["Title 0", "Title 0"]
    assert check.missing(ctx, "graphics", board)


def test_background_music_and_location_have_separate_answers(opening):
    _, board, docs, said = opening
    board["sound"] = {"music": "warm", "place": "up"}
    asks = bind.pins_of(board, bind.fit(board, [], ING))
    said["audio"] = [answer(a) for a in asks["audio"]]
    docs["audio"] = {"sound": {"asked": {"place": "up"}}}
    result = check.match(board, docs, said, None, {})
    assert result["states"]["music"] == "missing"
    assert result["states"]["sound"] == "done"
    assert result["faults"] == 1


def test_a_thumbnail_is_taken_at_the_approved_moment(opening):
    ctx, board, _, _ = opening
    board["thumbnail"] = {"time": 1, "file": "take.mp4", "idea": "A river"}
    asks = bind.pins_of(board, bind.fit(board, [], ING), ING)["thumbnails"]
    docs = {"thumbnails": [{"source_t": 12, "file": "x.jpg", "sha256": "x"}], "run": ctx.outdir}
    look = check._Look(follow.Clock([], [], 1), docs, None, {}, {"parts": []}, {"cut": []}, "")
    assert look.wrong("thumbnails", asks[0]) == "no thumbnail shows that moment"


def test_studio_uses_the_size_the_thumbnail_was_made_with(opening):
    from PIL import Image

    from rushes.thumbs.still import sha256_of

    ctx, board, _, _ = opening
    board["thumbnail"] = {"time": 1, "file": "take.mp4", "idea": "A river"}
    asks = bind.pins_of(board, bind.fit(board, [], ING), ING)
    pins.write(ctx.work, asks)
    path = ctx.o("thumbnail_1.jpg")
    Image.new("RGB", (640, 360)).save(path)
    item = dict(source_t=1, file=str(path), sha256=sha256_of(path), brief="x", compositor={}, gates={}, needs_a_look=False)
    item |= dict(creative=dict(tier="x", model=None, attempts=[], flags=[]), needs_a_look_reasons=[])
    write_artifact(ctx.o("thumbnails.json"), "thumbnails", [item])
    pins.record(ctx, "thumbnails", asks["thumbnails"], more={"thumbnail": {"size": (640, 360)}})
    ctx.profile.values |= {"thumbnails.width": 1280, "thumbnails.height": 720}  # reopened with the usual size
    assert not check.missing(ctx, "thumbnails", board)


def test_a_failure_belongs_to_the_approval_it_was_found_under(opening):
    from rushes.pipeline import load_state, mark
    from rushes.serve.live_plan import _gaps

    ctx, board, _, _ = opening
    ctx.w("edl.json").touch()
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ING)), board)
    mark(ctx, "graphics", "held", error="Part 1, the card is missing.", kind="gate_failed", storyboard_missing=True)
    assert "graphics" in _gaps(ctx, load_state(ctx))
    board["title"] = "An island"  # the cards are asked for as before
    write_artifact(ctx.outdir / pins.FILE, "storyboard_approved", board)
    pins.write(ctx.work, bind.pins_of(board, bind.fit(board, [], ING)), board)
    assert not _gaps(ctx, load_state(ctx))


def test_studio_waits_for_a_review_change_to_be_made(opening):
    from rushes.pipeline import load_state, mark
    from rushes.serve.live_plan import _gaps

    ctx, board, docs, said = opening
    ctx.w("edl.json").touch()
    asks = bind.pins_of(board, bind.fit(board, [], ING))
    pins.write(ctx.work, asks, board)
    mark(ctx, "graphics", "held", error="Part 1, the card is missing.", kind="gate_failed", storyboard_missing=True)
    assert "graphics" in _gaps(ctx, load_state(ctx))
    edit = {"kind": "title-card", "t": 0, "ask": asks["graphics"][1]["key"], "time": 1}
    write_artifact(ctx.take / "edits.json", "edits", {"graphics": [edit]})
    assert not _gaps(ctx, load_state(ctx))


def test_a_known_failure_has_no_running_time(ctx_factory, capsys):
    from rushes import pipeline

    ctx = ctx_factory()
    pipeline.mark(ctx, "graphics", "done", secs=480.0)
    info = {"kind": "gate_failed", "storyboard_missing": True, "title": "", "detail": "", "reportable": False}
    pipeline._stage_failure(ctx, "graphics", None, "Part 1 is missing.", info)
    assert "480" not in capsys.readouterr().err
    assert pipeline.load_state(ctx)["stages"]["graphics"]["secs"] == 480.0  # kept for the next estimate


def test_the_exact_decision_beats_an_older_one():
    from rushes.decision_id import near, reviewed

    old, new = {"kind": "x", "t": 1.0, "title": "Legacy"}, {"kind": "x", "t": 1.0, "ask": "a", "hide": True}
    fits = lambda e, t: near(e, t)  # noqa: E731
    assert reviewed([new, old], {"a": 1.0}, fits) == {"a": new}
    assert reviewed([old], {"a": 1.0, "b": 1.0}, fits) == {"a": old}  # one older edit is about one item
    assert not reviewed([new], {"b": 1.0}, fits)  # another item in the same place
    assert not reviewed([new], {"a": 9.0}, fits)  # the item it named is somewhere else now


def test_a_card_moved_by_hand_gets_no_timing_warning(opening):
    from types import SimpleNamespace

    from rushes.stages import qa

    ctx, _, docs, _ = opening
    pieces = [p | {"out0": 0, "out1": 4} for p in docs["edl"]["pieces"]]
    run = SimpleNamespace(ctx=ctx, edl={"pieces": pieces}, fps=30, art=lambda *_: [])
    card = {"kind": "stat-card", "anchor": {"t": 3}, "out0": 1}
    assert len(qa._anchored_cues(run, [card])) == 1
    assert not qa._anchored_cues(run, [card | {"ask": "a/card"}])  # the storyboard check compares it with its own change
