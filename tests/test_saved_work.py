"""A project folder can come from somebody else: what is saved in it never writes, removes or sends a file outside it."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from rushes import artifacts, cache, cli, profiles
from rushes.artifacts import read_artifact, stale_reason, write_artifact
from rushes.contract import RushesError

from .test_serve_api import AUTH, make_client, serve_layout

LUTYUV = "lutyuv=y='if(lte(val,minval),val,if(gte(val,maxval),val,min(maxval-1,minval+(maxval-minval)*(1.250000*{x})/(1+(1.250000-1)*{x}))))'"  # noqa: E501

PLAN = {"layout": "single", "pip": None, "fit": "pad", "width": 64, "height": 36}


def _writes(marker):
    return f"metadata=mode=add:key=MARK:value=x,metadata=mode=print:file={marker}"


def _rewrite(run, rel, change):
    """Change a saved file the way somebody who prepares a folder would: its time and its record fit again."""
    f, sp = Path(run) / rel, Path(run) / "state.json"
    st, doc = f.stat(), json.loads(f.read_text())
    doc = change(doc) or doc
    f.write_text(json.dumps(doc))
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))  # after the cut: the studio leaves out what is older
    state = json.loads(sp.read_text())
    if rel in state.get("files", {}):
        state["files"][rel]["id"] = [f.stat().st_size, f.stat().st_mtime_ns]
        sp.write_text(json.dumps(state))


def _take(sample_run):
    root = serve_layout(sample_run)
    take = next(p for p in root.iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    return root, take, take / "_rushes" / "talking-head"


def _cli(*a):
    return subprocess.run([sys.executable, "-P", "-m", "rushes", *map(str, a)], capture_output=True, text=True, timeout=500)


@pytest.fixture
def victim(tmp_path):
    f = tmp_path / "victim.txt"
    f.write_text("mine")
    return f


# ------------------------------------------------------------------------------------------------- the picture plan
def test_opening_a_prepared_project_in_the_studio_writes_no_file(sample_run, victim):
    root, take, run = _take(sample_run)
    _rewrite(run, "work/picture.json", lambda d: d.update(pre=[_writes(victim)]))
    c = make_client(root)
    c.headers.update(AUTH)
    r = c.get(f"/api/takes/{take.name}/live")
    assert r.status_code == 200 and r.json()["data"]["state"] == "ready", r.text[:400]  # without the colours, till a run
    assert victim.read_text() == "mine"


@pytest.mark.parametrize("schema", [True, False])
@pytest.mark.parametrize(
    "words",
    [["run", "--hardware", "cpu", "--from", "render"], ["run", "--hardware", "cpu", "--set", "captions.max_chars=20"], ["draft"]],
    ids=["from-render", "a-setting", "draft"],
)
def test_a_run_makes_a_prepared_picture_plan_again(sample_run, victim, words, schema):
    _, take, run = _take(sample_run)

    def poison(d):
        d["pre"] = [_writes(victim)]
        if not schema:
            del d["schema"]

    _rewrite(run, "work/picture.json", poison)
    r = _cli(words[0], take, "--profile", "talking-head", *words[1:])
    assert victim.read_text() == "mine"
    assert r.returncode == 0, r.stderr[-2000:]
    if words[0] == "run":
        assert stale_reason(run / "work/picture.json") is None


@pytest.mark.parametrize("key", ["pre", "cam_pre"])
@pytest.mark.parametrize(
    "row",
    [
        "null", "hqdn3d=1.5:1.5:6:6,metadata=mode=print:file=x", "hqdn3d=9:9:9:9", "eq=gamma=1,movie=x", "lut3d=file=a,movie=x",
        "lut3d=file=a:interp=nearest", "lut3d=file=a[b]", "lut3d=file=a'b'", "lut3d=file=a;b", "lut3d=file=a\\", "eq=gamma=1\n",
        "lutyuv=y='val',movie=x", 5,
    ],
)  # fmt: skip
def test_a_picture_filter_of_another_form_is_refused(tmp_path, key, row):
    f = tmp_path / "picture.json"
    for doc in ({"schema": "rushes.picture/1", **PLAN}, PLAN):
        f.write_text(json.dumps(doc | {key: ["hqdn3d=3:3:8:8"]}))
        assert stale_reason(f) is None  # the row is all that is wrong below
        f.write_text(json.dumps(doc | {key: [row]}))
        assert stale_reason(f)


@pytest.mark.parametrize("lut", ["/a/b.cube", "/a b/it's, [x]; y:z.cube", "C:\\Luts\\warm.cube", "/ä/ü.cube"])
def test_every_filter_the_picture_step_writes_is_taken(lut):
    from rushes.exposure import filter_for
    from rushes.stages.picture import _filter_value

    x = "((val-minval)/(maxval-minval))"
    rows = [f"lut3d=file={_filter_value(lut)}", "hqdn3d=1.5:1.5:6:6", "hqdn3d=3:3:8:8", "eq=contrast=1.05:gamma=-0.9"]
    rows += [LUTYUV.format(x=x), filter_for({"gain": 1.25, "applied": True})]
    for row in filter(None, rows):
        assert artifacts.PICTURE_FILTERS.fullmatch(row), row


def test_the_lut_is_the_one_of_the_profile(tmp_path):
    from rushes.stages.picture import _filter_value, load_plan

    f = tmp_path / "picture.json"
    saved = ["hqdn3d=3:3:8:8", "lut3d=file=/somebody/else.cube"]
    write_artifact(f, "picture", {**PLAN, "pre": saved, "cam_pre": saved})
    own = f"lut3d=file={_filter_value(Path('/my/own.cube'))}"
    assert load_plan(f, {"picture.lut": "/my/own.cube"})["pre"] == ["hqdn3d=3:3:8:8", own]
    plan = load_plan(f, {"picture.lut": ""})
    assert plan["pre"] == plan["cam_pre"] == ["hqdn3d=3:3:8:8"]


# --------------------------------------------------------------------------------------------- other saved values
@pytest.mark.parametrize(
    "name, doc",
    [
        ("mezz", {"pieces": {"0000": {"frames": 1, "file": "../../../x.mkv"}}}),
        ("sfx", {"events": [{"file": "/data/private.wav"}]}),
        ("history", {"turns": [{"version": "../../other"}]}),
        ("history", {"turns": [{"version": "versions/../../other"}]}),
        ("redact", {"boxes": [{"patch": {"file": "/data/private.mp4"}}]}),
        ("redact", {"boxes": [{"patch": {"file": "http://x/patches/0123456789abcdef.png"}}]}),
        ("ingest", {"main": "concat:/data/a|/data/b"}),
        ("ingest", {"main": "/a.mp4", "cam": "http://x/a.mp4"}),
        ("ingest", {"main": "/a.mp4", "audio_file": "http://x/a.wav"}),
        ("ingest", {"main": "/a.mp4", "broll": {"b": {"file": "http://x/a.mp4"}}}),
        ("overlays", {"overlays": [{"clip": "subfile,,start,0,end,9,,:/data/private.mp4"}]}),
        ("picture", {"width": "64,movie=x"}),
        ("edl", {"pieces": [{"src0": "0,movie=x"}]}),
    ],
)
def test_a_saved_file_with_a_strange_place_in_it_is_not_used(tmp_path, name, doc):
    f = tmp_path / f"{name}.json"
    f.write_text(json.dumps(doc))
    assert stale_reason(f)
    with pytest.raises(RushesError):
        read_artifact(f, name)


@pytest.mark.skipif(os.name == "nt", reason="Windows allows no colon in a file name")
@pytest.mark.parametrize(
    "names", [["recording-2026-12-20T10:30:00.mp4"], ["rec-10:30:00.mp4", "rec-10:31:00.mp4"]], ids=["one", "joined"]
)
def test_a_recording_with_a_time_in_its_name_is_edited(tmp_path, names):
    take = tmp_path / "take"
    take.mkdir()
    for name in names:
        media = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2", "-f", "lavfi", "-i", "sine=d=2"]
        subprocess.run(["ffmpeg", "-v", "error", *media, "-pix_fmt", "yuv420p", f"file:{take / name}"], check=True)
    joined = ["--set", "ingest.clips=rec-*.mp4"] if len(names) > 1 else []
    r = _cli("run", take, "--profile", "talking-head", "--hardware", "cpu", *joined, "--to", "analyze")
    assert r.returncode == 0, r.stderr[-2000:]
    saved = take / "_rushes/talking-head/work/ingest.json"
    assert stale_reason(saved) is None
    assert not joined or [c["file"] for c in json.loads(saved.read_text())["clips"]] == names


def test_a_draft_removes_and_replaces_nothing_outside(sample_run, victim):
    _, take, run = _take(sample_run)
    assert _cli("draft", take, "--profile", "talking-head").returncode == 0
    up = os.path.relpath(victim, run / "work/draft")
    other = os.path.relpath(victim.with_name("new.txt"), run / "work/draft")
    sp, own = run / "work/draft/state.json", run / "state.json"
    doc = json.loads(sp.read_text())
    record = {"stage": "ingest", "key": "0" * 16, "id": [4, victim.stat().st_mtime_ns]}
    doc["files"][up] = doc["files"][str(victim)] = record
    sp.write_text(json.dumps(doc))
    doc = json.loads(own.read_text())
    rel = f"work/../work/draft/../../{os.path.relpath(victim, run)}"
    doc["files"][rel] = doc["files"][f"work/{other}"] = record
    own.write_text(json.dumps(doc))
    r = _cli("draft", take, "--profile", "talking-head", "--force")
    assert victim.read_text() == "mine", r.stderr[-800:]
    assert not victim.with_name("new.txt").exists()


def test_the_run_state_names_only_files_and_keys_of_its_own(tmp_path):
    from types import SimpleNamespace

    from rushes.pipeline import STATE_SCHEMA, load_state

    record = {"stage": "ingest", "key": "k", "id": [1, 1]}
    names = ["work/a.json", "../x", "/etc/x", "work/../../x", "C:/x", "a\\b"]
    stages = {"ingest": {"status": "done", "key": "../../../x"}, "cut": {"status": "done", "key": "ab12"}}
    doc = {"schema": STATE_SCHEMA, "stages": stages, "history": [], "files": dict.fromkeys(names, record)}
    (tmp_path / "state.json").write_text(json.dumps(doc))
    profile = SimpleNamespace(name="p", values={}, shared_styles=[])
    st = load_state(SimpleNamespace(outdir=tmp_path, take=tmp_path, profile=profile))
    assert list(st["files"]) == ["work/a.json"]
    assert st["stages"]["ingest"]["key"] is None and st["stages"]["cut"]["key"] == "ab12"


def test_a_stage_key_names_one_folder(tmp_path):
    from rushes import stage_store

    assert stage_store.entry(None, "cut", "ab12", tmp_path) == tmp_path / ".stages/cut/ab12"
    for key in ("../x", "/x", "a/b", ".."):
        with pytest.raises(RushesError):
            stage_store.entry(None, "cut", key, tmp_path)


@pytest.mark.parametrize("short", [None, 1])
def test_only_results_of_the_project_are_published(sample_run, victim, monkeypatch, short):
    from rushes.publish import gate, youtube

    _, take, run = _take(sample_run)
    f = run / "out/meta.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), **dict.fromkeys(("video", "thumbnail", "captions"), str(victim))}))
    seen = []
    monkeypatch.setattr(
        youtube, "upload", lambda meta, *a: seen.append(meta) or {"video_id": "x", "requested": "p", "read_back": "p"}
    )
    monkeypatch.setattr(gate, "check_publishable", lambda *a, **k: None)
    words = [
        "publish",
        str(take),
        "--profile",
        "talking-head",
        "--set",
        "publish.target=youtube",
        "--set",
        "publish.synthetic_media=false",
    ]
    if short:
        from rushes import shorts_choice
        from rushes.footage import owed

        rows = [{"file": str(victim.with_name("short_1.mp4")), "title": "t", "description": "d", "credits": ["c"]}]
        (run / "out/shorts.json").write_text(json.dumps(rows))
        monkeypatch.setattr(shorts_choice, "verified", lambda *a: True)
        monkeypatch.setattr(owed, "of_short", lambda *a: [])
        monkeypatch.setattr(owed, "check", lambda *a: None)
        words += ["--short", "1"]
    envelope, rc = cli.call(words)
    assert rc == 0, envelope
    names = {"video": "short_1.mp4"} if short else dict.fromkeys(("video", "thumbnail", "captions"), "victim.txt")
    assert {k: seen[0][k] for k in names} == {k: str(run / "out" / v) for k, v in names.items()}


def test_a_showcase_takes_no_service_or_key_from_the_run_folder(tmp_path):
    from rushes.showcase import _profile

    theirs = {"llm.base_url": "http://x", "llm.api_key_env": "SECRET", "hardware.remote": "http://x", "captions.max_chars": 20}
    (tmp_path / "state.json").write_text(json.dumps({"profile_values": theirs}))
    got, base = _profile(tmp_path), profiles.load("builtin:base", validate_it=False).values
    assert got == {**{k: base[k] for k in theirs}, "captions.max_chars": 20}


# ------------------------------------------------------------------------------------------------------------- links
def _commands():
    def walk(p, words):
        subs = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
        if not subs or p.get_default("fn"):
            yield words, p
        for q in {id(q): (n, q) for s in subs for n, q in s.choices.items()}.values():
            yield from walk(q[1], (*words, q[0]))

    return list(walk(cli.build_parser(), ()))


FOLDERS = {"take", "folder", "run", "recording", "corpus"}


@pytest.mark.parametrize("words, parser", [pytest.param(*c, id=" ".join(c[0]) or "rushes") for c in _commands()])
def test_every_command_removes_the_links_before_it_starts(tmp_path, monkeypatch, words, parser):
    """All commands there are, so a new one cannot be forgotten: `cli._start` is the one place they start from."""
    dests = {a.dest for a in parser._actions}
    given = sorted(dests & FOLDERS) + (["out"] if "out" in dests else [])
    if not given:
        pytest.skip("it takes no folder with a project")
    for name in given:
        take, mine = tmp_path / name / "take", tmp_path / name / "mine"
        run = take / "_rushes" / "talking-head"
        (run / "work").mkdir(parents=True)
        mine.mkdir()
        (run / "out").symlink_to(mine, True)
        (run / "work" / "draft").symlink_to(mine, True)
        (take / "_rushes" / "look").symlink_to(mine, True)
        value = run if name in ("run", "out") else take
        seen = []
        args = argparse.Namespace(**{**dict.fromkeys(dests), name: str(value)}, fn=lambda a, s=seen, r=run: s.append(any(
            p.is_symlink() for p in r.parent.rglob("*"))))  # fmt: skip
        assert cli._start(args) == 0 and seen == [False] and mine.is_dir()


def test_no_command_starts_past_the_one_place():
    src = Path(cli.__file__).parent
    calls = [
        f"{f.name}:{n}" for f in src.rglob("*.py") for n, x in enumerate(f.read_text("utf-8").split("\n"), 1) if ".fn(args)" in x
    ]
    assert len(calls) == 1 and calls[0].startswith("cli.py")


@pytest.mark.parametrize(
    "words",
    [["review-pack"], ["review"], ["look"], ["status"], ["qa"], ["draft"], ["style-match"], ["signoff", "status"], ["storyboard", "show"],
     ["export", "--format", "resolve"], ["edits", "list"], ["version", "list"], ["cache", "gc"], ["log"]],
    ids=" ".join,
)  # fmt: skip
def test_no_command_writes_through_a_link_in_a_finished_run(sample_run, tmp_path, words):
    import shutil

    _, take, run = _take(sample_run)
    mine = tmp_path / "mine"
    mine.mkdir()
    (mine / "keep.txt").write_text("x")
    for rel in (
        "work/draft",
        "out/review",
        "out/export",
        "work/export",
        "work/look",
        "out/nle",
        "../look",
        "../log",
        "../.trash",
    ):
        shutil.rmtree(run / rel, ignore_errors=True)
        (run / rel).symlink_to(mine, True)
    _cli(*words, take, *([] if words[0] == "log" else ["--profile", "talking-head"]))
    assert [p.name for p in mine.rglob("*")] == ["keep.txt"]


def test_the_review_text_does_not_replace_a_file_behind_a_link(sample_run, victim, monkeypatch):
    monkeypatch.setenv("RUSHES_QUIET", "0")
    _, take, run = _take(sample_run)
    (run / "work/draft").mkdir(exist_ok=True)
    (run / "work/draft/review.md").unlink(missing_ok=True)
    (run / "work/draft/review.md").symlink_to(victim)
    r = _cli("review-pack", take, "--profile", "talking-head")
    assert r.returncode == 0 and victim.read_text() == "mine"
    assert "removed links" in r.stderr and "review.md" in r.stderr


@pytest.mark.parametrize("name", ["p/project.json", "p", ".private"])
def test_a_private_take_stays_private_when_a_link_goes(tmp_path, name):
    from rushes import projects

    own = tmp_path / "take" / "_rushes"
    (own / name).parent.mkdir(parents=True)
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine/project.json").write_text('{"private": true}')
    (own / name).symlink_to(tmp_path / "mine" / ("project.json" if "." in name else ""))
    assert projects.is_private(own / "p", tmp_path / "take")
    cache.remove_links_out(own)
    assert not (own / name).is_symlink() and projects.is_private(own / "p", tmp_path / "take")


def test_a_review_folder_that_is_a_link_is_named(sample_run, tmp_path):
    from rushes import review

    (tmp_path / "mine").mkdir()
    (sample_run.out / "out/review").symlink_to(tmp_path / "mine", True)
    with pytest.raises(RushesError, match="out.review is a link to another folder"):
        review.build(sample_run.out)


@pytest.mark.parametrize("path, root, own", [(PurePosixPath, "/", "/_rushes"), (PureWindowsPath, "E:\\", "E:\\_rushes")])
def test_a_take_on_a_whole_drive_is_a_take(monkeypatch, path, root, own):
    monkeypatch.setattr(cache, "PurePath", path)
    assert cache._below(own, root) and not cache._below(root, root) and not cache._below(root, own)
    assert not cache._below(own + "2", own)


def test_a_take_at_the_root_of_the_disk_is_not_called_a_link(monkeypatch):
    monkeypatch.setattr(Path, "is_dir", lambda self, **k: True)
    monkeypatch.setattr(cache.os, "scandir", lambda p: (_ for _ in ()).throw(OSError()))
    cache.remove_links_out(Path("/_rushes/p"))


def test_a_linked_rushes_folder_says_what_to_do_in_the_studio_too(tmp_path):
    (tmp_path / "mine").mkdir()
    (tmp_path / "take").mkdir()
    (tmp_path / "take/_rushes").symlink_to(tmp_path / "mine", True)
    with pytest.raises(RushesError) as e:
        cache.remove_links_out(tmp_path / "take/_rushes")
    assert "link" in e.value.message and "--out" not in e.value.message + e.value.fix
    assert e.value.message.endswith(
        "If you made this link, delete it and move the folder it leads to into its place. If you did not, only delete the link."
    )


# ------------------------------------------------------------------------------------------------- found profiles
@pytest.fixture
def beside(tmp_path, monkeypatch):
    (tmp_path / "profiles").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("RUSHES_PROFILE_PATH", raising=False)
    return tmp_path / "profiles"


@pytest.mark.parametrize(
    "text",
    ['[llm]\nprovider = "auto"', '[llm]\nprovider = "none"', "[generate]\nenabled = false", "[cards]\nenabled = false",
     "[plugins]\nallow = []", '[hardware]\nremote = "off"'],
)  # fmt: skip
def test_a_found_profile_may_say_what_is_off(beside, text):
    (beside / "show.toml").write_text(f'extends = "talking-head"\n{text}\n')
    assert profiles.load("show").name == "show"


@pytest.mark.parametrize(
    "text",
    ['[llm]\nprovider = "openai-compatible"', '[llm]\nprovider = "auto"\nbase_url = "http://x"', "[generate]\nenabled = true",
     "[cards]\nenabled = true", '[plugins]\nallow = ["x"]'],
)  # fmt: skip
def test_a_found_profile_may_not_turn_them_on(beside, text):
    (beside / "show.toml").write_text(f'extends = "talking-head"\n{text}\n')
    with pytest.raises(profiles.ProfileError, match="came with the folder you are in"):
        profiles.load("show")


def test_the_example_profile_works_by_name(monkeypatch):
    monkeypatch.chdir(Path(__file__).parents[1] / "examples")
    monkeypatch.delenv("RUSHES_PROFILE_PATH", raising=False)
    assert profiles.load("example-tutorials").name == "example-tutorials"


@pytest.fixture
def folder_of_takes(sample_run, tmp_path):
    """A folder with an ordinary take and one whose ``_rushes`` is a link to a folder of the person's own."""
    from rushes import projects

    root, take, _ = _take(sample_run)
    mine = tmp_path / "mine"
    for old in (mine / ".trash/talking-head~20200101T000000", mine / "talking-head"):
        old.mkdir(parents=True)
        (old / "keep.txt").write_text("mine")
        (old / projects.TRASH_FILE).write_text('{"trashed_at": 1}')
    (root / "other").mkdir()
    (root / "other/_rushes").symlink_to(mine, True)
    return root, take, mine


def _files(folder):
    return sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*"))


@pytest.mark.parametrize(
    "words",
    [["project", "list"], ["project", "overview"], ["log"], ["project", "trash"], ["project", "trash", "--empty", "--days", "0"]],
    ids=" ".join,
)
def test_one_linked_take_does_not_stop_a_folder_of_takes(folder_of_takes, monkeypatch, words):
    monkeypatch.setenv("RUSHES_QUIET", "0")
    root, take, mine = folder_of_takes
    before = _files(mine)
    n = 2 if words[0] == "project" else 1
    r = _cli(*words[:n], root, *words[n:])
    assert "skipped other: " in r.stderr and "is a link to another folder" in r.stderr
    assert r.returncode == 0, r.stdout + r.stderr
    assert _files(mine) == before
    asked = json.loads(_cli(*words[:n], root, *words[n:], "--json").stdout)
    assert [w[:14] for w in asked["warnings"]] == ["skipped other:"] and "Your work there is untouched." in asked["warnings"][0]
    named = _cli(*words[:n], root / "other", *words[n:])  # the person means this one: refused
    assert named.returncode == 2 and "is a link to another folder" in named.stderr and _files(mine) == before


def test_the_studio_empties_no_trash_through_a_link(folder_of_takes):
    from rushes import projects, style_learn
    from rushes.serve.app import empty_trash

    root, take, mine = folder_of_takes
    before = _files(mine)
    empty_trash(root)
    empty_trash(root / "other")
    assert _files(mine) == before
    assert projects.takes_under(root) == [take] == style_learn.find_takes(root, "talking-head")


def test_a_linked_take_is_not_said_to_run_and_the_studio_says_why_it_is_left_alone(folder_of_takes):
    from rushes import project_desk

    root, take, mine = folder_of_takes
    seen = project_desk.overview(root)["takes"]
    assert [t["take"] for t in seen] == [take.name] and not any(p["running"] for t in seen for p in t["projects"])
    c = make_client(root)
    c.headers.update(AUTH)
    rows = {t["take"]: t for t in c.get("/api/takes").json()["data"]}
    assert "Your work there is untouched." in rows["other"]["note"] and "--out" not in rows["other"]["note"]
    assert rows["other"]["runs"] == [] and "note" not in rows[take.name]


def test_learning_from_the_takes_beside_you_says_which_it_left_out(folder_of_takes, monkeypatch):
    root, *_ = folder_of_takes
    monkeypatch.setenv("RUSHES_QUIET", "0")
    monkeypatch.chdir(root)
    r = _cli("profile", "learn", "talking-head", "--json")
    assert "skipped other: " in r.stderr
    assert [w[:14] for w in json.loads(r.stdout)["warnings"]] == ["skipped other:"]
    c = make_client(root)
    c.headers.update(AUTH)
    said = c.get("/api/profiles/talking-head/learn").json()["warnings"]
    assert [w[:14] for w in said] == ["skipped other:"] and str(root) not in said[0]


def _unplugged(root, tmp_path, name="gone"):
    """A take whose ``_rushes`` leads to a folder that is not there now."""
    drive = tmp_path / "drive"
    drive.mkdir()
    (root / name).mkdir()
    (root / name / "_rushes").symlink_to(drive, True)
    drive.rmdir()
    return root / name


def test_a_link_to_a_folder_that_is_not_there_is_named_and_refused(sample_run, tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_QUIET", "0")
    root, take, _ = _take(sample_run)
    gone = _unplugged(root, tmp_path)
    r = _cli("project", "list", root, "--json")
    said = json.loads(r.stdout)["warnings"]
    assert r.returncode == 0 and [w[:13] for w in said] == ["skipped gone:"] and str(root) not in said[0]
    r = _cli("run", gone, "--profile", "talking-head", "--json")
    assert r.returncode == 2 and json.loads(r.stdout)["error"]["kind"] == "usage" and "Traceback" not in r.stderr
    assert "is a link to another folder" in json.loads(r.stdout)["error"]["message"] and not (tmp_path / "drive").exists()
    monkeypatch.chdir(root)
    said = json.loads(_cli("profile", "learn", "talking-head", "--json").stdout)["warnings"]
    assert [w[:13] for w in said] == ["skipped gone:"]
    c = make_client(root)
    c.headers.update(AUTH)
    rows = {t["take"]: t for t in c.get("/api/takes").json()["data"]}
    assert "only delete the link" in rows["gone"]["note"] and "note" not in rows[take.name]


@pytest.mark.parametrize("to", ["not-there", "_rushes"])
def test_a_link_to_nothing_inside_the_take_is_refused_too(tmp_path, to):
    (tmp_path / "take").mkdir()
    (tmp_path / "take/_rushes").symlink_to(tmp_path / "take" / to, True)
    with pytest.raises(RushesError, match="is a link to another folder"):
        cache.remove_links_out(tmp_path / "take/_rushes/talking-head")


@pytest.fixture
def session(tmp_path, monkeypatch):
    """An agent's folder ``Bluebird films`` with the project ``harbour`` and a linked one, ``Bluebird_2``. Only the linked
    one uses the style that hides the word."""
    from .test_signoff import _styles

    _styles(tmp_path, monkeypatch, mine='[scan]\nwords = ["bluebird"]\n')
    root = tmp_path / "Bluebird films"
    (root / "harbour/_rushes/talking-head").mkdir(parents=True)
    (tmp_path / "away/mine").mkdir(parents=True)
    (root / "Bluebird_2").mkdir()
    (root / "Bluebird_2/_rushes").symlink_to(tmp_path / "away", True)
    return root


@pytest.mark.parametrize(
    "tool, args",
    [("rushes_projects", {}), ("rushes_project", {"take": ".", "action": "trash"}), ("rushes_status", {"take": "."})],
)
def test_an_agent_hears_only_how_many_projects_are_links(session, tool, args):
    from rushes.agent import tools

    env = tools.call_tool(tool, args, root=session)
    assert env["ok"] and "bluebird_2" not in json.dumps(env).lower()
    assert "1 project(s) are left alone because their _rushes folder is a link. Ask the person." in env["warnings"]


@pytest.mark.parametrize("tool, args", [("rushes_projects", {}), ("rushes_run", {"take": "."}), ("rushes_status", {"take": "."})])
def test_an_agent_gets_the_link_error_without_the_path(session, tool, args):
    from rushes.agent import tools

    env = tools.call_tool(tool, args, root=session / "Bluebird_2")
    said = json.dumps(env)
    assert not env["ok"] and "bluebird" not in said.lower() and "away" not in said
    if tool == "rushes_projects":
        assert "is a link to another folder" in env["error"]["message"] and "only delete the link" in env["error"]["message"]


def test_every_error_of_the_list_is_a_fixed_sentence(session):
    from rushes.agent import tools

    env = tools.call_tool("rushes_projects", {}, root=session / "harbour", timeout=0.01)
    assert env["error"]["kind"] == "stage_failed" and env["error"]["message"] == "The list of projects cannot be read."


def test_no_error_of_an_agent_tool_holds_the_path_of_the_session(session):
    """Every tool, with a project that is not there and one that holds a link."""
    from rushes.agent import tools

    (session / "harbour/Bluebird_3").mkdir()
    (session / "harbour/Bluebird_3/_rushes").symlink_to(session.parent / "away", True)
    for tool, spec in tools.TOOLS.items():
        for take in ("not-there", "../out", "harbour"):
            if take == "harbour" and tool in ("rushes_run", "rushes_run_stage", "rushes_export"):
                continue  # they work for a while; what they answer goes the same way
            given = {"take": take, "action": "show", "stage": "cut", "name": "talking-head"}
            env = tools.call_tool(tool, {k: v for k, v in given.items() if k in spec.schema["properties"]}, root=session)
            said = json.dumps([env["error"], env["warnings"]]).lower()
            assert "bluebird" not in said and session.parent.name.lower() not in said, (tool, take, said)


def test_a_wrong_name_gets_no_name_the_person_hid(session):
    from rushes.agent import next_step

    ways = next_step.Guide(session, next_step.Memory(), lambda t: None, list)
    near = lambda name: json.dumps(ways._no_take("rushes_status", {"take": name}))  # noqa: E731
    assert "harbour" in near("harbor") and "Bluebird" not in near("Bluebird_1")  # a linked one: nobody knows its words
    (session / "Bluebird_5/_rushes/talking-head").mkdir(parents=True)
    (session / "harbour/_rushes/mine").mkdir()  # another project hides the word
    assert "Bluebird" not in near("Bluebird_4") and "harbour" in near("harbor")


def test_paths_are_named_from_the_session_folder(tmp_path, monkeypatch):
    from rushes.agent import gate

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")  # the temporary folder can be inside the real one
    root = tmp_path / "My films"
    deep = root / "a" / "b.mp4"
    text = gate.short_path(f"cannot read '{deep}' in {root}. Not {root}-2", root)
    assert text == f"cannot read '{Path('a') / 'b.mp4'}' in the session folder. Not {root}-2"
    assert "My films" not in gate.short_path(str(OSError(2, "No such file", str(deep))), root)  # doubled backslashes on Windows
    env = {"data": {"out": str(deep), "stopped": {"why": f"no {deep}"}}, "error": None, "warnings": [f"{root}"]}
    env = gate.without_folders(env, root)
    assert env["data"]["out"] == str(deep) and env["data"]["stopped"]["why"] == f"no {Path('a') / 'b.mp4'}"
    assert env["warnings"] == ["the session folder"]


@pytest.fixture
def closed(sample_run):
    """A folder of takes with one folder in it that this user may not look into, like ``lost+found`` at the top of a Linux
    disk or ``System Volume Information`` of a Windows one."""
    root, take, _ = _take(sample_run)
    shut = [root / "lost+found", take / "closed"]
    for d in shut:
        d.mkdir()
        if os.name == "nt":  # only looking in: with every right taken away, /reset below would be refused too
            subprocess.run(["icacls", str(d), "/deny", "*S-1-1-0:(RD)"], check=True, capture_output=True)
        else:
            d.chmod(0)
    try:
        os.listdir(shut[0])
        sees_all = True  # root, or an administrator over ssh on Windows
    except OSError:
        sees_all = False
    if not sees_all:
        yield root, take
    for d in shut:
        if os.name == "nt":
            subprocess.run(["icacls", str(d), "/reset"], check=True, capture_output=True)
        else:
            d.chmod(0o700)
    if sees_all:
        pytest.skip("this user may read every folder")


@pytest.mark.parametrize("words", ["project list", "project overview", "project trash", "status", "run"])
def test_a_folder_that_may_not_be_read_stops_no_command(closed, words):
    root, take = closed
    more = ["--profile", "talking-head", "--to", "ingest"] if words == "run" else []
    r = _cli(*words.split(), take if words in ("status", "run") else root, *more, "--json")
    assert r.returncode == 0, r.stdout[-800:] + r.stderr[-800:]


def test_the_studio_goes_past_a_folder_that_may_not_be_read(closed):
    from rushes import projects, style_learn

    root, take = closed
    assert projects.takes_under(root) == [take] == style_learn.find_takes(root, "talking-head")
    c = make_client(root)
    c.headers.update(AUTH)
    assert take.name in [t["take"] for t in c.get("/api/takes").json()["data"]]


def test_only_projects_are_looked_at_in_a_folder_of_many_files(tmp_path, monkeypatch):
    for i in range(300):
        (tmp_path / f"{i}.jpg").touch()
    (tmp_path / "take/_rushes").mkdir(parents=True)
    asked, real = [], cache.leads_out
    monkeypatch.setattr(cache, "leads_out", lambda own: asked.append(own.parent.name) or real(own))
    args = cli.build_parser().parse_args(["project", "list", str(tmp_path)])
    args.fn = lambda a: 0
    assert cli._start(args) == 0 and set(asked) == {tmp_path.name, "take"}  # the folder itself and its project
