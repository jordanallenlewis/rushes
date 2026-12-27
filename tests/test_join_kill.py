"""Credit, the note on generated media and the choice of the Shorts hold together, also when Rushes is killed at any moment.

One case has all three at once: pictures of others, a generated picture and Shorts a person chose, one of which cannot be
made. The build is stopped before every one of its file steps (`tests.kills`). What lies there then says the truth about
itself or says that nobody knows, and `rushes publish` refuses it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from rushes import made_facts, overlays, shorts_choice
from rushes.artifacts import read_artifact, write_artifact
from rushes.contract import RushesError
from rushes.footage import owed, sources
from rushes.pipeline import load_stages
from rushes.util import jsave

from .kills import at_every_step, needs_fork
from .test_credit_everywhere import _cli, _doc, _finished, _package, _pass, needs_ffmpeg
from .test_generated_media import WORDS

LOST = [(3, 0), (0, 99)]  # runs backwards; no such sentence


def _choose(ctx, *ranges) -> None:  # noqa: ANN001
    doc = {"schema": "rushes.edits/2", "shorts": [{"from": a, "to": b} for a, b in ranges]}
    (ctx.take / "edits.json").write_text(json.dumps(doc), encoding="utf-8")


def _all_at_once(tmp_path: Path, *, generated: bool):  # noqa: ANN202
    """A run over whose voice lie three pictures of others and one that was generated (or filmed)."""
    ctx = _finished(tmp_path)
    _over_the_voice(ctx, generated, "")
    return ctx


def _over_the_voice(ctx, generated: bool, maker: str) -> None:  # noqa: ANN001
    doc = read_artifact(ctx.w("broll.json"), "broll")
    for sp in doc["spans"]:
        sp.pop("generated", None)
        sp["made"] = "none"
    if generated:
        doc["spans"][0].pop("made")
        doc["spans"][0]["generated"] = {"capability": "image", "provider": "x"}
    if maker:
        # other clips of the same names: the same clip under another maker would be a source that was put right
        doc["sources"] = {n: {**d, "maker": maker, "sha256": d["sha256"][::-1]} for n, d in doc["sources"].items()}
    write_artifact(ctx.w("broll.json"), "broll", doc)


def _quick(monkeypatch, build: list[str]) -> None:  # noqa: ANN001
    """The Shorts step without its pictures: every other step is the real one. The files of all builds are equally long, so
    that no size gives one away."""
    from rushes.stages import shorts

    def reframe(ctx, k, win, S0, S1, spans, aud):  # noqa: ANN001, ANN202
        shows = [o for o in overlays.load(ctx) if o["out0"] < S1 / 30 and o["out1"] > S0 / 30]
        shorts._new(ctx, k).write_text(f"{build[0]} {win['from']}-{win['to']}")
        crop = {"size": [608, 1080], "y": 0, "source": [1920, 1080], "moves": [], "faces": 0, "path": f"work/short{k}.crop"}
        crop["groups"] = [{"f0": 0, "f1": S1 - S0, "x": 0, "reason": "x", "take_ms": round(win["t0"] * 1000)}]
        laid = [{"id": o["id"], "px": [0, 0, 1, 1]} for o in shows]
        return {"file": str(ctx.o(f"short_{k}.mp4")), "overlays": laid, "crop": crop}

    monkeypatch.setattr(shorts, "render_reframe", reframe)
    monkeypatch.setattr(shorts, "short_audio", lambda *a: {"target": -14.0, "gain_db": 0.0, "lufs": -14.0, "true_peak": -1.0})


def _doc_of(ctx) -> dict:  # noqa: ANN001
    made = ctx.o("shorts.json")
    return read_artifact(made, "shorts", unwrap=False) if made.is_file() else {"items": []}


def _truth(ctx) -> dict[bytes, tuple[dict, str | None]]:  # noqa: ANN001
    """What a finished build says about each of its videos: the entry and the text, by what is in the file."""
    out = {}
    for item in _doc_of(ctx)["items"]:
        video = ctx.o(Path(item["file"]).name)
        text = video.with_suffix(".txt")
        out[video.read_bytes()] = (item, text.read_text(encoding="utf-8") if text.is_file() else None)
    return out


def _makers(item: dict) -> set[str]:
    return {d["maker"] for d in item["shown"].values() if sources.wants_credit(d)}


def _is_true(ctx, truth: dict) -> list[str]:  # noqa: ANN001
    """Check everything that lies there against ``truth``; the names of the videos no list names."""
    doc = _doc_of(ctx)
    items = {Path(i["file"]).name: i for i in doc["items"]}
    ids = [x for i in doc["items"] for x in (i["id"], *(g["id"] for g in (i.get("crop") or {}).get("groups") or []))]
    assert len(items) == len(doc["items"]) and len(set(ids)) == len(ids), f"two Shorts share an id: {ids}"
    lost = [(r["from"], r["to"]) for r in doc.get("not_made") or []]
    assert lost == [(c["from"], c["to"]) for c in doc.get("chosen") or [] if (c["from"], c["to"]) in LOST]
    assert lost or not ctx.o("shorts.json").is_file(), "what could not be made is not named any more"
    assert len(shorts_choice.to_say(ctx.o("shorts.json"))) == len(lost)
    unknown = []
    for video in sorted(ctx.o("x").parent.glob("short_*.mp4")):
        text = video.with_suffix(".txt")
        said = text.read_text(encoding="utf-8") if text.is_file() else None
        item = items.get(video.name)
        if ".part" in video.name:  # a half-made one: nobody can say
            assert item is None and None in owed.of_file(video).values()
            assert made_facts.look(video).generated is None
            continue
        true, words = truth[video.read_bytes()]
        assert said in (None, words), f"{video.name} has the text of another Short"
        if item is None:
            unknown.append(video.name)
            assert None in owed.of_file(video).values(), f"nobody would ask whom {video.name} owes"
            assert made_facts.look(video).generated is None
            continue
        assert said == words, f"{video.name} is listed without its text"
        for key in ("from", "to", "shown", "generated", "credits", "description", "title"):
            assert item.get(key) == true.get(key), f"{video.name}: {key} is of another Short"
        assert item["id"] == true["id"] or "earlier" in item["key"], f"{video.name} has the id of another Short"
        assert owed.of_file(video) == true["shown"]
        assert made_facts.look(video).generated is bool(true["generated"]["found"])
    return unknown


def _publish_tells(ctx, capsys, truth: dict, shorts: int) -> list[bool]:  # noqa: ANN001
    """Whether each Short may go; one that goes says its makers and whether it has generated media."""
    out = []
    for k in range(1, shorts + 1):
        code, said = _cli(capsys, "publish", ctx.take, "--dry-run", "--short", k)
        out.append(code == 0)
        if code == 0 and not (video := ctx.o(f"short_{k}.mp4")).is_file():
            assert said["data"]["generated"]["answer"] == "not known"  # nothing is there to upload, and nobody uploads it
        elif code == 0:
            item, _ = truth[video.read_bytes()]
            text = said["data"]["body"]["snippet"]["description"]
            assert all(m in text for m in _makers(item))
            assert said["data"]["generated"]["answer"] == ("yes" if item["generated"]["found"] else "no")
    return out


def _state(ctx, shorts: str) -> None:  # noqa: ANN001
    doc = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))
    doc["stages"]["shorts"]["status"] = shorts
    jsave(ctx.outdir / "state.json", doc)


def _write_master(ctx, *, generated: bool) -> None:  # noqa: ANN001
    """The master describes the same cut as the package, even when its description is edited by hand."""
    master = ctx.o("master.mp4")
    edl = read_artifact(ctx.w("edl.json"), "edl")
    made = {"file": str(master), "runtime": edl["runtime"], "width": 960, "height": 540, "captions_burned": True}
    facts = made_facts.Facts({"a": "picture"} if generated else {}).record(master)
    made |= {"pieces": len(edl["pieces"]), "shown": owed.of_run(ctx.outdir, ctx.p), "generated": facts}
    write_artifact(ctx.o("master.json"), "master", made)


def _two_results(tmp_path: Path, monkeypatch, finished):  # noqa: ANN001, ANN202
    """Two finished runs one after the other in one folder: three chosen Shorts and nothing generated, then two of others
    with a generated picture. ``finished(ctx, n)`` keeps each."""
    ctx, build = _all_at_once(tmp_path, generated=False), ["1st"]
    _quick(monkeypatch, build)
    truth: dict = {}
    for n, chosen in enumerate(([(0, 1), LOST[0], (2, 3), (1, 1)], [(2, 3), (0, 0), LOST[1]])):
        if n:
            build[0] = "2nd"
            _over_the_voice(ctx, True, "New Person")
        _choose(ctx, *chosen)
        ctx.stage = "shorts"
        load_stages()["shorts"].fn(ctx)
        _package(ctx), _pass(ctx)
        master = ctx.o("master.mp4")
        master.write_text(f"{build[0]} video")
        _write_master(ctx, generated=bool(n))
        truth |= _truth(ctx) | {master.read_bytes(): (read_artifact(ctx.o("master.json"), "master"), None)}
        _recorded(ctx, f"key {n}")
        finished(ctx, n + 1)
    return ctx, truth


def _recorded(ctx, key: str) -> None:  # noqa: ANN001
    """Record the inputs publish compares across versions, along with each step's key and files."""
    from rushes.pipeline import _file_id, _run_inputs

    doc = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))
    steps = {"master": "render", "short": "shorts", "qa": "qa", "meta": "package", "description": "package"}
    files = {f"out/{p.name}": p for p in ctx.o("x").parent.iterdir() if p.is_file()}
    whose = {
        rel: steps[p.stem.split("_")[0].rstrip("s") if p.stem == "shorts" else p.stem.split("_")[0]] for rel, p in files.items()
    }
    doc["files"] = {rel: {"stage": whose[rel], "key": key, "id": _file_id(p)} for rel, p in files.items()}
    doc["stages"]["package"] = {"status": "done", "at": "2026-01-01T00:00:00Z"}
    stages = load_stages()
    for name, record in doc["stages"].items():
        record.update(key=key, inputs=_run_inputs(ctx, stages[name]))
    rest = {"take": str(ctx.take), "created": "2026-01-01T00:00:00Z", "history": [], "notes": []}
    write_artifact(ctx.outdir / "state.json", "state", {**rest, **doc})


def _master_is_true(ctx, truth: dict) -> None:  # noqa: ANN001
    master = ctx.o("master.mp4")
    if master.is_file():
        true, _ = truth[master.read_bytes()]
        shown = owed.of_file(master)
        assert None in shown.values() or _makers({"shown": shown}) >= _makers(true)
        assert made_facts.look(master).generated in (None, bool(true["generated"]["found"]))


@needs_fork
@needs_ffmpeg
def test_an_undo_stopped_after_every_file_step(tmp_path, monkeypatch, capsys):
    """The earlier Shorts are put back in place of the new ones. Until all of them are there, the step is not finished."""
    from rushes import kept

    monkeypatch.setattr(kept, "FREE_GB", 0)
    ctx, truth = _two_results(tmp_path, monkeypatch, lambda ctx, n: kept._keep(ctx, "shorts", f"key {n - 1}"))
    step = load_stages()["shorts"]
    assert len(list(ctx.outdir.glob(".stages/shorts/*/manifest.json"))) == 2
    said = set()
    for _stop in at_every_step(lambda: kept.bring_one(ctx, step, "key 0") or 1 / 0, ctx.outdir):
        unknown = _is_true(ctx, truth)
        record = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))["stages"]["shorts"]
        said.add(record["status"])
        goes = _publish_tells(ctx, capsys, truth, 3)
        if record["status"] == "done":
            assert not unknown and sum(goes) == {"key 0": 3, "key 1": 2}[record["key"]]
        else:
            assert not any(goes)
    assert said == {"running", "done"} and record["key"] == "key 0" and all(goes)


@pytest.mark.parametrize("went_back", [False, True], ids=["", "after going back to a version"])
@pytest.mark.parametrize(
    "fails",
    [
        "before it began",
        "at its cleaning up",
        "at a list that has not come",
        "with a note it cannot touch",
        "and cannot take it back",
    ],
)
@needs_ffmpeg
def test_an_undo_that_fails_is_only_finished_over_its_own_files(fails, went_back, tmp_path, monkeypatch):
    """Ctrl-C or a bad disk after the files moved: the step may say it is done only where all of them are the ones it made."""
    from rushes import kept, stage_store

    monkeypatch.setattr(kept, "FREE_GB", 0)
    ctx, truth = _two_results(tmp_path, monkeypatch, lambda ctx, n: kept._keep(ctx, "shorts", f"key {n - 1}"))
    if fails == "before it began":
        (note,) = [p for p in ctx.outdir.glob(".stages/shorts/*/manifest.json") if "key 0" in str(p)]
        (note.parent / "files/out/short_3.mp4").write_bytes(b"damaged")
    elif fails == "at its cleaning up":
        real, said = stage_store.shutil.rmtree, []

        def stops(path, **k):  # noqa: ANN001, ANN003, ANN202
            if ".store-" in str(path) and not said:
                said.append(path)
                raise KeyboardInterrupt
            real(path, **k)

        monkeypatch.setattr(stage_store.shutil, "rmtree", stops)
    elif fails == "with a note it cannot touch":
        real_touch = Path.touch
        no = lambda p, *a, **k: (_ for _ in ()).throw(PermissionError()) if p.name == "manifest.json" else real_touch(p, *a, **k)  # noqa: E731
        monkeypatch.setattr(Path, "touch", no)
    else:
        move, count = stage_store._move, []

        def breaks(*a):  # noqa: ANN002, ANN202
            count.append(a)
            if fails == "at a list that has not come":
                if len(count) == 3:
                    raise OSError(5, "Input/output error")
            elif len(count) > 6:
                raise OSError(5, "Input/output error")
            move(*a)

        monkeypatch.setattr(stage_store, "_move", breaks)
    state = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))
    state["stages"]["shorts"]["key"] = key = None if went_back else "key 1"
    jsave(ctx.outdir / "state.json", state)
    try:
        kept.bring_one(ctx, load_stages()["shorts"], "key 0")
    except KeyboardInterrupt:
        pass
    record = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))["stages"]["shorts"]
    if fails in ("before it began", "at a list that has not come"):  # all of it is as it was
        assert (record["status"], record["key"]) == ("done", key) and not _is_true(ctx, truth)
    elif fails == "with a note it cannot touch":
        assert (record["status"], record["key"]) == ("done", "key 0") and not _is_true(ctx, truth)
    else:
        assert record["status"] == "running"


@needs_fork
@needs_ffmpeg
def test_going_back_to_a_version_stopped_after_every_file_step(tmp_path, monkeypatch, capsys):
    from rushes import agent_rights, history

    ctx, truth = _two_results(tmp_path, monkeypatch, lambda ctx, n: history.keep(ctx.outdir, ctx.take, n))
    turns = [{"n": n, "run": None, "at": "x", "stages": [], "decisions": [], "outputs": [], "log_n": 0} for n in (1, 2)]
    turns = [t | {"version": f"versions/{t['n']}", "summary": "x"} for t in turns]
    turns[-1]["outputs"] = history.outputs(ctx.outdir)
    write_artifact(ctx.outdir / history.FILE, "history", {"turns": turns})
    seen = set()
    for _stop in at_every_step(lambda: history.revert(ctx.outdir, ctx.take, 1), ctx.take):
        state = json.loads((ctx.outdir / "state.json").read_text(encoding="utf-8"))["stages"]
        there = tuple(sorted((p.name, p.read_bytes()) for p in ctx.o("x").parent.iterdir()))
        if (now := (there, json.dumps(state))) in seen:
            continue
        seen.add(now)
        _is_true(ctx, truth), _master_is_true(ctx, truth)
        first = ctx.o("master.mp4").is_file() and ctx.o("master.mp4").read_bytes().startswith(b"1st")
        covers = agent_rights.video_steps(ctx.outdir, ctx.take) or {}
        assert not first or not covers, "a sign-off of the later version would count for the earlier video"
        goes = _publish_tells(ctx, capsys, truth, 3)
        code, said = _cli(capsys, "publish", ctx.take, "--dry-run")
        videos = {p.read_bytes()[:3] for p in ctx.o("x").parent.glob("*.mp4") if not p.name.startswith(".")}
        assert len(videos) == 1 or not (any(goes) or code == 0), "it goes while the videos of two versions lie there"
    assert code == 0, said
    assert goes == [True] * 3 and state["shorts"]["status"] == "done" and state["shorts"]["key"] is None


@needs_fork
@needs_ffmpeg
@pytest.mark.parametrize("then", ["others are chosen", "one more is chosen", "none is left"])
def test_shorts_stopped_after_every_file_step(then, tmp_path, monkeypatch, capsys):
    ctx, build = _all_at_once(tmp_path, generated=False), ["1st"]
    _quick(monkeypatch, build)
    make = load_stages()["shorts"].fn
    _choose(ctx, (0, 1), LOST[0], (2, 3), (1, 1))
    make(ctx)
    _package(ctx), _pass(ctx)
    ctx.stage = "shorts"
    truth = _truth(ctx)
    assert len(truth) == 3 and _publish_tells(ctx, capsys, truth, 3) == [True] * 3
    kept = shutil.copytree(ctx.outdir, tmp_path / "kept")
    # the next build: a generated picture, other makers, the passage of the second Short is now the first one
    build[0] = "2nd"
    _over_the_voice(ctx, True, "New Person")
    new = {"others are chosen": [(2, 3), (0, 0)], "one more is chosen": [(2, 3), (0, 1), (1, 1), (0, 0)], "none is left": []}
    _choose(ctx, *new[then], LOST[1], LOST[0])
    make(ctx)
    after = _doc_of(ctx)
    assert [(i["from"], i["to"]) for i in after["items"]] == new[then] and len(after["not_made"]) == 2
    truth |= _truth(ctx)
    shown = [bool(i["generated"]["found"]) for i in after["items"]]
    assert then == "none is left" or (True in shown and any("New Person" in _makers(i) for i in after["items"]))
    assert not ctx.o("short_4.mp4").exists() or then == "one more is chosen"
    shutil.rmtree(ctx.outdir / "out")  # the Shorts of the first build again, beside the plan of the second
    shutil.copytree(kept / "out", ctx.outdir / "out")
    seen, unknown = set(), set()
    for _stop in at_every_step(lambda: make(ctx), ctx.outdir):
        left = _is_true(ctx, truth)
        unknown |= set(left)
        there = tuple(sorted((p.name, p.read_bytes()) for p in ctx.o("x").parent.glob("short*") if p.is_file()))
        if there in seen:
            continue
        seen.add(there)
        _state(ctx, "running")  # what the runner wrote before the step began
        assert not any(_publish_tells(ctx, capsys, truth, 4))
        _state(ctx, "done")  # and if somebody had written that it is finished
        _publish_tells(ctx, capsys, truth, 4)
    assert _doc_of(ctx) == after and not left
    assert unknown == {f"short_{k}.mp4" for k in range(1, len(new[then]) + 1)}  # each was between two states once


def _picture(path: Path, colour: tuple[int, int, int], *, owes: str = "", generated: bool = False) -> None:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 36), colour).save(path)
    if owes:
        sources.write(path, {**_doc(owes), "sha256": sources.sha256(path)})
    if generated:
        note = {"schema": "rushes.generated-asset/1", "generated": True, "capability": "image", "provider": "x"}
        Path(f"{path}.json").write_text(json.dumps(note), encoding="utf-8")


WALLS = {  # what the wall shows: whom it owes, and whether one of its pictures was generated
    "of others": {"owes": "walk.mkv"},
    "of others and a generated one": {"owes": "boat.mkv", "generated": True},
    "of one's own": {},
}
NAMES = {"walk.mkv": "Jane Doe", "boat.mkv": "Max Muster / Example Archive"}


def _wall(src: Path, out: Path, owes: str = "", generated: bool = False) -> None:
    from rushes import montage

    if not src.is_dir():
        _picture(src / "found" / "a.png", (200, 30, 30), owes=owes)
        _picture(src / "found" / "b.png", (30, 200 if owes else 90, 30), generated=generated)
    files, roots = montage.collect(str(src / "found"), None)
    montage.render(montage.plan(files, roots, width=64, height=36, fps=10.0, seed=0, max_tiles=4, tilt=False, mask=None), out)


@needs_fork
@needs_ffmpeg
@pytest.mark.parametrize(("old", "new"), [(a, b) for a in [None, *WALLS] for b in WALLS if a != b])
def test_a_wall_stopped_after_every_file_step(old, new, tmp_path):
    """The mark is inside the file and its sources are in the list. Stopped anywhere, the wall that lies there still has the
    credits it owes in both, and nobody calls a generated picture filmed."""
    out, truth = tmp_path / "walls" / "wall.mp4", {}
    out.parent.mkdir()
    for name in (new, old):
        for f in out.parent.iterdir():
            f.unlink()
        if name:
            _wall(tmp_path / name, out, **WALLS[name])
            truth[out.read_bytes()] = name
    for _stop in at_every_step(lambda: _wall(tmp_path / new, out, **WALLS[new]), out.parent):
        if not out.is_file():
            continue
        name = truth[out.read_bytes()]
        owes, generated = WALLS[name].get("owes"), bool(WALLS[name].get("generated"))
        shown = owed.of_file(out)
        text = owed.beside(out).read_text(encoding="utf-8") if owed.beside(out).is_file() else ""
        if owes:
            assert None in shown.values() or NAMES[owes] in {d["maker"] for d in shown.values()}, f"the list of a wall {name}"
            assert NAMES[owes] in text, f"the credits beside a wall {name}"
        said = made_facts.look(out)
        assert said.generated in (generated, None), f"a wall {name} is called {said}"
        if generated:  # also under another name, without its list: the mark is inside
            alone = tmp_path / "alone" / "x.mp4"
            alone.parent.mkdir(exist_ok=True)
            shutil.copy(out, alone)
            assert made_facts.look(alone).generated is True
    assert truth[out.read_bytes()] == new and said.generated is bool(WALLS[new].get("generated"))
    assert {d["maker"] for d in shown.values()} == ({NAMES[WALLS[new]["owes"]]} if WALLS[new].get("owes") else set())
    assert owed.beside(out).is_file() is bool(WALLS[new].get("owes"))
    assert sorted(p.name for p in out.parent.iterdir()) == sorted(
        ["wall.mp4", "wall.json", *(["wall.credits.txt"] if WALLS[new].get("owes") else [])]
    )


def _card(file: Path, generated: bool) -> dict:
    words = {"file": str(file), "brief": "b", "compositor": {}, "gates": {}, "needs_a_look": False, "needs_a_look_reasons": []}
    return {**words, "creative": WORDS, "generated": generated, "source_t": 1.0}


@needs_ffmpeg
@pytest.mark.parametrize("generated", [True, False])
def test_a_reel_and_a_copy_say_whether_they_were_generated(generated, tmp_path, monkeypatch, capsys):
    from rushes import project_desk

    from .test_credit_everywhere import _reel

    ctx, build = _all_at_once(tmp_path, generated=generated), ["1st"]
    _quick(monkeypatch, build)
    _choose(ctx, (0, 1))
    load_stages()["shorts"].fn(ctx)
    _package(ctx), _pass(ctx)
    _write_master(ctx, generated=generated)
    _reel(ctx, capsys, monkeypatch)
    assert made_facts.look(ctx.take.parent / "reel.mp4").generated is generated
    other = tmp_path / "other"
    other.mkdir()
    picture = ctx.o("thumbnail_1.jpg")
    picture.write_bytes(b"a picture")
    write_artifact(ctx.o("thumbnails.json"), "thumbnails", {"items": [_card(picture, generated)]})
    project_desk.add(other, [str(picture)])
    assert made_facts.look(other / picture.name).generated is generated
    for file in (ctx.o("short_1.mp4"), ctx.take.parent / "reel.mp4"):
        project_desk.add(other, [str(file)])
        assert made_facts.look(other / file.name).generated is generated
        assert "Jane Doe" in owed.block(owed.of_file(other / file.name))


@pytest.mark.parametrize("stops", ["before", "after"])
def test_a_stop_by_hand_leaves_a_reel_its_credits(stops, tmp_path):
    """Ctrl-C while a new reel takes the place of an old one: before, the old one has its own; after, both are named."""
    reel = tmp_path / "reel.mp4"
    for name in ("walk.mkv", "boat.mkv"):
        shown = {name: _doc(name)}
        try:
            with owed.goes_along(reel, shown, {"file": str(reel), "sources_shown": shown}):
                if name == "boat.mkv" and stops == "before":
                    raise KeyboardInterrupt
                (tmp_path / "new").write_text(name, encoding="utf-8")
                (tmp_path / "new").replace(reel)
                if name == "boat.mkv":
                    raise KeyboardInterrupt
        except KeyboardInterrupt:
            pass
    makers = {d["maker"] for d in owed.of_file(reel).values()}
    text = owed.beside(reel).read_text(encoding="utf-8")
    assert reel.read_text(encoding="utf-8") == ("walk.mkv" if stops == "before" else "boat.mkv")
    assert makers == ({"Jane Doe"} if stops == "before" else set(NAMES.values())) and all(m in text for m in makers)


def test_a_publish_needs_the_credit_and_the_answer(tmp_path, monkeypatch, capsys):
    """Each of the two alone holds a video and a Short back, and with both they go."""
    ctx = _all_at_once(tmp_path, generated=True)
    _quick(monkeypatch, ["1st"])
    _choose(ctx, (0, 1), LOST[0])
    load_stages()["shorts"].fn(ctx)
    ctx.profile.values["publish.target"] = "youtube"
    _package(ctx), _pass(ctx)
    _write_master(ctx, generated=True)
    meta = {k: v for k, v in read_artifact(ctx.o("meta.json"), "meta").items() if k != "thumbnail"}
    write_artifact(ctx.o("meta.json"), "meta", meta)
    _recorded(ctx, "key 0")
    sent: list[dict] = []
    upload = {"video_id": "v", "requested": "private", "read_back": "private"}
    monkeypatch.setattr("rushes.publish.youtube.upload", lambda meta, *a: sent.append(meta) or upload)
    out = ctx.o("x").parent

    def goes(*short) -> str:  # noqa: ANN002
        code, said = _cli(capsys, "publish", ctx.take, *short)
        assert (code == 0) is bool(sent)
        if code:
            if said["error"]["kind"] == "gate_failed":
                assert "does not credit" in said["error"]["message"], said
            return said["error"]["kind"]
        body = sent.pop()
        assert "Jane Doe" in body["snippet"]["description"] and body["status"]["containsSyntheticMedia"] is True
        return "sent"

    for short, file in (((), "master.json"), (("--short", 1), "shorts.json")):
        whole = {f: (out / f).read_text(encoding="utf-8") for f in (file, "meta.json")}
        assert goes(*short) == "sent"
        doc = json.loads(whole[file])
        (doc if not short else doc["items"][0]).pop("generated")
        jsave(out / file, doc)
        assert goes(*short) == "publish_refused"  # the answer is missing
        doc = json.loads(whole[file])
        text = json.loads(whole["meta.json"])
        for where in (text["snippet"], doc["items"][0] if short else {}):
            where["description"] = "My own words."
        jsave(out / file, doc), jsave(out / "meta.json", text)
        assert goes(*short) == "gate_failed"  # the credit is missing
        for f, was in whole.items():
            (out / f).write_text(was, encoding="utf-8")
        assert goes(*short) == "sent"
    with pytest.raises(RushesError, match="nobody knows where"):
        owed.refuse_unknown({"walk.mkv": None})


def test_a_reel_that_is_as_long_as_the_new_one_is_not_called_what_that_is(tmp_path, monkeypatch):
    """The size cannot tell the two apart: until the new one is there, nobody says whether it is generated."""
    reel = tmp_path / "reel.mp4"
    note = {"found": [], "unsure": [], "bytes": 3}
    for name in ("walk.mkv", "boat.mkv"):
        shown = {name: _doc(name)}
        with owed.goes_along(reel, shown, {"file": str(reel), "sources_shown": shown, "generated": note}):
            assert not reel.is_file() or made_facts.look(reel).generated is None
            reel.write_bytes(name[:3].encode())
    assert made_facts.look(reel).generated is False


@pytest.mark.parametrize("status", ["done", "failed"])
def test_a_damaged_plan_holds_no_finished_video_back(status, tmp_path):
    from .test_credit_everywhere import _run_with

    video = _run_with(tmp_path / "run", walk=_doc("walk.mkv"))
    (tmp_path / "run/work/broll.json").write_text("{", encoding="utf-8")
    jsave(tmp_path / "run/state.json", {"stages": {"render": {"status": status}}})
    if status == "done":  # the video has a note of its own
        assert list(owed.of_file(video)) == ["walk"]
    else:
        with pytest.raises(RushesError):
            owed.of_file(video)
