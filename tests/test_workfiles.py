"""What stopped and older runs left in a project goes, what is needed stays (#636)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections import namedtuple
from datetime import datetime
from pathlib import Path

import pytest

from rushes import workfiles as WF
from rushes.artifacts import write_artifact
from rushes.cache import RunLock
from rushes.cli import main
from rushes.engines import select
from rushes.pipeline import REGISTRY, Ctx, Stage, load_stages, run
from rushes.profiles import load
from rushes.range_cache import RangeCache, default_root

from .conftest import SAMPLE_ARGS
from .test_range_cache import CALLS, FramesReq, user_cache  # noqa: F401 - fixtures
from .test_range_cache import ctx_factory as _ctx_factory  # noqa: F401

DAY = 86400.0
AA, BB, CC = (c * 32 for c in "abc")  # the names of three ranges


@pytest.fixture
def ctx_factory(_ctx_factory):  # noqa: F811
    """Its folders are those of a project: a run has worked in them."""

    def make(**values):
        ctx = _ctx_factory(**values)
        put(ctx.outdir / "state.json").write_text('{"stages": {}}')
        put(ctx.w("draft/state.json")).write_text('{"stages": {}}')
        return ctx

    return make


@pytest.fixture
def dead() -> int:
    """The number of a process that has ended."""
    p = subprocess.Popen([sys.executable, "-c", ""])
    p.wait()
    return p.pid


@pytest.fixture
def living():
    """Another program of ours that is still at work."""
    p = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    yield p.pid
    p.communicate()


@pytest.fixture
def said(monkeypatch):
    lines: list[str] = []
    monkeypatch.setattr(WF, "log", lines.append)
    return lines


def put(p: Path, n: int = 1000, age: float = 0.0) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * n)
    if age:
        os.utime(p, (time.time() - age,) * 2)
    return p


def below(d: Path) -> list[str]:
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())


# --------------------------------------------------------------------------------------------------------- the scratch
def test_leftovers_of_a_dead_process_go_and_those_of_a_living_one_stay(ctx_factory, dead, living, said):  # noqa: F811
    ctx = ctx_factory()
    s = ctx.w("scratch")
    gone = [f"foreground-{dead}-0003.mkv", f"foreground-{dead}.mkv", f"skin-{dead}-ab12.mkv", f"matte-refine-{dead}-0001.mkv"]
    gone += [f"bokeh-{dead}-ab.mkv", f"mezz-{dead}-0000.mkv", f"ff-progress-pid{dead}-x1y2z3_4/progress"]
    gone += [
        f"matte-birefnet-2-1-pid{dead}-x1y2z3_4/alpha.mkv",
        f"spokentype-look-{dead}.mkv",
        f".mezz-{dead}-0003.mkv.{dead}.tmp",
    ]
    gone += [f"lipsync-other+model-pid{dead}-x1y2z3_4/out.mkv"]  # a plugin's engine of a family Rushes does not ship
    stay = [n.replace(str(dead), str(living)) for n in gone] + [f"foreground-{os.getpid()}-0001.mkv"]
    for n in gone + stay:
        put(s / n)
    put(ctx.w("ranges/e/." + AA + ".mkv.%d.tmp" % dead))
    put(ctx.w("ranges/e/." + BB + ".mkv.%d.tmp" % living))
    assert WF.usage(ctx.outdir)["scratch"] == {"entries": 23, "bytes": 23000, "unused": 12, "frees": 12000}
    WF.before_run(ctx)
    assert below(s) == sorted(stay)
    assert not any(p.is_dir() and not any(p.iterdir()) for p in s.iterdir())  # no empty folder is left either
    assert below(ctx.w("ranges")) == [f"e/.{BB}.mkv.{living}.tmp"]


def test_files_that_name_no_process_go_once_they_are_old(ctx_factory, monkeypatch):  # noqa: F811
    """Older versions named their folders after the engine alone."""
    ctx = ctx_factory()
    put(ctx.w("scratch/matte-birefnet-x1y2z3_4/alpha.mkv"))
    put(ctx.w("scratch/spokentype-look.mkv"))
    WF.before_run(ctx)
    assert below(ctx.w("scratch")) == ["matte-birefnet-x1y2z3_4/alpha.mkv", "spokentype-look.mkv"]
    now = time.time()
    monkeypatch.setattr(WF.time, "time", lambda: now + WF.NAMELESS_S + 60)
    WF.before_run(ctx)
    assert below(ctx.w("scratch")) == []


@pytest.mark.skipif(sys.platform != "linux", reason="the start time of a process is read from /proc")
def test_a_number_that_was_given_to_a_newer_program_does_not_keep_old_files(ctx_factory, living, monkeypatch):  # noqa: F811
    """In a container every run has the same few process numbers, often this run's own."""
    ctx = ctx_factory()
    assert abs(WF._started(living) - time.time()) < 30
    for pid in (living, os.getpid()):
        put(ctx.w(f"scratch/foreground-{pid}-0001.mkv"))
    real = WF._started
    monkeypatch.setattr(WF, "_started", lambda pid: real(pid) + DAY)  # both programs began after the files were written
    WF.before_run(ctx)
    assert below(ctx.w("scratch")) == []


def test_what_goes_is_said_before_it_goes(ctx_factory, dead, monkeypatch):  # noqa: F811
    ctx = ctx_factory()
    more = [put(ctx.w(f"scratch/skin-{dead}-{k:04d}.mkv")) for k in range(9)]
    f = put(ctx.w(f"scratch/foreground-{dead}-0001.mkv"), 2_000_000)
    old = put(ctx.w(f"ranges/e/{AA}.mkv"), 1_000_000)
    lines = []
    monkeypatch.setattr(WF, "log", lambda s: lines.append((s, f.exists(), old.exists())))
    ctx.profile.values["cache.take_ranges_max_gb"] = 0
    WF.before_run(ctx)
    assert [there for _, *there in lines] == [[True, True]] * 2 and not f.exists() and not old.exists()
    assert (
        all(p.name in lines[0][0] for p in (f, *more))
        and "2.0 MB" in lines[0][0]
        and f"ranges/e/{AA}.mkv" in lines[1][0]
        and "1.0 MB" in lines[1][0]
    )


# ---------------------------------------------------------------------------------------------------------- the ranges
def ask(ctx, *ranges) -> list[Path]:
    """The matte step of a run that needs these ranges."""
    ctx.stage = "matte"
    WF.step_begins(ctx.outdir, "matte")
    out = [Path(select("rangefake", ctx).run(FramesReq(ctx.take / "rush.mkv", a, b, 30.0), ctx).path) for a, b in ranges]
    WF.step_done(ctx.outdir, "matte")
    ctx.stage = None
    return out


def test_older_ranges_go_first_and_what_the_settings_use_stays(ctx_factory, said):  # noqa: F811
    ctx = ctx_factory()
    d = ctx.w("ranges")
    used = ask(ctx, (0, 10), (10, 20))
    for k, age in enumerate((3 * DAY, 9 * DAY, 6 * DAY)):
        put(d / f"rangefake-frames/{k:032d}.json", 1000, age)
    # the change time of a file cannot be set, so the order here is that of the write below
    items = WF.old_ranges(ctx.outdir, 0)
    assert {i.path.name for i in items} == {f"{k:032d}.json" for k in range(3)}  # never one of the two in use
    size = sum(p.stat().st_size for p in used)
    ctx.profile.values["cache.take_ranges_max_gb"] = (size + 2000) / 1e9
    first = min(items, key=lambda i: i.used).path
    assert [i.path for i in WF.old_ranges(ctx.outdir, (size + 2000) / 1e9)] == [first]
    WF.before_run(ctx)
    assert not first.exists() and len(below(d)) == 5  # two in use, two older ones within the limit, the list
    ctx.profile.values["cache.take_ranges_max_gb"] = 0
    WF.before_run(ctx)
    assert sorted(below(d)) == sorted([WF.USED, *(p.relative_to(d).as_posix() for p in used)])


def test_new_settings_make_the_old_ranges_old_but_only_once_the_step_is_done(ctx_factory):  # noqa: F811
    ctx = ctx_factory()
    (first,) = ask(ctx, (0, 10))
    ctx.stage = "matte"
    WF.step_begins(ctx.outdir, "matte")
    second = Path(select("rangefake", ctx).run(FramesReq(ctx.take / "rush.mkv", 0, 20, 30.0), ctx).path)
    WF.clear(ctx.outdir, 0)  # the step was stopped here: both stay
    assert first.exists() and second.exists()
    WF.step_done(ctx.outdir, "matte")
    WF.clear(ctx.outdir, 0)
    assert not first.exists() and second.exists()
    WF.step_begins(ctx.outdir, "matte")  # switched off: it runs and asks for nothing
    WF.step_done(ctx.outdir, "matte")
    WF.clear(ctx.outdir, 0)
    assert not second.exists()


def test_a_removed_range_is_made_again_the_same(ctx_factory, user_cache):  # noqa: F811
    ctx = ctx_factory()
    (first,) = ask(ctx, (0, 40))
    before = first.read_bytes()
    ask(ctx, (50, 60))
    WF.clear(ctx.outdir, 0)
    assert not first.exists()
    CALLS.clear()
    assert ask(ctx, (0, 40))[0].read_bytes() == before and not CALLS  # from the shared cache
    ask(ctx, (50, 60))
    WF.clear(ctx.outdir, 0)
    RangeCache(default_root(), 0).gc()
    (again,) = ask(ctx, (0, 40))
    assert CALLS and again == first and again.read_bytes() == before  # that was empty too: the engine ran


def test_a_file_the_shared_cache_holds_as_well_is_not_counted_as_freed(ctx_factory):  # noqa: F811
    ctx = ctx_factory()
    a = put(ctx.w(f"ranges/e/{AA}.mkv"), 5000)
    os.link(a, ctx.outdir / "elsewhere.mkv")
    b = put(ctx.w(f"ranges/e/{BB}.mkv"), 700)
    os.link(b, ctx.w(f"ranges/e/{CC}.mkv"))
    assert sum(i.bytes for i in WF.old_ranges(ctx.outdir, 0)) == 700


def test_a_whole_run_keeps_its_ranges_and_the_next_one_drops_the_older(ctx_factory, monkeypatch):  # noqa: F811
    """Through the runner: the same settings twice, `gc` between them, then other settings."""
    ctx = ctx_factory()
    ctx.profile.values["cache.take_ranges_max_gb"] = 0
    asked = {"end": 10}

    def step(c):
        asked["path"] = Path(select("rangefake", c).run(FramesReq(c.take / "rush.mkv", 0, asked["end"], 30.0), c).path)
        (c.outdir / "o.txt").write_bytes(asked["path"].read_bytes())

    load_stages()
    monkeypatch.setitem(REGISTRY, "plan", Stage("plan", step, [], [], ["o.txt"], "a step that asks for a range"))
    assert run(ctx, only=["plan"], force=True)
    first, result = asked["path"], (ctx.outdir / "o.txt").read_bytes()
    assert main(["cache", "gc", str(ctx.take)]) == 0 and first.exists()  # in use
    assert run(ctx, only=["plan"], force=True) and (ctx.outdir / "o.txt").read_bytes() == result and first.exists()
    asked["end"] = 20
    assert run(ctx, only=["plan"], force=True)
    second = asked["path"]
    assert second != first and first.exists()  # the run that replaces it may still be stopped
    assert run(ctx, only=["plan"], force=True) and second.exists() and not first.exists()


def test_steps_that_ask_for_nothing_keep_nothing(ctx_factory, monkeypatch):  # noqa: F811
    """Large type is off by default and its step stays as it is while the matte is made again and again; bokeh is left out."""
    ctx = ctx_factory()
    ctx.profile.values.update({"cache.take_ranges_max_gb": 0, "stages.skip": ["bokeh"]})
    asked = {"end": 10}

    def matte(c):
        asked["path"] = Path(select("rangefake", c).run(FramesReq(c.take / "rush.mkv", 0, asked["end"], 30.0), c).path)
        (c.outdir / "m.txt").write_text(str(asked["end"]))

    load_stages()
    monkeypatch.setitem(REGISTRY, "matte", Stage("matte", matte, [], [], ["m.txt"], "asks"))
    for name in ("spokentype", "bokeh"):
        quiet = Stage(name, lambda c: (c.outdir / "q.txt").write_text("x"), [], [], ["q.txt"], "asks for nothing")
        monkeypatch.setitem(REGISTRY, name, quiet)
    assert run(ctx, only=["spokentype", "bokeh"])
    made = []
    for end in (10, 20, 30):
        asked["end"] = end
        assert run(ctx, only=["matte", "spokentype", "bokeh"], force=end > 10)
        made.append(asked["path"])
    WF.before_run(ctx)
    assert [p.exists() for p in made] == [False, False, True]


def test_a_project_of_an_older_version_keeps_what_its_last_run_used(ctx_factory):  # noqa: F811
    """It has no list. What its last matte run was handed was linked then, the rest is older."""
    ctx = ctx_factory()
    old = put(ctx.w(f"ranges/e/{AA}.mkv"))
    time.sleep(0.05)
    after = old.stat().st_ctime + 0.02
    new = put(ctx.w(f"ranges/e/{BB}.mkv"))

    def state(**steps):
        (ctx.outdir / "state.json").write_text(json.dumps({"stages": steps}))

    row = {"status": "done", "secs": 1.0, "at": datetime.fromtimestamp(after + 6).astimezone().isoformat()}
    state(matte=row)
    if os.name == "nt":  # a link changes no time there: nothing tells what the last run used, so all of it stays
        assert WF.old_ranges(ctx.outdir, 0) == []
        return
    assert [i.path for i in WF.old_ranges(ctx.outdir, 0)] == [old]
    state(matte={**row, "status": "running"})  # stopped part way: nothing tells which it will ask for again
    assert WF.old_ranges(ctx.outdir, 0) == []
    WF.range_used(ctx.outdir, "matte", f"e/{AA}.mkv")
    state(matte=row, bokeh=row)  # the new version ran the matte only: the depth ranges are still judged by their age
    assert WF.old_ranges(ctx.outdir, 0) == []
    state(matte=row)
    assert [i.path for i in WF.old_ranges(ctx.outdir, 0)] == [new]
    (ctx.outdir / "state.json").write_text("{")
    assert WF.old_ranges(ctx.outdir, 0) == []


def test_the_steps_name_their_files_after_their_process():
    """Every writer into work/scratch is recognised as the owner of its file."""
    found = []
    for f in (Path(WF.__file__).parent).rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        found += re.findall(r'w\("scratch"\) / f"([^"]+)"', text)
        found += re.findall(r'(?:prefix=|name = )f"([^"]*pid\{os\.getpid\(\)\}-)"', text)
        assert not (plain := re.findall(r'w\("scratch"\) / "([^"]+)"', text)), f"{f.name}: {plain} names no process"
    names = [re.sub(r"\{[^{}]*\}", "x", n.replace("{os.getpid()}", "4711")) for n in found]
    assert len(names) >= 9, names
    for n in names:
        m = WF._OWNER.search(n if n.endswith(".mkv") else n.replace("x-pid", "matte-x-pid") + "ab12cd3_")
        assert m and "4711" in m.groups(), n


# ------------------------------------------------------------------------------------------------- what is not touched
def test_files_rushes_did_not_make_stay_wherever_a_run_writes(ctx_factory, dead, tmp_path, monkeypatch):  # noqa: F811
    """`--out` may name any folder, and that folder may hold a work/scratch of its owner."""
    ctx = ctx_factory()
    names = ["scratch/notes.txt", "scratch/thesis/ch1.txt", f"scratch/foreground-{dead}.psd", f"scratch/my-{dead}-film.mkv"]
    names += ["scratch/matte-painting/layer.psd", "scratch/holiday-pictures/1.jpg", "scratch/foreground-12345678901234567890.mkv"]
    names += [f"scratch/matte-pid{dead}-my-own-notes.txt", "scratch/matte-of-mountain.jpg", "scratch/matte-scene_01"]
    names += ["ranges/photos/a.raw", "ranges/e/mountains.mkv", f"ranges/e/.notes.{dead}.tmp"]
    mine = [put(ctx.w(n)) for n in names]
    now = time.time()
    monkeypatch.setattr(WF.time, "time", lambda: now + 10 * DAY)
    WF.clear(ctx.outdir, 0)
    assert all(p.exists() for p in mine)
    other = tmp_path / "home"  # and where no run has worked, not even names like ours go
    also = [put(other / f"work/scratch/foreground-{dead}-0001.mkv"), put(other / f"work/ranges/e/{AA}.mkv")]
    assert main(["cache", "gc", str(ctx.take), "--out", str(other)]) == 0
    assert all(p.exists() for p in also) and not (other / ".lock").exists()
    ctx.outdir = other
    ctx.profile.values["cache.take_ranges_max_gb"] = 0
    WF.before_run(ctx)  # the first run there: these files were not made by one before it
    assert all(p.exists() for p in also)


def test_ranges_of_a_step_that_is_left_out_are_not_in_use(ctx_factory):  # noqa: F811
    ctx = ctx_factory()
    (r,) = ask(ctx, (0, 10))
    ctx.profile.values.update({"stages.skip": ["matte"], "cache.take_ranges_max_gb": 0})
    WF.before_run(ctx)
    assert not r.exists()


def test_a_project_another_run_holds_is_not_touched(ctx_factory, dead, capsys):  # noqa: F811
    ctx = ctx_factory()
    f, r = put(ctx.w(f"scratch/foreground-{dead}-0001.mkv")), put(ctx.w(f"ranges/e/{AA}.mkv"))
    draft = put(ctx.w(f"draft/work/scratch/foreground-{dead}-0001.mkv"))
    with RunLock(ctx.outdir):
        assert main(["cache", "gc", str(ctx.take), "--json"]) == 0
        rows = json.loads(capsys.readouterr().out)["data"]["projects"]
        assert [r_["locked"] for r_ in rows] == [True, True]
        assert f.exists() and r.exists() and draft.exists()
    assert main(["cache", "gc", str(ctx.take)]) == 0
    assert not f.exists() and not r.exists() and not draft.exists()


def test_nothing_outside_the_two_folders_is_touched(ctx_factory, dead, tmp_path):  # noqa: F811
    ctx = ctx_factory()
    keep = [put(ctx.take / f"foreground-{dead}-0001.mkv"), put(ctx.outdir / f"foreground-{dead}-0001.mkv")]
    keep += [put(ctx.w("matte/0001.mkv")), put(ctx.w(f"mezz/foreground-{dead}-1.mkv")), put(ctx.o("master.mp4"))]
    mine = tmp_path / "mine"
    keep += [put(mine / f"foreground-{dead}-0001.mkv"), put(mine / f"e/{AA}.mkv")]
    ctx.w("scratch").symlink_to(mine, target_is_directory=True)  # a folder that leads elsewhere is not followed
    ctx.w("ranges").symlink_to(mine, target_is_directory=True)
    WF.clear(ctx.outdir, 0)
    ctx.w("scratch").unlink()
    ctx.w("ranges").unlink()
    ctx.w("ranges/e").mkdir(parents=True)
    ctx.w("scratch").mkdir()
    ctx.w(f"scratch/foreground-{dead}-0001").symlink_to(mine, target_is_directory=True)
    ctx.w(f"ranges/e/{BB}").symlink_to(mine, target_is_directory=True)
    ctx.w("ranges/away").symlink_to(mine / "e", target_is_directory=True)
    WF.clear(ctx.outdir, 0)
    assert all(p.exists() for p in keep)
    assert not os.path.lexists(ctx.w(f"ranges/e/{BB}")) and os.path.lexists(ctx.w("ranges/away"))  # the link went, not its target


def test_a_folder_that_cannot_be_tidied_does_not_stop_the_run(ctx_factory, monkeypatch, said):  # noqa: F811
    ctx = ctx_factory()
    monkeypatch.setattr(WF, "leftovers", lambda d: 1 / 0)
    WF.before_run(ctx)
    assert "were not cleaned up" in said[0]


# --------------------------------------------------------------------------------------------------------- the command
def test_the_cache_command_shows_and_clears_a_takes_files(ctx_factory, dead, capsys):  # noqa: F811
    ctx = ctx_factory()
    f = put(ctx.w(f"scratch/foreground-{dead}-0001.mkv"), 3_000_000)
    (used,) = ask(ctx, (0, 10))
    old = put(ctx.w(f"ranges/e/{AA}.mkv"), 2_000_000)
    assert main(["cache", "info", str(ctx.take)]) == 0
    text = capsys.readouterr().out
    assert "work/scratch" in text and "work/ranges" in text and "1 not needed any more" in text
    assert main(["cache", "info", str(ctx.take), "--json"]) == 0
    row = json.loads(capsys.readouterr().out)["data"]["projects"][0]
    assert row["scratch"]["frees"] == 3_000_000 and row["ranges"]["frees"] == 2_000_000 and row["ranges"]["entries"] == 2
    assert main(["cache", "gc", str(ctx.take), "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert str(f) in text and str(old) in text and str(used) not in text and f.exists() and old.exists()
    assert main(["cache", "gc", str(ctx.take), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["freed_bytes"] == 5_000_000
    assert not f.exists() and not old.exists() and used.exists()
    assert main(["cache", "gc", "--dry-run"]) == 2 and main(["cache", "info", str(ctx.take / "nowhere")]) == 2
    assert main(["cache", "info", str(ctx.take), "--out", str(ctx.take / "not-there")]) == 0
    assert not (ctx.take / "not-there").exists()


# ------------------------------------------------------------------------------------------------------- a whole run
def test_a_run_tidies_up_first_and_a_working_run_keeps_its_own(ctx_factory, dead, monkeypatch):  # noqa: F811
    ctx = ctx_factory()
    f = put(ctx.w(f"scratch/foreground-{dead}-0001.mkv"))
    seen = {}

    def plan(c):
        seen["left"] = f.exists()
        (c.outdir / "o.txt").write_text("x")

    load_stages()
    monkeypatch.setitem(REGISTRY, "plan", Stage("plan", plan, [], [], ["o.txt"], "a small step"))
    assert run(ctx, only=["plan"]) and seen == {"left": False}


@pytest.mark.e2e
def test_a_run_gives_the_same_video_before_and_after_gc(sample_run, capsys):
    from rushes.media import out

    def frames():
        return out(["ffmpeg", "-v", "error", "-i", sample_run.out / "out/master.mp4", "-f", "framemd5", "-"])

    args = ["run", str(sample_run.take), *SAMPLE_ARGS, "--out", str(sample_run.out), "--only", "render", "--force"]
    assert main(args) == 0
    before = frames()
    put(sample_run.out / f"work/ranges/e/{AA}.mkv")
    assert main(["cache", "gc", str(sample_run.take), "--out", str(sample_run.out)]) == 0
    assert not (sample_run.out / f"work/ranges/e/{AA}.mkv").exists()
    assert main(args) == 0
    assert frames() == before


# ---------------------------------------------------------------------------------------------------- room for the run
Disk = namedtuple("Disk", "total used free")


def film(monkeypatch, seconds, w=3840, h=2160, fps=30):
    from rushes import runplan

    monkeypatch.setattr(runplan, "footage", lambda ctx: runplan.Footage(seconds, seconds, w * h * fps, 1))


def test_a_run_that_needs_more_space_than_is_free_says_so_first(tmp_path, monkeypatch):
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    ctx.profile.values.update({"skin.enabled": True, "bokeh.enabled": False, "matte.enabled": True})
    film(monkeypatch, 62)  # the take of the report: a run of it made 5 to 6 GB
    need = sum(WF.reckon(ctx, ["audio", "matte", "skin", "render"], edit_s=62, pixels_s=3840 * 2160 * 30).values())
    assert 4e9 < need < 9e9
    steps = ["ingest", "audio", "matte", "skin", "render", "qa"]
    monkeypatch.setattr(WF.shutil, "disk_usage", lambda p: Disk(10**12, 0, int(need) + 10**9))
    assert WF.lack_of_space(ctx, steps) is None
    monkeypatch.setattr(WF.shutil, "disk_usage", lambda p: Disk(10**12, 0, 2 * 10**9))
    text = WF.lack_of_space(ctx, steps)
    assert f"{need / 1e9:.2f} GB" in text and "2.00 GB are free" in text
    assert WF.lack_of_space(ctx, ["ingest", "package"]) is None  # nothing large is left to make
    put(ctx.w("render/window_0000.mkv"), 10)
    put(ctx.outdir / "state.json")
    monkeypatch.setattr(WF, "_size", lambda p: int(need))  # a stopped render's parts go before the new ones come
    assert WF.lack_of_space(ctx, steps) is None


def test_the_last_render_says_how_large_this_one_will_be(tmp_path, monkeypatch):
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=load("talking-head", hardware="cpu"))
    guess = WF.reckon(ctx, ["render"], edit_s=60, pixels_s=1e6)["render"]
    doc = {
        "file": "x",
        "runtime": 1.0,
        "width": 100,
        "height": 100,
        "frames": 10,
        "parts_bytes": round(100_000 * WF.LOSSLESS_BPP * 2),
    }
    write_artifact(ctx.o("master.json"), "master", doc)
    assert WF.reckon(ctx, ["render"], edit_s=60, pixels_s=1e6)["render"] == pytest.approx(2 * guess)


def test_the_warning_comes_before_the_first_step_works(ctx_factory, monkeypatch):  # noqa: F811
    """Only the size of the disk and the length of the recording are made up."""
    ctx = ctx_factory()
    film(monkeypatch, 3600)
    monkeypatch.setattr(WF.shutil, "disk_usage", lambda p: Disk(10**12, 0, 2 * 10**9))
    said, seen = [], []
    emit = ctx.events.emit
    monkeypatch.setattr(ctx.events, "emit", lambda what, stage, **k: (said.append((what, stage, k)), emit(what, stage, **k))[1])

    def plan(c):
        seen.extend((stage, k["message"], k["kind"]) for what, stage, k in said if what == "notice")
        (c.outdir / "o.txt").write_text("x")

    load_stages()
    monkeypatch.setitem(REGISTRY, "render", Stage("render", plan, [], [], ["o.txt"], "a small step"))
    assert run(ctx, only=["render"])
    ((stage, text, kind),) = seen
    assert stage == "render" and kind == "warning" and re.search(r"need about \d+\.\d\d GB .* 2\.00 GB are free", text)


def test_shared_pictures_go_with_the_run_and_after_a_stopped_one(tmp_path, monkeypatch):
    from rushes import picture_cache

    put(tmp_path / "state.json").write_text("{}")  # a run has worked here
    work = tmp_path / "work"
    source = tmp_path / "recording.mp4"
    source.write_bytes(b"recording")
    store = picture_cache.PictureCache(work, source)
    key = store.key("frames", 1, 2)
    store.save([(key, b"pixels")])
    assert store.read(key, 100) == b"pixels"
    [folder] = (work / "scratch").iterdir()
    assert not WF.leftovers(tmp_path)  # this process is alive
    monkeypatch.setattr(WF, "_pid_alive", lambda pid: False)
    assert [i.path for i in WF.leftovers(tmp_path)] == [folder]
    picture_cache.clear(work)
    assert not folder.exists() and store.read(key, 100) is None
