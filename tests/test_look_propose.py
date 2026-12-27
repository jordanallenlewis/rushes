"""From a reading to a profile: what is sure is set, what is not is asked, and nothing of the video goes along (#1049)."""

from __future__ import annotations

import copy
import json
import shutil
import tomllib
from pathlib import Path

import pytest

from rushes import profiles, share
from rushes.cli import main
from rushes.contract import RushesError
from rushes.look import propose as P
from rushes.look import read as R
from rushes.look import save


def _v(value, sure=0.95, at=(3.2,), seen=""):
    return {"value": value, "sure": sure, "at": list(at), "seen": seen}


CAPTIONS = {
    "schema": R.SCHEMA, "seconds": 20.0, "size": [1280, 720], "phrases": 8, "marks": 0,
    "values": {
        "frame.shape": _v(1.778), "frame.bars": _v(0.0), "picture.drawn": _v(0.0), "text.kind": _v("captions"), "text.cover": _v(0.8),
        "text.serif": _v(True), "text.bold": _v(False), "text.pen": _v(0.1), "text.narrow": _v(False), "text.italic": _v(False), "text.upper": _v(True),
        "text.size": _v(0.05), "text.y": _v(0.72), "text.side": _v("middle"), "text.lines": _v(1), "text.chars": _v(26), "text.single": _v(False),
        "text.outline": _v(0.09), "text.box": _v(0.0), "text.entrance": _v("rise"), "colour.ink": _v("#ffeecc"), "colour.accent": _v("#ff0066"),
        "colour.job": _v("spoken"), "colour.ground": _v("#334455"), "rhythm.cuts_per_min": _v(12.0), "rhythm.mean_piece_s": _v(5.0),
        "rhythm.zooms_per_min": _v(3.0), "change.kind": _v("cut"), "rhythm.pushes_per_min": _v(0.0), "sound.music": _v(True), "sound.under_db": _v(18.0), "sound.hits": _v(False),
    },
}  # fmt: skip


def _large() -> dict:
    d = copy.deepcopy(CAPTIONS)
    d["values"] |= {
        "text.kind": _v("large"), "text.big.serif": _v(False), "text.big.narrow": _v(True), "text.serif": _v(False), "text.big.pen": _v(0.2),
        "text.ratio": _v(2.1), "colour.ink": _v("#101010"), "colour.ground": _v("#efe9dc"), "colour.paper": _v("#efe9dc"), "picture.drawn": _v(1.0),
        "frame.bars": _v(0.1),
    }  # fmt: skip
    return d


def test_a_sure_reading_becomes_the_settings():
    keys, own, left = P.chosen(P.propose(CAPTIONS))
    assert not own and not left
    assert keys["brand_values.font"] == "Instrument Serif" and keys["captions.bold"] is False and keys["captions.case"] == "upper"
    assert keys["captions.position"] == 0.72 and keys["captions.animate"] == "rise" and keys["captions.highlight"] == "spoken"
    assert keys["brand_values.text_color"] == "#ffeecc" and keys["brand_values.accent_color"] == "#ff0066"
    assert keys["sound.music"] == "auto" and keys["sound.music_under_db"] == 18.0 and keys["sound.sfx"] == "off"


def test_an_unsure_value_is_asked_and_not_written():
    d = copy.deepcopy(CAPTIONS)
    d["values"]["text.serif"]["sure"] = 0.5
    doc = P.propose(d)
    row = next(r for r in doc["rows"] if r["id"] == "letters")
    assert row["ask"] and row["pick"] is None and row["guess"] == "serif" and "letters" in doc["summary"]
    text, info = P.profile_text(doc, "mine", "talking-head")
    assert "brand_values" in text and "font" not in tomllib.loads(text)["brand_values"] and info["open"] == ["letters"]
    text, info = P.profile_text(doc, "mine", "talking-head", {"letters": "narrow"})
    assert tomllib.loads(text)["brand_values"]["font"] == "Anton" and not info["open"]
    assert tomllib.loads(text)["provenance"]["brand_values.font"] == "your answer"


def test_answers_win_and_wrong_ones_are_refused():
    doc = P.propose(CAPTIONS)
    keys, own, _ = P.chosen(doc, {"ink": "#00FF00", "accent": "#112233", "music": "leave", "place": "top"})
    assert (
        keys["brand_values.text_color"] == "#00ff00"
        and keys["brand_values.accent_color"] == "#112233"
        and "sound.music" not in keys
    )
    assert keys["captions.position"] == 0.16 and {o["id"] for o in own} == {"ink", "accent", "music", "place"}
    for bad in ({"nothing": "x"}, {"place": "#ffffff"}, {"letters": "comic"}):
        with pytest.raises(RushesError):
            P.chosen(doc, bad)


def test_what_rushes_cannot_do_is_said():
    doc = P.propose(_large())
    assert [c["part"] for c in doc["cannot"]] == ["size", "case", "ink", "accent", "entrance", None]
    keys = P.chosen(doc)[0]
    assert (
        keys["graphics.type.fonts"] == "poster" and keys["graphics.type.colour"] == "#efe9dc"
    )  # never dark words on the dark shade
    assert doc["not_read"]


@pytest.mark.parametrize("reading", [CAPTIONS, _large()], ids=["captions", "large"])
def test_every_choice_validates(reading):
    doc, base = P.propose(reading), profiles.load("talking-head")
    for row in doc["rows"]:
        assert row["guess"] in {c["id"] for c in row["choices"]}
        for c in row["choices"]:
            text, _ = P.profile_text(doc, "mine", "talking-head", {row["id"]: c["id"]})
            flat = P.merged(c["keys"])
            assert not profiles.value_errors(base, {k: v for k, v in flat.items() if not k.startswith("style.targets.")}), (
                row["id"],
                c,
            )
            tomllib.loads(text)


@pytest.mark.parametrize("reading", [CAPTIONS, _large()], ids=["captions", "large"])
def test_the_profile_can_be_shared_and_names_no_video(tmp_path, reading):
    got = save.save(reading, "My look", directory=tmp_path)
    prof = profiles.load("my-look", [str(tmp_path)])
    assert not profiles.validate(prof) and got["name"] == "my-look"
    out = share.export(prof, names=())
    text = out.shared.text()
    shared = share.read(text.encode())
    assert shared.values["brand_values.accent_color"] == "#ff0066"
    assert (
        not [k for k in shared.values if k.startswith("provenance")]
        and "look.json" not in text
        and "finished video at" not in text
    )


def test_an_existing_profile_is_never_replaced(tmp_path):
    save.save(CAPTIONS, "mine", directory=tmp_path)
    before = (tmp_path / "mine.toml").read_text()
    for name in ("mine", "talking-head", "../x"):
        with pytest.raises(RushesError):
            save.save(_large(), name, directory=tmp_path)
    assert (tmp_path / "mine.toml").read_text() == before and save.load(tmp_path / "mine.toml")["reading"] == CAPTIONS


def test_an_agent_cannot_take_the_name_of_a_style_that_asks_the_person(tmp_path, monkeypatch):
    """A look is written by the same rule as every profile: what the person is asked stays as it is."""
    asks, folder = tmp_path / "asks", tmp_path / "mine"
    asks.mkdir()
    (asks / "calm.toml").write_text('extends = "talking-head"\n[review]\nlevel = "hands-on"\n')
    monkeypatch.setenv("RUSHES_AGENT_GUARD", "1")
    with pytest.raises(RushesError, match="cannot decide what you are asked"):
        save.save(CAPTIONS, "calm", directory=folder, paths=[str(asks)])
    assert not folder.exists()
    assert save.save(CAPTIONS, "new", directory=folder, paths=[str(asks)])["name"] == "new"
    monkeypatch.delenv("RUSHES_AGENT_GUARD")
    assert save.save(CAPTIONS, "calm", directory=folder, paths=[str(asks)])["name"] == "calm"  # the person may


def test_the_differences_wanted_are_kept(tmp_path):
    save.save(_large(), "mine", answers={"music": "none"}, directory=tmp_path)
    kept = save.load(tmp_path / "mine.toml")["kept"]
    assert {k["part"] for k in kept} >= {"music", "ink", "accent"} and all(k["why"] for k in kept)


def test_the_command_reads_asks_and_saves(tmp_path, monkeypatch, capsys):
    d = copy.deepcopy(CAPTIONS)
    d["values"]["sound.hits"]["sure"] = 0.4
    monkeypatch.setattr(R, "read", lambda p, stop=None: d)
    assert main(["profile", "suggest", "v.mp4", "--look"]) == 0
    said = capsys.readouterr().out
    assert "? hits" in said and "--answer hits=on|off" in said and "nothing was written" in said
    argv = [
        "profile",
        "suggest",
        "v.mp4",
        "--look",
        "--as",
        "mine",
        "--dir",
        str(tmp_path),
        "--answer",
        "hits=on",
        "--answer",
        "ink=#00ff00",
        "--json",
    ]
    assert main(argv) == 0
    saved = json.loads(capsys.readouterr().out)["data"]["saved"]
    assert (
        saved["open"] == [] and saved["settings"]["brand_values.text_color"] == "#00ff00" and (tmp_path / "mine.toml").is_file()
    )
    for bad in (["--answer", "hits"], ["--answer", "hits=on"], ["--style"]):
        assert main(["profile", "suggest", "v.mp4", "--look", *bad]) == 2
    assert main(["profile", "suggest", "https://example.com/v.mp4", "--look"]) == 2


def test_a_relative_base_still_works_from_another_folder(tmp_path, monkeypatch):
    base = tmp_path / "base" / "mine.toml"
    base.parent.mkdir()
    base.write_text('extends = "talking-head"\n')
    here = tmp_path / "here"
    here.mkdir()
    monkeypatch.chdir(here)
    saved = save.save(CAPTIONS, "copy", "../base/mine.toml", directory=tmp_path)
    monkeypatch.chdir(tmp_path)
    assert profiles.load(saved["path"]).chain[1] == base.resolve()


def test_the_base_profile_keeps_what_the_look_does_not_set(tmp_path):
    """#1049, MUST 4: a setting that holds several values was written anew, and the others of the base were lost."""
    (tmp_path / "house.toml").write_text(
        'extends = "talking-head"\n[graphics.type]\nwhere = "key"\nsize = 1.4\nfonts = "poster"\nside = "left"\n'
        '[transitions]\nbroll_in = { style = "dip", duration_s = 0.7 }\n[style.targets]\ncuts_per_min = { value = 3.0, tolerance = 2.0 }\n'
    )
    for reading, own in ((CAPTIONS, {"letters": "leave"}), (CAPTIONS, {}), (_large(), {"size": "leave", "place": "leave"})):
        got = save.save(
            reading, f"my-{len(own)}-{reading['phrases']}-{len(reading['values'])}", "house", own, tmp_path, [str(tmp_path)]
        )
        prof = profiles.load(got["name"], [str(tmp_path)])
        typ = prof.get("graphics.type")
        assert typ["size"] == 1.4 and typ["side"] == "left", typ
        if "letters" in own:
            assert typ["fonts"] == "poster"
        assert prof.get("transitions.broll_in")["duration_s"] == 0.7
        assert prof.get("style.targets")["cuts_per_min"] == {"value": 12.0, "tolerance": 2.0}


def test_the_colours_have_names_a_person_would_use():
    names = {"#4c4e36": "olive", "#808000": "olive", "#6b4a1f": "brown", "#ffd400": "yellow", "#ff9a1f": "orange", "#39ff14": "green",
             "#ffb0c8": "pink", "#f2f2f2": "white", "#101010": "black", "#9a9a90": "grey", "#1a2340": "dark blue"}  # fmt: skip
    assert {h: P.named(h).split(" (")[0] for h in names} == names


def test_the_command_that_is_printed_finds_the_profile(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(R, "read", lambda p, stop=None: CAPTIONS)
    folder = tmp_path / "my styles"
    assert main(["profile", "suggest", "v.mp4", "--look", "--as", "mine", "--dir", str(folder)]) == 0
    said = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("use it: "))
    import shlex

    argv = shlex.split(said.removeprefix("use it: rushes "))
    at = argv.index("--profile-path")
    assert profiles.load(argv[argv.index("--profile") + 1], [argv[at + 1]]).get("captions.position") == 0.72


def test_a_soft_change_and_a_frame_are_said_and_set():
    d = copy.deepcopy(CAPTIONS)
    d["values"] |= {
        "change.kind": _v("dissolve"), "change.seconds": _v(0.6), "frame.split": _v("side by side"), "frame.border": _v("#efe9dc"), "frame.where": _v("all round"),
        "camera.step": _v(1.28), "order.parts": _v([{"kind": "filmed", "from": 0.0, "to": 8.0}, {"kind": "drawn", "from": 8.0, "to": 20.0}]),
    }  # fmt: skip
    doc = P.propose(d)
    keys = P.merged(P.chosen(doc)[0])
    assert keys["transitions.broll_in"]["style"] == "dissolve" and keys["transitions.broll_in"]["duration_s"] == 0.6
    assert keys["moves.close_up"] == 1.28
    said = " ".join(c["what"] for c in doc["cannot"])
    assert "side by side" in said and "#efe9dc" in said and "drawn" in said


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
@pytest.mark.parametrize("face", list(P.FACES))
def test_the_size_that_is_set_is_the_size_that_is_drawn(face, tmp_path):
    """libass takes a font's height from another table than Pillow does: the poster letters came out 13 % too small."""
    import subprocess

    import numpy as np

    from rushes import fonts

    family, bold = P.FACES[face][:2]
    file = fonts.BUNDLED.get(family.casefold()) or (fonts.BOLD if bold else fonts.REGULAR)
    (tmp_path / "fonts").mkdir()  # beside it: a filter cannot take the colon of a Windows path as it is
    shutil.copy(file, tmp_path / "fonts")
    size = P.caption_size(0.08, face, True) * 1000
    (tmp_path / "a.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1600\nPlayResY: 1000\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, Bold, BorderStyle, Outline, Shadow, Alignment\n"
        f"Style: D,{family},{size:.1f},&H00FFFFFF,{-int(bold)},1,0,0,5\n[Events]\nFormat: Layer, Start, End, Style, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:02.00,D,HHH\n"
    )
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=black:s=1600x1000:d=1",
        "-vf",
        "ass=a.ass:fontsdir=fonts,format=gray",
    ]
    got = subprocess.run([*cmd, "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True, cwd=tmp_path, check=True).stdout
    lines = np.nonzero(np.frombuffer(got, np.uint8).reshape(1000, 1600).max(axis=1) > 128)[0]
    assert abs((lines[-1] - lines[0] + 1) / 80 - 1) < 0.04


def test_a_coloured_box_is_set_in_its_colour():
    d = copy.deepcopy(CAPTIONS)
    d["values"] |= {"text.outline": _v(0.0, 0.3), "text.box": _v(1.0), "text.plate": _v("#ffe14a"), "colour.ink": _v("#101010")}
    keys = P.merged(P.chosen(P.propose(d))[0])
    assert keys["captions.box"] == 1.0 and keys["brand_values.outline_color"] == "#ffe14a"
    row = next(r for r in P.propose(d)["rows"] if r["id"] == "edge")
    assert "yellow" in row["says"]


def test_what_is_not_sure_is_not_said_as_a_fact():
    d = _large()
    for name, value in (
        ("frame.bars", 0.12),
        ("frame.border", "#efe9dc"),
        ("frame.where", "all round"),
        ("frame.split", "side by side"),
    ):
        d["values"][name] = _v(value, 0.5)
    d["values"]["order.parts"] = _v([{"kind": "filmed", "from": 0.0, "to": 8.0}, {"kind": "drawn", "from": 8.0, "to": 20.0}], 0.5)
    said = [c["what"] for c in P.propose(d)["cannot"] if c["part"] is None]
    assert len(said) == 4 and all(x.startswith("Perhaps: ") for x in said), said


def test_a_font_folder_of_the_base_does_not_win_over_the_copied_letters(tmp_path):
    """#1049: with a base that has a font folder, choosing Anton was drawn in plain Inter, without a word."""
    from types import SimpleNamespace

    from rushes import fonts
    from rushes.stages.render import burn_fontsdir

    (tmp_path / "faces").mkdir()
    shutil.copy(fonts.BUNDLED["abril fatface"], tmp_path / "faces" / "house.ttf")
    (tmp_path / "house.toml").write_text(
        f'extends = "talking-head"\n[brand_values]\nfont = "House"\nfont_dir = {json.dumps(str(tmp_path / "faces"))}\n'
    )

    def drawn_with(name: str) -> tuple[str, set[str]]:
        prof = profiles.load(name, [str(tmp_path)])
        ctx = SimpleNamespace(p=prof.get, w=lambda x: tmp_path / name / x)
        return prof.get("brand_values.font"), {f.name for f in Path(burn_fontsdir(ctx)).iterdir()}

    for face, (family, bold, *_) in P.FACES.items():
        save.save(CAPTIONS, f"of-{face}", "house", {"letters": face}, tmp_path)
        named, files = drawn_with(f"of-{face}")
        assert named == family and P._file(family, bold).name in files, face
    save.save(CAPTIONS, "left", "house", {"letters": "leave"}, tmp_path)
    assert drawn_with("left") == ("House", {"house.ttf", fonts.REGULAR.name, fonts.BOLD.name})
    save.save(CAPTIONS, "plain", "talking-head", {"letters": "narrow"}, tmp_path)
    assert "font_dir" not in (tmp_path / "plain.toml").read_text()  # nothing to undo, nothing said


def test_a_face_of_rushes_is_drawn_beside_a_font_folder_without_it(tmp_path):
    """A profile that names Anton and has a folder of other fonts was measured in Anton and drawn in Inter."""
    from types import SimpleNamespace

    from rushes import fonts
    from rushes.stages.render import burn_fontsdir

    (tmp_path / "faces").mkdir()
    shutil.copy(fonts.BUNDLED["abril fatface"], tmp_path / "faces" / "house.ttf")
    values = {"brand_values.font": "Anton", "brand_values.font_dir": str(tmp_path / "faces")}
    folder = Path(burn_fontsdir(SimpleNamespace(p=values.get, w=lambda x: tmp_path / "work" / x)))
    assert {"house.ttf", "Anton-Regular.ttf"} <= {f.name for f in folder.iterdir()}
    values["brand_values.font_dir"] = str(tmp_path / "moved")  # a folder that is not there any more
    folder = Path(burn_fontsdir(SimpleNamespace(p=values.get, w=lambda x: tmp_path / "work" / x)))
    assert "Anton-Regular.ttf" in {f.name for f in folder.iterdir()}


def test_a_brand_file_that_decides_is_named(tmp_path, capsys, monkeypatch):
    """A brand file has the last word in every profile built on it: what the look cannot set there is said."""
    (tmp_path / "brand.toml").write_text('[brand]\nfont = "House"\naccent_color = "#123456"\n')
    (tmp_path / "house.toml").write_text('extends = "talking-head"\nbrand = "brand.toml"\n')
    got = save.save(CAPTIONS, "mine", "house", None, tmp_path)
    assert got["brand"] == ["Letters", "Second colour"]
    monkeypatch.setattr(R, "read", lambda p, stop=None: CAPTIONS)
    argv = ["profile", "suggest", "v.mp4", "--look", "--extends", "house", "--dir", str(tmp_path), "--as"]
    assert main([*argv, "again"]) == 0
    assert "brand file" in capsys.readouterr().out
    assert save.save(CAPTIONS, "other", "talking-head", None, tmp_path)["brand"] == []


def test_capitals_do_not_change_a_brand_colour(tmp_path):
    (tmp_path / "brand.toml").write_text('[brand]\ntext_color = "#FFEECC"\naccent_color = "#FF0066"\n')
    (tmp_path / "house.toml").write_text('extends = "talking-head"\nbrand = "brand.toml"\n')
    got = save.save(CAPTIONS, "mine", "house", directory=tmp_path)
    assert got["brand"] == []
    file = Path(got["path"])
    assert save.load(file, profiles.load(str(file), [str(tmp_path)]).get)["kept"] == []
