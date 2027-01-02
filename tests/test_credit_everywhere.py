"""No picture of somebody else leaves Rushes without the credit its terms ask for, whichever way the video goes (#1100).

``WAYS`` is every way out of one finished run; ``test_every_way_out_names_whom_it_owes`` walks them all. A new command must be
put into ``GOES`` or ``STAYS`` first, and a new agent tool or address of the studio that makes a video fails a test, so
that nobody adds a way out without a thought for it.
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

import pytest

from rushes import nle, origin, overlays
from rushes.artifacts import read_artifact, write_artifact
from rushes.cli import build_parser, main
from rushes.contract import RushesError
from rushes.footage import owed, sources
from rushes.footage.libraries import Space
from rushes.footage.terms import of, public_domain
from rushes.pipeline import load_stages
from rushes.util import jsave

from .conftest import has_ffmpeg
from .test_shorts import _png, _run_shorts, _take_ctx

needs_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg missing")
WIKI = "https://commons.wikimedia.org/wiki/File:"
OWED = {
    "walk.mkv": ("Jane Doe", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/", WIKI + "Walk.webm"),
    "boat.mkv": ("Max Muster / Example Archive", "CC BY 3.0 DE", "https://creativecommons.org/licenses/by/3.0/de/", WIKI + "Boat.webm"),
    "ice.jpg": ("NASA's Goddard Space Flight Center", "Public domain", "does not endorse", "https://images.nasa.gov/details/ice"),
}  # fmt: skip


@pytest.fixture(autouse=True)
def _in_step(monkeypatch):
    """The runs here are put together by hand, without the records of a real one: whether the text belongs to the edit is
    tested in test_publish_in_step.py."""
    monkeypatch.setattr("rushes.publish.in_step.outdated", lambda ctx, command: None)


def _doc(name: str) -> dict:
    maker, label, _, page = OWED[name]
    licence = dict(Space.TERMS) if label == "Public domain" else of(label)[0]
    kind = "photo" if name.endswith(".jpg") else "video"
    return {"title": f"The {name.split('.')[0]}", "maker": maker, "page": page, "kind": kind, "seconds": 9.0, "licence": licence}


def _found(take: Path) -> dict[str, dict | None]:
    """The three found files and a free one in ``<take>/found``, each with its source, as the broll stage notes them."""
    files = {}
    for name in [*OWED, "free.mkv"]:
        p = sources.folder(take) / name
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(name.encode())
        doc = _doc(name) if name in OWED else {**_doc("walk.mkv"), "maker": "Nobody Asks", "licence": public_domain()}
        sources.write(p, {**doc, "sha256": sources.sha256(p)})
        files[name] = p
    return sources.shown(files)


def _finished(tmp_path: Path, *, portrait: bool = False, **values):  # noqa: ANN202
    """A run with four found pictures over the voice, as its stages leave it, up to Shorts and package."""
    ctx = _take_ctx(tmp_path)
    ctx.outdir = ctx.take / "_rushes" / "talking-head"
    shutil.copytree(tmp_path / "run", ctx.outdir)
    shutil.rmtree(tmp_path / "run")
    ctx.profile.values.update({"package.llm": False, "publish.target": "none", **values})
    if portrait:
        ctx.profile.values.update({"render.width": 1080, "render.height": 1920})
        plan = read_artifact(ctx.w("picture.json"), "picture")
        write_artifact(ctx.w("picture.json"), "picture", {**plan, "width": 1080, "height": 1920})
        seen = read_artifact(ctx.w("analysis.json"), "analysis")
        seen["rushes"]["main"]["faces"] = []  # beside a face an upright picture has no room in a Short
        write_artifact(ctx.w("analysis.json"), "analysis", seen)
    spans = []
    ctx.stage = "broll"
    for n, name in enumerate([*OWED, "free.mkv"]):
        a, b = 1.0 + 2 * n, 2.8 + 2 * n
        clip = _png(tmp_path / f"span{n}.png", (20 + 40 * n, 60, 200))
        overlays.register(ctx, f"broll-{n:04d}", "broll", a, b, (0, 0, 1, 1), clip, 5, layer="base")
        f0, f1 = round(a * 30), round(b * 30)
        sp = {"id": f"broll:{n:012d}", "key": [name, f0], "insert": name, "phrase": "x", "src": a, "f0": f0, "f1": f1}
        sp |= {"out0": a, "out1": b, "layout": "screen+cam", "playback": "restart", "overrun": "hold", "reason": "test"}
        spans.append(sp | {"overlay": f"broll-{n:04d}", "clip": str(clip), "file": str(sources.folder(ctx.take) / name)})
    doc = {"spans": spans, "dropped": [], "inserts": {sp["insert"]: {"file": sp["file"]} for sp in spans}, "fps": 30.0}
    write_artifact(ctx.w("broll.json"), "broll", doc | {"sources": _found(ctx.take)})
    ctx.stage = "graphics"
    load_stages()["graphics"].fn(ctx)
    ctx.stage = "shorts"
    return ctx


def _package(ctx) -> dict:  # noqa: ANN001
    ctx.stage = "package"
    load_stages()["package"].fn(ctx)
    ctx.stage = None
    return read_artifact(ctx.o("meta.json"), "meta")


def _pass(ctx) -> None:  # noqa: ANN001
    """The final check passed, so the video may go."""
    ctx.o("master.mp4").write_bytes(b"x")
    jsave(ctx.o("qa.json"), {"pass": True, "gates": {}, "failed": []})
    done = {"render": {"status": "done", "at": "2026-01-01T00:00:00Z"}, "qa": {"status": "done", "at": "2026-01-01T00:01:00Z"}}
    done["shorts"] = {"status": "done", "at": "2026-01-01T00:00:00Z"}
    jsave(ctx.outdir / "state.json", {"stages": done, "profile": "talking-head", "profile_values": ctx.profile.values})


def _cli(capsys, *args) -> tuple[int, dict]:  # noqa: ANN001
    capsys.readouterr()
    with origin.acting(origin.PERSON):
        code = main([*map(str, args), "--json"])
    return code, json.loads(capsys.readouterr().out)


def _published(ctx, capsys, *more) -> str:  # noqa: ANN001
    code, said = _cli(capsys, "publish", ctx.take, "--dry-run", *more)
    assert code == 0, said
    return said["data"]["body"]["snippet"]["description"]


def _zip(ctx, kind: str) -> str:  # noqa: ANN001
    dst = ctx.take.parent / f"{kind}.zip"
    nle.export_zip(ctx, kind, dst)
    with zipfile.ZipFile(dst) as z:
        return z.read("credits.txt").decode()


def _reel(ctx, capsys, monkeypatch) -> str:  # noqa: ANN001
    from rushes import showcase

    monkeypatch.setattr(showcase, "pick_windows", lambda run, layers, length: [showcase.Window(x.id, 0.0, 4.0) for x in layers])
    monkeypatch.setattr(showcase, "render_layer", lambda run, layer, window, out: Path(out).write_bytes(b"x") and Path(out))
    monkeypatch.setattr(showcase, "assemble", lambda clips, labels, out: Path(out).write_bytes(b"x"))
    got = showcase.build_showcase(ctx.outdir, out=ctx.take.parent / "reel.mp4")
    _names_all(owed.block(owed.of_file(ctx.take.parent / "reel.mp4")))  # as the opener of another video
    capsys.readouterr()
    assert main(["showcase", str(ctx.outdir), "--out", str(ctx.take.parent / "reel.mp4")]) == 0
    assert "publish it with the text of" in capsys.readouterr().out
    return Path(got["credits_file"]).read_text(encoding="utf-8")


def _wall(ctx, file: str) -> str:  # noqa: ANN001
    from rushes import montage

    shown = montage.sources_shown([ctx.o(file)])
    return owed.write_beside(ctx.take.parent / "wall.mp4", shown)


WAYS = {
    "the video, by rushes publish": lambda ctx, capsys, mp: _published(ctx, capsys),
    "the video, by hand from the studio": lambda ctx, capsys, mp: read_artifact(ctx.o("meta.json"), "meta")["snippet"][
        "description"
    ],
    "the video, by hand from its folder": lambda ctx, capsys, mp: ctx.o("description.txt").read_text(encoding="utf-8"),
    "a Short, by rushes publish": lambda ctx, capsys, mp: _published(ctx, capsys, "--short", 1),
    "a Short, by hand": lambda ctx, capsys, mp: ctx.o("short_1.txt").read_text(encoding="utf-8"),
    **{f"a timeline for {k}": (lambda ctx, capsys, mp, k=k: _zip(ctx, k)) for k in nle.FORMATS},
    "a reel of the layers": lambda ctx, capsys, mp: _reel(ctx, capsys, mp),
    "a wall of the video": lambda ctx, capsys, mp: _wall(ctx, "master.mp4"),
    "a wall of a Short": lambda ctx, capsys, mp: _wall(ctx, "short_1.mp4"),
}


def _names_all(text: str, whom=OWED) -> None:  # noqa: ANN001
    for name in whom:
        for part in OWED[name]:
            assert part in text, f"{name}: {part!r} is missing in:\n{text}"
    assert "Nobody Asks" not in text


@needs_ffmpeg
@pytest.mark.parametrize("portrait", [False, True], ids=["wide", "portrait"])
def test_every_way_out_names_whom_it_owes(portrait, tmp_path, capsys, monkeypatch):
    ctx = _finished(tmp_path, portrait=portrait)
    (short,) = _run_shorts(ctx)
    shows = {o["id"] for o in short["overlays"]}
    assert {f"broll-{n:04d}" for n in range(3)} <= shows  # else there is nothing to credit
    _package(ctx)
    _pass(ctx)
    for way, text in WAYS.items():
        try:
            _names_all(text(ctx, capsys, monkeypatch))
        except AssertionError as e:
            raise AssertionError(f"{way}: {e}") from None


@needs_ffmpeg
def test_a_rendered_short_names_whom_it_owes(tmp_path, capsys):
    """Only the pictures it shows, and also where it was cut from a run whose Shorts are older than this."""
    ctx = _finished(tmp_path)
    (short,) = _run_shorts(ctx)
    _package(ctx)
    _pass(ctx)
    items = read_artifact(ctx.o("shorts.json"), "shorts")
    del items[0]["credits"], items[0]["description"], items[0]["shown"]
    write_artifact(ctx.o("shorts.json"), "shorts", items)
    _names_all(_published(ctx, capsys, "--short", 1))
    items[0]["overlays"] = [o for o in items[0]["overlays"] if o["id"] != "broll-0001"]  # this one had no room
    write_artifact(ctx.o("shorts.json"), "shorts", items)
    text = _published(ctx, capsys, "--short", 1)
    _names_all(text, ["walk.mkv", "ice.jpg"])
    assert "Max Muster" not in text
    del items[0]["overlays"]  # it does not say what it shows: all that shows meanwhile
    write_artifact(ctx.o("shorts.json"), "shorts", items)
    _names_all(_published(ctx, capsys, "--short", 1))
    for n in (0, -1, 2):
        assert _cli(capsys, "publish", ctx.take, "--dry-run", "--short", n)[0] == 2


@needs_ffmpeg
@pytest.mark.parametrize("portrait", [False, True], ids=["wide", "portrait"])
def test_a_short_shows_the_credit_on_the_picture_where_the_profile_wants_it(portrait, tmp_path):
    from rushes import credit as CR

    ctx = _finished(tmp_path, portrait=portrait, **{"graphics.credit": {"found": True}})
    (short,) = _run_shorts(ctx)
    lines = {o["id"]: o for o in short["overlays"] if o["kind"] == CR.KIND}
    boxes = {o["id"]: o["px"] for o in short["overlays"]}
    assert short["layout_gates"]["gates"] == dict.fromkeys(short["layout_gates"]["gates"], True)
    for n in range(3):
        assert f"broll-{n:04d}" in boxes
        assert any(o.get("host") == f"broll-{n:04d}" for o in lines.values())
    assert len(lines) == 3 and all(o["short_text_px"] >= 15 for o in lines.values())  # none for the free one


@needs_ffmpeg
def test_short_checks_final_overlay_pixels(tmp_path, monkeypatch):
    """Move a credit past its insert and a graphic across the face and caption band after placement."""
    from rushes.stages import shorts

    ctx = _finished(tmp_path, **{"graphics.credit": {"found": True}})
    credit_inserts = shorts._credit_inserts
    warnings = []

    def shift(ctx, k, placed, width, min_text_px):
        credit_inserts(ctx, k, placed, width, min_text_px)
        credit = next(o for o in placed if o.get("host") == "broll-0000")
        _, y, w, h = credit["px"]
        credit["px"] = (536 - w, y, w, h)
        graphic = next(o for o in placed if o["id"] == "g-0001")
        graphic["content"] = graphic["box"]  # the wide picture's visible content would cross the Short's bottom edge
        graphic["px"] = (28, 350, 362, 280)

    monkeypatch.setattr(shorts, "_credit_inserts", shift)
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, **kw: warnings.append((kind, message)))
    (short,) = _run_shorts(ctx)
    credit = next(o for o in short["overlays"] if o.get("host") == "broll-0000")
    x, _, w, _ = credit["px"]
    assert x + w == 536 > short["safe"][2] == 480
    checks = short["layout_gates"]
    assert not checks["gates"]["overlay_safe"] and checks["unsafe"] == [credit["id"]]
    assert checks["overlays"]["unsafe"] == []
    assert not checks["gates"]["overlay_overlap"]
    assert {"a": "broll-0000", "b": credit["id"]} in checks["overlaps"]
    assert not checks["gates"]["overlay_face"] and checks["face"] == ["g-0001"]
    assert not checks["gates"]["overlay_captions"] and checks["captions"] == ["g-0001"]
    assert not short["captions"]["band_clear"]
    assert any(kind == "warning" and "overlay_safe" in message for kind, message in warnings)


@needs_ffmpeg
def test_a_picture_without_room_for_its_credit_is_left_out_of_the_short(tmp_path, monkeypatch):
    from rushes import credit as CR

    ctx = _finished(tmp_path, **{"graphics.credit": {"found": True}})
    ctx.w("overlays/graphics.json").unlink()
    measure = CR.measure
    monkeypatch.setattr(CR, "measure", lambda text, px: (measure(text, px)[0], 5000 if "Jane" in text else 20))
    (short,) = _run_shorts(ctx)
    skipped = {o["id"]: o["reason"] for o in short["overlays_skipped"]}
    assert "no room for the credit" in skipped["broll-0000"] and "broll-0001" not in skipped
    text = ctx.o("short_1.txt").read_text(encoding="utf-8")
    assert "Jane Doe" not in text and "Max Muster" in text


def _two_shorts(tmp_path):  # noqa: ANN202
    """A finished run with two Shorts, whose pictures have since been taken for others by "New Person"."""
    ctx = _finished(tmp_path, **{"shorts.count": 2, "shorts.min_s": 3, "shorts.max_s": 6})
    assert len(_run_shorts(ctx)) == 2
    doc = read_artifact(ctx.w("broll.json"), "broll")
    new = {n: {**d, "maker": "New Person"} for n, d in doc["sources"].items()}
    write_artifact(ctx.w("broll.json"), "broll", {**doc, "sources": new})
    return ctx


def _said(ctx, k: int) -> list[str]:  # noqa: ANN001
    """What the list, the text and a wall say about Short ``k``."""
    items = read_artifact(ctx.o("shorts.json"), "shorts")
    (item,) = [i for i in items if Path(i["file"]).name == f"short_{k}.mp4"]
    return [item["description"], ctx.o(f"short_{k}.txt").read_text(encoding="utf-8"), _wall(ctx, f"short_{k}.mp4")]


@needs_ffmpeg
@pytest.mark.parametrize("stops", ["while it is made", "at its check", "as it is put in place"])
def test_a_build_that_stops_at_the_second_short_loses_no_credit(stops, tmp_path, monkeypatch):
    from rushes.stages import shorts

    ctx = _two_shorts(tmp_path)
    old = ctx.o("short_2.mp4").read_bytes()
    name = {"while it is made": "render_reframe", "at its check": "_check", "as it is put in place": "put_in_place"}[stops]
    real, calls = getattr(shorts, name), []

    def fails(*a, **k):  # noqa: ANN002, ANN003, ANN202
        calls.append(a)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(*a, **k)

    monkeypatch.setattr(shorts, name, fails)
    with pytest.raises(KeyboardInterrupt):
        load_stages()["shorts"].fn(ctx)
    for text in _said(ctx, 1):
        assert "New Person" in text and "Jane Doe" not in text  # the new one
    assert ctx.o("short_2.mp4").read_bytes() == old and not list(ctx.o("x").parent.glob("*.part.mp4"))
    assert "New Person" not in ctx.o("short_2.txt").read_text(encoding="utf-8")
    if stops == "as it is put in place":  # which one lies there now, a killed run cannot say
        with pytest.raises(RushesError, match="nobody knows where short_2.mp4"):
            _wall(ctx, "short_2.mp4")
    else:
        assert all("New Person" not in text and "Footage" in text for text in _said(ctx, 2))


@needs_ffmpeg
@pytest.mark.parametrize("count", [0, 1])
def test_a_short_no_build_makes_any_more_goes_with_its_text_and_entry(count, tmp_path, monkeypatch):
    """Left there it would pass for one of the new build. The video goes first: a stop leaves none without its credit."""
    ctx = _two_shorts(tmp_path)
    was = ctx.o("short_2.txt").read_text(encoding="utf-8")
    ctx.profile.values["shorts.count"] = count
    real = Path.unlink

    def full(path, **k):  # noqa: ANN001, ANN003, ANN202
        if path.name == "short_2.mp4":
            raise PermissionError("open in another program")
        real(path, **k)

    with monkeypatch.context() as m:
        m.setattr(Path, "unlink", full)
        with pytest.raises(PermissionError):
            load_stages()["shorts"].fn(ctx)
    assert ctx.o("short_2.txt").read_text(encoding="utf-8") == was and _said(ctx, 2)[0] in was  # it keeps all of it
    assert len(_run_shorts(ctx)) == count
    assert not ctx.o("short_2.mp4").exists() and not ctx.o("short_2.txt").exists()


@needs_ffmpeg
def test_a_stop_right_after_the_new_short_is_in_place_leaves_no_old_text(tmp_path, monkeypatch):
    from rushes.stages import shorts

    ctx = _two_shorts(tmp_path)
    real = shorts.put_in_place

    def stops(new, video):  # noqa: ANN001, ANN202
        listed = [Path(i["file"]).name for i in read_artifact(ctx.o("shorts.json"), "shorts")]
        assert listed == ["short_2.mp4"] and not ctx.o("short_1.txt").exists()  # nothing old is there, whenever it is killed
        real(new, video)
        raise KeyboardInterrupt

    monkeypatch.setattr(shorts, "put_in_place", stops)
    with pytest.raises(KeyboardInterrupt):
        load_stages()["shorts"].fn(ctx)
    assert not ctx.o("short_1.txt").exists()
    with pytest.raises(RushesError, match="nobody knows where short_1.mp4"):
        _wall(ctx, "short_1.mp4")


@needs_ffmpeg
def test_a_skipped_step_still_publishes_the_shorts_that_are_there(tmp_path, capsys):
    ctx = _two_shorts(tmp_path)
    _package(ctx)
    _pass(ctx)
    state = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))
    state["stages"]["shorts"] = {"status": "skipped"}
    jsave(ctx.outdir / "state.json", state)
    assert "Footage" in _published(ctx, capsys, "--short", 1)
    items = read_artifact(ctx.o("shorts.json"), "shorts")
    write_artifact(ctx.o("shorts.json"), "shorts", items[1:])  # killed while Short 1 was replaced, then skipped
    assert _cli(capsys, "publish", ctx.take, "--dry-run", "--short", 1)[0] != 0


@pytest.mark.parametrize("status", ["running", "failed"])
def test_a_video_whose_render_failed_names_the_makers_of_both_plans(status, tmp_path):
    """The new video can lie there already, beside the list of the old one."""
    run = tmp_path / "run"
    video = _run_with(run, walk=_doc("walk.mkv"))
    write_artifact(
        run / "work" / "broll.json", "broll", {"spans": [], "dropped": [], "inserts": {}, "sources": {"boat": _doc("boat.mkv")}}
    )
    jsave(run / "state.json", {"stages": {"render": {"status": "done"}}})
    assert list(owed.of_file(video)) == ["walk"]
    jsave(run / "state.json", {"stages": {"render": {"status": status}}})
    assert sorted(owed.of_file(video)) == ["boat", "walk"]


@needs_ffmpeg
def test_a_new_short_that_owes_nothing_drops_the_old_text(tmp_path):
    ctx = _finished(tmp_path)
    _run_shorts(ctx)
    assert ctx.o("short_1.txt").is_file()
    ctx.profile.values["shorts.fit"] = "blur"
    _run_shorts(ctx)
    assert not ctx.o("short_1.txt").exists()


def test_a_short_no_list_names_as_the_outro_of_its_own_run_comes_to_an_end(tmp_path):
    run = tmp_path / "take" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (run / "work").mkdir()
    short = run / "out" / "short_3.mp4"
    short.write_bytes(b"x")
    jsave(run / "state.json", {"profile_values": {"render.outro": str(short)}})
    assert owed.of_run(run, owed.recorded(run)) == {} == owed.of_file(short)
    write_artifact(
        run / "work" / "broll.json", "broll", {"spans": [], "dropped": [], "inserts": {}, "sources": {"w": _doc("walk.mkv")}}
    )
    assert owed.of_run(run, owed.recorded(run))["short_3.mp4"] is None


def test_a_short_no_list_names_is_only_unknown_where_somebody_may_be_owed(tmp_path):
    run = tmp_path / "take" / "_rushes" / "talking-head"
    (run / "out").mkdir(parents=True)
    (run / "work").mkdir()
    short = run / "out" / "short_1.mp4"
    short.write_bytes(b"x")
    assert owed.of_file(short) == {}  # a project without pictures of others: as before
    many = short.with_name("short_12.mp4")
    many.write_bytes(b"x")
    many.with_suffix(".txt").write_text("Footage\n", encoding="utf-8")
    assert owed.of_file(many) == {"short_12.mp4": None}
    short.with_suffix(".txt").write_text("Title\n\nWords.\n\nMy own credit line\n", encoding="utf-8")
    assert owed.of_file(short) == {}
    short.with_suffix(".txt").write_text("Title\n\nWords.\n\nFootage\n“Walk” by Jane Doe\n", encoding="utf-8")
    assert owed.of_file(short) == {"short_1.mp4": None}
    short.with_suffix(".txt").unlink()
    recording = _with_source(tmp_path / "take" / "1.mp4")
    jsave(run / "work" / "ingest.json", {"main": str(recording)})
    assert owed.of_file(short) == {"short_1.mp4": None}
    jsave(run / "work" / "ingest.json", {})
    write_artifact(
        run / "work" / "broll.json", "broll", {"spans": [], "dropped": [], "inserts": {}, "sources": {"w": _doc("walk.mkv")}}
    )
    assert owed.of_file(short) == {"short_1.mp4": None}
    (run / "work" / "broll.json").unlink()
    brought = sources.folder(tmp_path / "take") / "commons-walk-0a0a0a0a.mkv"
    brought.parent.mkdir()
    brought.write_bytes(b"x")
    short.rename(short.with_name("short_1.part.mp4"))  # what a killed build leaves
    assert owed.of_file(short.with_name("short_1.part.mp4")) == {"short_1.part.mp4": None}
    short.with_name("short_1.part.mp4").rename(short)
    brought.unlink()
    jsave(run / "out" / "master.json", {"shown": {"walk": _doc("walk.mkv")}})
    assert owed.of_file(short)["short_1.mp4"] is None


@needs_ffmpeg
@pytest.mark.parametrize("status", ["running", "failed", None])
def test_no_short_is_published_from_a_build_that_was_stopped(status, tmp_path, capsys):
    ctx = _finished(tmp_path)
    _run_shorts(ctx)
    _package(ctx)
    _pass(ctx)
    _names_all(_published(ctx, capsys, "--short", 1))
    state = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))
    state["stages"].pop("shorts")
    jsave(ctx.outdir / "state.json", {**state, "stages": state["stages"] | ({"shorts": {"status": status}} if status else {})})
    code, said = _cli(capsys, "publish", ctx.take, "--dry-run", "--short", 1)
    assert code != 0 and said["error"]["kind"] == "gate_failed" and "Shorts" in said["error"]["message"]
    _names_all(_published(ctx, capsys))  # the video itself is finished


@needs_ffmpeg
def test_the_finished_meta_json_holds_the_credit(tmp_path):
    """What the package stage writes is what is published: not only the function that makes the lines."""
    ctx = _finished(tmp_path)
    meta = _package(ctx)
    _names_all(meta["snippet"]["description"])
    _names_all(ctx.o("description.txt").read_text(encoding="utf-8"))
    assert meta["snippet"]["description"].count("Jane Doe") == 1


@needs_ffmpeg
def test_a_description_edited_by_hand_does_not_go_without_a_credit(tmp_path, capsys):
    ctx = _finished(tmp_path)
    _run_shorts(ctx)
    meta = _package(ctx)
    _pass(ctx)
    good = meta["snippet"]["description"]
    for gone in ("Jane Doe", OWED["boat.mkv"][3], "CC BY 3.0 DE"):
        meta["snippet"]["description"] = good.replace(gone, "")
        write_artifact(ctx.o("meta.json"), "meta", meta)
        code, said = _cli(capsys, "publish", ctx.take, "--dry-run")
        assert code != 0 and said["error"]["kind"] == "gate_failed" and "does not credit" in said["error"]["message"]
    meta["snippet"]["description"] = "My own words.\n\n" + good
    write_artifact(ctx.o("meta.json"), "meta", meta)
    assert "My own words" in _published(ctx, capsys)
    items = read_artifact(ctx.o("shorts.json"), "shorts")
    items[0]["description"] = "My own words."
    write_artifact(ctx.o("shorts.json"), "shorts", items)
    assert _cli(capsys, "publish", ctx.take, "--dry-run", "--short", 1)[0] != 0


def test_a_picture_nobody_knows_goes_nowhere(tmp_path):
    shown = {"lost.mkv": None}
    with pytest.raises(RushesError, match="does not credit lost.mkv"):
        owed.check("anything", shown, "x")
    with pytest.raises(RushesError, match="nobody knows where lost.mkv is from"):
        owed.write_beside(tmp_path / "reel.mp4", shown)


@needs_ffmpeg
def test_an_opener_and_a_recording_with_a_source_are_credited_too(tmp_path, capsys):
    """A found file as the intro, a recording of somebody else with a source beside it, a wall built from found files."""
    from rushes import montage

    ctx = _finished(tmp_path)
    opener = sources.folder(ctx.take) / "boat.mkv"
    main_file = ctx.take / "take.mp4"
    note = {**_doc("ice.jpg"), "kind": "video", "sha256": sources.sha256(main_file)}
    sources.write(main_file, note)
    broll = read_artifact(ctx.w("broll.json"), "broll")
    write_artifact(ctx.w("broll.json"), "broll", {**broll, "spans": [], "sources": {}})
    ctx.profile.values["render.intro"] = str(opener)
    assert set(owed.of_run(ctx.outdir, ctx.p)) == {"boat.mkv", "take.mp4"}
    _names_all(_package(ctx)["snippet"]["description"], ["boat.mkv", "ice.jpg"])
    from rushes.stages import package

    assert sources.beside(opener) in package._inputs(ctx) and "render.intro" in package._key_values(ctx, {})
    wall = tmp_path / "wall.mp4"
    wall.write_bytes(b"x")
    shown = montage.sources_shown([sources.folder(ctx.take) / "walk.mkv"])
    jsave(wall.with_suffix(".json"), {"clip": str(wall), "sources_shown": shown})
    ctx.profile.values["render.intro"] = str(wall)
    _names_all(_package(ctx)["snippet"]["description"], ["walk.mkv", "ice.jpg"])


def test_many_credits_fit_what_youtube_takes():
    long = "A walk along the harbour of the old town in the first light of a winter morning, seen from the pier"
    shown = {
        f"f{n}": {**_doc("walk.mkv"), "title": f"{long} {n}", "maker": f"Person Number {n}", "page": f"{WIKI}Walk_{n:02d}.webm"}
        for n in range(26)
    }
    full = "\n".join(owed.lines(shown, 1 << 30))
    assert len(full) > owed.MOST  # what stopped the package step
    text = owed.block(shown)
    assert len(text) <= owed.MOST and not owed.unnamed(text, shown)
    assert text.count("https://creativecommons.org/licenses/by/4.0/") == 1
    said = owed.short_text({"text": "word " * 900}, shown)
    assert len(said) <= owed.MOST and not owed.unnamed(said, shown) and said.startswith("word")
    with pytest.raises(RushesError, match="more than a description takes"):
        owed.short_text(
            {"text": "x"}, {f"{k}{n}": {**d, "maker": f"{d['maker']} of {n}"} for n in range(4) for k, d in shown.items()}
        )


@needs_ffmpeg
def test_too_many_credits_are_said_and_not_cut(tmp_path):
    from rushes.pipeline import StageFailed

    ctx = _finished(tmp_path)
    broll = read_artifact(ctx.w("broll.json"), "broll")
    many = {f"f{n}": {**_doc("walk.mkv"), "maker": f"Person {n} " + "x" * 200, "page": f"{WIKI}{n}"} for n in range(30)}
    write_artifact(ctx.w("broll.json"), "broll", {**broll, "sources": many})
    with pytest.raises(StageFailed, match="credits the footage asks for"):
        _package(ctx)


def _made(ctx) -> None:  # noqa: ANN001
    """What the render writes beside the video it made: which pictures are in it."""
    write_artifact(ctx.o("master.json"), "master", {**MASTER, "shown": owed.of_run(ctx.outdir, ctx.p)})


MASTER = {"file": "master.mp4", "runtime": 10.0, "width": 960, "height": 540, "captions_burned": True, "pieces": 1}


@needs_ffmpeg
@pytest.mark.parametrize("then", ["went back", "work is gone", "work is gone, old run"])
def test_what_the_video_was_made_of_counts_not_what_was_planned_later(then, tmp_path, capsys):
    from rushes import montage

    ctx = _finished(tmp_path)
    _run_shorts(ctx)
    meta = _package(ctx)
    _pass(ctx)
    if then != "work is gone, old run":
        _made(ctx)
    brought = sources.folder(ctx.take) / "commons-walk-0a0a0a0a.mkv"
    (sources.folder(ctx.take) / "walk.mkv").rename(brought)  # as Rushes names it
    if then == "went back":  # to the version with the pictures, after a newer plan without them
        write_artifact(ctx.w("broll.json"), "broll", {"spans": [], "dropped": [], "inserts": {}})
    else:
        ctx.w("broll.json").unlink()
    if then != "work is gone, old run":
        _names_all(_published(ctx, capsys))
        _names_all(_published(ctx, capsys, "--short", 1))
        _names_all(owed.write_beside(tmp_path / "w.mp4", montage.sources_shown([ctx.o("master.mp4")])))
        kept = ctx.outdir / "versions" / "1" / "out"
        shutil.copytree(ctx.o("x").parent, kept)
        for f in (kept / "master.mp4", kept / "cards" / "still.png"):
            _names_all(owed.write_beside(tmp_path / "w.mp4", montage.sources_shown([f])))
        _names_all(owed.block(owed.of_file(ctx.o("master.mp4"))))  # the video as somebody's intro
    write_artifact(ctx.o("meta.json"), "meta", {**meta, "snippet": {**meta["snippet"], "description": "My own words."}})
    assert _cli(capsys, "publish", ctx.take, "--dry-run")[0] != 0


@needs_ffmpeg
def test_an_old_run_without_found_footage_is_published_as_before(tmp_path, capsys):
    ctx = _finished(tmp_path)
    ctx.w("broll.json").unlink()
    shutil.rmtree(sources.folder(ctx.take))
    _package(ctx)
    _pass(ctx)
    assert "Footage" not in _published(ctx, capsys)


@needs_ffmpeg
def test_no_timeline_goes_with_a_picture_nobody_knows(tmp_path):
    ctx = _finished(tmp_path)
    broll = read_artifact(ctx.w("broll.json"), "broll")
    write_artifact(ctx.w("broll.json"), "broll", {**broll, "sources": {**broll["sources"], "walk.mkv": None}})
    ctx.stage = None
    with pytest.raises(RushesError, match="nobody knows where walk.mkv is from"):
        nle.export_zip(ctx, "resolve", tmp_path / "x.zip")
    assert not (tmp_path / "x.zip").exists()


@needs_ffmpeg
def test_the_final_check_looks_at_an_opener_too(tmp_path):
    from rushes.stages import qa

    ctx = _finished(tmp_path)
    write_artifact(ctx.w("broll.json"), "broll", {"spans": [], "dropped": [], "inserts": {}})
    opener = sources.folder(ctx.take) / "commons-boat-0b0b0b0b.mkv"
    for f in (lambda p: p, sources.beside):
        f(sources.folder(ctx.take) / "boat.mkv").rename(f(opener))
    ctx.profile.values["render.intro"] = str(opener)
    ctx.stage = "qa"

    def gates() -> dict:
        r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
        qa.picture_sources_gate(r)
        qa.credit_gate(r)
        return r.gates

    assert gates() == {"picture_sources": True}
    ctx.profile.values["graphics.credit"] = {"found": True}  # nothing draws a line over an opener: say so, do not pass
    assert gates() == {"picture_sources": True, "credit_shown": False}
    ctx.profile.values["graphics.credit"] = {}
    sources.beside(opener).unlink()
    assert gates() == {"picture_sources": False}


@needs_ffmpeg
def test_a_real_wall_and_what_the_commands_say(tmp_path, capsys):
    """``rushes montage`` and ``rushes export`` as a person runs them: the credits lie there and the last line says so."""
    from PIL import Image

    take = tmp_path / "take"
    for n, name in enumerate(["a.jpg", "b.jpg"]):
        p = take / "found" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (320, 180), (80 * n, 90, 60)).save(p)
        sources.write(p, {**_doc(["walk.mkv", "ice.jpg"][n]), "sha256": sources.sha256(p)})
    out = tmp_path / "wall.mp4"
    sets = ["montage.source=found", "montage.max_tiles=4", "render.width=320", "render.height=180", "render.fps=30"]
    capsys.readouterr()
    assert main(["montage", str(take), "--out", str(out), *[x for v in sets for x in ("--set", v)]]) == 0
    assert "publish it with the text of" in capsys.readouterr().out
    _names_all(owed.beside(out).read_text(encoding="utf-8"), ["walk.mkv", "ice.jpg"])
    (tmp_path / "second").mkdir()
    ctx = _finished(tmp_path / "second")
    write_artifact(ctx.w("broll.json"), "broll", {"spans": [], "dropped": [], "inserts": {}})
    ctx.profile.values["render.outro"] = str(out)  # the wall as the end of another video
    _names_all(_package(ctx)["snippet"]["description"], ["walk.mkv", "ice.jpg"])


@needs_ffmpeg
def test_export_says_that_credits_go_along(tmp_path, capsys):
    ctx = _finished(tmp_path)
    capsys.readouterr()
    assert main(["export", str(ctx.take), "--format", "resolve"]) == 0
    assert "credits.txt in it" in capsys.readouterr().out


@needs_ffmpeg
def test_a_voiceover_of_a_found_film_keeps_its_source(tmp_path, monkeypatch):
    from rushes import generate, voiceover

    from .footage_fake import make_film

    film = sources.folder(tmp_path) / "commons-walk-0a0a0a0a.mkv"
    film.parent.mkdir()
    make_film(film, 3)
    voice = tmp_path / "v.wav"
    import numpy as np
    import soundfile as sf

    sf.write(voice, np.full(voiceover.SR, 0.1, np.float32), voiceover.SR)
    said = type("Said", (), {"path": voice, "provider": "x", "model": "y", "cached": False, "notices": []})()
    monkeypatch.setattr(generate, "voice", lambda *a, **k: said)
    with pytest.raises(RushesError, match="nobody knows where"):
        voiceover.build(film, "0:00 Hello there.", tmp_path / "no")
    sources.write(film, {**_doc("walk.mkv"), "sha256": sources.sha256(film)})
    voiceover.build(film, "0:00 Hello there.", tmp_path / "new")
    make_film(tmp_path / "mine.mkv", 3)
    voiceover.build(film, "0:00 Hello there.", tmp_path / "again")
    voiceover.build(tmp_path / "mine.mkv", "0:00 Hello there.", tmp_path / "again")  # into the same folder
    assert owed.of_file(tmp_path / "again" / voiceover.TAKE_VIDEO) == {}
    (tmp_path / "run" / "work").mkdir(parents=True)
    jsave(tmp_path / "run" / "work" / "ingest.json", {"main": str(tmp_path / "new" / voiceover.TAKE_VIDEO)})
    _names_all(owed.block(owed.of_run(tmp_path / "run", {}.get)), ["walk.mkv"])


@needs_ffmpeg
def test_footage_the_profile_tags_itself_is_credited_in_a_short(tmp_path):
    from rushes import credit as CR
    from rushes.stages import shorts

    text = "Footage: Old Town Museum"
    ctx = _finished(tmp_path, **{"graphics.credit": {"text": text}})
    broll = read_artifact(ctx.w("broll.json"), "broll")
    broll["inserts"]["free.mkv"]["credit"] = True
    write_artifact(ctx.w("broll.json"), "broll", {**broll, "sources": {}})
    assert ctx.w("broll.json") in shorts._inputs(ctx) and "graphics.credit" in shorts._key_values(ctx, {})
    ctx.w("overlays/graphics.json").unlink()  # the line of the wide video had no place
    (short,) = _run_shorts(ctx)
    (line,) = [o for o in short["overlays"] if o["kind"] == CR.KIND]
    assert line["host"] == "broll-0003"
    assert text in ctx.o("short_1.txt").read_text(encoding="utf-8")


@needs_ffmpeg
def test_a_short_cut_from_the_recording_alone_owes_nothing(tmp_path):
    from rushes.stages import shorts

    ctx = _finished(tmp_path, **{"shorts.fit": "blur"})
    (short,) = _run_shorts(ctx)
    assert short["shown"] == {} and "credits" not in short and not ctx.o("short_1.txt").exists()
    note = sources.beside(ctx.take / "take.mp4")
    sources.write(ctx.take / "take.mp4", {**_doc("walk.mkv"), "sha256": sources.sha256(ctx.take / "take.mp4")})
    assert note in shorts._inputs(ctx)


@needs_ffmpeg
def test_the_credits_leave_room_for_the_text_of_the_video(tmp_path):
    ctx = _finished(tmp_path)
    ctx.profile.values["package.description"] = "{lead} " + "word " * 760
    broll = read_artifact(ctx.w("broll.json"), "broll")
    many = {f"f{n}": {**_doc("walk.mkv"), "maker": f"Person {n}", "page": f"{WIKI}Walk_{n}.webm"} for n in range(9)}
    write_artifact(ctx.w("broll.json"), "broll", {**broll, "sources": many})
    text = _package(ctx)["snippet"]["description"]
    assert len(text) <= owed.MOST and not owed.unnamed(text, many)


def test_videos_that_open_with_each_other_come_to_an_end(tmp_path):
    """A reel in the run's own out/ as its intro, and two runs that end with each other's video."""
    runs = [tmp_path / n / "_rushes" / "x" for n in ("one", "two")]
    for run, other, name in zip(runs, reversed(runs), OWED, strict=False):
        (run / "work").mkdir(parents=True)
        (run / "out").mkdir()
        for f in ("master.mp4", "showcase.mp4"):
            (run / "out" / f).write_bytes(b"x")
        write_artifact(
            run / "work" / "broll.json", "broll", {"spans": [], "dropped": [], "inserts": {}, "sources": {name: _doc(name)}}
        )
        values = {"render.intro": str(run / "out" / "showcase.mp4"), "render.outro": str(other / "out" / "master.mp4")}
        jsave(run / "state.json", {"profile_values": values})
    for run in runs:
        get = owed.recorded(run)
        assert set(owed.of_run(run, get)) == set(owed.of_video(run, get)) == {"walk.mkv", "boat.mkv"}


@needs_ffmpeg
def test_a_folder_of_ones_own_called_found_stops_nobody(tmp_path, capsys):
    from rushes.stages import qa

    ctx = _finished(tmp_path)
    shutil.rmtree(sources.folder(ctx.take))
    for folder in (sources.folder(ctx.take), ctx.take.parent / "found"):
        folder.mkdir()
        (folder / "holiday.jpg").write_bytes(b"x")
        (folder / "clip-of-mine.mkv").write_bytes(b"x")
    mine = sources.folder(ctx.take) / "clip-of-mine.mkv"
    broll = read_artifact(ctx.w("broll.json"), "broll")
    write_artifact(ctx.w("broll.json"), "broll", {**broll, "sources": sources.shown({"clip-of-mine.mkv": mine})})
    r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
    qa.picture_sources_gate(r)
    assert "picture_sources" not in r.gates
    nle.export_zip(ctx, "resolve", tmp_path / "x.zip")
    ctx.w("broll.json").unlink()
    _package(ctx)
    _pass(ctx)
    assert "Footage" not in _published(ctx, capsys)


def test_a_reel_used_as_an_opener_brings_its_credits(tmp_path):
    reel = tmp_path / "reel.mp4"
    reel.write_bytes(b"x")
    shown = {"walk.mkv": _doc("walk.mkv")}
    jsave(reel.with_suffix(".json"), {"schema": "rushes.showcase/1", "file": str(reel), "sources_shown": shown})
    _names_all(owed.block(owed.of_file(reel)), ["walk.mkv"])


def _reel_of(path: Path, *names: str, **docs) -> dict:
    """What a reel or a wall writes beside itself about the pictures in it."""
    shown = {n: {**_doc(n), "sha256": str(k) * 64} for k, n in enumerate(names)} | docs
    jsave(path.with_suffix(".json"), {"schema": "rushes.showcase/1", "file": str(path), "sources_shown": shown})
    return shown


@needs_ffmpeg
def test_a_reel_over_the_voice_keeps_its_credits(tmp_path, capsys):
    """From the real stages: a reel is an insert like any other clip, and its makers are named wherever the video goes."""
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import broll

    from .test_broll_stage import _run, _take

    take = _take(tmp_path)
    reel = take / "screen-map.mp4"
    _reel_of(reel, *OWED)
    out = _run(tmp_path, take, "package.llm=false")
    assert set(read_artifact(out / "out" / "master.json", "master")["shown"]) == set(OWED)
    args = ["run", str(take), "--profile", str(tmp_path / "br.toml"), "--hardware", "cpu", "--out", str(out)]
    assert main([*args, "--set", "package.llm=false", "--only", "package"]) == 0
    _names_all(read_artifact(out / "out" / "meta.json", "meta")["snippet"]["description"])
    get = {"broll.enabled": True}.get
    assert owed.unnamed("My own words.", owed.of_video(out, get)) == list(OWED)
    ctx = Ctx(take=take, outdir=out, profile=load(str(tmp_path / "br.toml")))
    assert reel.with_suffix(".json") in broll._inputs(ctx)  # another list of makers is another key


def _over_the_voice(ctx, name: str, files: dict[str, Path]) -> dict:  # noqa: ANN001
    """work/broll.json with one span of ``name``, its sources written as the stage does."""
    doc = read_artifact(ctx.w("broll.json"), "broll")
    doc["spans"] = [{**doc["spans"][0], "insert": name}, *doc["spans"][1:]]
    doc["inserts"][name] = {"file": str(files[name])}
    del doc["sources"]
    doc |= owed.noted({sp["insert"]: files.get(sp["insert"]) for sp in doc["spans"]})
    write_artifact(ctx.w("broll.json"), "broll", doc)
    return doc


@needs_ffmpeg
def test_a_short_and_the_picture_itself_name_the_makers_in_a_reel(tmp_path, monkeypatch):
    from rushes import credit as CR
    from rushes.stages import qa

    ctx = _finished(tmp_path, **{"graphics.credit": {"found": True}})
    reel = tmp_path / "launch.mp4"
    reel.write_bytes(b"x")
    _reel_of(reel, "walk.mkv", "boat.mkv")
    doc = _over_the_voice(ctx, "launch", {"launch": reel})
    line = "Jane Doe, CC BY 4.0; Max Muster / Example Archive, CC BY 3.0 DE"
    assert CR.found(doc["spans"], doc["sources"], doc["within"]) == [(1.0, 2.8, "launch", line)]
    ctx.w("overlays/graphics.json").unlink()
    ctx.stage = "graphics"
    load_stages()["graphics"].fn(ctx)

    def gate():  # noqa: ANN202
        r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
        qa.credit_gate(r)
        qa.picture_sources_gate(r)
        return r

    assert gate().gates == {"credit_shown": True, "picture_sources": True}
    assert [k["maker"] for k in gate().info["picture_sources"]["known"]] == ["Jane Doe", "Max Muster / Example Archive"]
    ctx.stage = "shorts"
    drawn, draw = [], CR.draw
    monkeypatch.setattr(CR, "draw", lambda text, px, dst: drawn.append(" ".join(text.split())) or draw(text, px, dst))
    (short,) = _run_shorts(ctx)
    text = ctx.o("short_1.txt").read_text(encoding="utf-8")
    _names_all(text, ["walk.mkv", "boat.mkv"])
    assert drawn == [line] and [o["host"] for o in short["overlays"] if o["kind"] == CR.KIND] == ["broll-0000"]
    ctx.w("overlays/graphics.json").unlink()
    assert gate().gates["credit_shown"] is False


@pytest.mark.parametrize("gone", ["the list", "one entry", "no list"])
def test_a_reel_whose_list_is_damaged_is_a_picture_nobody_knows(gone, tmp_path):
    reel = tmp_path / "reel.mp4"
    reel.write_bytes(b"x")
    shown = _reel_of(reel, "walk.mkv", "boat.mkv")
    owed.beside(reel).write_text(owed.block(shown), encoding="utf-8")
    if gone == "the list":
        reel.with_suffix(".json").unlink()
    elif gone == "no list":
        jsave(reel.with_suffix(".json"), {"sources_shown": ["Jane Doe"]})
    else:
        shown["boat.mkv"] = {"title": "x", "licence": "CC BY"}
        jsave(reel.with_suffix(".json"), {"sources_shown": shown})
    got = owed.of_file(reel)
    assert None in got.values()
    with pytest.raises(RushesError, match="nobody knows where"):
        owed.refuse_unknown(got)


def test_equal_names_do_not_mix_up_makers(tmp_path):
    """An intro made by Rushes and the video both have a picture called "launch"."""
    ours, intro = (tmp_path / n / "_rushes" / "x" for n in ("ours", "intro"))
    docs = {ours: {**_doc("walk.mkv"), "sha256": "a" * 64}, intro: {**_doc("boat.mkv"), "sha256": "b" * 64}}
    for run, doc in docs.items():
        (run / "out").mkdir(parents=True)
        (run / "work").mkdir()
        (run / "out" / "master.mp4").write_bytes(b"x")
        plan = {"spans": [], "dropped": [], "inserts": {}, "sources": {"launch": doc}}
        write_artifact(run / "work" / "broll.json", "broll", plan)
    get = {"render.intro": str(intro / "out" / "master.mp4")}.get
    shown = owed.of_run(ours, get)
    text = owed.block(shown)
    _names_all(text, ["walk.mkv", "boat.mkv"])
    write_artifact(ours / "out" / "master.json", "master", {**MASTER, "shown": shown})
    assert not owed.unnamed(text, owed.of_video(ours, get))
    write_artifact(ours / "work" / "broll.json", "broll", {**plan, "sources": {"launch": None}})
    lost = owed.of_run(ours, get)  # a known intro does not hide a lost picture of the same name
    assert sorted(map(bool, lost.values())) == [False, True]
    with pytest.raises(RushesError, match="nobody knows where"):
        owed.refuse_unknown(lost)


@needs_ffmpeg
def test_the_final_check_sees_a_lost_picture_behind_an_opener_of_the_same_name(tmp_path):
    from rushes.stages import qa

    ctx = _finished(tmp_path)
    doc = read_artifact(ctx.w("broll.json"), "broll")
    write_artifact(ctx.w("broll.json"), "broll", {**doc, "sources": {**doc["sources"], "walk.mkv": None}})
    ctx.profile.values["render.intro"] = str(sources.folder(ctx.take) / "walk.mkv")
    r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
    qa.picture_sources_gate(r)
    assert r.gates == {"picture_sources": False} and "walk.mkv" in r.info["picture_sources"]["lost"]
    assert str(tmp_path) not in str(r.info)


@needs_ffmpeg
def test_publishing_asks_for_the_maker_in_the_video_not_in_a_newer_plan(tmp_path, capsys):
    """The insert keeps its name and gets another clip; nothing is rendered yet."""
    ctx = _finished(tmp_path)
    _package(ctx)
    _pass(ctx)
    _made(ctx)
    doc = read_artifact(ctx.w("broll.json"), "broll")
    other = {**_doc("walk.mkv"), "maker": "Somebody Else", "sha256": "f" * 64}
    write_artifact(ctx.w("broll.json"), "broll", {**doc, "sources": {**doc["sources"], "walk.mkv": other}})
    _names_all(_published(ctx, capsys))
    assert "Somebody Else" not in str(owed.of_video(ctx.outdir, ctx.p))
    same = {**doc["sources"]["walk.mkv"], "maker": "Jane Doe Junior"}  # the same clip, its source put right meanwhile
    write_artifact(ctx.w("broll.json"), "broll", {**doc, "sources": {**doc["sources"], "walk.mkv": same}})
    assert owed.of_video(ctx.outdir, ctx.p)["walk.mkv"]["maker"] == "Jane Doe Junior"


@needs_ffmpeg
def test_a_wall_that_could_not_be_made_again_keeps_the_credits_of_the_old_one(tmp_path, monkeypatch):
    from PIL import Image

    from rushes import montage

    (tmp_path / "src").mkdir()
    for n in range(4):
        Image.new("RGB", (320, 180), (60 * n, 90, 60)).save(tmp_path / "src" / f"p{n}.jpg")
    out = tmp_path / "wall.mp4"
    beside = [out, owed.beside(out), out.with_suffix(".json")]

    def wall() -> None:
        shown = {"walk.mkv": _doc("walk.mkv")} if owes else {}
        monkeypatch.setattr(montage, "sources_shown", lambda files: shown)
        montage.render(
            montage.plan(*montage.collect(str(tmp_path / "src"), None), width=320, height=180, fps=10, max_tiles=4), out
        )

    owes = True
    wall()
    old = [p.read_bytes() for p in beside]
    owes, put = False, montage.put_in_place
    for at in ("_encode", "put_in_place"):
        with monkeypatch.context() as m:
            m.setattr(montage, at, lambda *a, **k: (_ for _ in ()).throw(OSError("no")))
            with pytest.raises(OSError):
                wall()
        assert [p.read_bytes() for p in beside] == old, at
    assert montage.put_in_place is put
    wall()
    assert not owed.beside(out).exists() and not owed.of_file(out)  # the new one owes nobody anything


@needs_ffmpeg
def test_a_reel_that_could_not_be_made_again_keeps_the_credits_of_the_old_one(tmp_path, capsys, monkeypatch):
    from rushes import showcase

    ctx = _finished(tmp_path)
    _package(ctx)
    _pass(ctx)
    old = _reel(ctx, capsys, monkeypatch)
    write_artifact(ctx.w("broll.json"), "broll", {"spans": [], "dropped": [], "inserts": {}})
    monkeypatch.setattr(showcase, "assemble", lambda *a: (_ for _ in ()).throw(RushesError("stage_failed", "no")))
    reel = ctx.take.parent / "reel.mp4"
    with pytest.raises(RushesError):
        showcase.build_showcase(ctx.outdir, out=reel)
    assert owed.beside(reel).read_text(encoding="utf-8") == old and len(owed.of_file(reel)) >= 3


def _run_with(run: Path, **shown) -> Path:
    (run / "out").mkdir(parents=True)
    (run / "work").mkdir()
    (run / "out" / "master.mp4").write_bytes(b"x")
    write_artifact(run / "out" / "master.json", "master", {**MASTER, "shown": shown})
    return run / "out" / "master.mp4"


def test_an_output_reached_through_a_link_or_from_its_own_folder_keeps_its_credits(tmp_path, monkeypatch):
    video = _run_with(tmp_path / "run", walk=_doc("walk.mkv"))
    for link, to in (("latest", video.parent), ("one.mp4", video)):
        try:
            (tmp_path / link).symlink_to(to)
        except OSError:
            pytest.skip("no links here")
    for way in (video, tmp_path / "latest" / "master.mp4", tmp_path / "one.mp4"):
        assert owed.of_file(way) == {"walk": _doc("walk.mkv")}, way
    monkeypatch.chdir(video.parent)
    assert owed.of_file(Path("master.mp4")) == {"walk": _doc("walk.mkv")}


@pytest.mark.parametrize("name", ["short_1.mp4", "master.mp4"])
def test_an_output_of_the_run_itself_as_its_opener_keeps_its_credits(name, tmp_path):
    """The pictures are off the storyboard by now, but the file still shows them."""
    run = tmp_path / "run"
    video = _run_with(run, walk=_doc("walk.mkv"))
    item = {"id": "s", "file": str(run / "out" / "short_1.mp4"), "t0": 0.0, "t1": 1.0, "shown": {"walk": _doc("walk.mkv")}}
    (run / "out" / "shorts.json").write_text(json.dumps([item]), encoding="utf-8")
    write_artifact(run / "work" / "broll.json", "broll", {"spans": [], "dropped": [], "inserts": {}})
    opener = video.with_name(name)
    opener.write_bytes(b"x")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(owed, "read_artifact", lambda p, kind: json.loads(Path(p).read_text(encoding="utf-8")))
    try:
        assert owed.of_run(run, {"render.intro": str(opener)}.get) == {"walk": _doc("walk.mkv")}
    finally:
        monkeypatch.undo()


def _with_source(path: Path, name: str = "walk.mkv") -> Path:
    path.write_bytes(path.name.encode())
    sources.write(path, {**_doc(name), "sha256": sources.sha256(path)})
    return path


def test_only_the_recordings_themselves_are_credited(tmp_path):
    take = tmp_path / "take"
    run = take / "_rushes" / "x"
    (run / "work").mkdir(parents=True)
    (take / "take1.mp4").write_bytes(b"x")
    _with_source(take / "1.mp4")
    ingest = {"main": str(take / "take1.mp4"), "cam": None, "warnings": ["1.mp4 is not used"]}
    jsave(run / "work" / "ingest.json", ingest)
    assert owed.of_run(run, {}.get) == {}
    jsave(run / "work" / "ingest.json", {**ingest, "cam": str(take / "1.mp4")})
    assert list(owed.of_run(run, {}.get)) == ["1.mp4"]


@pytest.mark.parametrize("old", [False, True])
def test_recordings_joined_into_one_are_credited(old, tmp_path):
    take = tmp_path / "take"
    run = take / "_rushes" / "x"
    (run / "work" / "clips").mkdir(parents=True)
    (run / "work" / "clips" / "joined.mkv").write_bytes(b"x")
    clip = _with_source(take / "line1.mp4")
    doc = {"main": str(run / "work" / "clips" / "joined.mkv"), "clips": [{"file": "line1.mp4", "t0": 0, "t1": 1}]}
    jsave(run / "work" / "ingest.json", doc | ({} if old else {"clip_files": [str(clip)]}))
    assert [d["maker"] for d in owed.of_run(run, {}.get).values()] == ["Jane Doe"]


def test_a_file_of_the_same_name_but_for_its_ending_is_another_one(tmp_path):
    reel = tmp_path / "reel.mp4"
    reel.write_bytes(b"x")
    shown = _reel_of(reel, "walk.mkv")
    owed.beside(reel).write_text(owed.block(shown), encoding="utf-8")
    for other in ("reel.mov", "reel.png"):
        (tmp_path / other).write_bytes(b"y")
        assert owed.of_file(tmp_path / other) == {}
    reel.rename(tmp_path / "opener.mp4")  # renamed with its list: still the one the list is about
    reel.with_suffix(".json").rename(tmp_path / "opener.json")
    assert owed.of_file(tmp_path / "opener.mp4") == shown
    with pytest.raises(RushesError, match="does not end in .mp4"):
        owed.new_name(tmp_path / "reel.mov")


def test_a_renamed_reel_keeps_its_credits_when_the_next_one_takes_its_old_name(tmp_path):
    for name in ("walk.mkv", "boat.mkv"):
        reel = tmp_path / "reel.mp4"
        reel.write_bytes(name.encode())
        shown = _reel_of(reel, name)
        owed.beside(reel).write_text(owed.block(shown), encoding="utf-8")
        if name == "walk.mkv":
            for f in (reel, reel.with_suffix(".json"), owed.beside(reel)):
                f.rename(f.with_name(f.name.replace("reel", "opener")))
    assert list(owed.of_file(tmp_path / "opener.mp4")) == ["walk.mkv"]
    assert list(owed.of_file(reel)) == ["boat.mkv"]


@pytest.mark.parametrize("said", ["/", "x" * 400 + ".mov", "a\0b", ["x"]])
def test_a_list_that_names_nonsense_breaks_nothing(said, tmp_path):
    reel = tmp_path / "reel.mp4"
    reel.write_bytes(b"x")
    jsave(reel.with_suffix(".json"), {"file": said, "sources_shown": {"walk": _doc("walk.mkv")}})
    assert list(owed.of_file(reel)) == ["walk"]


@pytest.mark.parametrize("ingest", [{}, {"clip_files": [None, 3]}, {"clips": ["a", {"t0": 1}]}, {"clips": 7, "main": ["x"]}])
def test_a_run_right_below_the_root_and_a_damaged_ingest_break_nothing(ingest, monkeypatch):
    monkeypatch.setattr(owed, "_json", lambda p: ingest)
    assert owed.of_run(Path("/rushes-out-of-a-test"), {}.get) == {}


def test_two_reels_written_at_once_to_one_place_do_not_mix(tmp_path, monkeypatch):
    import tempfile
    import threading

    monkeypatch.setattr(tempfile, "gettempdir", lambda: pytest.fail("a folder other people of this computer use too"))

    video, begun, order = tmp_path / "reel.mp4", threading.Event(), []

    def write(name: str) -> None:
        with owed.goes_along(video, {name: _doc(name)}, {"file": str(video), "sources_shown": {name: _doc(name)}}):
            order.append(name)
            begun.set()
            threading.Event().wait(0.5 if name == "walk.mkv" else 0)  # the first one is the slow one
            video.write_text(name, encoding="utf-8")

    one = threading.Thread(target=write, args=("walk.mkv",))
    one.start()
    begun.wait(5)
    write("boat.mkv")
    one.join()
    assert order == ["walk.mkv", "boat.mkv"] and video.read_text(encoding="utf-8") == "boat.mkv"
    assert list(owed.of_file(video)) == ["boat.mkv"]
    text = owed.beside(video).read_text(encoding="utf-8")
    _names_all(text, ["boat.mkv"])
    assert "“The boat”" in text and "Jane Doe" not in text


@needs_ffmpeg
def test_the_final_check_keeps_two_pictures_of_one_file_name_apart(tmp_path):
    from rushes.stages import qa

    ctx = _finished(tmp_path)
    doc = read_artifact(ctx.w("broll.json"), "broll")
    doc["spans"] = [{**doc["spans"][0], "insert": "launch"}]
    doc |= {"inserts": {"launch": {"file": "walk.mkv"}}, "within": {"launch": ["launch", "walk.mkv"]}}
    write_artifact(ctx.w("broll.json"), "broll", doc | {"sources": {"launch": None, "walk.mkv": _doc("walk.mkv")}})
    r = qa.QARun(ctx=ctx, Q={}, master=Path("master.mp4"), probe={})
    qa.picture_sources_gate(r)
    assert r.gates == {"picture_sources": False} and r.info["picture_sources"]["lost"] == ["walk.mkv"]


def test_a_large_recording_is_counted_once(tmp_path, monkeypatch):
    import os
    import time

    film, counted, count = _with_source(tmp_path / "film.mp4"), [], sources.sha256
    monkeypatch.setattr(sources, "sha256", lambda p: counted.append(p) or count(p))
    monkeypatch.setattr(sources, "SETTLED_S", -1.0)
    assert sources.known(film) and sources.known(film) and len(counted) == 1
    film.write_bytes(b"another film")
    os.utime(film, (time.time() + 60,) * 2)
    assert sources.known(film) is None and len(counted) == 2
    monkeypatch.setattr(sources, "SETTLED_S", 1e9)  # changed a moment ago: never believed
    film.write_bytes(b"film again")
    sources.known(film), sources.known(film)
    assert len(counted) == 4


def test_a_checksum_that_is_none_breaks_nothing(tmp_path):
    video = _run_with(tmp_path / "run", walk=_doc("walk.mkv"))
    reel = video.with_name("reel.mp4")
    jsave(reel.with_suffix(".json"), {"sources_shown": {"walk": {**_doc("walk.mkv"), "sha256": [1]}}})
    (doc,) = owed._listed(reel).values()
    assert doc["maker"] == "Jane Doe" and "sha256" not in doc


def test_a_line_drawn_into_a_short_fades_with_its_picture(tmp_path):
    from rushes import credit as CR
    from rushes.stages import shorts

    ctx = _finished(tmp_path, **{"graphics.credit": {"found": True}})
    fade = {"in": 0.2, "out": 0.3, "ease": "smooth"}
    host = {"id": "broll-0000", "insert": True, "px": (0, 0, 540, 300), "out0": 1.0, "out1": 2.8, "fade": fade}
    placed = [host, {**{k: v for k, v in host.items() if k != "fade"}, "id": "broll-0001"}]
    shorts._credit_inserts(ctx, 1, placed, 540, 30.0)
    assert [o.get("fade") for o in placed if o.get("kind") == CR.KIND] == [fade, None]


def test_a_picture_whose_source_is_found_again_is_rendered_again(tmp_path):
    from rushes.stages.render import _key_values

    ctx = _finished(tmp_path)
    assert _key_values(ctx, {"a": 1}) == {"a": 1}  # every other render keeps its key
    doc = read_artifact(ctx.w("broll.json"), "broll")
    write_artifact(ctx.w("broll.json"), "broll", {**doc, "sources": {**doc["sources"], "walk.mkv": None}})
    assert _key_values(ctx, {"a": 1}) == {"a": 1, "lost": ["walk.mkv"]}


def test_two_reels_with_a_picture_of_one_name_each_name_their_own(tmp_path):
    files = {}
    for insert, name in (("one", "walk.mkv"), ("two", "boat.mkv"), ("three", "walk.mkv")):
        files[insert] = tmp_path / f"{insert}.mp4"
        files[insert].write_bytes(b"x")
        jsave(files[insert].with_suffix(".json"), {"sources_shown": {"clip": {**_doc(name), "sha256": name}}})
    got = owed.noted({**files, "made here": None})
    makers = {k: [d["maker"] for d in owed.of_insert(got, k).values()] for k in [*files, "made here"]}
    jane, max_ = ["Jane Doe"], ["Max Muster / Example Archive"]
    assert makers == {"one": jane, "two": max_, "three": jane, "made here": []} and len(got["sources"]) == 2


# ------------------------------------------------------------------------------------------- nobody adds a way unseen
# run writes out/: the description, a Short's text; voiceover makes a new recording of an old one
GOES = {"publish", "export", "showcase", "montage", "run", "voiceover"}
STAYS = {
    "agent", "bench", "cache", "contract", "deps", "doctor", "draft", "edits", "eval", "examples", "feedback", "footage", "keep",
    "log", "look", "mcp", "models", "plugins", "profile", "project", "qa", "review", "review-pack", "select", "serve", "setup", "signoff",
    "skills", "stages", "status", "storyboard", "style", "style-match", "taste", "telemetry", "thread", "tools", "updates", "version",
    "worker",
}  # fmt: skip


def test_every_command_was_thought_about():
    """A command that makes a video for others belongs into GOES and WAYS; one that does not, into STAYS."""
    sub = next(a for a in build_parser()._actions if a.dest == "cmd" or getattr(a, "choices", None) and "run" in a.choices)
    assert set(sub.choices) == GOES | STAYS


def test_no_address_of_the_studio_sends_a_video_anywhere():
    """What the studio gives out is the files of a run: its texts carry the credit. A new address must be thought about."""
    from rushes.serve.spec import ENDPOINTS

    words = ("publish", "upload", "export", "showcase", "montage", "share", "voiceover")
    makes = {path for _, path, _ in ENDPOINTS if any(w in path for w in words)}
    assert makes == MAKES


MAKES = {
    "/api/profiles/{profile}/publish",  # a style, never a video
    "/api/takes/{take}/upload/{name}",  # a recording into the project
    "/api/takes/{take}/export",  # a local timeline zip in out/ with credits.txt when owed
    "/api/takes/{take}/export/{id}",  # job status and the local path only
}  # fmt: skip


def test_no_agent_tool_publishes_and_the_ones_that_run_leave_the_credit():
    """Over MCP a video leaves as a run's files (WAYS: by hand): ``rushes_export`` renders the video of a run, with its
    description beside it, and sends nothing. Publishing is the person's."""
    pytest.importorskip("mcp")
    from rushes.agent.tools import tool_table

    names = {t["name"] for t in tool_table()}
    makes = {n for n in names if any(w in n for w in ("publish", "upload", "export", "showcase", "montage"))}
    assert makes <= {"rushes_export"}, "a new way out for agents: give it a credit and a place in WAYS"
    from rushes.agent.tools import TOOLS

    assert TOOLS["rushes_export"].argv({"take": "x"})[0] == "run"


def test_the_reader_of_a_recorded_profile(tmp_path):
    jsave(tmp_path / "state.json", {"profile_values": {"render.intro": "a", "graphics": {"credit": {"found": True}}}})
    get = owed.recorded(tmp_path)
    assert (get("render.intro"), get("graphics.credit"), get("render.outro")) == ("a", {"found": True}, None)
    assert owed.recorded(tmp_path / "nowhere")("render.intro") is None


def test_the_test_would_see_a_missing_credit():
    with pytest.raises(AssertionError, match="is missing"):
        _names_all("Footage\nJane Doe")


def test_a_short_owes_only_the_pictures_in_its_own_seconds(ctx_factory, tmp_path):
    from rushes.stages import shorts

    opening = _with_source(tmp_path / "opening.mp4")
    closing = _with_source(tmp_path / "closing.mp4", "boat.mkv")
    ctx = ctx_factory(**{"render.intro": str(opening), "render.outro": str(closing)})
    main = _with_source(tmp_path / "main.mp4", "ice.jpg")
    jsave(ctx.w("ingest.json"), {"main": str(main)})
    jsave(ctx.w("edl.json"), {"out_fps": 30, "intro": {"place": "after_hook", "at_frame": 150, "frames": 60}})
    assert set(owed.of_run(ctx.outdir, ctx.p)) == {main.name, opening.name, closing.name}
    for start in range(20):
        item = {"t0": start, "t1": start + 4, "text": "A walk.", "fit": "reframe", "overlays": []}
        shorts._owe(ctx, item)
        expected = {main.name, opening.name} if start < 7 and start + 4 > 5 else {main.name}
        assert set(item["shown"]) == expected
        assert OWED["boat.mkv"][0] not in item["description"]
    edl = {"out_fps": 30, "intro": {"place": "after_hook", "at_frame": 150, "frames": 60}}
    edl["pieces"] = [{"src0": 0, "src1": 5, "out0": 0, "out1": 5}, {"src0": 5, "src1": 9, "out0": 7, "out1": 11}]
    jsave(ctx.w("edl.json"), edl)
    assert set(owed.of_short(ctx.outdir, {"t0": 5, "t1": 7}, ctx.p)) == {opening.name}
    jsave(ctx.w("edl.json"), {"out_fps": 30, "intro": {"place": "start", "frames": 60}})
    assert set(owed.of_short(ctx.outdir, {"t0": 0, "t1": 4}, ctx.p)) == {main.name}


def test_a_short_uses_the_selected_camera_and_only_the_joined_clips_it_shows(tmp_path):
    run = tmp_path / "_rushes" / "x"
    (run / "work").mkdir(parents=True)
    cam, first, second = [_with_source(tmp_path / f"{name}.mp4") for name in ("cam", "first", "second")]
    clips = [{"file": f.name, "t0": i * 5, "t1": i * 5 + 5} for i, f in enumerate((first, second))]
    jsave(run / "work" / "ingest.json", {"cam": str(cam), "clips": clips, "clip_files": [str(first), str(second)]})
    jsave(run / "work" / "edl.json", {"pieces": [{"src0": 2, "src1": 10, "out0": 0, "out1": 8}]})
    item = {"t0": 3, "t1": 6, "base": "main"}
    assert set(owed.of_short(run, item, {}.get)) == {"second.mp4"}
    assert set(owed.of_short(run, item | {"base": "cam"}, {}.get)) == {"cam.mp4"}
