"""Earlier results of every stage come back for an undone edit (rushes.kept, #850), on the sample take."""

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess

import pytest

from rushes import kept, pipeline, stage_store
from rushes.cli import main
from rushes.pipeline import _file_id, load_stages, load_state, state_path, write_artifact

from .access_recorder import recording
from .conftest import SAMPLE_ARGS, SAMPLE_SET


class Project:
    """The sample's private copy, with its edits.json written the way a person's decisions end up in it."""

    def __init__(self, sample):
        self.take, self.out = sample.take, sample.out

    def edits(self, **sections) -> None:
        (self.take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", **sections}))

    def run(self, *flags: str) -> set[str]:
        """The stages that really ran."""
        before = json.loads((self.out / "state.json").read_text())["history"]
        with contextlib.redirect_stdout(io.StringIO()) as said:
            code = main(["run", str(self.take), *SAMPLE_ARGS, "--out", str(self.out), "--json", *flags])
        assert code == 0, said.getvalue()[-2000:]
        rows = json.loads((self.out / "state.json").read_text())["history"]
        return {r["stage"] for r in rows[len(before) :] if r["status"] == "running"}

    def files(self) -> dict[str, str]:
        """What the current result of every stage consists of."""
        state = json.loads((self.out / "state.json").read_text())
        mine = [rel for rel, f in state["files"].items() if f["key"] == state["stages"][f["stage"]]["key"]]
        return {rel: hashlib.sha256((self.out / rel).read_bytes()).hexdigest() for rel in mine}

    def keys(self) -> dict[str, str]:
        state = json.loads((self.out / "state.json").read_text())
        return {n: r.get("key") for n, r in state["stages"].items()}


@pytest.fixture
def project(sample_run, monkeypatch):
    monkeypatch.setattr("rushes.kept.FREE_GB", 0)  # how full the disk of the test machine is says nothing here
    return Project(sample_run)


@pytest.mark.e2e
def test_undo_runs_nothing(project):
    """A cut touches nearly every stage; taking it back runs none of them, and doing it again runs none either."""
    keys, files = project.keys(), project.files()
    project.edits(redact=[{"rush": "main", "t0": 0.5, "t1": 1.5, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}])
    assert {"scan", "render", "qa"} <= project.run()
    changed_keys, changed_files = project.keys(), project.files()
    assert changed_keys["scan"] != keys["scan"] and changed_files["work/edl.json"] != files["work/edl.json"]
    (project.take / "edits.json").unlink()
    assert project.run() == set()
    assert project.keys() == keys and project.files() == files
    project.edits(redact=[{"rush": "main", "t0": 0.5, "t1": 1.5, "x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}])
    assert project.run() == set()
    assert project.keys() == changed_keys and project.files() == changed_files


@pytest.mark.e2e
def test_undo_and_redo_in_the_history_run_nothing(project):
    """The same through the history itself, the way the studio and the commands do it."""
    from rushes import edit_history, edit_log

    keys, files = project.keys(), project.files()
    edit_log.write(
        project.take,
        [
            edit_history.row(
                "person", say="Other words", set=[{"entry": "captions/0.56", "to": {"t": 0.56, "text": "Other words"}}]
            )
        ],
    )
    assert "render" in project.run()
    changed = project.keys(), project.files()
    assert changed[1]["out/master.mp4"] != files["out/master.mp4"]
    assert edit_history.act(project.take, "undo", by="person")["changed"]
    assert project.run() == set() and (project.keys(), project.files()) == (keys, files)
    assert edit_history.act(project.take, "redo", by="person")["changed"]
    assert project.run() == set() and (project.keys(), project.files()) == changed


@pytest.mark.e2e
def test_a_caption_makes_its_seconds_of_the_video_and_its_undo_none(project):
    """Through a whole run, by the stage that really makes captions: the rest of the video is copied, the undo starts no
    step, and the change after it finds the master it can take the rest from."""

    def made() -> dict | None:
        return json.loads((project.out / "out/master.json").read_text()).get("made_again")

    whole = json.loads((project.out / "out/master.json").read_text())["frames"]
    files = project.files()
    assert "work/master-parts.json" in files and made() is None
    project.edits(captions=[{"t": 0.56, "text": "Other words"}])
    assert "render" in project.run()
    first = made()
    assert first and 0 < first["frames"] < 0.8 * whole and first["ranges"][0][0] == 0 and not first["sound"]
    (project.take / "edits.json").unlink()
    assert project.run() == set()
    assert project.files() == files and made() is None
    project.edits(captions=[{"t": 0.56, "text": "Again others"}])
    assert "render" in project.run()
    assert made() == first


@pytest.mark.e2e
def test_a_clip_taken_out_makes_its_seconds_of_the_video(project, tmp_path):
    """The step that places clips runs, and of the finished video only the seconds the clip was seen in."""
    lib = tmp_path / "library"
    lib.mkdir()
    shapes = ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=8", "-c:v", "libx264", "-pix_fmt", "yuv420p"]
    subprocess.run(["ffmpeg", "-v", "error", *shapes, str(lib / "shapes.mp4")], check=True)
    inserts = 'broll.inserts={shapes={file="shapes*", phrases=["every cut lands"], min_read_s=0, max_s=4}}'
    on = [x for v in ("broll.enabled=true", f'broll.library="{lib.as_posix()}"', inserts) for x in ("--set", v)]
    project.run(*on)
    whole = json.loads((project.out / "out/master.json").read_text())
    (clip,) = json.loads((project.out / "work/overlays/broll.json").read_text())["overlays"]
    (span,) = json.loads((project.out / "work/broll.json").read_text())["spans"]
    assert clip["id"] in whole["overlay_ids"]
    project.edits(broll=[{"insert": "shapes", "t": span["src"], "hide": True}])
    assert {"broll", "render"} <= project.run(*on)
    info = json.loads((project.out / "out/master.json").read_text())
    (a, _), (_, b) = info["made_again"]["ranges"][0], info["made_again"]["ranges"][-1]
    assert clip["id"] not in info["overlay_ids"] and a <= clip["out0"] and clip["out1"] <= b
    assert info["frames"] == whole["frames"] and info["made_again"]["frames"] < 0.8 * whole["frames"]


@pytest.mark.e2e
def test_an_undone_style_setting_is_known_to_be_kept(project):
    """The settings with and without this video's own value are told apart the way a run reads them."""
    from rushes import edit_effects
    from rushes.pipeline import Ctx
    from rushes.profiles import load

    def told(before: dict, now: dict) -> dict:
        ctx = Ctx(take=project.take, outdir=project.out, profile=load("talking-head", hardware="cpu", overrides=SAMPLE_SET))
        return edit_effects.effect(ctx, before, now)

    own = {"profile": {"captions.max_chars": 21}}
    assert not told({}, own)["kept"]
    project.edits(**own)
    assert "captions" in project.run()
    assert told(own, {})["kept"]
    (project.take / "edits.json").unlink()
    assert project.run() == set()
    assert told({}, own)["kept"]


@pytest.mark.e2e
def test_a_cleaned_or_damaged_copy_runs_the_stage(project):
    """Someone empties the folder, or a file in it is not what was kept: the stage runs and the result is right."""
    keys = project.keys()
    project.edits(captions=[{"t": 0.0, "text": "Other words"}], thumbnail={"text": "New words"})
    assert project.run() == {"captions", "render", "qa", "thumbnails", "shorts"}
    for file in (project.out / ".stages" / "captions").glob("*/files/work/captions.json"):
        file.write_text("{}")
    for folder in (project.out / ".stages" / "thumbnails").iterdir():
        if folder.is_dir():
            shutil.rmtree(folder)
    (project.take / "edits.json").unlink()
    assert {"captions", "thumbnails"} <= project.run() <= {"captions", "thumbnails", "render", "qa", "shorts"}
    assert project.keys() == keys
    shutil.rmtree(project.out / ".stages")
    assert project.run() == set(), "what is in place needs no copy"
    assert project.keys() == keys


@pytest.mark.e2e
def test_files_only_the_newer_result_had_are_gone(project):
    """A result with fewer files leaves nothing of the newer one behind."""
    from rushes.pipeline import REGISTRY, Ctx
    from rushes.profiles import load

    ctx = Ctx(take=project.take, outdir=project.out, profile=load("talking-head", hardware="cpu", overrides=SAMPLE_SET))
    old = project.keys()["captions"]
    kept.before_writing(ctx, REGISTRY["captions"])
    extra = project.out / "work/only-newer.png"
    extra.write_bytes(b"x")
    state = load_state(ctx)
    for rec in state["files"].values():
        if rec["stage"] == "captions":
            rec["key"] = "newer"
    state["files"]["work/only-newer.png"] = {"stage": "captions", "key": "newer", "id": _file_id(extra)}
    state["stages"]["captions"]["key"] = "newer"
    (project.out / "state.json").write_text(json.dumps(state))
    assert kept.bring_back(ctx, REGISTRY, ["captions"], {}) == ["captions"]
    assert not extra.exists() and project.keys()["captions"] == old
    assert (project.out / ".stages/captions/newer/files/work/only-newer.png").is_file(), "a redo finds it"


def test_the_oldest_results_go_first_and_zero_keeps_none(ctx_factory, monkeypatch):
    ctx = ctx_factory()
    ctx.w("a.bin").write_bytes(b"x" * 1000)
    for n in range(4):
        assert stage_store.save(ctx, "broll", f"k{n}", ["work/a.bin"], {}, home=ctx.outdir)
        os.utime(ctx.outdir / f".stages/broll/k{n}/manifest.json", (n, n))
    monkeypatch.setenv("RUSHES_UNDO_CACHE_GB", str(2500 / 1e9))
    kept._prune(ctx)
    assert sorted(p.name for p in (ctx.outdir / ".stages/broll").glob("k*")) == ["k2", "k3"]
    monkeypatch.setenv("RUSHES_UNDO_CACHE_GB", "0")
    assert not kept.wanted(ctx)


@pytest.mark.e2e
def test_nothing_is_kept_when_the_disk_is_nearly_full(project, monkeypatch):
    from rushes.pipeline import REGISTRY, Ctx
    from rushes.profiles import load

    ctx = Ctx(take=project.take, outdir=project.out, profile=load("talking-head", hardware="cpu", overrides=SAMPLE_SET))
    monkeypatch.setattr(kept.shutil, "disk_usage", lambda p: type("Use", (), {"free": 10})())
    kept.before_writing(ctx, REGISTRY["captions"])
    assert not (project.out / ".stages/captions").exists()


def test_keeping_is_the_runners_work_and_not_a_stages_access(ctx_factory):
    """The declared reads and writes of a stage say what its result depends on; copying an earlier result is neither."""
    ctx = ctx_factory()
    st = load_stages()["thumbnails"]
    for rel in st.outputs:
        (ctx.outdir / rel).parent.mkdir(parents=True, exist_ok=True)
        (ctx.outdir / rel).write_text("{}")
    files = {rel: {"stage": st.name, "key": "k1", "id": _file_id(ctx.outdir / rel)} for rel in st.outputs}
    state = {**load_state(ctx), "stages": {st.name: {"status": "done", "key": "k1"}}, "files": files}
    write_artifact(state_path(ctx), "state", state)
    pipeline._RUNNING.stage = "scan"
    try:
        with recording(ctx.outdir) as seen:
            kept.before_writing(ctx, st)
        assert pipeline.running_stage() == "scan"
    finally:
        pipeline._RUNNING.stage = None
    assert (stage_store.entry(ctx, st.name, "k1", ctx.outdir) / stage_store.MANIFEST).exists()
    assert seen == {}
