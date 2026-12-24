"""Layer-1 contracts of the audio family (DESIGN 8.3): the deep-filter, ffmpeg-normalize and ffmpeg voice-chain
command lines are the ones components/registry.yaml states."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from rushes import contracts
from rushes.artifacts import write_artifact
from rushes.audio import chain as voice_chain
from rushes.stages import audio as audio_stage

DEEP = contracts.invocation("deepfilternet3")
NORM = contracts.invocation("ffmpeg-normalize")
FF = contracts.invocation("ffmpeg-voice-chain")
SR = 48000
LOUDNORM = {"input_i": "-20.1", "input_tp": "-3.2", "input_lra": "4.0", "input_thresh": "-30.5", "target_offset": "0.3"}


def parse_chain(chain: str) -> list[dict]:
    """``a=k=v:k=v,b=x`` -> ``[{a: {k: v}}, {b: {"": x}}]``: the filters in order, each with its options."""
    out = []
    for f in chain.split(","):
        name, _, args = f.partition("=")
        out.append({name: dict(a.split("=", 1) if "=" in a else ("", a) for a in args.split(":")) if args else {}})
    return out


def filled_chain(want: list[dict], **values) -> list[dict]:
    return [{name: contracts.filled(opts, **values)} for f in want for name, opts in f.items()]


def chain_mismatches(chain: str, want: list[dict]) -> list[str]:
    got = parse_chain(chain)
    names, wanted = [next(iter(f)) for f in got], [next(iter(f)) for f in want]
    if names != wanted:
        return [f"filters: {names} (contract: {wanted})"]
    out = []
    for g, w, name in zip(got, want, names, strict=True):
        out += [f"{name} {m}" for m in contracts.kwarg_mismatches(g[name], w[name])]
        out += [f"{name} {k}: not in the contract" for k in g[name].keys() - w[name].keys()]
    return out


def assert_every_option_matters(chain: str, want: list[dict]) -> None:
    """Drop, then change, each option of each filter (and drop each filter): the check must catch every one."""
    parts = chain.split(",")
    for i, part in enumerate(parts):
        assert chain_mismatches(",".join(parts[:i] + parts[i + 1 :]), want), f"dropping {part} passed"
        name, _, args = part.partition("=")
        opts = args.split(":")
        for j, opt in enumerate(opts):
            for new in (opts[:j] + opts[j + 1 :], [*opts[:j], opt + "9", *opts[j + 1 :]]):
                mutated = f"{name}={':'.join(new)}" if new else name
                assert chain_mismatches(",".join([*parts[:i], mutated, *parts[i + 1 :]]), want), f"{part} -> {mutated}"


def assert_every_flag_matters(argv: list[str], want: dict) -> None:
    for flag, v in want.items():
        if v is False:
            assert contracts.argv_mismatches([*argv, flag], want), f"adding {flag} passed"
            continue
        i = argv.index(flag)
        assert contracts.argv_mismatches(argv[:i] + argv[i + (1 if v is True else 2) :], want), f"dropping {flag} passed"
        if v is not True:
            assert contracts.argv_mismatches([*argv[: i + 1], "zz", *argv[i + 2 :]], want), f"changing {flag} passed"


def _write(path: str | Path, seconds: float = 2.0) -> None:
    t = np.arange(int(SR * seconds)) / SR
    sf.write(str(path), (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), SR, subtype="FLOAT")


@pytest.fixture
def stage(ctx_factory, monkeypatch):
    """Runs the audio stage (simple chain) with recorders in place of every outside program; returns
    run_stage(deep_filter=..., normalize=..., miss=...) -> (ctx, list of command lines)."""

    def run_stage(deep_filter: bool = False, normalize: bool = False, miss: float = 0.0):
        values = {
            "audio.chain": "simple",
            "audio.target_lufs": -16.0,
            "audio.true_peak": -1.5,
            "audio.highpass": 70.0,
            "audio.denoise": "deepfilternet" if deep_filter else "afftdn",
            "audio.deess": True,
            "audio.compress": True,
            "audio.music": "",
            "audio.music_duck_db": 18.0,
            "cut.fade_ms": 30,
            "qa.warn_only": ["integrated", "true_peak", "crest", "limiter", "pause_floor", "no_clipping"],
        }
        ctx = ctx_factory(**values)
        ctx.work.mkdir(parents=True, exist_ok=True)
        _write(ctx.w("voice.wav"))
        piece = {"rush": "main", "src0": 0.0, "src1": 2.0, "out0": 0.0, "out1": 2.0, "f0": 0, "f1": 60, "sids": [0]}
        edl = {"engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "take.mp4", "pieces": [piece], "runtime": 2.0}
        edl |= {"source_duration": 2.0, "cut_sentences": [], "kept_sentences": [0], "chapters": [], "reject": []}
        write_artifact(ctx.w("edl.json"), "edl", edl | {"warnings": []})

        seen: list[list[str]] = []

        def fake_run(cmd, **kw):
            argv = [str(c) for c in cmd]
            seen.append(argv)
            if argv[0] == "deep-filter":
                shutil.copy(argv[-1], Path(argv[argv.index("-o") + 1]) / Path(argv[-1]).name)
            elif argv[0] == "ffmpeg-normalize":
                _write(argv[argv.index("-o") + 1])
            else:
                _write(argv[-1])

        def fake_stderr(cmd):
            seen.append([str(c) for c in cmd])
            return "[Parsed_loudnorm]\n" + json.dumps(LOUDNORM)

        measured = iter([-20.0, -16.0 - miss])  # the take, then the first mix

        def fake_measure(path, words=None, loud=None):
            level = next(measured, -16.0)
            return {"I": level, "TP": -3.0, "floor": -40.0, "floor_pause": -40.0, "clipped": 0, "crest": 15.0}

        monkeypatch.setattr(audio_stage, "run", fake_run)
        monkeypatch.setattr(audio_stage, "stderr_of", fake_stderr)
        monkeypatch.setattr(audio_stage, "measure", fake_measure)
        monkeypatch.setattr(audio_stage, "find_deep_filter", lambda: "deep-filter" if deep_filter else None)
        monkeypatch.setattr(audio_stage, "which", lambda name: name if normalize else None)
        monkeypatch.setattr(audio_stage, "_program_version", lambda program: "test")
        audio_stage.audio(ctx)
        return ctx, seen

    return run_stage


def _of(seen: list[list[str]], program: str) -> list[str]:
    (argv,) = [a for a in seen if a[0] == program]
    return argv


def _filtered(seen: list[list[str]], name: str) -> list[str]:
    """The one command line whose -af chain uses the filter ``name``."""
    (argv,) = [a for a in seen if "-af" in a and f"{name}=" in a[a.index("-af") + 1]]
    return argv


# ffmpeg voice chain


def test_the_simple_chain_honours_the_contract(stage):
    _ctx, seen = stage(normalize=True)
    argv = _filtered(seen, "deesser")
    chain, want = argv[argv.index("-af") + 1], filled_chain(FF["chain"], highpass=70.0)
    assert chain_mismatches(chain, want) == []
    assert contracts.argv_mismatches(argv, FF["codec"]) == []
    assert_every_option_matters(chain, want)
    assert_every_flag_matters(argv, FF["codec"])


def test_the_two_pass_loudness_honours_the_contract(stage):
    _ctx, seen = stage()
    values = {"target": -16.0, "tp": -1.5, "i": "-20.1", "mtp": "-3.2", "lra": "4.0", "thresh": "-30.5", "offset": "0.3"}
    measure, apply = [a for a in seen if "-af" in a and "loudnorm=" in a[a.index("-af") + 1]]
    for argv, key in ((measure, "loudness_measure"), (apply, "loudness_apply")):
        chain, want = argv[argv.index("-af") + 1], filled_chain(FF[key], **values)
        assert chain_mismatches(chain, want) == []
        assert_every_option_matters(chain, want)
    assert measure[-3:] == ["-f", "null", "-"]  # the first pass writes nothing
    assert contracts.argv_mismatches(apply, FF["codec"]) == []


def test_the_trim_limiter_honours_the_contract(stage):
    _ctx, seen = stage(miss=2.0)
    argv = _filtered(seen, "alimiter")
    chain = argv[argv.index("-af") + 1]
    want = filled_chain(FF["trim"], gain="2.00", limit=f"{10 ** ((-1.5 - 0.3) / 20):.4f}")
    assert chain_mismatches(chain, want) == []
    assert_every_option_matters(chain, want)


@pytest.fixture
def denoise(monkeypatch, tmp_path):
    """Runs the voice chain's denoise step with a recorder in place of the program; returns run(engine) -> argv."""
    seen: list[list[str]] = []

    def fake_run(cmd, **kw):
        argv = [str(c) for c in cmd]
        seen.append(argv)
        assert kw["check"]  # a failed denoiser must stop the stage
        if argv[0] == "deep-filter":
            shutil.copy(argv[-1], Path(argv[argv.index("-o") + 1]) / Path(argv[-1]).name)
        else:
            shutil.copy(argv[argv.index("-i") + 1], argv[-1])

    monkeypatch.setattr(voice_chain.subprocess, "run", fake_run)
    monkeypatch.setattr(voice_chain, "find_deep_filter", lambda: "deep-filter")

    def run(engine: str) -> list[str]:
        x = (0.1 * np.sin(np.arange(SR) * 0.03)).astype(np.float32)
        voice_chain.denoise(x, SR, -50.0, engine, tmp_path)  # -50 dBFS room tone: 12 dB over the threshold + 8
        return seen[-1]

    return run


def test_the_voice_chain_afftdn_honours_the_contract(denoise):
    argv = denoise("afftdn")
    chain, want = argv[argv.index("-af") + 1], filled_chain(FF["voice_denoise"], cap=12, nf=-44)
    assert chain_mismatches(chain, want) == []
    assert contracts.argv_mismatches(argv, FF["codec"]) == []
    assert_every_option_matters(chain, want)


# DeepFilterNet


def test_deep_filter_in_the_voice_chain_honours_the_contract(denoise, tmp_path):
    argv = denoise("deepfilternet")
    want = contracts.filled(DEEP["argv"], cap=12, out=tmp_path / "denoise" / "df")
    assert contracts.argv_mismatches(argv, want) == [] and argv[-1].endswith("pre.wav")
    assert_every_flag_matters(argv, want)


def test_deep_filter_in_the_simple_chain_honours_the_contract(stage):
    ctx, seen = stage(deep_filter=True, normalize=True)
    argv = _of(seen, "deep-filter")
    want = contracts.filled(DEEP["simple"], out=ctx.w("df"))
    assert contracts.argv_mismatches(argv, want) == [] and argv[-1] == str(ctx.w("voice_edit.wav"))
    assert_every_flag_matters(argv, want)


# ffmpeg-normalize


def test_ffmpeg_normalize_honours_the_contract(stage):
    ctx, seen = stage(normalize=True)
    argv = _of(seen, "ffmpeg-normalize")
    want = contracts.filled(NORM["argv"], target=-16.0, tp=-1.5)
    assert contracts.argv_mismatches(argv, want) == []
    assert argv[1] == str(ctx.w("voice_clean.wav")) and argv[argv.index("-o") + 1] == str(ctx.w("mix.wav"))
    assert_every_flag_matters(argv, want)
