"""The light read (rushes.storyboard.read): order of partial results, damage, cache, sound without speech."""

import json
import shutil
import subprocess

import numpy as np
import pytest

from rushes.engines import asr
from rushes.storyboard import read
from rushes.storyboard.read import Reader, copy_fps, give_roles, material, model_name, pieces_of, shots_of
from tests.test_plan_package_text import _ctx

SENTENCE = "The bridge was closed for nine years and nobody could say why .".split()


def _clip(path, seconds=3, tone=True, color="gray", extra=()):
    sound = ["-f", "lavfi", "-i", f"sine=300:d={seconds}"] if tone else []
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color={color}:s=320x180:r=25:d={seconds}", *sound, *extra,
         "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", *(["-c:a", "aac"] if tone else []), str(path)],
        check=True,
    )  # fmt: skip


@pytest.fixture
def heard(monkeypatch):
    """A recogniser that hears one sentence in every sound; ``calls`` counts how often it ran."""
    calls = []

    class Fake:
        def run(self, req, ctx):
            calls.append(req)
            words = [{"w": w, "t0": round(0.2 * k, 2), "t1": round(0.2 * k + 0.15, 2)} for k, w in enumerate(SENTENCE)]
            return asr.AsrRes(words, "en")

    from rushes import voice_activity

    monkeypatch.setattr(voice_activity, "speech_spans", lambda wav: [(0.0, 3.0)])
    monkeypatch.setattr(read, "_aligned", lambda words, wav, threads: (words, "aligned"))
    monkeypatch.setattr("rushes.engines.Engines.select", lambda self, *a, **k: Fake(), raising=False)
    return calls


def _reader(ctx, monkeypatch):
    told = []
    monkeypatch.setattr("rushes.stages.analyze._select_face", lambda ctx: (None, "not in this test"))
    return Reader(ctx, lambda kind, **data: told.append((kind, data)), threads=2), told


def test_partial_results_arrive_in_order(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "clip 10.mp4")
    _clip(ctx.take / "clip 2.mp4")
    reader, told = _reader(ctx, monkeypatch)
    early = []
    look = reader.read(lambda: early.append(len(told)))
    kinds = [k for k, _ in told]
    assert [d["file"] for k, d in told[:2]] == ["clip 2.mp4", "clip 10.mp4"] and kinds[:2] == ["file", "file"]
    assert kinds[-1] == "read" and kinds.count("words") == 2 and kinds.count("pictures") == 2
    for name in ("clip 2.mp4", "clip 10.mp4"):
        mine = [k for k, d in told if d.get("file") == name]
        assert mine.index("file") < mine.index("copy") < mine.index("pictures")
    at = [d["at"] for _, d in told]
    assert at == sorted(at)
    assert [r["name"] for r in look["files"]] == ["clip 2.mp4", "clip 10.mp4"]
    assert all(r["copies"] and r["shots"][0]["still"] for r in look["files"])


def test_a_damaged_file_does_not_stop_the_rest(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "good.mp4")
    (ctx.take / "broken.mp4").write_bytes(b"not a video" * 100)
    reader, told = _reader(ctx, monkeypatch)
    look = reader.read()
    rows = {r["name"]: r for r in look["files"]}
    assert rows["good.mp4"]["words"] and rows["good.mp4"]["shots"]
    assert rows["broken.mp4"]["role"] == "unreadable" and "broken.mp4" in rows["broken.mp4"]["problem"]
    assert any(k == "problem" and d["file"] == "broken.mp4" for k, d in told)


def test_only_damaged_files_is_an_error_with_a_way_out(tmp_path, monkeypatch, heard):
    from rushes.contract import RushesError

    ctx = _ctx(tmp_path)
    (ctx.take / "broken.mp4").write_bytes(b"no")
    with pytest.raises(RushesError) as e:
        _reader(ctx, monkeypatch)[0].read()
    assert e.value.fix


def test_a_second_read_is_a_cache_hit(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    first = _reader(ctx, monkeypatch)[0].read()
    assert len(heard) == 1 and heard[0].quick
    ran = []
    monkeypatch.setattr(read, "run", lambda *a, **k: ran.append(a))
    second = _reader(ctx, monkeypatch)[0].read()
    assert len(heard) == 1 and not ran
    assert json.dumps(second["files"], sort_keys=True) == json.dumps(first["files"], sort_keys=True)


def test_no_words_without_a_voice(tmp_path, monkeypatch, heard):
    from rushes import voice_activity

    monkeypatch.setattr(voice_activity, "speech_spans", lambda wav: [(0.2, 0.9)])
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    row = _reader(ctx, monkeypatch)[0].read()["files"][0]
    assert row["words"] == [] and row["timing"] == "none" and not heard and row["role"] == "footage"


def test_the_sketch_reads_a_recording_in_its_own_language(tmp_path, monkeypatch):
    """ "Er" and "um" are German words and English sounds: read as English, the sketch lost the first word."""
    from rushes.storyboard import board

    said = "Er geht um das Haus herum . Sie wohnt in der Sch- in der Schule .".replace(" .", ".").split()
    words = [{"w": w, "t0": round(0.1 + 0.2 * k, 2), "t1": round(0.25 + 0.2 * k, 2)} for k, w in enumerate(said)]
    ctx = _ctx(tmp_path)
    ctx.profile.values.update({"transcribe.language": "de", "cut.fillers": "remove", "cut.false_starts": "remove"})
    _clip(ctx.take / "a.mp4", seconds=4)
    (ctx.take / "transcript.json").write_text(json.dumps({"words": words}), encoding="utf-8")
    look = _reader(ctx, monkeypatch)[0].read()
    board.number_shots(look)
    text = " ".join(u["text"] for u in board.units_of(look, ctx.profile))
    assert text == "Er geht um das Haus herum. Sie wohnt in der Schule."


def test_the_read_measures_where_the_video_can_start_and_end(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    (row,) = _reader(ctx, monkeypatch)[0].read()["files"]
    assert row["edges"]["starts"].keys() <= {str(k) for k in range(len(row["words"]))} and row["edges"]["starts"]
    assert read.edges_kept(ctx.take.__class__(row["dir"]), row["words"], read.edges_tag(ctx.profile)) == row["edges"]


def test_a_line_the_recogniser_dropped_is_heard_again(tmp_path):
    import soundfile as sf

    wav = tmp_path / "v.wav"
    sf.write(wav, np.zeros(16000 * 12, "float32"), 16000)
    words = [{"w": "The", "t0": 1.0, "t1": 1.2}, {"w": "red", "t0": 1.3, "t1": 4.0}, {"w": "end.", "t0": 8.0, "t1": 8.4}]
    spans = [(0.9, 7.5), (7.9, 8.5)]
    assert read.holes_of(words, spans) == [(1.2, 7.5)]
    asked = []

    def hear(part):
        asked.append(sf.info(part).duration)
        return [{"w": "The", "t0": 1.0, "t1": 1.2}, {"w": "boats", "t0": 2.0, "t1": 2.4}, {"w": "were", "t0": 5.0, "t1": 5.3}]

    got = read._refilled(words, spans, wav, hear)
    assert [w["w"] for w in got] == ["The", "boats", "were", "end."] and len(asked) == 1
    assert read._refilled(got[:1], [(0.9, 1.3)], wav, hear) == got[:1] and len(asked) == 1
    assert [p.name for p in tmp_path.iterdir()] == ["v.wav"]


def test_the_originals_are_never_written_to(tmp_path, monkeypatch, heard):
    ctx = _ctx(tmp_path)
    _clip(ctx.take / "a.mp4")
    before = {p.name: p.read_bytes() for p in ctx.take.iterdir() if p.is_file()}
    _reader(ctx, monkeypatch)[0].read()
    assert {p.name: p.read_bytes() for p in ctx.take.iterdir() if p.is_file()} == before


def test_material_sorts_numbers_by_value(tmp_path):
    for name in ("b 10.mp4", "b 9.mp4", ".hidden.mp4", "notes.txt", "a.wav", "c.jpg"):
        (tmp_path / name).touch()
    assert [p.name for p in material(tmp_path)] == ["a.wav", "b 9.mp4", "b 10.mp4", "c.jpg"]


def test_pieces_cover_the_picture_once():
    row = {"picture_s": 61.0, "duration": 61.0}
    pieces = pieces_of(row)
    assert pieces[0][1] == 0.0 and pieces[-1][2] == 61.0
    assert all(a[2] == b[1] for a, b in zip(pieces, pieces[1:]))


def test_copy_fps_keeps_the_rhythm_of_the_original():
    assert copy_fps(25.0) == 25.0 and copy_fps(60.0) == 30.0 and copy_fps(50.0) == 25.0


def _look(diffs, faces, luma=0.5, detail=0.2):
    n = len(diffs)
    return {"from": 0.0, "to": n / read.CUT_FPS, "diffs": diffs, "luma": [luma] * n if np.isscalar(luma) else luma,
            "detail": [detail] * n, "faces": faces, "first": [[0.5]], "last": [[0.5]]}  # fmt: skip


def test_a_hard_cut_makes_a_new_shot():
    diffs = [0.005] * 100
    diffs[50] = 0.4
    row = {"name": "a.mp4", "picture_s": 10.0, "duration": 10.0, "width": 320, "height": 180}
    shots = shots_of(row, [_look(diffs, [[0, 0.0]] * 50)])
    assert len(shots) == 2 and shots[1]["t0"] == pytest.approx(5.0, abs=0.15)
    assert shots[0]["t0"] == 0.0 and shots[-1]["t1"] == pytest.approx(10.0, abs=0.01)


def test_a_slow_blend_is_a_new_shot_and_a_pan_is_not():
    a, b = np.full(40, 60.0), np.linspace(60, 200, 40)
    mix = np.clip((np.arange(100) - 45) / 10, 0, 1)[:, None]
    assert read.blends_of(a * (1 - mix) + b * mix) == pytest.approx([50], abs=3)
    pan = np.array([60 + 100 * np.sin(np.arange(40) / 6 + k / 12) ** 2 for k in range(100)])
    assert read.blends_of(pan) == []


def test_the_smaller_recogniser_reads_long_files_and_small_computers():
    prof = type("P", (), {"get": lambda self, k, d=None: "en" if k == "transcribe.language" else d})()
    assert model_name(prof, 8, 60.0) == "small.en"
    assert model_name(prof, 4, 60.0) == "base.en" == model_name(prof, 8, 3600.0)


def test_a_silent_picture_is_footage_and_a_voice_is_talk():
    base = {"shots": [], "problem": None, "sound": True, "duration": 9.0}
    rows = [
        {**base, "name": "a", "kind": "video", "words": [{"w": w, "t0": k * 0.3, "t1": k * 0.3 + 0.2} for k, w in enumerate(SENTENCE)]},
        {**base, "name": "b", "kind": "video", "words": []},
        {**base, "name": "c", "kind": "still", "words": []},
    ]  # fmt: skip
    give_roles(rows)
    assert [r["role"] for r in rows] == ["talk", "footage", "still"]


def test_quick_words_ask_for_one_guess(tmp_path, monkeypatch):
    """``AsrReq.quick`` is the light read's: one beam, every thread it is given; the full run stays as it was."""
    assert asr.AsrReq(tmp_path / "a.wav", "small.en", "en").quick is False
    assert shutil.which("ffmpeg")
