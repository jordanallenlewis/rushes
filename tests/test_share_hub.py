"""``hub:`` profiles (#824): shared styles kept on this computer, checked by hash on every load, named handle--name, usable
in agent sessions, and never a reason to open a connection or to run a stage again."""

import json
import shutil
import socket
import stat
from pathlib import Path

import pytest

from rushes import profile_edit, share
from rushes import profile_history as H
from rushes import profiles as P
from rushes.cache import fingerprint_modules
from rushes.cli import _outdir, call, main
from rushes.contract import RushesError
from rushes.pipeline import Ctx, load_stages, load_state

from .programs import set_home

CALM = "[cut]\nmax_pause = 1.5\n[captions]\nsize = 0.05\n"


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    set_home(monkeypatch, tmp_path / "home")
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    d = tmp_path / "home" / ".config" / "rushes" / "profiles"
    d.mkdir(parents=True)
    return d


def _put(tmp_path, ref="example/quick-cuts@4", body=CALM):
    """A style as the hub would hand it out: exported, given its id and version, stored."""
    f = tmp_path / "source.toml"
    f.write_text(f'description = "Calm"\nextends = "talking-head"\n{body}')
    out = share.export(P.load(str(f)), names=())
    name, _, version = ref.partition("@")
    out.shared.share |= {"id": name, "version": int(version)}
    return share.store(out.shared.text().encode(), f"hub:{ref}", out.lock.encode())


def test_a_stored_style_loads_under_its_own_name(tmp_path):
    f = _put(tmp_path)
    assert f == tmp_path / "data" / "hub" / "example" / "quick-cuts" / "4.toml"
    prof = P.load("hub:example/quick-cuts@4")
    assert prof.name == prof.get("name") == "example--quick-cuts" and prof.get("captions.size") == 0.05
    assert [p.stem for p in prof.chain] == ["4", "talking-head", "base"]
    assert prof.get("qa.max_pause") == 1.6 and prof.source["qa.max_pause"] == str(f.resolve())  # the check follows
    assert prof.shared_styles == ["example/quick-cuts@4"]
    assert P.load(str(f)).name == "example--quick-cuts"  # the same file by its path


def _later_rushes(tmp_path, monkeypatch):
    later = tmp_path / "later" / "profiles"
    shutil.copytree(P.BUILTIN, later)
    f = later / "talking-head.toml"
    f.write_text(f.read_text().replace('fillers = "remove"', 'fillers = "keep"').replace("strength = 0.21", "strength = 0.4"))
    monkeypatch.setattr(P, "BUILTIN", later)


def test_a_version_looks_the_same_with_a_later_rushes(tmp_path, monkeypatch, data_dir):
    _put(tmp_path)
    (data_dir / "mine.toml").write_text('extends = "hub:example/quick-cuts@4"\n[skin]\nstrength = 0.1\n')
    before = {n: share.effective(P.load(n)) for n in ("hub:example/quick-cuts@4", "mine")}
    _later_rushes(tmp_path, monkeypatch)
    assert P.load("builtin:talking-head").get("cut.fillers") == "keep"
    assert {n: share.effective(P.load(n)) for n in before} == before and before["mine"]["skin.strength"] == 0.1


def test_the_stored_files_are_the_bytes_that_were_hashed(tmp_path, monkeypatch):
    """Windows writes a text's line ends as CR LF, and the check on load reads bytes."""

    def windows(self, data, encoding=None, errors=None, newline=None):  # noqa: ANN001, ANN202
        return self.write_bytes(data.replace("\n", "\r\n").encode())

    monkeypatch.setattr(Path, "write_text", windows)
    f = _put(tmp_path)
    assert b"\r" not in f.read_bytes() + f.with_suffix(".lock.json").read_bytes() + f.with_suffix(".sha256").read_bytes()
    assert P.load("hub:example/quick-cuts@4").get("cut.max_pause") == 1.5


def test_a_missing_or_changed_lock_stops_the_load_and_getting_it_again_repairs_it(tmp_path):
    f = _put(tmp_path)
    lock = f.with_suffix(".lock.json")
    good = lock.read_bytes()
    lock.chmod(0o644)
    lock.write_bytes(good.replace(b'"cut.tail"', b'"cut.tall"'))
    with pytest.raises(P.ProfileError, match="another version"):
        P.load("hub:example/quick-cuts@4")
    lock.unlink()
    with pytest.raises(P.ProfileError, match="cannot be read"):
        P.load("hub:example/quick-cuts@4")
    assert _put(tmp_path) == f and lock.read_bytes() == good
    P.load("hub:example/quick-cuts@4")


def test_two_styles_at_version_4_get_two_run_folders(tmp_path):
    _put(tmp_path)
    _put(tmp_path, "another/interview@4", "[captions]\nsize = 0.06\n")
    names = [P.load(f"hub:{r}@4").name for r in ("example/quick-cuts", "another/interview")]
    folders = {_outdir(tmp_path / "take", n, None).name for n in names}
    assert folders == {"example--quick-cuts", "another--interview"}


def test_the_run_records_the_version(tmp_path, data_dir):
    _put(tmp_path)
    (data_dir / "mine.toml").write_text('extends = "hub:example/quick-cuts@4"\n')
    for name in ("hub:example/quick-cuts@4", "mine"):
        prof = P.load(name)
        ctx = Ctx(take=tmp_path, outdir=tmp_path / "run" / prof.name, profile=prof)
        assert load_state(ctx)["shared_styles"] == ["example/quick-cuts@4"]
    plain = Ctx(take=tmp_path, outdir=tmp_path / "run" / "plain", profile=P.load("builtin:vlog"))
    assert "shared_styles" not in load_state(plain)


def test_your_thin_profile_wins_over_the_style(tmp_path, data_dir):
    _put(tmp_path)
    (data_dir / "mine.toml").write_text('extends = "hub:example/quick-cuts@4"\n[captions]\nsize = 0.07\n[qa]\nmax_pause = 1.7\n')
    prof = P.load("mine")
    assert prof.name == "mine" and prof.get("captions.size") == 0.07 and prof.get("cut.max_pause") == 1.5
    assert prof.get("qa.max_pause") == 1.7


def test_it_works_in_an_agent_session(tmp_path, data_dir, monkeypatch):
    """With the search path an agent's tools get, where a path-like parent is refused: hub: is tested first."""
    _put(tmp_path)
    (data_dir / "mine.toml").write_text('extends = "hub:example/quick-cuts@4"\n')
    (data_dir / "path.toml").write_text('extends = "../../../data/hub/example/quick-cuts/4.toml"\n')
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    monkeypatch.setenv("RUSHES_PROFILE_SEARCH", "builtin,user")
    assert P.load("mine").get("cut.max_pause") == P.load("hub:example/quick-cuts@4").get("cut.max_pause") == 1.5
    with pytest.raises(P.ProfileError, match="leaves the profile folders"):
        P.load("path")


def test_a_shared_style_stays_untrusted_in_an_agent_session(tmp_path, monkeypatch):
    _put(tmp_path)
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    monkeypatch.setattr(share, "stored", lambda _f: {"extends": "builtin:base", "llm": {"provider": "openai"}})
    with pytest.raises(P.ProfileError, match="agent sessions refuse network and credential"):
        P.load("hub:example/quick-cuts@4")


@pytest.mark.parametrize(
    "name",
    ["hub:", "hub:example", "hub:example/quick-cuts", "hub:example/quick-cuts@0", "hub:example/quick-cuts@4.toml",
     "hub:../quick-cuts@4", "hub:example/../../x@4", "hub:/etc/passwd@4", "hub:example/quick--cuts@4", "hub:Example/x@4",
     "hub:ex/x@4", "hub:example\\x@4", "hub:example/x@4\n"],
)  # fmt: skip
def test_only_a_full_plain_name_is_taken(tmp_path, name):
    with pytest.raises(P.ProfileError, match="is not a shared style"):
        P.load(name)


def test_a_style_that_is_not_here_is_not_downloaded(tmp_path, data_dir):
    with pytest.raises(P.ProfileNotFound, match="not on this computer .a run never downloads one"):
        P.load("hub:example/quick-cuts@4")
    (data_dir / "mine.toml").write_text('extends = "hub:example/quick-cuts@5"\n')
    with pytest.raises(P.ProfileNotFound, match="quick-cuts@5"):
        P.load("mine")
    with pytest.raises(P.ProfileError, match="not a platforms file"):
        P.find("hub:example/quick-cuts@4", sub="platforms/")


def test_a_run_of_a_removed_style_stays_readable(tmp_path):
    run = tmp_path / "take" / "_rushes" / "example--quick-cuts"
    run.mkdir(parents=True)
    (run / "state.json").write_text(json.dumps({"schema": 3, "stages": {}, "profile_values": {"captions.max_chars": 20}}))
    env, rc = call(["status", str(tmp_path / "take"), "--profile", "hub:example/quick-cuts@4"])
    assert rc == 0 and env["data"]["profile_missing"]["profile"] == "example--quick-cuts"


def test_a_changed_file_is_refused_on_every_load(tmp_path):
    f = _put(tmp_path)
    P.load("hub:example/quick-cuts@4")
    good = f.read_bytes()
    f.chmod(0o644)
    f.write_bytes(good.replace(b"1.5", b"1.4"))
    with pytest.raises(P.ProfileError, match="was changed on this computer"):
        P.load("hub:example/quick-cuts@4")
    f.write_bytes(good)
    assert P.load("hub:example/quick-cuts@4").get("cut.max_pause") == 1.5
    f.with_suffix(".sha256").chmod(0o644)  # Windows does not remove a read-only file
    f.with_suffix(".sha256").unlink()
    with pytest.raises(P.ProfileError, match="cannot be read"):
        P.load("hub:example/quick-cuts@4")


def test_a_version_never_changes_and_is_read_only(tmp_path):
    f = _put(tmp_path)
    assert not f.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
    before = f.read_bytes()
    assert _put(tmp_path) == f
    with pytest.raises(share.ShareError, match="already here with other values"):
        _put(tmp_path, body="[cut]\nmax_pause = 0.4\n")
    assert f.read_bytes() == before
    with pytest.raises(RushesError, match="its versions never change") as e:
        profile_edit.set_keys(f, [("captions.size", 0.06, "p")])
    assert "--extends hub:example/quick-cuts@4" in e.value.fix  # and that command works:
    assert main(["profile", "new", "my-style", "--extends", "hub:example/quick-cuts@4", "--dir", str(tmp_path)]) == 0
    assert P.load("my-style", [str(tmp_path)]).get("cut.max_pause") == 1.5


def test_only_the_style_that_was_asked_for_is_stored(tmp_path):
    f = _put(tmp_path)
    raw, lock = f.read_bytes(), f.with_suffix(".lock.json").read_bytes()
    for other in ("hub:example/quick-cuts@5", "hub:another/quick-cuts@4"):
        with pytest.raises(share.ShareError, match="is another style than"):
            share.store(raw, other, lock)
    with pytest.raises(share.ShareError, match="another version"):
        share.store(raw, "hub:example/quick-cuts@4", lock.replace(b'"captions.size": 0.05', b'"captions.size": 0.06'))


def test_an_export_of_your_own_version_names_its_parent(tmp_path, data_dir):
    _put(tmp_path)
    (data_dir / "mine.toml").write_text('extends = "hub:example/quick-cuts@4"\n[captions]\nsize = 0.07\n')
    out = share.export(P.load("mine"), names=())
    assert out.shared.share["parent"] == "example/quick-cuts@4" and out.shared.share["id"] == ""
    assert out.shared.values["extends"] == "builtin:talking-head"  # a copy of the values: no style builds on another's
    assert out.shared.values["cut.max_pause"] == 1.5 and out.shared.values["captions.size"] == 0.07


def test_versions_can_be_compared_by_name(tmp_path, capsys):
    _put(tmp_path)
    _put(tmp_path, "example/quick-cuts@5", CALM.replace("0.05", "0.06"))
    assert H.split_ref("hub:example/quick-cuts@4") == ("hub:example/quick-cuts@4", None)
    assert main(["profile", "diff", "hub:example/quick-cuts@4", "hub:example/quick-cuts@5", "--json"]) == 0
    assert [r["key"] for r in json.loads(capsys.readouterr().out)["data"]] == ["captions.size"]


# ---------------------------------------------------------------------------------------------- cache keys and the network
def test_the_share_table_changes_no_value_and_no_cache_key(tmp_path):
    head = 'description = "x"\nextends = "talking-head"\n'
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "mine.toml").write_text(head + CALM)
    (tmp_path / "b" / "mine.toml").write_text(head + '[share]\nformat = 1\nid = "example/x"\nfixed = ["cut.tail"]\n' + CALM)
    a, b = P.load("mine", [str(tmp_path / "a")]), P.load("mine", [str(tmp_path / "b")])
    assert a.values == b.values and not any(k.split(".")[0] == "share" for k in b.values)
    for st in load_stages().values():
        assert a.subset(st.reads) == b.subset(st.reads)
        assert not any(r.split(".")[0] == "share" for r in st.reads), f"{st.name} reads [share]"


def test_the_sharing_code_is_not_part_of_any_stage():
    """Otherwise every new rule for shared files would run every stage of every video again."""
    for module in {st.module or "rushes.pipeline" for st in load_stages().values()}:
        assert "rushes.share" not in fingerprint_modules(module), module


def test_a_run_opens_no_socket(tmp_path, sample_take, monkeypatch):
    _put(tmp_path)
    opened = []

    def refuse(*args, **_kw):
        opened.append(args[1:] or args)
        raise OSError("no network in this test")

    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, refuse)
    for name in ("create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, refuse)
    env, rc = call(["run", str(sample_take), "--profile", "hub:example/quick-cuts@4", "--to", "cut"])
    assert rc == 0, env["error"]
    run = sample_take / "_rushes" / "example--quick-cuts"
    state = json.loads((run / "state.json").read_text())
    assert state["stages"]["cut"]["status"] == "done" and state["shared_styles"] == ["example/quick-cuts@4"]
    assert opened == []
