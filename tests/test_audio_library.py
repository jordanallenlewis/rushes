"""rushes style audio: one licence per folder, auto-tags, a correction table; untagged or unlicensed files are never used.
Test audio is project-made only (the procedural CC0 starter pack and synthetic click tracks)."""

import json
import shutil

import numpy as np
import pytest
import soundfile as sf
from hypothesis import example, given, settings
from hypothesis import strategies as st

from rushes.audio import library as lib
from rushes.audio import soundpack
from rushes.audio import soundscape as ss
from rushes.cli import main

SR = 48000
CC0 = {"licence": "CC0-1.0", "source": "project-made test audio", "author": "Rushes contributors"}


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    return soundpack.materialise(tmp_path_factory.mktemp("sound"))


def clicks(bpm: float, dur: float, first: float, accent: int, per_bar: int = 4) -> np.ndarray:
    """A click track with one louder click per bar (beat ``accent`` of the bar)."""
    n = round(0.02 * SR)
    k = (np.exp(-np.arange(n) / (0.003 * SR)) * np.sin(2 * np.pi * 2000 * np.arange(n) / SR)).astype(np.float32)
    y = np.zeros(round(dur * SR), np.float32)
    t, i = first, 0
    while t < dur - 0.03:
        j = round(t * SR)
        y[j : j + n] += k * (1.0 if i % per_bar == accent else 0.3)
        t, i = t + 60 / bpm, i + 1
    return y


def folder(tmp_path, pack, names=("upbeat-pulse", "calm-pad", "room-air", "whoosh-soft")):
    d = tmp_path / "library"
    (d / "music").mkdir(parents=True)
    for name in names:
        shutil.copy(pack / f"{name}.flac", d / ("music" if name.endswith(("pulse", "pad")) else "") / f"{name}.flac")
    (d / "licence.json").write_text(json.dumps(CC0))
    return d


@settings(max_examples=20, deadline=None)
@given(st.floats(70, 160), st.floats(0.05, 0.5), st.integers(0, 3))
@example(121.0, 0.5, 0)  # accented bars: the raw tracker finds half the tempo
@example(123.0, 0.5, 0)  # the raw phase drifts 0.039 s; the refit grid does not
def test_the_tagger_finds_tempo_and_downbeat_of_an_accented_click_track(bpm, first, accent):
    row = lib.tag(clicks(bpm, 16.0, first, accent), SR)
    assert row["kind"] == "music" and abs(row["bpm"] - bpm) / bpm < 0.01
    bar = 4 * 60 / bpm
    off = (row["downbeat0"] - (first + accent * 60 / bpm)) % bar
    assert min(off, bar - off) < 0.03


def test_the_tagger_tells_kinds_apart_and_reads_a_clear_beat(pack):
    tags = {
        n: lib.tag(*sf.read(str(pack / f"{n}.flac"), dtype="float32", always_2d=True))
        for n in ("upbeat-pulse", "room-air", "pop-soft")
    }
    assert (tags["upbeat-pulse"]["kind"], tags["upbeat-pulse"]["mood"]) == ("music", "upbeat")
    assert abs(tags["upbeat-pulse"]["bpm"] - 112) < 1.5
    assert tags["room-air"]["kind"] == "ambience" and tags["pop-soft"]["kind"] == "sfx"


def test_a_tagged_folder_feeds_the_library_and_untagged_files_are_listed_and_refused(tmp_path, pack):
    d = folder(tmp_path, pack)
    res = lib.import_library(d)
    assert {f["file"] for f in res["untagged"]} == {"music/calm-pad.flac"}  # a pad has no beat: its mood stays blank
    assert {f["file"] for f in res["tagged"]} == {"music/upbeat-pulse.flac", "room-air.flac", "whoosh-soft.flac"}
    cat = {a.id: a for a in ss.scan(d, "library")}
    up = cat["upbeat-pulse"]
    assert up.licensed and up.kind == "music" and up.mood == "upbeat" and abs(up.bpm - 112) < 1.5
    assert up.record()["licence"] == "CC0-1.0" and cat["room-air"].kind == "ambience" and cat["whoosh-soft"].kind == "sfx"
    assert "fill its mood" in cat["calm-pad"].problem
    assert "calm-pad" not in {a.id for a in ss.catalogue(tmp_path / "nopack", d) if a.licensed}


def test_a_correction_wins_and_survives_a_reimport(tmp_path, pack):
    d = folder(tmp_path, pack)
    lib.import_library(d)
    table = (d / lib.TAGS).read_text()
    (d / lib.TAGS).write_text(table.replace("music/calm-pad.flac,music,", "music/calm-pad.flac,music,calm", 1))
    res = lib.import_library(d)
    assert [f["file"] for f in res["corrected"]] == ["music/calm-pad.flac"] and res["untagged"] == []
    row = lib.read_table(d)["music/calm-pad.flac"]
    assert row["mood"] == "calm" and row["by"] == "creator"
    pad = {a.id: a for a in ss.scan(d, "library")}["calm-pad"]
    assert pad.licensed and pad.mood == "calm"
    assert lib.import_library(d)["corrected"] == res["corrected"]  # a third import still keeps it


def test_unlicensed_files_are_listed_and_refused(tmp_path, pack):
    d = folder(tmp_path, pack)
    (d / "licence.json").unlink()
    (d / "music" / "licence.json").write_text(json.dumps(CC0 | {"licence": "CC-BY-NC-4.0", "terms": "x"}))
    res = lib.import_library(d)
    problems = {f["file"]: f["problem"] for f in res["unlicensed"]}
    assert problems["room-air.flac"] == "no licence file" and "non-commercial" in problems["music/upbeat-pulse.flac"]
    assert not any(a.licensed for a in ss.scan(d, "library"))


def test_a_file_licence_beats_the_folder_one_and_a_deeper_folder_beats_a_higher_one(tmp_path, pack):
    d = folder(tmp_path, pack)
    (d / "music" / "licence.json").write_text("{not json")
    (d / "whoosh-soft.licence.json").write_text(json.dumps(CC0 | {"licence": "CC-BY-NC-4.0"}))
    lib.import_library(d)
    cat = {a.id: a for a in ss.scan(d, "library")}
    assert "not valid JSON" in cat["upbeat-pulse"].problem and "non-commercial" in cat["whoosh-soft"].problem
    assert cat["room-air"].licensed


def test_a_library_without_a_table_keeps_the_per_file_rules(tmp_path, pack):
    d = tmp_path / "old"
    d.mkdir()
    shutil.copy(pack / "warm-keys.flac", d)
    (d / "warm-keys.licence.json").write_text(json.dumps(CC0 | {"mood": "warm", "bpm": 84}))
    (a,) = ss.scan(d, "library")
    assert a.licensed and a.mood == "warm" and a.bpm == 84


row_text = st.text(st.characters(blacklist_categories=("Cs", "Cc")), max_size=12).map(str.strip)


@settings(max_examples=100, deadline=None)
@given(st.lists(st.fixed_dictionaries({k: row_text for k in lib.COLUMNS}), max_size=6, unique_by=lambda r: r["file"]))
def test_the_table_round_trips(tmp_path_factory, rows):
    d = tmp_path_factory.mktemp("t")
    lib.write_table(d, rows)
    assert lib.read_table(d) == {r["file"]: r for r in rows}


def test_the_cli_lists_untagged_files(tmp_path, pack, capsys):
    d = folder(tmp_path, pack)
    assert main(["style", "audio", str(d)]) == 0
    out = capsys.readouterr().out
    assert "untagged: 1" in out and "music/calm-pad.flac: untagged: fill its mood" in out


@pytest.mark.parametrize("name", [lib.TAGS, lib.AUTO])
def test_interrupted_tag_write_preserves_file(tmp_path, pack, monkeypatch, name):
    from pathlib import Path

    d = folder(tmp_path, pack, ("whoosh-soft",))
    lib.import_library(d)
    original = (d / name).read_text()
    write = Path.write_text

    def interrupt(path, data, *args, **kwargs):
        if name in path.name:
            write(path, data[:1])
            raise OSError("interrupted")
        return write(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        lib.import_library(d)
    assert (d / name).read_text() == original


@pytest.mark.parametrize(
    "field,value", [("kind", "musci"), ("bpm", "120 bpm"), ("bpm", "0"), ("beat0", "nan"), ("downbeat0", "bad")]
)
def test_bad_tag_only_refuses_its_row(tmp_path, pack, field, value):
    d = folder(tmp_path, pack, ("upbeat-pulse", "whoosh-soft"))
    lib.import_library(d)
    rows = lib.read_table(d)
    rel = "music/upbeat-pulse.flac"
    rows[rel][field] = value
    lib.write_table(d, list(rows.values()))
    bad, good = ss.scan(d, "library")
    assert good.licensed and not bad.licensed and field in bad.problem
    result = lib.import_library(d)
    assert [r["file"] for r in result["untagged"]] == [rel]
    assert lib.read_table(d)[rel][field] == value


def test_duplicate_stems_use_library_relative_ids(tmp_path):
    names = ["a/song.wav", "a/song.flac", "b/song.wav"]
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.touch()
    assert {a.id for a in ss.scan(tmp_path, "library")} == set(names)
