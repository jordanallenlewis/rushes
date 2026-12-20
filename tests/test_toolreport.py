"""out/features.json ``tools``: which tool did each job, and why the first choice did not."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from rushes import features, toolreport
from rushes.artifacts import SCHEMA_DIR

NAMES = ("Cinetic", "HyperFrames", "earshot", "DeepFilterNet", "BiRefNet cut-out", "a local scene model", "a video generator")
ALL = {n: (True, f"get {n}") for n in NAMES}
NONE = {n: (False, f"get {n}") for n in NAMES}


def _put(out, rel, doc):
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc))


def _cfg(**values):
    return lambda key, default=None: values.get(key.replace(".", "__"), default)


def _rows(out, ready, **values):
    return {r["job"]: r for r in toolreport.collect(out, _cfg(**values), ready)}


def _graphics(out, *engines):
    _put(out, "work/graphics.json", {"engine": engines[0], "reason": None, "cues": [{"kind": "x", "engine": e} for e in engines]})


def test_the_first_choice_did_the_job(tmp_path):
    _graphics(tmp_path, "graphics/cinetic", "graphics/hyperframes")
    _put(tmp_path, "work/sfx.json", {"events": [{"id": "a", "generated": {"provider": "earshot"}}]})
    _put(tmp_path, "work/audio.json", {"stages": {"denoise": "denoise: DeepFilterNet, at most 9 dB"}})
    _put(tmp_path, "work/matte.json", {"engine": "matte/birefnet"})
    _put(tmp_path, "work/bokeh.json", {"pieces": {"0": {"frames": 3}}})
    _put(tmp_path, "work/ingest.json", {"broll": {"sea": {"generated": {"asset": "x"}}}})
    _put(tmp_path, "out/thumbnails.json", {"items": [{}], "staged": {"used": True, "reason": ""}})
    rows = _rows(
        tmp_path, ALL, graphics__enabled=True, sound__sfx="subtle", bokeh__enabled=True, matte__enabled=True,
        broll__inserts={"sea": {"generate": "waves"}},
    )  # fmt: skip
    assert {r["status"] for r in rows.values()} == {"best"}
    assert rows["motion graphics"]["used"] == "Cinetic and HyperFrames"
    assert toolreport.attention(list(rows.values())) == []


@pytest.mark.parametrize(
    "job, files, values, fix",
    [
        (
            "motion graphics",
            {"work/graphics.json": {"engine": "graphics/hyperframes", "cues": [{"kind": "x"}]}},
            {"graphics__enabled": True, "graphics__engine": "graphics/hyperframes"},
            'graphics.engine = "auto"',
        ),
        (
            "sound effects",
            {"work/sfx.json": {"events": [{"id": "a"}]}},
            {"sound__sfx": "subtle", "sound__sfx_source": "pack"},
            'sound.sfx_source = "auto"',
        ),
        (
            "voice clean-up",
            {"work/audio.json": {"stages": {"denoise": "denoise: ffmpeg afftdn=nr=12"}}},
            {"audio__denoise": "afftdn"},
            'audio.denoise = "auto"',
        ),
        ("background blur", {}, {"bokeh__enabled": True}, "matte.enabled = true"),
    ],
)
def test_an_installed_tool_left_unused_is_told_with_the_key_that_uses_it(tmp_path, job, files, values, fix):
    for rel, doc in files.items():
        _put(tmp_path, rel, doc)
    row = _rows(tmp_path, ALL, **values)[job]
    assert row["status"] == "fallback" and fix in row["fix"]
    assert toolreport.attention([row]) == [row]


def test_a_missing_optional_tool_names_its_install_and_raises_no_warning(tmp_path):
    _graphics(tmp_path, "graphics/hyperframes")
    _put(tmp_path, "work/sfx.json", {"events": [{"id": "a"}]})
    rows = _rows(tmp_path, NONE, graphics__enabled=True, sound__sfx="subtle", bokeh__enabled=True)
    assert rows["motion graphics"]["fix"] == "get Cinetic" and rows["sound effects"]["fix"] == "get earshot"
    assert rows["background blur"]["status"] == "off"
    assert toolreport.attention(list(rows.values())) == []


def test_a_clip_the_profile_asked_for_and_nothing_made_is_always_told(tmp_path):
    row = _rows(tmp_path, NONE, broll__inserts={"sea": {"generate": "waves"}})["generated B-roll"]
    assert row["used"] is None and "get none" not in row["why"] and toolreport.attention([row]) == [row]
    assert "not done" in toolreport.line(row) and "get a video generator" in toolreport.line(row)


def test_an_empty_run_has_every_job_and_fits_the_schema(tmp_path):
    rows = toolreport.collect(tmp_path, _cfg(), NONE)
    assert len(rows) == len(toolreport.JOBS) and {r["status"] for r in rows} <= {"off", "idle"}
    doc = features.write(tmp_path, [], rows)
    jsonschema.validate(doc, json.loads((SCHEMA_DIR / "features.json").read_text()))


def test_this_machine_answers_for_every_first_choice():
    ready = toolreport.machine(_cfg())
    assert set(ready) == set(NAMES) and all(how for _, how in ready.values())


def test_the_simple_audio_chain_reports_its_denoise_in_steps(tmp_path):
    """The simple chain writes work/audio.json ``steps`` (a list), the voice chain ``stages`` (a dict)."""
    _put(tmp_path, "work/audio.json", {"steps": ["highpass=f=80:poles=2", "denoise: DeepFilterNet"]})
    assert _rows(tmp_path, ALL)["voice clean-up"]["status"] == "best"
    _put(tmp_path, "work/audio.json", {"steps": ["denoise: ffmpeg afftdn"]})
    row = _rows(tmp_path, ALL, audio__denoise="afftdn")["voice clean-up"]
    assert row["status"] == "fallback" and row["used"] == "ffmpeg afftdn"


def test_the_machine_reads_the_generate_section_of_a_flat_profile(monkeypatch):
    from rushes import generate
    from rushes.profiles import Profile

    seen = []
    monkeypatch.setattr(generate, "provider_status", lambda settings=None: seen.append(settings) or [])
    prof = Profile(name="t", path=None, values={"generate.enabled": True, "generate.prefer": "local"})
    toolreport.machine(prof.get, section=prof.section)
    assert seen == [{"enabled": True, "prefer": "local"}]
    toolreport.collect(Path("."), prof.get, dict.fromkeys(NAMES, (True, "")), section=prof.section)  # accepted here too
