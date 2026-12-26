import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes import cache
from rushes.cache import RunLock, atomic_write, code_fingerprint, rush_hash, stage_key
from rushes.contract import RushesError

keys = st.text(alphabet="abcdefgh.", min_size=1, max_size=6)
values = st.one_of(st.integers(), st.booleans(), st.text(max_size=8), st.lists(st.integers(), max_size=3))


def key(subset, **kw):
    args = dict(
        name="cut", version=1, module="rushes.pipeline", engine_fp="e1", tool_fp="t1", profile_subset=subset, input_fps=["a", "b"]
    )
    args.update(kw)
    return stage_key(**args)


@settings(max_examples=40, deadline=None)
@given(st.dictionaries(keys, values, min_size=1))
def test_stage_key_stable_under_dict_order(subset):
    rev = dict(reversed(list(subset.items())))
    assert key(subset) == key(rev)


@settings(max_examples=40, deadline=None)
@given(st.dictionaries(keys, values, min_size=1), st.data())
def test_stage_key_changes_when_declared_key_changes(subset, data):
    k = data.draw(st.sampled_from(sorted(subset)))
    new = data.draw(values.filter(lambda v: v != subset[k] or type(v) is not type(subset[k])))
    changed = {**subset, k: new}
    if json.dumps(changed, sort_keys=True) == json.dumps(subset, sort_keys=True):
        return
    assert key(subset) != key(changed)


def test_other_declared_inputs_change_key():
    base = key({"a": 1})
    assert key({"a": 1}, name="plan") != base
    assert key({"a": 1}, version=2) != base
    assert key({"a": 1}, engine_fp="e2") != base
    assert key({"a": 1}, tool_fp="t2") != base
    assert key({"a": 1}, tool_fp=None) != base
    assert key({"a": 1}, input_fps=["a", "c"]) != base


def test_undeclared_key_does_not_change_key(sample_take):
    import dataclasses

    from rushes.pipeline import Ctx, cache_key, load_stages
    from rushes.profiles import load

    st_ = load_stages()["captions"]
    p1 = load("base", None, None, None)
    undeclared = next(
        k
        for k, v in p1.values.items()
        if isinstance(v, (int, float)) and not any(k == r or k.startswith(r + ".") for r in st_.reads)
    )
    p2 = dataclasses.replace(p1, values={**p1.values, undeclared: p1.values[undeclared] + 7})
    c1 = Ctx(take=sample_take, outdir=sample_take / "_r", profile=p1)
    c2 = Ctx(take=sample_take, outdir=sample_take / "_r", profile=p2)
    assert cache_key(c1, st_) == cache_key(c2, st_)
    declared = next(k for k, v in p1.values.items() if isinstance(v, (int, float)) and k.startswith("render.width"))
    p3 = dataclasses.replace(p1, values={**p1.values, declared: p1.values[declared] + 1})
    assert cache_key(Ctx(take=sample_take, outdir=sample_take / "_r", profile=p3), st_) != cache_key(c1, st_)


def test_imported_helper_change_changes_key(tmp_path, monkeypatch):
    pkg = tmp_path / "fakepkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "helper.py").write_text("X = 1\n")
    (pkg / "stage.py").write_text("from fakepkg import helper\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    before = code_fingerprint("fakepkg.stage")
    assert code_fingerprint("fakepkg.stage") == before
    (pkg / "helper.py").write_text("X = 2\n")
    assert code_fingerprint("fakepkg.stage") != before


def test_same_size_midfile_change_detected(tmp_path):
    f = tmp_path / "r.mp4"
    n = 5 << 20
    f.write_bytes(b"a" * n)
    memo = tmp_path / "hashes.json"
    h1 = rush_hash(f, memo)
    b = bytearray(f.read_bytes())
    b[n // 2] = ord("b")
    f.write_bytes(bytes(b))
    assert f.stat().st_size == n
    assert rush_hash(f, memo) != h1


def test_rush_hash_memo_hit_skips_read(tmp_path, monkeypatch):
    f = tmp_path / "r.mp4"
    f.write_bytes(b"x" * 1000)
    memo = tmp_path / "sub" / "hashes.json"
    h1 = rush_hash(f, memo)
    assert memo.exists()

    def boom(*a, **k):
        raise AssertionError("file was read")

    monkeypatch.setattr(cache, "_blake_file", boom)
    assert rush_hash(f, memo) == h1


def test_crash_mid_write_leaves_no_output(tmp_path):
    out = tmp_path / "x.json"
    out.write_text("old")
    with pytest.raises(RuntimeError):
        with atomic_write(out) as tmp:
            tmp.write_text("half")
            raise RuntimeError("crash")
    assert out.read_text() == "old"
    assert [p.name for p in tmp_path.iterdir()] == ["x.json"]
    new = tmp_path / "y.json"
    with pytest.raises(RuntimeError):
        with atomic_write(new) as tmp:
            tmp.write_text("half")
            raise RuntimeError("crash")
    assert not new.exists()
    with atomic_write(new) as tmp:
        tmp.write_text("ok")
    assert new.read_text() == "ok"


def test_second_run_on_same_folder_is_locked(sample_take, tmp_path):
    from rushes.pipeline import Ctx, run
    from rushes.profiles import load

    outdir = sample_take / "_rushes" / "base"
    ctx = Ctx(take=sample_take, outdir=outdir, profile=load("base", None, None, None))
    with RunLock(outdir):
        with pytest.raises(RushesError) as e:
            run(ctx, only=["ingest"])
        assert e.value.kind == "locked"
        with pytest.raises(RushesError):
            RunLock(outdir).__enter__()
    with RunLock(outdir):  # released
        pass


def test_old_state_schema_reruns_with_note(sample_take):
    from rushes.pipeline import Ctx, load_state
    from rushes.profiles import load
    from rushes.util import jsave

    outdir = sample_take / "_rushes" / "base"
    jsave(outdir / "state.json", {"take": "x", "stages": {"cut": {"status": "done", "key": "k"}}, "history": []})
    ctx = Ctx(take=sample_take, outdir=outdir, profile=load("base", None, None, None))
    s = load_state(ctx)
    assert s["stages"] == {} and s["schema"] == "rushes.state/2" and s["notes"]


def test_atomic_write_permissions(tmp_path):
    import os

    new = tmp_path / "n.json"
    with atomic_write(new) as tmp:
        tmp.write_text("1")
    umask = os.umask(0)
    os.umask(umask)
    assert new.stat().st_mode & 0o777 == 0o666 & ~umask
    old = tmp_path / "o.json"
    old.write_text("x")
    old.chmod(0o640)
    with atomic_write(old) as tmp:
        tmp.write_text("2")
    # Windows keeps one bit of the mode, "may be written"; who may read a file there comes from its folder
    assert old.stat().st_mode & 0o777 == (0o666 if os.name == "nt" else 0o640)


def test_atomic_write_survives_the_target_vanishing_mid_write(tmp_path, monkeypatch):
    """#494: a concurrent cache GC deleted the old record between exists() and stat(); the writer must still land."""
    import os

    rec = tmp_path / "e.rec"
    rec.write_text("old")
    cls = type(rec)  # PosixPath or WindowsPath: may override Path.exists
    target, real_exists, real_stat = str(rec), cls.exists, os.stat

    inside_exists = []

    def exists_then_gc(self, *a, **k):  # the GC unlinks the target right after the writer saw it
        inside_exists.append(1)
        try:
            found = real_exists(self, *a, **k)
        finally:
            inside_exists.pop()
        if found and str(self) == target:
            os.unlink(target)
        return found

    def gc_then_stat(path, *a, **k):  # the same interleaving if the writer only stats
        if not inside_exists and os.fspath(path) == target and os.path.lexists(target):
            os.unlink(target)
        return real_stat(path, *a, **k)

    with atomic_write(rec) as tmp:
        tmp.write_text("new")
        monkeypatch.setattr(cls, "exists", exists_then_gc)
        monkeypatch.setattr(os, "stat", gc_then_stat)
    monkeypatch.undo()
    umask = os.umask(0)
    os.umask(umask)
    assert rec.read_text() == "new" and rec.stat().st_mode & 0o777 == 0o666 & ~umask


def test_multi_hop_relative_import_and_third_party_excluded(tmp_path, monkeypatch):
    pkg = tmp_path / "hoppkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "sub" / "__init__.py").write_text("")
    (pkg / "leaf.py").write_text("V = 1\n")
    (pkg / "mid.py").write_text("import json\nimport pytest\nfrom . import leaf\n")
    (pkg / "sub" / "stage.py").write_text("from .. import mid\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    before = code_fingerprint("hoppkg.sub.stage")
    (pkg / "leaf.py").write_text("V = 2\n")
    assert code_fingerprint("hoppkg.sub.stage") != before
    mods = set(cache.fingerprint_modules("hoppkg.sub.stage"))
    assert {"hoppkg.sub.stage", "hoppkg.mid", "hoppkg.leaf"} <= mods
    assert not {m for m in mods if not m.startswith("hoppkg")}


def test_locked_error_names_holder_pid(tmp_path):
    import os

    with RunLock(tmp_path):
        with pytest.raises(RushesError) as e:
            RunLock(tmp_path).__enter__()
    assert f"pid {os.getpid()}" in e.value.message
    assert ".lock" not in e.value.fix


def test_rush_hashes_reads_memo_once(tmp_path, monkeypatch):
    fs = []
    for i in range(3):
        f = tmp_path / f"r{i}"
        f.write_bytes(bytes([i]) * 10)
        fs.append(f)
    memo = tmp_path / "hashes.json"
    writes = []
    real = cache.atomic_write
    monkeypatch.setattr(cache, "atomic_write", lambda p: (writes.append(p), real(p))[1])
    hs = cache.rush_hashes(fs, memo)
    assert len(set(hs)) == 3 and len(writes) == 1
    cache.rush_hashes(fs, memo)
    assert len(writes) == 1


# ---------------------------------------------------------------------------------------------------- producer keys


def _stages(write_big):
    """Two throwaway stages: ``a`` writes work/a.bin (3 MB, the middle depends on profile key x.v), ``b`` reads it."""
    from rushes.pipeline import Stage

    ran: list[str] = []

    def a(ctx):
        ran.append("a")
        write_big(ctx.w("a.bin"), int(ctx.p("x.v")))

    def b(ctx):
        ran.append("b")
        ctx.w("b.json").write_text(json.dumps({"size": ctx.w("a.bin").stat().st_size}))

    sa = Stage("a", a, ["x.v"], [], ["work/a.bin"], "", module="rushes.pipeline")
    sb = Stage("b", b, [], ["work/a.bin"], ["work/b.json"], "", module="rushes.pipeline")
    return sa, sb, ran


def _big(path, v):
    data = bytearray(3 << 20)
    data[len(data) // 2] = v  # same size, same first and last MB: only the middle differs
    path.write_bytes(bytes(data))


def test_artifact_input_keyed_on_its_producer(ctx_factory):
    """A stage-produced input is fingerprinted by the key its producer recorded, not by size + head/tail bytes."""
    from rushes.pipeline import load_state, run_stage

    sa, sb, ran = _stages(_big)
    ctx = ctx_factory(**{"x.v": 1})
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    files = load_state(ctx)["files"]
    assert files["work/a.bin"]["stage"] == "a" and files["work/a.bin"]["key"] == load_state(ctx)["stages"]["a"]["key"]
    ctx.profile.values["x.v"] = 2  # a re-runs; its output differs only in the middle of a 3 MB file
    ran.clear()
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    assert ran == ["a", "b"]
    ran.clear()
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    assert ran == []  # nothing changed: both cached


def test_moving_a_run_keeps_paths_across_stages_and_their_producer_keys(ctx_factory, tmp_path):
    from rushes.pipeline import Stage, load_state, run_stage

    ctx = ctx_factory(**{"x.v": 1})
    sa, _, ran = _stages(_big)
    external = str(ctx.take / "work/a.bin")

    def b(ctx):
        ran.append("b")
        src = str(ctx.w("a.bin"))
        ctx.o("clip.mov").touch()
        ctx.w("b.json").write_text(json.dumps({"spans": [{"file": src, "clip": str(ctx.o("clip.mov"))}], "cam": external}))

    sb = Stage("b", b, [], ["work/a.bin"], ["work/b.json", "out/clip.mov"], "", module="rushes.pipeline")
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    for name in ("renamed", "another edit"):
        ctx.outdir = ctx.outdir.rename(tmp_path / name)
        assert run_stage(ctx, sb)
        assert ran == ["a", "b"]
        doc = json.loads(ctx.w("b.json").read_text())
        assert doc == {"spans": [{"file": str(ctx.w("a.bin")), "clip": str(ctx.o("clip.mov"))}], "cam": external}
        stat = ctx.w("b.json").stat()
        assert load_state(ctx)["files"]["work/b.json"]["id"] == [stat.st_size, stat.st_mtime_ns]


@pytest.mark.parametrize("broken", [False, True])
def test_a_touched_report_never_stops_a_moved_run(ctx_factory, tmp_path, broken):
    """A copy with new file times, or a report edited by hand, moves too; one that cannot be read is made again."""
    from rushes.pipeline import load_state, run_stage

    sa, sb, ran = _stages(_big)
    ctx = ctx_factory(**{"x.v": 1})
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    ctx.w("b.json").write_text("{" if broken else json.dumps({"file": str(ctx.w("a.bin")), "note": "keep"}))
    ctx.outdir = ctx.outdir.rename(tmp_path / "moved")
    ran.clear()
    assert run_stage(ctx, sb)
    assert ran == (["b"] if broken else [])
    if not broken:
        assert json.loads(ctx.w("b.json").read_text()) == {"file": str(ctx.w("a.bin")), "note": "keep"}
    assert load_state(ctx)["outdir"] == str(ctx.outdir)


@pytest.mark.parametrize("events", [None, "", '{"type": "start"}\n', '{"type": "run_st'])
@pytest.mark.parametrize("moved", [False, True])
def test_a_run_of_an_older_version_goes_on(ctx_factory, tmp_path, events, moved):
    """Older runs kept their folder only in the event log, which may be gone: what names another folder runs again."""
    from rushes.pipeline import Stage, load_state, run_stage

    ctx = ctx_factory(**{"x.v": 1})
    sa, _, ran = _stages(_big)

    def b(ctx):
        ran.append("b")
        ctx.w("b.json").write_text(json.dumps({"file": str(ctx.w("a.bin"))}))

    sb = Stage("b", b, [], ["work/a.bin"], ["work/b.json"], "", module="rushes.pipeline")
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    state = load_state(ctx)
    del state["outdir"]
    (ctx.outdir / "state.json").write_text(json.dumps(state))
    ctx.w("events.ndjson").unlink(missing_ok=True)
    if events is not None:
        ctx.w("events.ndjson").write_text(events)
    ctx._shared.pop("prepared_output", None)
    if moved:
        ctx.outdir = ctx.outdir.rename(tmp_path / "moved")
    ran.clear()
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    assert ran == (["b"] if moved else [])
    assert json.loads(ctx.w("b.json").read_text()) == {"file": str(ctx.w("a.bin"))}


def test_done_stage_records_its_run_folder_input_fingerprints(ctx_factory):
    """A finished stage records the fingerprint of each run-folder input it ran on, so a reader can tell later whether
    an input changed since (the review pack's stale check) without computing any key."""
    from rushes.pipeline import load_state, run_file_fp, run_stage

    sa, sb, ran = _stages(_big)
    ctx = ctx_factory(**{"x.v": 1})
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    st = load_state(ctx)
    rec = st["stages"]["b"]["inputs"]
    assert rec == {"work/a.bin": f"a.bin:a:{st['stages']['a']['key']}"}
    assert rec["work/a.bin"] == run_file_fp(ctx.outdir, st["files"], ctx.w("a.bin"), "b")
    assert st["stages"]["a"]["inputs"] == {}
    ctx.profile.values["x.v"] = 2
    assert run_stage(ctx, sa)  # a re-ran: b's recorded input no longer matches the file now
    st = load_state(ctx)
    assert st["stages"]["b"]["inputs"]["work/a.bin"] != run_file_fp(ctx.outdir, st["files"], ctx.w("a.bin"), "b")


def test_hand_edited_artifact_falls_back_to_content(ctx_factory):
    from rushes.pipeline import run_stage

    sa, sb, ran = _stages(_big)
    ctx = ctx_factory(**{"x.v": 1})
    assert run_stage(ctx, sa) and run_stage(ctx, sb)
    ctx.w("a.bin").write_bytes(b"edited by hand")  # no stage wrote this: its recorded producer no longer vouches for it
    ran.clear()
    assert run_stage(ctx, sb)
    assert ran == ["b"]


def test_stage_rewriting_its_own_input_stays_cached(ctx_factory):
    """scan rewrites edl.json (policy cut): its own rewrite must not invalidate it on the next run."""
    from rushes.pipeline import Stage, run_stage

    ran: list[str] = []

    def rewrite(ctx):
        ran.append("s")
        f = ctx.w("e.json")
        f.write_text(json.dumps({"n": json.loads(f.read_text())["n"] + 1}))

    s = Stage("s", rewrite, [], ["work/e.json"], ["work/e.json"], "", module="rushes.pipeline")
    ctx = ctx_factory()
    ctx.w("e.json").write_text('{"n": 0}')
    assert run_stage(ctx, s) and run_stage(ctx, s)
    assert ran == ["s"]


def test_edits_file_is_a_declared_input(ctx_factory):
    from rushes.pipeline import load_stages

    st_ = load_stages()
    ctx = ctx_factory()
    for name in ("plan", "cut", "scan", "thumbnails", "shorts"):
        assert ctx.take / "edits.json" in st_[name].input_paths(ctx), name


def test_render_keyed_on_edits_file(ctx_factory):
    from rushes.pipeline import load_stages

    ctx = ctx_factory()
    assert ctx.take / "edits.json" in load_stages()["render"].input_paths(ctx)


def test_fingerprint_reads_the_source_and_never_runs_it(tmp_path, monkeypatch):
    """A module that cannot be imported (an optional library that is missing or broken) still has a fingerprint."""
    pkg = tmp_path / "norunpkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "sub" / "__init__.py").write_text("")
    (pkg / "broken.py").write_text("raise OSError('cudnn')\n")
    (pkg / "sub" / "leaf.py").write_text("X = 1\n")
    (pkg / "stage.py").write_text("def run():\n    from .broken import f\n    from .sub import leaf\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    mods = set(cache.fingerprint_modules("norunpkg.stage"))
    assert mods == {"norunpkg", "norunpkg.stage", "norunpkg.broken", "norunpkg.sub", "norunpkg.sub.leaf"}


def test_a_fingerprint_lists_each_folder_once_and_sees_a_new_file_the_next_time(tmp_path, monkeypatch):
    """It asks for every name a module imports, most of them functions, and each was looked for on the disk: most of a
    second for one `rushes status`."""
    import os

    pkg = tmp_path / "oncepkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "sub" / "__init__.py").write_text("")
    names = ", ".join(f"f{i}" for i in range(50))
    (pkg / "tools.py").write_text("")
    (pkg / "ports.py").write_text("")
    (pkg / "stage.py").write_text(f"from .tools import {names}\nfrom . import PORTS, later\nfrom .sub import {names}\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    listed = []
    real = os.listdir
    monkeypatch.setattr(os, "listdir", lambda p=".": listed.append(str(p)) or real(p))
    mods = set(cache.fingerprint_modules("oncepkg.stage"))
    assert mods == {"oncepkg", "oncepkg.stage", "oncepkg.tools", "oncepkg.sub"}, "the constant PORTS is not ports.py"
    assert sorted(p for p in listed if p.startswith(str(pkg))) == [str(pkg), str(pkg / "sub")]
    before = code_fingerprint("oncepkg.stage")
    (pkg / "later.py").write_text("")
    assert "oncepkg.later" in cache.fingerprint_modules("oncepkg.stage") and code_fingerprint("oncepkg.stage") != before


def test_a_folder_that_vanishes_while_the_run_is_listed_is_no_error(ctx_factory, monkeypatch):
    """A step running beside this one removes its temporary folder between two reads of the listing."""
    import os
    import shutil

    from rushes import pipeline

    ctx = ctx_factory()
    gone = ctx.w("generate/tmp")
    (gone / "deep").mkdir(parents=True)
    (gone / "deep" / "part.bin").write_bytes(b"x")
    ctx.w("kept.json").write_text("{}", encoding="utf-8")
    scan = os.scandir
    removed = []

    def scandir(path="."):
        if str(path).endswith("tmp") and not removed:
            removed.append(path)  # once: on Windows rmtree lists the folder with this same function
            shutil.rmtree(gone, ignore_errors=True)
        return scan(path)

    monkeypatch.setattr(os, "scandir", scandir)
    snap = pipeline._snapshot(ctx)
    assert not gone.exists() and "work/kept.json" in snap and not any("tmp" in rel for rel in snap)
