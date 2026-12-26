"""A shared style after Rushes, or the computer, changed (#824): a changed built-in profile is noticed and the person
chooses which values count, and a version that is missing here comes back."""

import os
import shutil
import tomllib
from concurrent.futures import ThreadPoolExecutor

import pytest

from rushes import hub, hub_styles, share
from rushes import profile_history as H
from rushes import profiles as P
from rushes.cli import call, main
from rushes.contract import RushesError
from rushes.profile_builder import user_profiles_dir
from tests.hub_fake import start_hub  # noqa: F401 - the fake_hub fixture

REF = "example/quick-cuts"
FILLERS = "cut.fillers"  # the style says nothing about it: "remove" on the day it is made, "keep" in the later Rushes


@pytest.fixture
def later(tmp_path, monkeypatch):
    """Call it, and Rushes was updated: the built-in profile the style builds on has another value."""

    def go():
        there = tmp_path / "later" / "profiles"
        shutil.copytree(P.BUILTIN, there)
        f = there / "talking-head.toml"
        text = f.read_text(encoding="utf-8")
        assert text.count('fillers = "remove"') == 1
        f.write_text(text.replace('fillers = "remove"', 'fillers = "keep"'), encoding="utf-8")
        monkeypatch.setattr(P, "BUILTIN", there)

    return go


def _do(*argv):
    env, code = call(["profile", *argv])
    assert code == 0, env["error"]
    return env["data"]


def _says(capsys, *argv):
    capsys.readouterr()
    assert main(["profile", *argv]) == 0
    return capsys.readouterr().out


def _file(name):
    return user_profiles_dir() / f"{name}.toml"


def _wipe(ref=f"{REF}@1", *endings):
    """The style's files are gone, as on a new computer that has only the person's own profiles."""
    f = share.hub_file(P.HUB + ref)
    for x in [f, *(f.with_suffix(e) for e in (".lock.json", ".sha256", ".hub.json"))]:
        if not endings or x.name.endswith(endings):
            os.chmod(x, 0o644)
            x.unlink()


# ---- the choice
def test_a_changed_built_in_is_said_before_you_get_a_style_and_you_choose(fake_hub, later, capsys):
    later()
    said = _says(capsys, "get", REF)
    assert "Rushes changed 1 setting under it since it was made" in said and "--keep today" in said
    assert "Filler words: made with remove, today keep" in said and not list(user_profiles_dir().iterdir())
    for keep, value in (("made", "remove"), ("today", "keep")):
        d = _do("get", REF, f"with-{keep}", "--keep", keep, "--yes")
        assert (d["keep"], d["changed_since"]) == (keep, [{"key": FILLERS, "made": "remove", "today": "keep"}])
        prof = P.load(f"with-{keep}")
        assert (prof.get(FILLERS), prof.get("cut.max_pause"), prof.get("qa.max_pause")) == (value, 1.5, 1.6), keep
        assert (FILLERS in {r["key"] for r in d["changes"]}) is (keep == "made")  # what it changes, as it will be
    assert _do("get", REF, "usual", "--yes")["keep"] == "made" and P.load("usual").get(FILLERS) == "remove"


def test_a_fork_follows_the_choice_too(fake_hub, later):
    later()
    _do("fork", REF, "then", "--yes")
    _do("fork", REF, "now", "--keep", "today", "--yes")
    assert [P.load(n).get(FILLERS) for n in ("then", "now")] == ["remove", "keep"]
    assert P.load("now").get("cut.max_pause") == 1.5


def test_the_choice_can_be_changed_at_any_time(fake_hub, later, capsys):
    """Rushes was updated after the style was got: that is noticed, nothing changes by itself, and nobody is asked."""
    _do("get", REF, "mine", "--yes")
    f = _file("mine")
    f.write_bytes(f.read_bytes() + b"\n[captions]\nsize = 0.07  # bigger\n")
    before = f.read_bytes()
    later()
    assert P.load("mine").get(FILLERS) == "remove"
    for said in (_says(capsys, "update"), _says(capsys, "update", "mine"), _says(capsys, "validate", "mine")):
        assert "Rushes changed 1 setting under it since it was made" in said
    fake_hub.asked.clear()
    said = _says(capsys, "update", "mine", "--keep", "today")
    assert "Filler words: remove -> keep" in said and "add --yes" in said and f.read_bytes() == before
    d = _do("update", "mine", "--keep", "today", "--yes")
    assert d["was"] == "made" and d["back"] == "rushes profile update mine --keep made"
    prof = P.load("mine")
    assert (prof.get(FILLERS), prof.get("cut.max_pause"), prof.get("captions.size")) == ("keep", 1.5, 0.07)
    assert "# bigger" in f.read_text() and H.versions(f)[-1]["path"] and prof.made == {}
    again = f.read_bytes()
    assert _do("update", "mine", "--keep", "today", "--yes")["changes"] == [] and f.read_bytes() == again
    _do("update", "mine", "--keep", "made", "--yes")
    assert P.load("mine").get(FILLERS) == "remove" and P.load("mine").get("captions.size") == 0.07
    assert fake_hub.asked == []


def test_an_update_keeps_the_choice(fake_hub, later):
    later()
    _do("get", REF, "mine", "--keep", "today", "--yes")
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")  # made with the later Rushes
    d = _do("update", "mine")
    assert d["keep"] == "today" and "share.keep" not in d["yours"] and FILLERS not in {r["key"] for r in d["changes"]}
    _do("update", "mine", "--yes")
    assert (P.load("mine").get(FILLERS), P.load("mine").get("cut.max_pause")) == ("keep", 1.8)
    assert tomllib.loads(_file("mine").read_text())["share"] == {"keep": "today"}


def test_an_imported_style_can_change_its_mind_too(fake_hub, later, tmp_path):
    (tmp_path / "own.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 1.5\n')
    out = tmp_path / "show.rushes-profile.toml"
    _do("export", str(tmp_path / "own.toml"), "-o", str(out))
    _do("import", str(out))
    later()
    assert P.load("show").get(FILLERS) == "remove"
    _do("update", "show", "--keep", "today", "--yes")
    assert P.load("show").get(FILLERS) == "keep" and P.load("show").get("cut.max_pause") == 1.5
    _do("update", "show", "--keep", "made", "--yes")
    assert P.load("show").get(FILLERS) == "remove"


def test_an_export_holds_the_look_that_was_chosen(fake_hub, later):
    later()
    _do("get", REF, "mine", "--keep", "today", "--yes")
    lock = share.read_lock(share.export(P.load("mine"), names=()).lock.encode())
    assert lock.shared[FILLERS] == "keep"
    _do("update", "mine", "--keep", "made", "--yes")
    lock = share.read_lock(share.export(P.load("mine"), names=()).lock.encode())
    assert lock.shared[FILLERS] == "remove"


def test_what_cannot_be_chosen_says_so(fake_hub):
    _file("own").write_text('extends = "talking-head"\n')
    for argv in (["update", "own"], ["update", "nothing"], ["update", "../own"], ["update"], ["remove", "own"], ["search", "x"]):
        env, code = call(["profile", *argv, "--keep", "today", "--yes"])
        assert code == 2 and env["error"]["kind"] == "usage" and env["error"]["fix"], argv
    assert _file("own").read_text() == 'extends = "talking-head"\n'


def test_the_nearest_choice_counts(fake_hub, later):
    """A profile of yours that builds on another one of yours, which builds on the style."""
    _do("get", REF, "mine", "--keep", "today", "--yes")
    _file("child").write_text('extends = "mine"\n')
    later()
    assert P.load("child").get(FILLERS) == "keep"
    assert _do("update", "child", "--keep", "today")["changes"] == []
    d = _do("update", "child", "--keep", "made", "--yes")
    assert d["was"] == "today" and [(r["key"], r["to"]) for r in d["changes"]] == [(FILLERS, "remove")]
    assert (P.load("child").get(FILLERS), P.load("mine").get(FILLERS)) == ("remove", "keep")


@pytest.mark.parametrize("usual", [None, 1.65, 2.0])
@pytest.mark.parametrize("way", ["get", "fork", "import", "import of before"])
def test_the_pauses_check_follows_the_choice(fake_hub, tmp_path, monkeypatch, way, usual):
    """``qa.max_pause`` belongs to the pauses the cut leaves (``share.COUPLED``): with today's longer one it is longer too."""
    if way.startswith("import"):
        _file("own").write_text('extends = "talking-head"\n[cut]\nmax_pause = 1.5\n')
        _do("export", "own", "-o", str(tmp_path / "mine.rushes-profile.toml"))
        _do("import", str(tmp_path / "mine.rushes-profile.toml"))
    else:
        _do(way, REF, "mine", "--yes")
    if way == "import of before":  # the file an earlier Rushes wrote does not say which checks are its own
        head, _, rest = _file("mine").read_text().partition("\n[share.checks]\n")
        _file("mine").write_text(head + "\n[share.made]\n" + rest.partition("[share.made]\n")[2])
        assert "checks" not in tomllib.loads(_file("mine").read_text())["share"]
    there = tmp_path / "later" / "profiles"
    shutil.copytree(P.BUILTIN, there)
    base = (there / "base.toml").read_text(encoding="utf-8")
    assert base.count("\nkey_pause = ") == base.count("\nmax_pause = 1.2") == 1
    base = base.replace("\nkey_pause = ", "\nkey_pause = 1.9 # was ")
    if usual:  # a later Rushes changes the pause and its check together
        base = base.replace("\nmax_pause = 1.2", f"\nmax_pause = {usual}")
    (there / "base.toml").write_text(base, encoding="utf-8")
    monkeypatch.setattr(P, "BUILTIN", there)
    seen = lambda: (P.load("mine").get("cut.key_pause"), P.load("mine").get("qa.max_pause"))  # noqa: E731
    before = seen()
    assert before[1] == (max(1.6, usual or 0) if way == "get" else 1.6)
    _do("update", "mine", "--keep", "today", "--yes")
    assert seen() == (1.9, 2.0)
    _do("update", "mine", "--keep", "made", "--yes")
    assert seen() == before
    f = _file("mine")  # one the person set stays theirs
    text = f.read_text()
    f.write_text(text.replace("\nmax_pause = 1.6", "\nmax_pause = 1.7") if way != "get" else text + "\n[qa]\nmax_pause = 1.7\n")
    _do("update", "mine", "--keep", "today", "--yes")
    assert seen() == (1.9, 1.7)


def _later_base(tmp_path, monkeypatch, old, new):
    """Rushes was updated: one line of the base profile is another one."""
    there = tmp_path / "later" / "profiles"
    shutil.copytree(P.BUILTIN, there)
    base = (there / "base.toml").read_text(encoding="utf-8")
    assert base.count(f"\n{old}") == 1
    (there / "base.toml").write_text(base.replace(f"\n{old}", f"\n{new}"), encoding="utf-8")
    monkeypatch.setattr(P, "BUILTIN", there)


def test_a_change_in_a_table_that_merges_is_noticed(fake_hub, tmp_path, monkeypatch, capsys):
    """Also when the person has an entry of their own in it."""
    _do("get", REF, "mine", "--yes")
    f = _file("mine")
    f.write_text(f.read_text() + "\n[style.targets]\nmusic_share = { value = 1.0, tolerance = 0.5, weight = 1.0 }\n")
    assert "Rushes changed" not in _says(capsys, "validate", "mine")
    names = P.load("builtin:talking-head").get("style.targets")
    more = "[style.targets]\nbroll_share = { value = 0.21, tolerance = 0.1, weight = 1.0 } #"
    assert "broll_share" not in names
    _later_base(tmp_path, monkeypatch, "[style.targets]", more)
    assert "Rushes changed 1 setting under it" in _says(capsys, "validate", "mine")


def test_a_check_the_person_set_stays_theirs(fake_hub, tmp_path, monkeypatch):
    """Even the very number Rushes could have written."""
    from rushes.profile_edit import set_keys

    _file("own").write_text('extends = "talking-head"\n[captions]\nsize = 0.05\n')
    out = str(tmp_path / "cap.rushes-profile.toml")
    _do("export", "own", "-o", out)
    _do("import", out)
    set_keys(_file("cap"), [("qa.max_pause", 1.2, "me")])
    _later_base(tmp_path, monkeypatch, "max_pause = 1.2", "max_pause = 2.0")
    _do("update", "cap", "--keep", "today", "--yes")
    assert P.load("cap").get("qa.max_pause") == 1.2


def test_importing_again_keeps_the_choice(fake_hub, later, tmp_path):
    _file("own").write_text('extends = "talking-head"\n[cut]\nmax_pause = 1.5\n')
    out = str(tmp_path / "show.rushes-profile.toml")
    _do("export", "own", "-o", out)
    _do("import", out, "--keep", "today")
    later()
    assert _do("import", out, "--yes")["lock"]["keep"] == "today" and P.load("show").get(FILLERS) == "keep"
    assert _do("import", out, "--yes", "--keep", "made")["lock"]["keep"] == "made" and P.load("show").get(FILLERS) == "remove"
    _do("update", "show", "--keep", "today", "--yes")  # and back, also after an import with today's values
    assert P.load("show").get(FILLERS) == "keep"


def test_odd_files_of_a_person(fake_hub, later):
    _do("get", REF, "mine", "--yes")
    f = _file("mine")
    plain = f.read_bytes()
    later()
    f.write_bytes(b"\xef\xbb\xbf" + plain)  # the mark an editor on Windows puts first
    assert hub_styles.mine() == {"mine": f"{REF}@1"}
    _do("update", "mine", "--keep", "today", "--yes")
    assert f.read_bytes().startswith(b"\xef\xbb\xbf") and P.load("mine").get(FILLERS) == "keep"
    f.write_bytes(b'share = "x"\n' + plain)
    env, code = call(["profile", "update", "mine", "--keep", "today", "--yes"])
    assert code == 2 and "laid out in a way" in env["error"]["message"] and f.read_bytes().startswith(b'share = "x"')
    f.write_bytes(plain + b'\n[share]\nkeep = "Today"\n')
    assert "does nothing" in " ".join(call(["profile", "validate", "mine"])[0]["warnings"])


def test_a_file_in_an_old_code_page(fake_hub, later, monkeypatch):
    """On Windows a profile may be in the computer's old code page: it is read as that there."""
    from rushes import cache

    _do("get", REF, "mine", "--yes")
    f = _file("mine")
    f.write_bytes(f.read_bytes() + "# café\n".encode("cp1252"))
    monkeypatch.setattr(cache, "_on_windows", lambda: True)
    monkeypatch.setattr(cache.locale, "getencoding", lambda: "cp1252")
    later()
    _do("update", "mine", "--keep", "today", "--yes")
    assert P.load("mine").get(FILLERS) == "keep" and "# café" in f.read_text(encoding="utf-8")


def test_an_update_works_beside_something_else_that_is_broken(fake_hub):
    """What is wrong elsewhere in a profile, or in this computer's settings, is no reason to call the style damaged."""
    from rushes import settings

    _do("get", REF, "mine", "--yes")
    f = _file("mine")
    plain = f.read_text()
    f.write_text('brand = "gone.toml"\n' + plain)
    assert _do("update", "mine")["current"] and _do("update")[0]["here"]
    f.write_text(plain)
    settings.path().write_text('[hardware]\nmax_memory_gb = "x"\n')
    fake_hub.asked.clear()
    assert _do("update")[0]["here"] and not [p for _, p, _, _ in fake_hub.asked if p.endswith(".toml")]


def test_a_comparison_goes_by_the_choice(fake_hub, later):
    later()
    _do("get", REF, "mine", "--keep", "today", "--yes")
    assert hub_styles.compare(REF, "mine")["changes"] == []


def test_an_agent_session_does_not_choose(fake_hub, monkeypatch):
    _do("get", REF, "mine", "--yes")
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    env, code = call(["profile", "update", "mine", "--keep", "today", "--yes"])
    assert code and "for the person to do" in env["error"]["message"]


# ---- a version that is not here any more
@pytest.mark.parametrize("gone", [(), (".lock.json",), (".sha256",), ("1.toml",)])
def test_a_missing_or_damaged_version_is_fetched_again(fake_hub, capsys, gone):
    _do("get", REF, "mine", "--yes")
    before, prof = _file("mine").read_bytes(), P.load("mine")
    _wipe(f"{REF}@1", *gone)
    env, code = call(["profile", "validate", "mine"])
    assert code and "rushes profile update" in env["error"]["fix"]
    assert "missing or damaged on this computer: rushes profile update mine" in _says(capsys, "update")
    d = _do("update", "mine")
    assert d["fetched_again"] and "is back" in d["note"]
    assert P.load("mine").values == prof.values and _file("mine").read_bytes() == before


def test_a_hash_that_is_no_text_is_damage_too(fake_hub):
    _do("get", REF, "mine", "--yes")
    sha = share.hub_file(f"hub:{REF}@1").with_suffix(".sha256")
    os.chmod(sha, 0o644)
    sha.write_bytes(b"\xff\xfe\x00")
    assert call(["profile", "validate", "mine"])[0]["error"]["kind"] == "profile_invalid"
    assert _do("update")[0]["here"] is False
    assert _do("update", "mine")["fetched_again"] and _do("update")[0]["here"]


def test_several_repairs_at_once(fake_hub):
    _do("get", REF, "mine", "--yes")
    f = share.hub_file(f"hub:{REF}@1")
    good = f.read_bytes()
    for _ in range(4):
        os.chmod(f, 0o644)
        f.write_bytes(b"damaged")
        with ThreadPoolExecutor(6) as pool:
            assert all(d["current"] for d in pool.map(lambda _n: hub_styles.update("mine"), range(6)))
        assert f.read_bytes() == good


def test_a_changed_file_is_replaced_by_the_listed_one(fake_hub):
    _do("get", REF, "mine", "--yes")
    f = share.hub_file(f"hub:{REF}@1")
    good = f.read_bytes()
    os.chmod(f, 0o644)
    f.write_bytes(good.replace(b"1.5", b"0.4"))
    with pytest.raises(P.ProfileError, match="was changed on this computer"):
        P.load("mine")
    assert _do("update", "mine")["fetched_again"] and f.read_bytes() == good
    assert P.load("mine").get("cut.max_pause") == 1.5


def test_a_missing_version_that_was_withdrawn_or_blocked(fake_hub):
    """Withdrawn: people who have it keep it, so it comes back. Blocked: it does not, and a newer one is the way out."""
    _do("get", REF, "mine", "--yes")
    _wipe()
    fake_hub.withdrawn.add(REF)
    assert _do("update", "mine")["fetched_again"] and P.load("mine").get("cut.max_pause") == 1.5
    _wipe()
    fake_hub.blocked = {share.sha256(fake_hub.styles[REF][1][0]): "loud"}
    fake_hub.sequence += 1
    with pytest.raises(RushesError, match="blocked") as e:
        hub_styles.update("mine")
    assert e.value.code == "blocked"
    fake_hub.withdrawn.clear()
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    plan = hub_styles.update("mine")
    assert "compares with the built-in profile" in "\n".join(plan.lines)
    plan.do()
    assert P.load("mine").get("cut.max_pause") == 1.8


def test_a_missing_version_while_the_hub_is_down(fake_hub):
    _do("get", REF, "mine", "--yes")
    _wipe()
    fake_hub.close()
    assert _do("update", "mine")["fetched_again"]  # from the file of all styles on this computer
    assert P.load("mine").get("cut.max_pause") == 1.5


def test_an_older_missing_version_while_the_hub_is_down(fake_hub):
    """The copy here has only the newest version: that one is offered, and nothing is done before a yes."""
    _do("get", REF, "mine", "--yes")
    fake_hub.add(f"{REF}@2", "[cut]\nmax_pause = 1.8\n")
    (hub._copies() / "asked").unlink()  # the copy is brought up to date once an hour, and that hour is over
    _do("get", REF, "other", "--yes")
    _wipe()
    before = _file("mine").read_bytes()
    fake_hub.close()
    plan = hub_styles.update("mine")
    assert "Version 1 is not here and cannot be fetched now" in "\n".join(plan.lines) and _file("mine").read_bytes() == before
    plan.do()
    assert P.load("mine").get("cut.max_pause") == 1.8
