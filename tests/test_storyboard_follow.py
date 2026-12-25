"""What each step does with its part of the approved storyboard, and every reason it may give instead (#849)."""

import pytest

from rushes.artifacts import read_artifact
from rushes.picture.moves import COVER_KINDS, gates
from rushes.pipeline import load_stages, load_state, run_stage
from rushes.stages.cut import timeline
from rushes.storyboard import bind, follow, pins
from rushes.util import run

from .conftest import has_ffmpeg
from .test_graphics import _ctx as cards_ctx
from .test_graphics import _said, fake_graphics  # noqa: F401 - a fixture
from .test_moves_stage import _run_folder
from .test_sound_stage import _ctx as sound_ctx
from .test_storyboard_bind import ING, approved, full, part, script

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
FPS = 30.0


@pytest.fixture(autouse=True)
def _validate(monkeypatch):
    monkeypatch.setenv("RUSHES_VALIDATE_ARTIFACTS", "1")


def words_of(spec):
    return [{"i": i, "w": w, "t0": a, "t1": b} for i, (w, a, b) in enumerate(spec)]


def clock(*spans, words=()):
    pieces = [{"src0": a, "src1": b, "sids": []} for a, b in spans]
    timeline(pieces, FPS)
    return follow.Clock(pieces, list(words), FPS)


def shows(file, at=None, hold=2.0, start=0.0, still=False):
    return {"file": file, "still": still, "from": start, "hold": hold, "at": at}


def ask(*shown, words=(), spans=((0.0, 5.0),), **joins):
    row = {"key": "beat:01/picture", "id": "beat:01", "words": list(words), "spans": [list(s) for s in spans]}
    return row | {"shows": list(shown), "in": None, "out": None} | joins


def lay(asks, clk, frames, vetoes=(), gaps=()):
    return follow.pictures(asks, clk, frames, list(vetoes), list(gaps), layout="screen+cam", floor_s=2.5)


SPEC = [("one", 0.5, 0.9), ("two", 1.0, 1.4), ("three", 6.0, 6.4), ("four", 6.5, 6.9)]


# ---------------------------------------------------------------------------------------------------------- the clock
def test_a_part_is_found_again_after_the_cut():
    clk = clock((0.4, 1.5), (5.9, 7.0), words=words_of(SPEC))
    rows = clk.stretches({"words": [2, 3], "spans": [[5.9, 7.0]]})
    assert [(r[2], r[3]) for r in rows] == [(33, 66)]
    assert clk.frame(rows, 6.4) == 33 + 15
    assert clk.frame(rows, 3.0) == 33, "a moment that was taken out is the next one that plays"


def test_a_piece_with_two_parts_is_shared_between_their_words():
    clk = clock((0.4, 1.5), words=words_of(SPEC))
    a = clk.stretches({"words": [0], "spans": []})
    b = clk.stretches({"words": [1], "spans": []})
    assert a[0][3] == b[0][2] and (a[0][2], b[0][3]) == (0, 33)


# ------------------------------------------------------------------------------------------------------- the pictures
def test_pictures_lie_where_the_storyboard_shows_them():
    clk = clock((0.0, 5.0))
    spans, odd = lay([ask(shows("a.mp4", at=1.0), shows("b.png", at=3.0, still=True))], clk, {"a.mp4": 300, "b.png": 30})
    assert [(s["insert"], s["f0"], s["f1"]) for s in spans] == [("a.mp4", 30, 90), ("b.png", 90, 150)]
    assert not odd and spans[0]["join_out"] == spans[1]["id"]


def test_the_speaker_never_flashes_between_two_pictures():
    clk, asks = clock((0.0, 9.0)), [ask(shows("a.mp4", at=1.0), shows("b.mp4", at=3.7), spans=((0.0, 9.0),))]
    at = lambda frames, gaps=(): [(s["f0"], s["f1"]) for s in lay(asks, clk, frames, gaps=gaps)[0]]  # noqa: E731
    assert at({"a.mp4": 300, "b.mp4": 300}) == [(30, 111), (111, 171)], "the first runs on"
    assert at({"a.mp4": 70, "b.mp4": 300}) == [(30, 100), (100, 171)], "its clip ends: the next one starts early"
    asks = [ask(shows("a.mp4", at=1.0), shows("b.mp4", at=4.0), spans=((0.0, 9.0),))]
    assert at({"a.mp4": 300, "b.mp4": 300}) == [(30, 90), (120, 180)], "a second of the speaker is a shot of its own"


def test_every_reason_is_said_once():
    clk = clock((0.0, 5.0))
    short = lay([ask(shows("a.mp4", at=1.0, hold=4.0))], clk, {"a.mp4": 60})[1]
    assert short["beat:01/picture"] == ("adjusted", "the clip is 2.0 s, you asked for 4.0 s; the file ends there")
    gone = lay([ask(shows("a.mp4"))], clk, {})[1]["beat:01/picture"]
    assert gone == ("not_possible", "a.mp4 is not in the project folder")
    late = lay([ask(shows("a.mp4", start=9.9))], clk, {"a.mp4": 300})[1]["beat:01/picture"]
    assert late == ("not_possible", "a.mp4 ends before the moment you chose")
    absent = lay([ask(shows("a.mp4"), words=(), spans=((8.0, 9.0),))], clk, {"a.mp4": 300})[1]["beat:01/picture"]
    assert absent == ("not_possible", "the part is not in the video")
    brief = lay([ask(shows("a.mp4"), words=(), spans=((0.0, 0.3),))], clk, {"a.mp4": 300})[1]["beat:01/picture"]
    assert brief[0] == "not_possible" and "only 0.3 s long" in brief[1]


def test_what_was_changed_in_review_comes_before_the_storyboard():
    clk, frames = clock((0.0, 5.0)), {"a.mp4": 300}
    spans, odd = lay([ask(shows("a.mp4", at=1.0))], clk, frames, [{"insert": "a.mp4", "t": 1.0, "hide": True}])
    assert not spans and odd["beat:01/picture"] == ("adjusted", "you took a.mp4 out in Review")
    spans, odd = lay([ask(shows("a.mp4", at=1.0))], clk, frames, [{"insert": "a.mp4", "t": 1.0, "time": 2.0, "hold": 1.0}])
    assert (spans[0]["f0"], spans[0]["f1"]) == (60, 90) and odd["beat:01/picture"][0] == "adjusted"


def test_a_picture_joins_as_approved_and_its_neighbour_picture_with_a_cut():
    clk = clock((0.0, 5.0), (6.0, 11.0), (12.0, 14.0))
    one = ask(shows("a.mp4", hold=5.0), words=(), out="dip") | {"key": "beat:01/picture", "id": "beat:01"}
    two = ask(shows("b.mp4", hold=5.0), words=(), spans=((6.0, 11.0),), **{"in": "dip", "out": "dissolve"})
    two |= {"key": "beat:02/picture", "id": "beat:02"}
    spans, odd = lay([one, two], clk, {"a.mp4": 300, "b.mp4": 300})
    assert follow.styles(spans[1], {"in": "cut", "out": "cut"})["out"] == "dissolve"
    assert odd["beat:01/picture"][0] == "adjusted" and "only be a cut, not a dip" in odd["beat:01/picture"][1]


@needs_ffmpeg
def test_the_broll_step_shows_the_approved_file_and_not_the_profiles(tmp_path):
    from .test_broll_stage import _frames, _is, _run, _screen, _take

    take = _take(tmp_path)  # the profile lays a red clip over "warming" at 3 s
    _screen(take / "other.mp4", 3.0, "640x360", colour="green")
    out = _run(tmp_path, take, "cut.max_pause=5")
    ctx = _ctx_of(out, take, tmp_path)
    row = ask(shows("other.mp4", at=6.0, hold=2.0), words=(), spans=((5.0, 9.5),))
    pins.write(ctx.work, {"broll": [{"key": "only", "id": ""}, row]})
    for name in ("broll", "render"):
        assert run_stage(ctx, load_stages()[name])
    spans = read_artifact(ctx.w("broll.json"), "broll")["spans"]
    assert [s["insert"] for s in spans] == ["other.mp4"]
    said = read_artifact(ctx.work / "followed/broll.json", "followed")["rows"]
    assert [(r["key"], r["state"]) for r in said] == [("only", "followed"), ("beat:01/picture", "followed")]
    f = _frames(out / "out" / "master.mp4")
    mid = f[(spans[0]["f0"] + spans[0]["f1"]) // 2][20:-20, 20:-20].reshape(-1, 3).mean(0)
    assert mid[1] > 100 and mid[0] < 60 and mid[2] < 60, "the approved green clip is in the film"
    assert _is("blue", f[round(4.0 * 30)]), "the profile's own clip is not"


@needs_ffmpeg
def test_footage_found_for_the_board_reaches_the_film_and_its_credit_the_description(tmp_path):
    """From the file in ``<take>/found`` to the finished text, through the real steps (#1100)."""
    import json

    from rushes.footage import owed, sources
    from rushes.footage.terms import of
    from rushes.stages import qa

    from .test_broll_stage import _frames, _run, _screen, _take

    take = _take(tmp_path)
    name = "commons-walk-0a0a0a0a.mkv"
    found = sources.folder(take) / name
    found.parent.mkdir()
    _screen(found, 3.0, "640x360", colour="green")
    page = "https://commons.wikimedia.org/wiki/File:Walk.webm"
    doc = {"title": "A walk", "maker": "Jane Doe", "page": page, "kind": "video", "licence": of("CC BY 4.0")[0]}
    sources.write(found, {**doc, "sha256": sources.sha256(found)})
    out = _run(tmp_path, take, "cut.max_pause=5")
    ctx = _ctx_of(out, take, tmp_path)
    pins.write(
        ctx.work, {"broll": [{"key": "only", "id": ""}, ask(shows(name, at=6.0, hold=2.0), words=(), spans=((5.0, 9.5),))]}
    )
    for stage in ("broll", "render", "package"):
        assert run_stage(ctx, load_stages()[stage])
    said = json.loads((out / "out" / "meta.json").read_text(encoding="utf-8"))["snippet"]["description"]
    assert "“A walk” by Jane Doe, CC BY 4.0" in said and page in said
    assert read_artifact(ctx.o("master.json"), "master")["shown"][name]["maker"] == "Jane Doe"
    assert owed.of_video(out, ctx.p)[name]["page"] == page
    sp = read_artifact(ctx.w("broll.json"), "broll")["spans"][0]
    mid = _frames(out / "out" / "master.mp4")[(sp["f0"] + sp["f1"]) // 2][20:-20, 20:-20].reshape(-1, 3).mean(0)
    assert mid[1] > 100 and mid[0] < 60
    assert {qa.picture_sources_gate, qa.credit_gate} <= set(qa.GATE_FAMILIES)


def _ctx_of(out, take, tmp_path):
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    sets = ["cut.max_pause=5", "cut.lead_in=0", "cut.tail=0", "qa.min_lead_s=0", "qa.min_tail_s=0"]
    return Ctx(take=take, outdir=out, profile=load(str(tmp_path / "br.toml"), hardware="cpu", overrides=sets))


# ---------------------------------------------------------------------------------------------------------- the cards
def card(kind, text, at=None, n=0, words=(), spans=((0.0, 60.0),)):
    row = {"key": f"beat:01/card{n}", "id": "beat:01", "words": list(words), "spans": [list(s) for s in spans]}
    return row | {"kind": kind, "text": text, "sub": "", "at": at}


def test_the_approved_cards_replace_the_profiles(ctx_factory, fake_graphics):  # noqa: F811
    own = {"graphics.callouts": {"second": {"title": "Not approved"}}, "graphics.enabled": False}
    ctx = cards_ctx(ctx_factory, words=_said("first second third", 20.0), **own)
    pins.write(ctx.work, {"graphics": [{"key": "only", "id": ""}, card("title-card", "A film"), card("callout", "42", 30.0, 1)]})
    assert run_stage(ctx, load_stages()["graphics"])
    cues = read_artifact(ctx.w("graphics.json"), "graphics")["cues"]
    assert [(c["kind"], c["params"]["title"]) for c in cues] == [("title-card", "A film"), ("stat-card", "42")]
    assert abs(cues[1]["out0"] - 30.0) < 0.1
    rows = read_artifact(ctx.work / "followed/graphics.json", "followed")["rows"]
    assert {r["state"] for r in rows} == {"followed"} and len(rows) == 3


def test_a_card_without_room_says_so(ctx_factory, fake_graphics):  # noqa: F811
    face = [0.0, 0.0, 1.0, 1.0]  # it fills the picture
    ctx = cards_ctx(ctx_factory, words=_said("first second third", 20.0), face=face)
    pins.write(ctx.work, {"graphics": [card("callout", "42", 30.0, 1)]})
    run_stage(ctx, load_stages()["graphics"])
    rows = read_artifact(ctx.work / "followed/graphics.json", "followed")["rows"]
    assert rows[0]["state"] == "not_possible" and rows[0]["why"].startswith("no room for the card")


# --------------------------------------------------------------------------------------------------------- the camera
def camera(k, pieces):
    p = pieces[k]
    return {"key": f"beat:{k:02x}/camera", "id": f"beat:{k:02x}", "words": [], "spans": [[p["src0"], p["src1"]]]}


def join(k, pieces):
    row = camera(k, pieces)
    return row | {"key": f"beat:{k:02x}/join", "next": camera(k + 1, pieces)}


def moved(tmp_path, asks_of, *overrides):
    ctx = _run_folder(tmp_path, overrides)
    pieces = read_artifact(ctx.w("edl.json"), "edl")["pieces"]
    pins.write(ctx.work, {"moves": asks_of(pieces)})
    assert run_stage(ctx, load_stages()["moves"]), load_state(ctx)["stages"]["moves"].get("error")
    ok, info = gates(read_artifact(ctx.w("moves.json"), "moves"))
    assert all(ok.values()), (ok, info)
    said = ctx.work / "followed/moves.json"
    rows = read_artifact(said, "followed")["rows"] if said.exists() else []
    return read_artifact(ctx.w("moves.json"), "moves"), rows


def test_the_camera_moves_in_where_approved(tmp_path):
    doc, rows = moved(tmp_path, lambda p: [camera(3, p)], "moves.max_per_min=0.1")
    assert [m["piece"] for m in doc["moves"] if "approved storyboard" in m["reason"]] == [3]
    assert rows[0]["state"] == "followed"


def test_the_picture_is_held_still_where_somebody_decided_it(tmp_path):
    """Only what hides a jump at a cut is left; the rules' own push-ins and slow moves stay away."""
    calm = lambda doc, ks: [m for m in doc["moves"] if m["piece"] in ks and m["kind"] not in COVER_KINDS]  # noqa: E731
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    free, _ = moved(tmp_path / "a", lambda p: [])
    busy = {m["piece"] for m in calm(free, range(99))}
    assert busy  # without the decision the camera does move there
    doc, rows = moved(tmp_path / "b", lambda p: [camera(k, p) | {"key": f"beat:{k:02x}/still"} for k in sorted(busy)])
    assert not calm(doc, busy) and {r["state"] for r in rows} == {"followed"}


@pytest.mark.parametrize("bars", ["shown", "cut-off", "cut-off-large"])
def test_an_approved_move_on_a_screen_wins_over_the_still_screen(tmp_path, monkeypatch, bars):
    """A screen recording stays whole and still (#912), except in the part the person approved a camera move for."""
    from rushes.stages import moves as stage

    from .test_screen_reframe import fake_desktop

    (tmp_path / "take").mkdir()
    fake_desktop((1920, 1080), (1100, 530)).save(tmp_path / "desktop.png")
    still_image = ["-loop", "1", "-framerate", "2", "-i", str(tmp_path / "desktop.png"), "-t", "40", "-c:v", "libx264rgb"]
    run(["ffmpeg", "-v", "error", *still_image, "-crf", "0", "-threads", "2", str(tmp_path / "take/main.mp4")])
    monkeypatch.setattr(stage, "ocr_boxes", lambda _im: ([], "heuristic"))
    still = ("camoverlay.enabled=false", "screen.source=screen", "moves.max_upscale=1.1")
    if bars != "shown":  # the screen is held without its browser bars; the approved move starts from that view
        still = (*still[:2], "screen.crop_chrome=true", f"moves.max_upscale={1.1 if bars == 'cut-off' else 1.6}")
    doc, rows = moved(tmp_path, lambda p: [camera(1, p), camera(3, p)], *still)
    if bars == "cut-off":
        assert {r["state"] for r in rows} == {"not_possible"} and "no spare pixels" in rows[0]["why"], rows
        assert all(m["kind"] == "screen-reframe" for m in doc["moves"])
        return
    assert [r["state"] for r in rows] == ["followed", "followed"], rows
    if bars == "cut-off-large":
        assert len(doc["moves"]) == 5, "the other parts keep their one view"
        for m in (m for m in doc["moves"] if m["piece"] in (1, 3)):
            assert m["kind"] == "push-in" and 1.2 < m["scale0"] < m["scale1"] and m["centre"][0] == m["centre"][1]
        return
    assert {m["piece"] for m in doc["moves"]} == {1, 3}, "every other screen stays still"
    for m in doc["moves"]:
        assert m["kind"] == "push-in" and m["scale0"] == 1.0 < m["scale1"] and m["centre"] == [[0.5, 0.5], [0.5, 0.5]]


def test_moves_switched_off_is_a_reason(tmp_path):
    doc, rows = moved(tmp_path, lambda p: [camera(3, p), join(1, p)], "moves.style=off")
    assert not doc["moves"] and {r["state"] for r in rows} == {"not_possible"} and "switched off" in rows[0]["why"]


def test_a_dissolve_needs_a_cut_between_the_parts(tmp_path):
    def straight(p):
        row = join(1, p)
        mid = (p[1]["src0"] + p[1]["src1"]) / 2
        return [row | {"next": row["next"] | {"spans": [[mid, p[1]["src1"]]]}}]

    _, rows = moved(tmp_path, straight)
    assert rows[0]["state"] == "not_possible" and "no cut to dissolve" in rows[0]["why"]


def test_a_dissolve_never_shows_two_speakers(tmp_path):
    doc, rows = moved(tmp_path, lambda p: [join(k, p) for k in range(4)])
    made = {d["piece"] for d in doc["dissolves"] if d.get("approved")}
    for k, r in enumerate(rows):
        assert (r["state"] == "followed") == (k + 1 in made), r
        assert r["state"] == "followed" or "two of them" in r["why"] or "too short" in r["why"], r


# ------------------------------------------------------------------------------------------- the words and the music
def test_names_are_written_as_approved():
    from rushes.vocab import correct

    ow = [[0.0, 0.3, "Say"], [0.3, 0.6, "roshes,"], [0.6, 0.9, "new"], [0.9, 1.2, "ton"]]
    src = [0, 1, 2, 3]
    spelling = [{"heard": "roshes", "write": "Rushes"}, {"heard": "new ton", "write": "Newton"}]
    follow.spelled(ow, src, spelling, correct)
    assert [w[2] for w in ow] == ["Say", "Rushes,", "Newton"]


def test_the_music_says_what_plays():
    row = {"music": {"track": "calm.wav", "mood": None, "where": "all"}}
    assert follow.music(row, {}, "calm.wav") == ("followed", "")
    assert follow.music(row, {}, "loud.wav")[0] == "adjusted"
    state, why = follow.music(row, {"sound": {"skipped": ["no track fits the mood"]}}, "")
    assert state == "not_possible" and "no track fits the mood" in why


@needs_ffmpeg
def test_the_audio_step_records_the_music(ctx_factory):
    from .test_audio_chain import speechlike

    x, words = speechlike(6.0, seed=4, room_db=-62.0)
    ctx = sound_ctx(ctx_factory, x, words, **{"sound.music": "none", "sound.ambience": "none"})
    pins.write(ctx.work, {"audio": [{"key": "music", "id": "", "music": {"track": None, "mood": "calm", "where": "all"}}]})
    run_stage(ctx, load_stages()["audio"])
    row = read_artifact(ctx.work / "followed/audio.json", "followed")["rows"][0]
    assert row["state"] == "not_possible" and row["why"].startswith("no music plays")


# ------------------------------------------------------------------------------------------------- who is asked what
def test_each_part_of_the_storyboard_reaches_the_step_that_owns_it():
    spec, at = script()
    more = {"kind": "clip", "file": "b.mp4", "from": 1.0, "start": {"t": at[1][0] + 0.4, "text": "is"}, "hold": 2.0}
    parts = [
        part(1, *at[0], join="dissolve", camera={"kind": "push-in"}),
        part(2, *at[1], join="dip", seen={"kind": "clip", "file": "a.mp4", "from": 0.0, "more": [more]}),
        part(3, *at[2], join="dissolve", cards=[{"kind": "callout", "text": "2", "sub": "", "t": at[2][0]}]),
        part(4, *at[3]),
    ]
    doc = approved(parts, spec) | {"spelling": [{"heard": "um", "write": "Um"}]}
    words = full(spec, lambda t: t + 0.12)  # the full words come a little later than the quick ones
    wanted = bind.pins_of(doc, bind.fit(doc, words, ING))
    ids = [p["id"] for p in parts]
    assert [a["key"] for a in wanted["broll"]] == ["only", f"{ids[1]}/picture"]
    shown = wanted["broll"][1]
    assert (shown["in"], shown["out"]) == ("dissolve", "dip")
    assert [s["file"] for s in shown["shows"]] == ["a.mp4", "b.mp4"]
    assert shown["shows"][1]["at"] == pytest.approx(at[1][0] + 0.52), "the word of the full transcript"
    assert [a["key"] for a in wanted["moves"]] == [f"{ids[0]}/camera", f"{ids[2]}/join"]
    assert [a["key"] for a in wanted["graphics"]] == ["only", f"{ids[2]}/card0"]
    assert wanted["graphics"][1]["at"] == pytest.approx(at[2][0] + 0.12)
    assert wanted["captions"][0]["spelling"] == [{"heard": "um", "write": "Um"}] and "audio" not in wanted


def test_nothing_approved_leaves_every_step_alone(ctx_factory, fake_graphics):  # noqa: F811
    ctx = cards_ctx(ctx_factory, words=_said("first second", 20.0), **{"graphics.callouts": {"second": {"title": "Mine"}}})
    before = load_stages()["graphics"].input_paths(ctx)
    run_stage(ctx, load_stages()["graphics"])
    assert not [p for p in before if "pins" in str(p)]
    assert [c["params"]["title"] for c in read_artifact(ctx.w("graphics.json"), "graphics")["cues"]] == ["Mine"]
    assert not (ctx.work / "followed").exists()
