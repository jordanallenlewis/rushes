"""The audiotag port and its CED-Base engine; sound classes into kind and mood (rushes style audio, #535)."""

import shutil
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from hypothesis import given, settings
from hypothesis import strategies as st

from rushes.audio import library as lib
from rushes.audio import soundpack
from rushes.cli import main
from rushes.engines import audiotag as at
from rushes.engines.ports import EngineError
from rushes.engines.testing import engine_contract

# Top classes CED-Base gave the procedural starter pack (rushes.audio.soundpack v1), rounded.
PACK_CLASSES = {
    "calm-pad": {"Music": 0.72, "Keyboard (musical)": 0.2, "Synthesizer": 0.18, "Ambient music": 0.17, "Piano": 0.15},
    "room-air": {"Pink noise": 0.6, "Waterfall": 0.33, "Stream": 0.11, "White noise": 0.07, "Outside": 0.05},
    "pop-soft": {"Plop": 0.86, "Sound effect": 0.18, "Music": 0.03, "Silence": 0.03},
    "upbeat-pulse": {"Music": 0.78, "Synthesizer": 0.12, "Electronic organ": 0.1, "New-age music": 0.09},
}
LABELS = ["Music", "Inside", "Inside", "Sound effect", "Ambient music"]


class FakeSession:
    """Scores from the waveform's level, so windows matter: class i scores mean(|x|) * (i + 1) / 10."""

    def get_inputs(self):
        return [type("I", (), {"name": "waveform"})()]

    def run(self, _out, feed):
        x = feed["waveform"]
        assert x.dtype == np.float32 and x.shape[0] == 1
        return [np.array([[float(np.abs(x).mean()) * (i + 1) / 10 for i in range(len(LABELS))]], np.float32)]


@pytest.fixture
def fake_model(monkeypatch, tmp_path):
    monkeypatch.setattr(at, "_ort_present", lambda: True)
    monkeypatch.setattr(at, "_model", lambda: tmp_path)
    monkeypatch.setattr(at, "_session", lambda folder, backend: (FakeSession(), LABELS))


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    return soundpack.materialise(tmp_path_factory.mktemp("sound"))


def test_the_engine_meets_the_contract(fake_model, tmp_path):
    sf.write(str(tmp_path / "a.wav"), np.full(44100 * 3, 0.5, np.float32), 44100)
    engine_contract(at.ced_base, at.AudiotagReq(tmp_path / "a.wav"))
    res = at.ced_base(at.AudiotagReq(tmp_path / "a.wav"), type("C", (), {"backend": "cpu"})())
    assert list(res.classes) == ["Ambient music", "Sound effect", "Inside", "Music"]  # the duplicate label once, best
    assert res.classes["Inside"] == pytest.approx(0.15, abs=1e-3)  # 0.5 * 3 / 10, not the second "Inside" (0.1)


def test_an_unreadable_file_is_bad_input_and_no_runtime_is_unavailable(fake_model, tmp_path, monkeypatch):
    (tmp_path / "x.wav").write_text("not audio")
    with pytest.raises(EngineError) as e:
        at.ced_base(at.AudiotagReq(tmp_path / "x.wav"), type("C", (), {"backend": "cpu"})())
    assert e.value.kind == "bad_input"
    monkeypatch.setattr(at, "_ort_present", lambda: False)
    with pytest.raises(EngineError) as e:
        at.ced_base(at.AudiotagReq(tmp_path / "x.wav"), type("C", (), {"backend": "cpu"})())
    assert e.value.kind == "unavailable" and "rushes[audiotag]" in e.value.fix


@settings(max_examples=60, deadline=None)
@given(st.integers(at.SR, 3 * at.WINDOW + at.SR - 1), st.floats(0.01, 1.0))
def test_scores_average_the_windows_and_drop_a_short_tail(n, level):
    x = np.full(n, level, np.float32)
    tail = n % at.WINDOW
    x[n - tail :] = 0.0  # a silent tail: if it counted it would lower the mean
    got = at.scores(x, lambda b: FakeSession().run(None, {"waveform": b})[0], LABELS)
    full = n // at.WINDOW
    wins = full + (1 if tail >= at.SR else 0)
    want = level * full / wins if full else 0.0
    assert got["Ambient music"] == pytest.approx(round(want * 0.5, 4), abs=2e-4)


def test_mono16k_resamples_and_pads(tmp_path):
    sf.write(str(tmp_path / "s.wav"), np.zeros((4410, 2), np.float32), 44100)
    assert len(at.mono16k(tmp_path / "s.wav")) == at.SR


def test_pack_classes_give_kind_and_mood():
    got = {k: lib.from_classes(v) for k, v in PACK_CLASSES.items()}
    assert {k: g["kind"] for k, g in got.items()} == {
        "calm-pad": "music",
        "room-air": "ambience",
        "pop-soft": "sfx",
        "upbeat-pulse": "music",
    }
    assert got["calm-pad"]["mood"] == "calm" and got["calm-pad"]["mood_conf"] >= lib.MIN_CONF
    assert got["upbeat-pulse"]["mood_conf"] < lib.MIN_CONF  # 0.09 new-age is too faint to name a mood


label = st.sampled_from(sorted({c for v in (*lib.KIND_CLASSES.values(), *lib.MOOD_CLASSES.values()) for c in v} | {"Speech"}))


@settings(max_examples=200, deadline=None)
@given(st.dictionaries(label, st.floats(0, 1), max_size=8))
def test_class_votes_are_bounded_and_pick_the_strongest_kind(classes):
    c = lib.from_classes(classes)
    assert 0 <= c["kind_conf"] <= 1 and 0 <= c["mood_conf"] <= 1
    score = lambda k: max(
        [v for n, v in classes.items() if n in lib.KIND_CLASSES[k] or (k == "music" and "music" in n.lower())] or [0]
    )  # noqa: E731
    assert score(c["kind"]) == max(score(k) for k in lib.KIND_CLASSES)


def test_classes_give_a_beatless_pad_its_mood_and_fill_the_table(pack, tmp_path):
    y, sr = sf.read(str(pack / "calm-pad.flac"), dtype="float32", always_2d=True)
    assert lib.tag(y, sr)["mood"] == ""  # DSP alone: no beat, no mood
    row = lib.tag(y, sr, PACK_CLASSES["calm-pad"])
    assert (row["kind"], row["mood"]) == ("music", "calm") and row["classes"].startswith("Music 0.72; ")
    short = lib.tag(y[: 5 * sr], sr)  # five seconds: by length alone a sound effect
    assert short["kind"] == "sfx"
    assert lib.tag(y[: 5 * sr], sr, PACK_CLASSES["calm-pad"])["kind"] == "music"  # the confident class vote wins
    d = tmp_path / "lib"
    d.mkdir()
    shutil.copy(pack / "calm-pad.flac", d)
    (d / "licence.json").write_text('{"licence": "CC0-1.0", "source": "project-made"}')
    res = lib.import_library(d, classify=lambda p: PACK_CLASSES[Path(p).stem])
    assert [f["file"] for f in res["tagged"]] == ["calm-pad.flac"] and res["untagged"] == []


def test_the_cli_falls_back_to_dsp_when_the_model_is_missing(pack, tmp_path, monkeypatch, capsys):
    def missing():
        raise EngineError("unavailable", "model ced-base-onnx is not downloaded", fix="rushes models fetch ced-base-onnx")

    monkeypatch.setattr(at, "_ort_present", lambda: True)
    monkeypatch.setattr(at, "_model", missing)
    d = tmp_path / "lib"
    d.mkdir()
    shutil.copy(pack / "calm-pad.flac", d)
    (d / "licence.json").write_text('{"licence": "CC0-1.0", "source": "project-made"}')
    assert main(["style", "audio", str(d)]) == 0
    out = capsys.readouterr().out
    assert "untagged: 1" in out and "CLASSES: none (model ced-base-onnx is not downloaded; fix: rushes models fetch" in out


@pytest.mark.slow
def test_the_real_model_tells_room_tone_from_music(pack):
    pytest.importorskip("onnxruntime")
    try:
        at._model()
    except EngineError:
        pytest.skip("ced-base-onnx is not downloaded (rushes models fetch ced-base-onnx)")
    sess, labels = at._session(str(at._model()), "cpu")
    run = lambda b: sess.run(None, {sess.get_inputs()[0].name: b})[0]  # noqa: E731
    kinds = {
        n: lib.from_classes(at.scores(at.mono16k(pack / f"{n}.flac"), run, labels))["kind"]
        for n in ("room-air", "calm-pad", "pop-soft")
    }
    assert kinds == {"room-air": "ambience", "calm-pad": "music", "pop-soft": "sfx"}


def test_style_audio_ignores_take_edits(tmp_path):
    (tmp_path / "edits.json").write_text("{")
    assert main(["style", "audio", str(tmp_path)]) == 0


@pytest.mark.parametrize("failure", ["session", "run"])
def test_runtime_failure_falls_back_to_dsp(fake_model, tmp_path, monkeypatch, capsys, failure):
    def fail(*args):
        raise RuntimeError("provider failed")

    if failure == "session":
        monkeypatch.setattr(at, "_session", fail)
    else:
        monkeypatch.setattr(FakeSession, "run", fail)
    sf.write(tmp_path / "short.wav", np.zeros(at.SR), at.SR)
    assert main(["style", "audio", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "provider failed" in out and "DSP tags only" in out
    assert lib.read_table(tmp_path)["short.wav"]["kind"] == "sfx"
