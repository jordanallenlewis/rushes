"""rushes style import: a brand kit folder becomes brand keys and picture.lut with provenance, and a render uses them."""

import json
import shutil
import struct
import subprocess
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from PIL import Image

from rushes import profiles
from rushes.cli import main
from rushes.contract import RushesError
from rushes.profile_history import versions
from rushes.style import _luma, colour_roles, font_names, import_kit, read_font

from .conftest import has_ffmpeg

FONTS = Path(profiles.__file__).parent / "data" / "fonts"
INVERT_CUBE = "LUT_3D_SIZE 2\n" + "".join(
    f"{1 - r} {1 - g} {1 - b}\n" for b in (0, 1) for g in (0, 1) for r in (0, 1)
)  # red fastest, as .cube orders it: every colour becomes its inverse


def sfnt(names: dict[int, str]) -> bytes:
    """A minimal TrueType file holding only a name table (Windows, US English records)."""
    recs, blob = [], b""
    for nid, text in sorted(names.items()):
        raw = text.encode("utf-16-be")
        recs.append(struct.pack(">6H", 3, 1, 0x409, nid, len(raw), len(blob)))
        blob += raw
    table = struct.pack(">HHH", 0, len(recs), 6 + 12 * len(recs)) + b"".join(recs) + blob
    return b"\x00\x01\x00\x00" + struct.pack(">HHHH", 1, 16, 0, 0) + struct.pack(">4sIII", b"name", 0, 28, len(table)) + table


def kit(tmp_path: Path) -> Path:
    """The sample brand folder: an OFL font with its licence, a palette, a logo and a LUT (nothing personal)."""
    k = tmp_path / "sample-kit"
    (k / "fonts").mkdir(parents=True)
    shutil.copy(FONTS / "Anton-Regular.ttf", k / "fonts")
    shutil.copy(FONTS / "OFL-anton.txt", k / "fonts" / "OFL.txt")
    (k / "colors.txt").write_text("background #10131A\nink #F4F1EA\nsignal #FF6A13\nmuted #6B7280\n")
    Image.new("RGBA", (64, 64), (255, 106, 19, 255)).save(k / "logo.png")
    (k / "look.cube").write_text('TITLE "invert"\n' + INVERT_CUBE)
    return k


def test_a_sample_kit_yields_keys_that_explain_shows_with_provenance(tmp_path):
    res = import_kit(kit(tmp_path), tmp_path / "out", name="sample", extends="talking-head")
    prof = profiles.load("sample", extra=[str(tmp_path / "out")])
    assert prof.get("brand_values.font") == "Anton"
    assert (
        prof.get("brand_values.accent_color"),
        prof.get("brand_values.text_color"),
        prof.get("brand_values.outline_color"),
    ) == (
        "#FF6A13",
        "#F4F1EA",
        "#10131A",
    )
    assert prof.get("picture.lut").endswith("look.cube") and prof.get("brand_values.logo").endswith("logo.png")
    rows = {k: label for k, _v, label in profiles.explain(prof)}
    assert "imported from fonts/Anton-Regular.ttf (licence OFL-1.1" in rows["brand_values.font"]
    assert "imported from colors.txt (accent)" in rows["brand_values.accent_color"]
    assert "imported from look.cube" in rows["picture.lut"] and "imported from logo.png" in rows["brand_values.logo"]
    tokens = json.loads((tmp_path / "out" / "sample.tokens.json").read_text())
    assert tokens["fonts"][0]["licence"] == "OFL-1.1" and tokens["palette"]["accent"] == "#FF6A13"
    assert res["warnings"] == [] and "sample" in {n for n, _p, _d in profiles.list_profiles([str(tmp_path / "out")])}


def test_an_overriding_value_drops_the_import_note(tmp_path):
    import_kit(kit(tmp_path), tmp_path / "out", name="sample", extends="talking-head")
    prof = profiles.load("sample", extra=[str(tmp_path / "out")], overrides=['picture.lut=""'])
    rows = {k: label for k, _v, label in profiles.explain(prof)}
    assert rows["picture.lut"] == "--set" and "imported" in rows["brand_values.font"]


def test_a_font_without_a_licence_is_recorded_as_unknown_with_a_warning(tmp_path):
    k = tmp_path / "k"
    k.mkdir()
    (k / "Mystery-Bold.otf").write_bytes(sfnt({1: "Mystery", 2: "Bold"}))
    res = import_kit(k, tmp_path / "out", name="m", extends="base")
    assert res["tokens"]["fonts"] == [
        {
            "file": "Mystery-Bold.otf",
            "family": "Mystery",
            "licence": "unknown",
            "licence_source": "none found",
            "path": "Mystery-Bold.otf",
        }
    ]
    assert any("no licence found" in w for w in res["warnings"])


def test_a_licence_text_beside_the_font_names_its_licence(tmp_path):
    (tmp_path / "Plain.ttf").write_bytes(sfnt({1: "Plain"}))
    (tmp_path / "LICENSE.txt").write_text("Apache License, Version 2.0 ...")
    assert read_font(tmp_path / "Plain.ttf")["licence"] == "Apache-2.0"


def test_bad_input_is_a_usage_error(tmp_path):
    with pytest.raises(RushesError):
        import_kit(tmp_path / "missing", tmp_path / "out", name="x", extends="base")
    (tmp_path / "bad.cube").write_text("not a lut\n")
    with pytest.raises(RushesError) as e:
        import_kit(tmp_path, tmp_path / "out", name="x", extends="base")
    assert e.value.kind == "usage" and "LUT_3D_SIZE" in e.value.message


@settings(max_examples=200, deadline=None)
@given(st.dictionaries(st.sampled_from([1, 2, 4, 13, 14, 16]), st.text(min_size=1, max_size=40), min_size=1))
def test_the_name_table_reader_round_trips(names):
    assert font_names(sfnt(names)) == names


@settings(max_examples=300, deadline=None)
@given(st.lists(st.integers(0, 0xFFFFFF), min_size=3, max_size=8, unique=True))
def test_colour_roles_are_distinct_and_ordered_by_light(colours):
    hexs = [f"#{c:06X}" for c in colours]
    roles = colour_roles(" ".join(hexs))
    assert set(roles) == {"accent", "text", "outline"} and len(set(roles.values())) == 3 and set(roles.values()) <= set(hexs)
    rest = [h for h in hexs if h != roles["accent"]]
    assert all(_luma(roles["text"][1:]) >= _luma(h[1:]) for h in rest)
    assert all(_luma(roles["outline"][1:]) <= _luma(h[1:]) for h in rest if h != roles["text"])


def test_named_roles_win_over_the_automatic_pick():
    assert colour_roles("accent: #00FF00\ntext=#000000\nother #FF0000 #FFFFFF") == {
        "accent": "#00FF00",
        "text": "#000000",
        "outline": "#FF0000",
    }
    assert colour_roles("#123456") == {"accent": "#123456"}


def test_the_cli_writes_into_the_folder_given(tmp_path, capsys):
    assert main(["style", "import", str(kit(tmp_path)), "--out", str(tmp_path / "o"), "--name", "demo", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["profile"].endswith("demo.toml") and (tmp_path / "o" / "brand-demo.toml").exists()


def test_the_captions_use_the_imported_font_and_colours(tmp_path):
    from rushes.pipeline import Ctx
    from rushes.stages.captions import build_subs, caption_cfg

    import_kit(kit(tmp_path), tmp_path / "out", name="sample", extends="talking-head")
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=profiles.load("sample", extra=[str(tmp_path / "out")]))
    cfg = caption_cfg(ctx, 1920, 1080)
    subs = build_subs([[[0.0, 0.4, "Hello"], [0.5, 0.9, "there"]]], cfg, 1920, 1080)
    style = subs.styles["Cap"]
    assert style.fontname == "Anton"
    assert (style.primarycolor.r, style.primarycolor.g, style.primarycolor.b) == (0xF4, 0xF1, 0xEA)


@pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
def test_the_picture_stage_applies_the_imported_lut_in_a_render(tmp_path, monkeypatch):
    from rushes.artifacts import read_artifact
    from rushes.pipeline import Ctx
    from rushes.stages.picture import picture

    import_kit(kit(tmp_path), tmp_path / "out", name="sample", extends="talking-head")
    prof = profiles.load("sample", extra=[str(tmp_path / "out")], overrides=['picture.exposure="off"'])
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    for n in ("ingest.json", "analysis.json"):
        ctx.w(n).touch()
    fake = {"ingest": {"main": "camera.mp4", "cam": None, "duration": 2.0}, "analysis": {}}
    monkeypatch.setattr("rushes.stages.picture.read_artifact", lambda _p, name: fake[name])
    picture(ctx)
    pre = read_artifact(ctx.w("picture.json"), "picture")["pre"]
    assert any("look.cube" in f for f in pre)
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=0x202020:s=16x16:d=0.04", "-vf", ",".join([*pre, "format=rgb24"]),
         "-frames:v", "1", "-f", "rawvideo", "-"], capture_output=True, check=True,
    ).stdout  # fmt: skip
    assert min(out) > 0xD0  # dark grey rendered through the imported LUT comes out light


# ------------------------------------------------------------------------------------------ review round (#533)


def test_an_existing_name_is_refused_and_nothing_is_written(tmp_path):
    out = tmp_path / "o"
    out.mkdir()
    for f in ("brand-demo.toml", "demo.toml", "demo.tokens.json"):
        (out / f).write_text(f"KEEP {f}\n")
    with pytest.raises(RushesError) as e:
        import_kit(kit(tmp_path), out, name="demo", extends="talking-head")
    assert e.value.kind == "usage" and "--force" in e.value.fix and "demo.toml" in e.value.message
    assert all((out / f).read_text() == f"KEEP {f}\n" for f in ("brand-demo.toml", "demo.toml", "demo.tokens.json"))


def test_one_existing_file_is_enough_to_refuse(tmp_path):
    out = tmp_path / "o"
    out.mkdir()
    (out / "demo.tokens.json").write_text("KEEP\n")
    with pytest.raises(RushesError):
        import_kit(kit(tmp_path), out, name="demo", extends="talking-head")
    assert sorted(p.name for p in out.iterdir()) == ["demo.tokens.json"]


def test_force_overwrites_after_a_dated_backup_of_every_file(tmp_path, capsys):
    out = tmp_path / "o"
    out.mkdir()
    for f in ("brand-demo.toml", "demo.toml"):
        (out / f).write_text(f"KEEP {f}\n")
    args = ["style", "import", str(kit(tmp_path)), "--out", str(out), "--name", "demo", "--json"]
    assert main(args) == 2 and json.loads(capsys.readouterr().out)["error"]["kind"] == "usage"
    assert main([*args, "--force"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    backups = sorted(p.name for p in out.glob("*.bak-*"))
    assert len(backups) == 2 and {b.split(".bak-")[0] for b in backups} == {"brand-demo.toml", "demo.toml"}
    assert all((out / b).read_text().startswith("KEEP") for b in backups) and sorted(data["backups"]) == sorted(
        str(out / b) for b in backups
    )
    assert "KEEP" not in (out / "demo.toml").read_text()
    kept = versions(out / "demo.toml")  # the profile's history has it too, so `rushes profile restore demo@1` works
    assert [v["reason"] for v in kept] == ["before rushes style import --force"]


def test_a_kit_is_saved_beside_the_target_of_a_link(tmp_path):
    out = tmp_path / "profiles"
    out.mkdir()
    real = tmp_path / "show.toml"
    real.write_text('extends = "talking-head"\n')
    link = out / "demo.toml"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("this system makes no links here")
    brand = tmp_path / "brand-demo.toml"
    brand.write_text("[brand]\n")
    result = import_kit(kit(tmp_path), out, name="demo", extends="talking-head", force=True)
    assert profiles.load("demo", [str(out)]).get("brand_values.font") == "Anton"
    assert link.is_symlink() and Path(result["brand"]) == brand
    assert any(Path(p).read_text() == "[brand]\n" for p in result["backups"])


def test_json_palette_roles_are_read_as_named():
    assert colour_roles('{"accent":"#000000","text":"#FF0000","outline":"#FFFFFF"}') == {
        "accent": "#000000",
        "text": "#FF0000",
        "outline": "#FFFFFF",
    }
    assert colour_roles("{'text-color': '#112233', 'x': '#FF0000'}")["text"] == "#112233"


def test_conflicting_licence_files_leave_each_font_unknown(tmp_path):
    for n in ("A", "B"):
        (tmp_path / f"{n}.ttf").write_bytes(sfnt({1: n}))
    (tmp_path / "LICENSE-Apache.txt").write_text("Apache License, Version 2.0 ...")
    (tmp_path / "OFL.txt").write_text("SIL Open Font License, Version 1.1 ...")
    for n in ("A", "B"):
        f = read_font(tmp_path / f"{n}.ttf")
        assert f["licence"] == "unknown" and "LICENSE-Apache.txt" in f["licence_source"] and "OFL.txt" in f["licence_source"]


def test_a_licence_file_named_after_its_font_wins(tmp_path):
    for n in ("Alpha", "Beta"):
        (tmp_path / f"{n}-Regular.ttf").write_bytes(sfnt({1: n}))
    (tmp_path / "Alpha-LICENSE.txt").write_text("Apache License, Version 2.0 ...")
    (tmp_path / "OFL-beta.txt").write_text("SIL Open Font License, Version 1.1 ...")
    a, b = read_font(tmp_path / "Alpha-Regular.ttf"), read_font(tmp_path / "Beta-Regular.ttf")
    assert (a["licence"], a["licence_source"]) == ("Apache-2.0", "Alpha-LICENSE.txt")
    assert (b["licence"], b["licence_source"]) == ("OFL-1.1", "OFL-beta.txt")


def test_several_licence_files_that_agree_are_one_licence(tmp_path):
    (tmp_path / "Plain.ttf").write_bytes(sfnt({1: "Plain"}))
    (tmp_path / "OFL.txt").write_text("SIL Open Font License, Version 1.1")
    (tmp_path / "LICENSE.txt").write_text("This Font Software is licensed under the SIL Open Font License, Version 1.1.")
    assert read_font(tmp_path / "Plain.ttf")["licence"] == "OFL-1.1"


@settings(max_examples=60, deadline=None)
@given(
    st.sampled_from(["A", "B", "Lic", "Apache", "OFL", "Inter"]), st.sampled_from(["LICENSE-Apache.txt", "OFL.txt", "COPYING"])
)
def test_a_font_name_matches_a_licence_file_only_as_a_whole_word(tmp_path_factory, name, other):
    d = tmp_path_factory.mktemp("f")
    (d / f"{name}.ttf").write_bytes(sfnt({1: name}))
    (d / f"{name}-LICENSE.txt").write_text("SIL Open Font License, Version 1.1")
    (d / other).write_text("Apache License, Version 2.0")
    f = read_font(d / f"{name}.ttf")
    named = other.lower().split(".")[0].split("-")
    if name.lower() in named:  # the other file names this font too: two files, two licences, nothing to tell them apart
        assert f["licence"] == "unknown"
    else:
        assert (f["licence"], f["licence_source"]) == ("OFL-1.1", f"{name}-LICENSE.txt")
