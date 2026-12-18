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
