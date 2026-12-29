"""A lock keeps a look, and never changes it: whatever a stage reads is the same for a style with and without its lock."""

from __future__ import annotations

import json
import shutil
import tomllib
from pathlib import Path

import pytest

from rushes import profiles as P
from rushes import share
from rushes.cli import main
from rushes.pipeline import Ctx, load_stages
from rushes.stages.shorts import vertical_captions

STYLES = Path(__file__).parents[1] / "examples" / "styles"
SUFFIX = share.P.SHARED_SUFFIX
BUILT_IN = sorted(f.stem for f in P.BUILTIN.glob("*.toml"))
STARTERS = sorted(f.name.removesuffix(SUFFIX) for f in STYLES.glob(f"*{SUFFIX}"))
SHAPES = {"wide": (1920, 1080), "upright": (1080, 1920)}
SIZE = 'extends = "talking-head"\ndescription = "Small captions"\n[captions]\nsize = 0.05\n'


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(P, "hub_dir", lambda: tmp_path / "data" / "hub")


def _style(name: str, folder: Path) -> share.Export:
    """A starter style, or a style that says nothing but which built-in it is."""
    if name in STARTERS:
        return share.export(P.load(str(STYLES / f"{name}{SUFFIX}")), names=())
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plain.toml").write_text(f'extends = "builtin:{name}"\ndescription = "Nothing of its own"\n')
    return share.export(P.load("plain", [str(folder)]), names=())


def _write(folder: Path, text: str) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "style.toml").write_text(text, encoding="utf-8")
    return str(folder / "style.toml")


def _written_out(out: share.Export) -> str:
    """The file an earlier Rushes installed: every value of the lock among the author's own."""
    values = share.resolved(out.shared, share.read_lock(out.lock.encode()))
    longest = max(values["cut.max_pause"], values["cut.key_pause"])
    usual = P.load(str(values["extends"])).get("qa.max_pause")
    values["qa.max_pause"] = min(2.0, max(usual, round(longest + 0.1, 3)))
    return share.Shared(values, out.shared.share).text("Every setting is written out, so the look stays as it was made.")


def _stored(out: share.Export, ref: str = "example/quick-cuts@4") -> str:
    shared = share.read(out.shared.text().encode())
    name, version = ref.split("@")
    shared.share |= {"id": name, "version": int(version)}
    share.store(shared.text().encode(), f"hub:{ref}", out.lock.encode())
    return f"hub:{ref}"


def _seen(profile: str, take: Path, shape: str) -> dict:
    """Every setting each stage reads, as it enters the stage's key."""
    w, h = SHAPES[shape]
    prof = P.load(profile, overrides=[f"render.width={w}", f"render.height={h}"])
    ctx = Ctx(take=take, outdir=take / "_rushes" / "x", profile=prof)
    out = {}
    for name, stage in load_stages().items():
        values = prof.subset(stage.reads)
        if stage.key_values:
            values = stage.key_values(ctx, values)
        out[name] = {k: v for k, v in values.items() if k not in ("name", "description")}
    assert "vertical_captions" in out["shorts"]
    return json.loads(json.dumps(out, default=str))


@pytest.mark.parametrize("name", BUILT_IN + STARTERS)
def test_every_stage_reads_the_same_with_and_without_the_lock(tmp_path, name):
    out = _style(name, tmp_path / "own")
    lock = share.read_lock(out.lock.encode())
    take = tmp_path / "take"
    take.mkdir()
    kept = _write(tmp_path / "kept", out.shared.installed(lock))
    again = share.export(P.load(kept), names=())
    ways = {
        "kept as it was made": kept,
        "from the hub": _stored(out),
        "installed by an earlier Rushes": _write(tmp_path / "old", _written_out(out)),
        "exported and imported again": _write(tmp_path / "again", again.shared.installed(share.read_lock(again.lock.encode()))),
    }
    (tmp_path / "thin").mkdir()
    (tmp_path / "thin" / "style.toml").write_text('extends = "hub:example/quick-cuts@4"\n')
    ways["a profile on the hub's style"] = str(tmp_path / "thin" / "style.toml")
    today = _write(tmp_path / "today", out.shared.installed())
    for shape in SHAPES:
        want = _seen(today, take, shape)
        for way, profile in ways.items():
            got = _seen(profile, take, shape)
            assert {s: v for s, v in got.items() if v != want[s]} == {}, f"{way}, {shape}"


def test_an_export_of_a_kept_style_is_the_same_style(tmp_path):
    out = _style("talk-to-camera", tmp_path)
    lock = share.read_lock(out.lock.encode())
    for text in (out.shared.installed(lock), _written_out(out)):
        again = share.export(P.load(_write(tmp_path / "kept", text)), names=())
        assert again.lock == out.lock and again.shared.values == out.shared.values


@pytest.mark.parametrize("platforms", [["shorts"], ["shorts", "youtube"]])
@pytest.mark.parametrize("target", [None, -18.0])
def test_an_earlier_install_keeps_the_authors_loudness_target(tmp_path, platforms, target):
    text = f"platforms = {json.dumps(platforms)}\n" + SIZE
    if target is not None:
        text += f"[audio]\ntarget_lufs = {target}\n"
    out = share.export(P.load(_write(tmp_path / "own", text)), names=())
    old = P.load(_write(tmp_path / "old", _written_out(out)))
    assert ("audio.target_lufs" in old.made) == (target is None)
    again = share.export(old, names=())
    assert again.shared.values == out.shared.values and again.lock == out.lock


def _later(tmp_path, monkeypatch):
    later = tmp_path / "later" / "profiles"
    shutil.copytree(P.BUILTIN, later)
    f = later / "base.toml"
    text = f.read_text()
    assert "\nposition = " in text and "\noutline = " in text
    f.write_text(text.replace("\noutline = ", "\noutline = 0.03 # was ", 1))
    monkeypatch.setattr(P, "BUILTIN", later)
    monkeypatch.setattr("rushes.profiles.BUILTIN", later)


def test_a_later_rushes_changes_neither_the_look_nor_the_shorts(tmp_path, monkeypatch):
    out = _style("talk-to-camera", tmp_path)
    kept = _write(tmp_path / "kept", out.shared.installed(share.read_lock(out.lock.encode())))
    ctx = lambda p: Ctx(take=tmp_path, outdir=tmp_path / "x", profile=P.load(p))  # noqa: E731
    names = (kept, _stored(out))
    before = [(share.effective(ctx(p).profile), vertical_captions(ctx(p))) for p in names]
    _later(tmp_path, monkeypatch)
    assert P.load("base").get("captions.outline") == 0.03
    assert [(share.effective(ctx(p).profile), vertical_captions(ctx(p))) for p in names] == before
    again = share.export(P.load(kept), names=())
    assert again.lock == out.lock and again.shared.values == out.shared.values  # an export keeps the day it was made


def test_what_a_person_changes_in_a_kept_style_is_theirs(tmp_path):
    from rushes import profile_edit

    (tmp_path / "mine.toml").write_text(SIZE)
    out = share.export(P.load(str(tmp_path / "mine.toml")), names=())
    kept = _write(tmp_path / "kept", out.shared.installed(share.read_lock(out.lock.encode())))
    portrait = lambda: vertical_captions(Ctx(take=tmp_path, outdir=tmp_path / "x", profile=P.load(kept)))  # noqa: E731
    usual = portrait()
    assert usual["size"] == 0.05 and usual["position"] == 0.708
    profile_edit.set_key(Path(kept), "captions.position", 0.6, provenance="a note")
    assert portrait() == usual | {"position": 0.6} and P.load(kept).get("captions.position") == 0.6
    again = share.export(P.load(kept), names=())
    assert set(again.shared.values) == set(out.shared.values) | {"captions.position"}


def test_the_values_of_the_lock_are_only_ones_a_style_may_hold(tmp_path, monkeypatch):
    """The table in the installed file is no way around the rules, nor around an agent session's."""
    text = _style("talk-to-camera", tmp_path).shared.installed()
    for bad in ('"llm.provider" = "openai"', '"cut.max_pause" = 60', '"picture.lut" = "x.cube"', '"no.such" = 1'):
        f = _write(tmp_path / "bad", f"{text}\n[share.made]\n{bad}\n")
        with pytest.raises(P.ProfileError, match="share.made"):
            P.load(f)


def test_explain_says_which_values_are_kept(tmp_path, capsys):
    out = _style("talk-to-camera", tmp_path)
    kept = _write(tmp_path / "kept", out.shared.installed(share.read_lock(out.lock.encode())))
    assert "made" in tomllib.loads(Path(kept).read_text())["share"]
    said = {k: label for k, _v, label in P.explain(P.load(kept))}
    assert "kept as it was made" in said["cut.tail"] and "kept as it was made" not in said["captions.position"]
    assert main(["profile", "validate", kept]) == 0
