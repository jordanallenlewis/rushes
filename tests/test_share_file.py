"""The shared file and its lock (rushes.share, #824): export, checks of private text, the checks that follow shared
settings, the round trip of the built-ins, and "Keep it as it was made"."""

import json
import math
import re
import shutil
import tomllib

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rushes import profiles as P
from rushes import share
from rushes.cli import main
from rushes.contract import RushesError
from rushes.pipeline import Ctx, run
from tests.fixtures.share.make_bad_files import setting, style

from .conftest import SAMPLE_SET, has_ffmpeg

MINE = 'description = "Calm talk"\nextends = "talking-head"\n[captions]\nsize = 0.05\n'
BUILT_IN = sorted(f.stem for f in P.BUILTIN.glob("*.toml"))


def _own(tmp_path, body=MINE, name="mine"):
    (tmp_path / f"{name}.toml").write_text(body, encoding="utf-8")
    return P.load(name, [str(tmp_path)])


def _export(tmp_path, body=MINE, **kw):
    return share.export(_own(tmp_path, body), **{"names": (), **kw})


# ---------------------------------------------------------------------------------------------- the file
def test_an_export_has_the_format_of_the_design(tmp_path):
    out = _export(tmp_path, 'locks = ["captions.size", "qa.max_pause"]\n' + MINE + "[matte]\nenabled = true\n")
    doc = tomllib.loads(out.shared.text())
    assert doc["description"] == "Calm talk" and doc["extends"] == "builtin:talking-head"
    head = doc["share"]
    assert (head["format"], head["schema"], head["version"], head["id"]) == (1, 1, 1, "")
    assert head["licence"] == "CC0-1.0" and re.fullmatch(r"\d+\.\d+\.\d+\S*", head["made_with"])
    assert head["works_best_with"] == ["matte"] and head["fixed"] == ["captions.size"]  # locks travel as advice only
    assert "locks" not in doc and head["values_sha256"] == share.sha256(out.lock)
    assert out.slug == "mine" and out.lock_name == "mine@1.lock.json"
    assert f"Needs Rushes {share.NEEDS} or newer" in out.shared.text()


def test_the_file_is_written_again_from_its_values(tmp_path):
    text = style("[cut]\nmax_pause = 0.4 # hidden\n\n\n   tail=0.5", description='"Fast\\u202e cuts\\u0007\\u200b"') + "# note\n"
    shared = share.read(text.encode())
    again = shared.text()
    assert shared.values["description"] == "Fast  cuts" and "hidden" not in again and "# note" not in again
    assert "\\u" not in again and share.read(again.encode()).text() == again


def test_every_shared_key_fits_in_one_file():
    """The limits of size and number of keys leave room for a style that sets everything."""
    flat = P.load("builtin:base").values
    keys = {k: v for k, v in share.effective(P.load("builtin:base")).items()}
    text = share.Shared({"extends": "builtin:base", **keys}, tomllib.loads(style())["share"]).text()
    assert len(keys) > 200 and len(text.encode()) < share.MAX_BYTES / 2
    assert share.read(text.encode()).values["captions.size"] == flat["captions.size"]


def test_the_limits_have_an_exact_edge():
    assert share.read(style(description=json.dumps("a" * share.MAX_DESCRIPTION)).encode())
    full = style().encode()
    pad = b"#" * (share.MAX_BYTES - len(full))
    assert share.read(full + pad)
    with pytest.raises(share.ShareError, match="larger than 64 KB"):
        share.read(full + pad + b"#")


def test_the_size_is_checked_before_the_text_is_parsed(monkeypatch):
    monkeypatch.setattr(share.tomllib, "loads", lambda _t: pytest.fail("parsed"))
    with pytest.raises(share.ShareError, match="larger than"):
        share.read(b"#" * (share.MAX_BYTES + 1))


def test_a_newer_file_says_to_update_and_nothing_else():
    text = setting("cut.a_setting_of_tomorrow", "1").replace("schema = 1", "schema = 2")
    with pytest.raises(share.ShareError) as e:
        share.read(text.encode())
    assert [p.code for p in e.value.problems] == ["newer"] and e.value.fix == "Update Rushes to use this style"


def test_an_emoji_in_the_description_survives(tmp_path):
    out = _export(tmp_path, MINE.replace("Calm talk", "Ruhig \U0001f3ac größer"))
    assert share.read(out.shared.text().encode()).values["description"] == "Ruhig \U0001f3ac größer"


# ---------------------------------------------------------------------------------------------- export
def test_what_is_left_out_is_named_with_its_reason(tmp_path):
    body = MINE + '[picture]\nlut = "~/looks/warm.cube"\n[qa]\nmax_pause = 1.9\n[package]\ntags = ["cats"]\n[llm]\nseed = 3\n'
    out = _export(tmp_path, body + '[sound]\nmusic = "my-track"\n[demo]\nengine = "demo/run"\n')
    left = {x.key: (x.cls, x.why) for x in out.left_out}
    assert {k: c for k, (c, _w) in left.items()} == {
        "picture.lut": "local", "qa.max_pause": "local", "package.tags": "local", "llm.seed": "never",
        "sound.music": "local", "demo": "unknown",
    }  # fmt: skip
    assert "cannot loosen a check" in left["qa.max_pause"][1] and "your own library" in left["sound.music"][1]
    assert set(P.flatten(tomllib.loads(out.shared.text()))) & set(left) == set()


def test_the_colours_and_the_font_of_a_brand_file_travel_and_nothing_else_of_it(tmp_path):
    (tmp_path / "brand.toml").write_text(
        '[brand]\nname = "A channel"\nfont = "Inter Tight"\naccent_color = "#ffcc11"\nlogo = "logo.png"\n'
        'credits = "Someone"\nlinks = { site = "https://example.com" }\n',
        encoding="utf-8",
    )
    out = _export(tmp_path, 'brand = "brand.toml"\n' + MINE)
    doc = tomllib.loads(out.shared.text())
    assert doc["brand_values"] == {"accent_color": "#ffcc11", "font": "Inter Tight"}
    assert not any(x in out.shared.text() + out.lock for x in ("A channel", "logo.png", "Someone", "example.com", "brand.toml"))


@pytest.mark.parametrize(
    ("key", "value", "code"),
    [
        ("description", "made on studio-box for fun", "name"),
        ("description", "Someone's cuts", "name"),
        ("description", "more at example.com", "url"),
        ("cut.max_pause", 3.0, "limit"),
        ("picture.eq", "contrast=1.1,drawtext=textfile=x", "choice"),
    ],
)
def test_a_wrong_or_private_value_stops_the_export_and_names_the_key(tmp_path, key, value, code):
    sec, _, name = key.rpartition(".")
    line = f"{name} = {json.dumps(value)}\n"
    body = MINE + f"[{sec}]\n{line}" if sec else line + 'extends = "talking-head"\n'
    with pytest.raises(share.ShareError) as e:
        _export(tmp_path, body, names=("studio-box", "someone"))
    assert [(p.code, p.key) for p in e.value.problems] == [(code, key)] and "then export again" in e.value.fix


def test_the_names_of_this_computer_are_looked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(share.socket, "gethostname", lambda: "workshop7.example.org")
    monkeypatch.setattr(share.getpass, "getuser", lambda: "somebody")
    assert {"workshop7", "somebody"} <= set(share.local_names())
    with pytest.raises(share.ShareError, match="name of this computer"):
        share.export(_own(tmp_path, MINE.replace("Calm talk", "Rendered on WORKSHOP7")))
    monkeypatch.setattr(share.getpass, "getuser", lambda: "user")  # a word, not a name
    assert "user" not in share.local_names()


def test_plain_descriptions_are_not_refused():
    for text in ("Fast cuts, and/or calm. 16:9 at 30 fps", "0.4 s pauses; cuts 9-12/min", "Für Vlogs, z.B. draußen (v2)",
                 "Big captions... no music!", "At 10:30:15 it slows down", "50% faster, e.g. for news"):  # fmt: skip
        assert share.text_problem(text) is None, text


def test_a_built_in_profile_is_not_exported():
    with pytest.raises(RushesError, match="is a built-in profile"):
        share.export(P.load("builtin:vlog"))


@pytest.mark.parametrize("eq", ["contrast=1.03:saturation=1.06", "gamma=1.1", "", "brightness=-0.05"])
def test_eq_takes_plain_pairs(eq):
    assert share.read(setting("picture.eq", json.dumps(eq)).encode()).values["picture.eq"] == eq


@pytest.mark.parametrize(
    "eq", ["contrast=1.1:", "contrast", "contrast=1.1;movie=x", "contrast=t", "gamma=1:gamma=1", "contrast=1.1:eval=frame",
           "contrast=1.1[a];[a]negate", "contrast=9", "contrast = 1"],
)  # fmt: skip
def test_eq_refuses_anything_else(eq):
    with pytest.raises(share.ShareError, match="picture.eq"):
        share.read(setting("picture.eq", json.dumps(eq)).encode())


# ---------------------------------------------------------------------------------------------- the round trip
def _copies(tmp_path):
    """Every built-in profile as if it were a person's own, on top of the built-in base: ``own-<name>``, because an
    imported style never takes a built-in's name."""
    d = tmp_path / "own"
    d.mkdir()
    for name in BUILT_IN:
        if name != "base":
            shutil.copy(P.BUILTIN / f"{name}.toml", d / f"{name}.toml")  # the parent of the ones that extend it
            shutil.copy(P.BUILTIN / f"{name}.toml", d / f"own-{name}.toml")
    return d


@pytest.mark.parametrize("name", [f"own-{n}" for n in BUILT_IN if n != "base"])
def test_every_built_in_makes_the_round_trip(tmp_path, capsys, name):
    d, dest = _copies(tmp_path), tmp_path / "dest"
    f = tmp_path / f"{name}.rushes-profile.toml"
    assert main(["profile", "export", name, "--profile-path", str(d), "-o", str(f), "--json"]) == 0
    left = {x["key"] for x in json.loads(capsys.readouterr().out)["data"]["left_out"]}
    assert main(["profile", "import", str(f), "--dir", str(dest), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["lock"]["changed"] == []
    before, after = P.load(name, [str(d)]), P.load(name, [str(dest)])
    assert after.chain[-1].name == "base.toml" and len(after.chain) == 2  # its own values, not the built-in of that name
    differ = {k for k, _x, _y in P.diff(before, after)}
    differ = {next((x for x in left if k.startswith(f"{x}.")), k) for k in differ}  # a table is told of as one
    assert differ <= left | {"qa.max_pause"}, "a setting was lost without a word"
    assert after.get("qa.max_pause") > max(after.get("cut.max_pause"), after.get("cut.key_pause"))
    assert P.validate(after) == []


def _lines_of_an_idea(tmp_path):
    from rushes.idea import film, script

    from . import idea_help

    take = tmp_path / "idea"
    take.mkdir()
    lines = [
        {"say": s} for s in ("One roof waters 20 flowers.", "Then the sun comes up again.", "And the garden drinks all summer.")
    ]
    script.save(take, script.numbered(script.new("Rain", title="Rain", lines=lines)))
    film.board(take, take / "_rushes" / "idea", idea_help.profile(tmp_path))
    return take


@pytest.mark.e2e
@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
@pytest.mark.parametrize("name", [f"own-{n}" for n in BUILT_IN if n != "base"])
def test_every_shared_built_in_makes_a_video_that_passes(tmp_path, sample_take, capsys, name):
    """The sample through the imported style, with the settings of the session's sample run (tests/conftest.py). The styles of a
    video from an idea get what they are made for: the spoken lines of a script. Where those lie is never shared."""
    d, dest = _copies(tmp_path), tmp_path / "dest"
    f = tmp_path / f"{name}.rushes-profile.toml"
    assert main(["profile", "export", name, "--profile-path", str(d), "-o", str(f)]) == 0
    assert main(["profile", "import", str(f), "--dir", str(dest)]) == 0
    capsys.readouterr()
    more = []
    if name.startswith("own-idea"):
        sample_take, more = _lines_of_an_idea(tmp_path), [f"ingest.clips={P.load('idea').get('ingest.clips')}"]
    prof = P.load(name, [str(dest)], hardware="cpu", overrides=[*SAMPLE_SET, *more])
    ctx = Ctx(take=sample_take, outdir=tmp_path / "run", profile=prof)
    run(ctx)
    qa = json.loads((ctx.outdir / "out" / "qa.json").read_text(encoding="utf-8"))
    assert qa["failed"] == [], qa["info"]["long_pauses"]


# ---------------------------------------------------------------------------------------------- coupled checks
@pytest.mark.parametrize(
    ("settings_", "want"),
    [
        ({"cut.max_pause": 1.5}, 1.6),  # the longer pause and a little more
        ({"cut.key_pause": 1.9}, 2.0),  # never above 2 s
        ({"cut.max_pause": 0.3}, 1.2),  # never under the built-in value
        ({"cut.max_pause": 0.3, "cut.key_pause": 1.4}, 1.5),
        ({"captions.size": 0.05}, None),  # neither pause is set: the check is left alone
    ],
)
def test_the_pauses_check_follows_the_pauses(settings_, want):
    got = share.derived({"extends": "builtin:talking-head", **settings_})
    assert got == ({} if want is None else {"qa.max_pause": want})


def test_a_calm_style_brings_its_check_with_it(tmp_path, capsys):
    f = tmp_path / "calm.rushes-profile.toml"
    f.write_text(setting("cut.max_pause", "1.7"), encoding="utf-8")
    assert main(["profile", "import", str(f), "--dir", str(tmp_path / "p")]) == 0
    prof = P.load("calm", [str(tmp_path / "p")])
    assert prof.get("cut.max_pause") == 1.7 and prof.get("qa.max_pause") == 1.8


def test_coupled_checks_are_unshared_settings_that_follow_shared_ones():
    for c in share.COUPLED:
        assert len(c.why) > 20 and share.rule_of(c.check).cls == "local"
        for k in c.settings:
            assert share.rule_of(k).cls == "shared" and share.rule_of(k).hi + c.margin <= c.cap + 1e-9, k


# ---------------------------------------------------------------------------------------------- the lock
def test_the_lock_has_every_shared_setting_and_only_names_a_few_of_the_others(tmp_path):
    body = MINE + '[picture]\nlut = "~/looks/warm.cube"\n[audio]\neq = [[200, 1.0, -1.0]]\n[package]\ntags = ["cats"]\n'
    out = _export(tmp_path, body + '[graphics.lower_third]\ntemplate = "lower-third/bar"\ntitle = "Someone"\n[llm]\nseed = 5\n')
    lock = json.loads(out.lock)
    assert (
        set(lock) == {"format", "schema", "shared", "local"}
        and lock["shared"]["captions.size"] == 0.05
        and lock["shared"]["graphics.lower_third"] == {"template": "lower-third/bar"}
    )
    assert lock["shared"]["cut.fillers"] == "remove"  # a value of the built-in it extends
    assert lock["local"] == {"audio.eq": "set", "picture.lut": "set"}  # that they are set, and nothing about the rest
    assert [x for x in ("looks", "cats", "Someone", '"llm.', '"scan.', '"plugins.', '"hardware.') if x in out.lock] == []
    base = P.load("builtin:base").values
    keys = {k for k in base if "shared" in share._flat_rules().get(k, ()) and k != "description"}
    assert keys <= set(lock["shared"])


def test_equal_values_have_equal_hashes(tmp_path):
    a = _export(tmp_path, MINE.replace("0.05", "0.1") + "[render]\nfps = 30\n")
    b = _export(tmp_path, MINE.replace("0.05", "0.10").replace("Calm", "Other") + "[render]\nfps = 30.0\n")
    c = _export(tmp_path, MINE.replace("0.05", "0.11") + "[render]\nfps = 30\n")
    assert a.lock == b.lock != c.lock


def _changed_rushes(tmp_path, monkeypatch, **changes):
    """A later Rushes whose talking-head has other values."""
    later = tmp_path / "later" / "profiles"
    shutil.copytree(P.BUILTIN, later)
    text = (later / "talking-head.toml").read_text(encoding="utf-8")
    for old, new in changes.values():
        assert old in text, old
        text = text.replace(old, new)
    (later / "talking-head.toml").write_text(text, encoding="utf-8")
    monkeypatch.setattr(P, "BUILTIN", later)


@pytest.fixture
def exported(tmp_path, capsys):
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "mine.toml").write_text(MINE, encoding="utf-8")
    f = tmp_path / "mine.rushes-profile.toml"
    assert main(["profile", "export", "mine", "--profile-path", str(tmp_path / "own"), "-o", str(f)]) == 0
    capsys.readouterr()
    return f


FILLERS = ('fillers = "remove"', 'fillers = "keep"')
PAUSE = ("max_pause = 0.9", "max_pause = 0.7")


def test_a_changed_built_in_is_found_and_the_look_kept(tmp_path, monkeypatch, capsys, exported):
    made = share.effective(P.load("mine", [str(tmp_path / "own")]))
    _changed_rushes(tmp_path, monkeypatch, fillers=FILLERS, pause=PAUSE)
    assert main(["profile", "import", str(exported), "--dir", str(tmp_path / "p")]) == 0
    said = capsys.readouterr().out
    assert "Rushes changed 2 settings this style builds on since it was made; kept as it was made" in said
    assert 'cut.fillers: "remove" -> "keep"' in said
    prof = P.load("mine", [str(tmp_path / "p")])
    assert share.effective(prof) == made  # "as it was made" gives equal effective values
    assert prof.get("cut.fillers") == "remove" and prof.get("cut.max_pause") == 0.9


@pytest.mark.parametrize("keep", ["made", "today"])
def test_an_installed_style_and_a_later_rushes(tmp_path, monkeypatch, capsys, exported, keep):
    """Import first, then upgrade: "made" stays as it was, "today" is the choice that follows Rushes."""
    assert main(["profile", "import", str(exported), "--dir", str(tmp_path / "p"), "--keep", keep]) == 0
    before = share.effective(P.load("mine", [str(tmp_path / "p")]))
    _changed_rushes(tmp_path, monkeypatch, fillers=FILLERS, pause=PAUSE)
    after = share.effective(P.load("mine", [str(tmp_path / "p")]))
    differ = {k for k in before if before[k] != after[k]}
    assert differ == (set() if keep == "made" else {"cut.fillers", "cut.max_pause"})


def test_the_report_has_the_check_that_is_installed(tmp_path, monkeypatch, capsys):
    """The check follows the pauses as they were made, not the ones of a later Rushes the report first compared with."""
    (tmp_path / "own").mkdir()
    (tmp_path / "own" / "mine.toml").write_text('extends = "talking-head"\n[cut]\nmax_pause = 1.5\n', encoding="utf-8")
    f = tmp_path / "mine.rushes-profile.toml"
    assert main(["profile", "export", "mine", "--profile-path", str(tmp_path / "own"), "-o", str(f)]) == 0
    key_pause = P.load("builtin:talking-head").get("cut.key_pause")
    _changed_rushes(tmp_path, monkeypatch, key=("[cut]\n", "[cut]\nkey_pause = 1.8\n"))
    capsys.readouterr()
    argv = ["profile", "import", str(f), "--dir", str(tmp_path / "p"), "--yes"]
    assert main([*argv, "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    prof = P.load("mine", [str(tmp_path / "p")])
    assert data["checks"] == {"qa.max_pause": 1.6} and prof.get("qa.max_pause") == 1.6
    assert data["lock"]["changed"] == [["cut.key_pause", key_pause, 1.8]] and prof.get("cut.key_pause") == key_pause
    assert main(argv) == 0 and "this check follows the style: qa.max_pause = 1.6" in capsys.readouterr().out


def test_the_files_are_the_bytes_that_were_hashed_on_every_system(tmp_path, monkeypatch, capsys):
    """Windows writes a text's line ends as CR LF; the files are written as bytes."""
    from pathlib import Path

    def windows(self, data, encoding=None, errors=None, newline=None):  # noqa: ANN001, ANN202
        return self.write_bytes(data.replace("\n", "\r\n").encode())

    d = tmp_path / "own"
    d.mkdir()
    (d / "mine.toml").write_text(MINE, encoding="utf-8")
    monkeypatch.setattr(Path, "write_text", windows)
    f = tmp_path / "mine.rushes-profile.toml"
    assert main(["profile", "export", "mine", "--profile-path", str(d), "-o", str(f)]) == 0
    assert main(["profile", "import", str(f), "--dir", str(tmp_path / "p")]) == 0
    for made in (f, tmp_path / "mine@1.lock.json", tmp_path / "p" / "mine.toml"):
        assert b"\r" not in made.read_bytes(), made


def test_the_version_a_style_needs_is_one_that_has_been_reached():
    """A release that reads shared styles never says a file of its own needs a newer one (0.4.0b1 counts as 0.4.0)."""
    from rushes import __version__

    numbers = lambda v: tuple(int(n) for n in re.match(r"(\d+)\.(\d+)\.(\d+)", v).groups())  # noqa: E731
    assert numbers(__version__) >= numbers(share.NEEDS)


def test_todays_values_can_be_chosen(tmp_path, monkeypatch, capsys, exported):
    _changed_rushes(tmp_path, monkeypatch, fillers=FILLERS)
    argv = ["profile", "import", str(exported), "--dir", str(tmp_path / "p"), "--keep", "today", "--json"]
    assert main(argv) == 0
    data = json.loads(capsys.readouterr().out)["data"]["lock"]
    assert data["keep"] == "today" and data["changed"] == [["cut.fillers", "remove", "keep"]]
    assert P.load("mine", [str(tmp_path / "p")]).get("cut.fillers") == "keep"


def test_differences_that_depend_on_your_settings_are_listed_apart(tmp_path):
    out = _export(tmp_path, MINE + '[audio]\nmusic = "bed.wav"\n[transcribe]\nsentence_gap = 2.0\n')
    check = share.check_lock(share.load_text(out.shared.text()), share.read_lock(out.lock.encode()))
    assert check.changed == [] and check.added == check.gone == []
    assert check.local == ["audio.music"]  # what a viewer hears; how speech was read on one computer is not told


def test_a_setting_of_another_rushes_is_reported_not_written(tmp_path, capsys):
    out = _export(tmp_path)
    doc = json.loads(out.lock)
    doc["shared"]["cut.setting_of_old"] = 3
    del doc["shared"]["moves.flow"]
    lock = share.read_lock(json.dumps(doc).encode())
    check = share.check_lock(share.load_text(out.shared.text()), lock)
    assert check.gone == ["cut.setting_of_old"] and check.added == ["moves.flow"] and check.changed == []
    out.shared.share["values_sha256"] = lock.sha256
    f = tmp_path / "old.rushes-profile.toml"
    f.write_bytes(out.shared.text().encode())
    (tmp_path / "old@1.lock.json").write_text(json.dumps(doc), encoding="utf-8")
    argv = ["profile", "import", str(f), "--dir", str(tmp_path / "p")]
    assert main(argv) == 0
    said = capsys.readouterr().out  # the words a person reads name both, not only the JSON
    assert "no longer has these settings" in said and "  cut.setting_of_old\n" in said
    assert "newer than the style" in said and "  moves.flow" in said
    assert "setting_of_old" not in (tmp_path / "p" / "old.toml").read_text(encoding="utf-8")
    assert main([*argv, "--yes", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]["lock"]
    assert data["gone"] == ["cut.setting_of_old"] and data["added"] == ["moves.flow"]


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda d: d["shared"].update({"scan.enabled": False}), "scan.enabled"),
        (lambda d: d["shared"].update({"cut.max_pause": 60}), "between 0.1 and 1.9"),
        (lambda d: d["shared"].update({"picture.lut": "x"}), "picture.lut"),
        (lambda d: d["shared"].update({"picture.eq": "movie=x"}), "picture.eq"),
        (lambda d: d["local"].update({"picture.lut": "looks/warm"}), "picture.lut"),
        (lambda d: d["local"].update({"audio.eq": [[200, 1, -1]]}), "audio.eq"),
        (lambda d: d["local"].update({"transcribe.language": "set"}), "transcribe.language"),
        (lambda d: d["shared"].update({"cut.of_tomorrow": "/ho" + "me/someone/x"}), "private text"),
        (lambda d: d["shared"].update({"cut.tail": 1e999}), "not a valid lock file|not a number"),
        (lambda d: d["local"].update({"llm.provider": "set"}), "llm.provider"),
        (lambda d: d["local"].update({"graphics.lower_third": {"title": "Someone"}}), "graphics.lower_third"),
        (lambda d: d["local"].update({"A name": 1}), "not the name of a setting"),
        (lambda d: d.update(extra=1), "not a valid lock file"),
        (lambda d: d.update(shared=[]), "not a valid lock file"),
        (lambda d: d.update(format=2), "newer Rushes"),
        (lambda d: d["shared"].update({"cut.tail": float("nan")}), "not a valid lock file"),
    ],
)
def test_a_bad_lock_is_refused(tmp_path, change, why):
    doc = json.loads(_export(tmp_path).lock)
    change(doc)
    with pytest.raises(share.ShareError, match=why):
        share.read_lock(json.dumps(doc).encode())


def test_a_lock_of_another_version_is_refused(tmp_path, capsys, exported):
    lock = tmp_path / "mine@1.lock.json"
    lock.write_text(lock.read_text(encoding="utf-8").replace('"captions.size": 0.05', '"captions.size": 0.06'), encoding="utf-8")
    assert main(["profile", "import", str(exported), "--dir", str(tmp_path / "p"), "--json"]) == 2
    assert "belongs to another version" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert not (tmp_path / "p").exists()


def test_a_missing_lock_is_said_and_a_named_one_must_be_there(tmp_path, capsys, exported):
    (tmp_path / "mine@1.lock.json").rename(tmp_path / "elsewhere.json")
    argv = ["profile", "import", str(exported), "--dir", str(tmp_path / "p"), "--yes"]
    assert main(argv) == 0 and "no lock file beside it" in capsys.readouterr().out
    assert main([*argv, "--lock", str(tmp_path / "elsewhere.json")]) == 0
    assert main([*argv, "--lock", str(tmp_path / "nothing.json")]) != 0


def test_the_export_replaces_neither_file_unasked(tmp_path, capsys, exported):
    exported.unlink()
    argv = ["profile", "export", "mine", "--profile-path", str(tmp_path / "own"), "-o", str(exported), "--json"]
    assert main(argv) != 0 and "mine@1.lock.json exists" in json.loads(capsys.readouterr().out)["error"]["message"]
    assert main([*argv, "--yes"]) == 0


# ---------------------------------------------------------------------------------------------- random profiles
def _value(node: dict) -> st.SearchStrategy:
    """Any value the profile schema takes for a setting, private-looking texts among them."""
    if "enum" in node:
        return st.sampled_from(node["enum"])
    if "const" in node:
        return st.just(node["const"])
    lo, hi = node.get("minimum", -1000), node.get("maximum", 100000)
    hi = max(hi, lo)
    whole = st.integers(math.ceil(lo), math.floor(hi)) if math.ceil(lo) <= math.floor(hi) else st.nothing()
    texts = st.sampled_from(["", "auto", "~/looks/x.cube", "https://example.com/x", "me@example.com", "studio-box.lan", "word"])
    by_type = {
        "boolean": st.booleans(),
        "integer": whole,
        "number": st.floats(lo, hi, allow_nan=False) | whole,
        "string": texts | st.from_regex(node["pattern"], fullmatch=True) if "pattern" in node else texts,
    }
    if node.get("type") == "array":
        return st.lists(_value(node.get("items") or {"type": "string"}), max_size=4)
    kinds = node.get("type", "string")
    return st.one_of([by_type[k] for k in (kinds if isinstance(kinds, list) else [kinds]) if k in by_type] or [texts])


LEAVES = {k: n for k, n in share.schema_leaves() if not k.startswith(("share.", "extends", "name", "brand.")) and "*" not in k}


@settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(st.data())
def test_only_shared_settings_survive_a_random_profile(data):
    """Over every key of the schema: what comes out passes the reader, and holds nothing local, never or private."""
    keys = data.draw(st.lists(st.sampled_from(sorted(LEAVES)), min_size=1, max_size=25, unique=True))
    tree = P.unflatten({k: data.draw(_value(LEAVES[k]), label=k) for k in keys})
    sifted = share._sift(tree)
    bad = {p.key for p in sifted.problems}
    left = {x.key for x in sifted.left}
    for key in keys:
        rule = share.rule_of(key)
        if rule.cls != "shared":
            assert key in left or any(key.startswith(x + ".") for x in left), key
    values = P.flatten(sifted.tree)
    text = share.Shared({"extends": "builtin:base", **values}, tomllib.loads(style())["share"]).text()
    assert not any(x in text for x in ("~/looks", "example.com", "studio-box"))
    try:
        again = share.read(text.encode())
    except share.ShareError as e:
        assert {p.code for p in e.problems} == {"together"}, e  # two values that do not go together, such as min over max
        return
    assert again.text() == text and not bad & set(again.values)


@settings(max_examples=300, deadline=None)
@given(st.one_of(st.binary(max_size=400), st.text(max_size=300).map(lambda t: (style() + t).encode("utf-8", "replace"))))
def test_reading_never_fails_in_another_way(raw):
    for reader in (share.read, share.read_lock):
        try:
            reader(raw)
        except share.ShareError as e:
            assert e.problems


@settings(max_examples=150, deadline=None)
@given(st.recursive(st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
                    lambda x: st.lists(x, max_size=4) | st.dictionaries(st.text(max_size=8), x, max_size=4), max_leaves=12),
       st.sampled_from(sorted(LEAVES)))  # fmt: skip
def test_a_lock_of_any_shape_is_read_or_refused(value, key):
    doc = {"format": 1, "schema": 1, "shared": {key: value}, "local": {key: value}}
    for raw in (json.dumps(doc), json.dumps(value)):
        try:
            share.read_lock(raw.encode())
        except share.ShareError as e:
            assert e.problems


def test_the_length_of_a_shot_is_part_of_a_style(tmp_path):
    """How long a shot lasts is the rhythm a viewer sees; how long the video is belongs to one video."""
    body = MINE + '[cut]\nengine = "highlights"\nshot_min_s = 1.0\nshot_max_s = 2.5\ntarget_s = 45.0\ninclude = [[1.0, 4.0]]\n'
    out = _export(tmp_path, body)
    kept = {k: v for k, v in out.shared.values.items() if k.startswith("cut.")}
    assert kept == {"cut.engine": "highlights", "cut.shot_min_s": 1.0, "cut.shot_max_s": 2.5}
    assert {x.key for x in out.left_out} == {"cut.target_s", "cut.include"}
    lock = share.read_lock(out.lock.encode())
    assert (lock.shared["cut.shot_min_s"], lock.shared["cut.shot_max_s"]) == (1, 2.5) and "cut.target_s" not in lock.shared
    for bad in ("shot_min_s = 0.3", "shot_min_s = 3.0\nshot_max_s = 2.0", "shot_max_s = 500"):
        with pytest.raises(share.ShareError, match="shot_"):
            share.read(style("[cut]\n" + bad).encode())


def test_a_lock_from_before_a_setting_was_shared_still_counts(tmp_path):
    out = _export(tmp_path)
    doc = json.loads(out.lock)
    for key in ("cut.shot_min_s", "cut.shot_max_s"):
        del doc["shared"][key]
    lock = share.read_lock(json.dumps(doc).encode())
    check = share.check_lock(share.load_text(out.shared.text()), lock)
    assert check.added == ["cut.shot_max_s", "cut.shot_min_s"] and not (check.changed or check.gone or check.local)
    out.shared.share["values_sha256"] = lock.sha256
    f = tmp_path / "kept.toml"
    f.write_text(out.shared.installed(lock), encoding="utf-8")
    assert P.load(str(f)).get("cut.shot_max_s") == P.load("talking-head").get("cut.shot_max_s")
