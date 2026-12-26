"""A narration has one speaker, or it stops and says why (``rushes voiceover``, ``rushes.generate.voice``)."""

from __future__ import annotations

import json
import sys

import numpy as np
import pytest
import soundfile as sf

from rushes import generate
from rushes import voiceover as V
from rushes.generate import providers as GP
from tests.conftest import has_ffmpeg
from tests.test_voiceover import _recording

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")
SCRIPT = "0:00 First line.\n0:02 Second line.\n"


class Speaker(GP.Provider):
    """Speaks with a tone of its own; ``mute`` are the words it breaks on."""

    kind, capabilities, limits = GP.ProviderKind.LOCAL, frozenset({GP.Capability.VOICE}), GP.Limits()

    def __init__(self, name, hz, rank=10_000):
        self.name, self.hz, self.quality_rank = name, hz, rank
        self.mute, self.there, self.model, self.ver, self.spoken = "", True, "m", "1", []

    def available(self, settings=None):
        return self.there

    def generate(self, request):
        if self.mute and self.mute in request.prompt:
            raise RuntimeError("HTTP 500")
        self.spoken.append(request.prompt)
        hz = {"male": 110, "female": 440}.get(request.options.get("voice"), self.hz)
        t = np.arange(24000) / 24000
        sf.write(str(request.output), (0.3 * np.sin(2 * np.pi * hz * t)).astype(np.float32), 24000)
        return GP.Generated(request.output, model=self.model, version=self.ver)


@pytest.fixture
def one():
    made = GP.register(Speaker("one", 220), replace=True)
    yield made
    GP.unregister(made.id)


@pytest.fixture
def two():
    made = GP.register(Speaker("two", 330, 9_000), replace=True)
    yield made
    GP.unregister(made.id)


@pytest.fixture
def say(tmp_path):
    _recording(tmp_path / "rec.mp4", 4.0)

    def build(voice="", script=SCRIPT, **settings):
        ctx = {"generate": {"enabled": True, **settings}}
        return V.build(
            tmp_path / "rec.mp4", script, tmp_path / "take", ctx=ctx, voice_description=voice, cache_dir=tmp_path / "cache"
        )

    return build


def tones(folder, doc):
    y, sr = sf.read(str(folder / "narration.wav"))
    out = []
    for row in doc["lines"]:
        part = y[round(row["t0"] * sr) : round(row["t1"] * sr)]
        out.append(round(float(np.argmax(np.abs(np.fft.rfft(part))) * sr / len(part)) / 10) * 10)
    return out


@pytest.mark.parametrize("gone", ["breaks", "away"])
def test_an_older_line_in_another_voice_never_stands_in(say, one, tmp_path, gone):
    say("male")
    one.mute, one.there = "Second", gone == "breaks"
    with pytest.raises(RuntimeError, match="no voice provider could speak") as stop:
        say("female")
    assert ("HTTP 500" if gone == "breaks" else "local:one") in str(stop.value)
    one.mute, one.there = "", True
    assert tones(tmp_path / "take", say("female")) == [440, 440]


def test_a_single_voice_line_never_stands_in(one, tmp_path):
    ctx = {"generate": {"enabled": True}}
    assert generate.voice("Hello.", voice_description="male", ctx=ctx, cache_dir=tmp_path).path
    one.there = False
    for _ in range(3):
        got = generate.voice("Hello.", voice_description="female", ctx=ctx, cache_dir=tmp_path)
        assert got.path is None and not got.stand_in
    assert generate.voice("Hello.", voice_description="male", ctx=ctx, cache_dir=tmp_path).cached


def test_when_the_first_service_breaks_the_next_one_speaks_every_line(say, one, two, tmp_path):
    one.mute = "Second"
    doc = say()
    assert tones(tmp_path / "take", doc) == [330, 330]
    assert {r["provider"] for r in doc["lines"]} == {two.id}
    assert "local:one" in doc["notices"][0] and "Second line." in doc["notices"][0]
    two.mute = "First"
    with pytest.raises(RuntimeError, match="local:one.*local:two"):
        say(script=SCRIPT + "0:03 First and new.\n")


@pytest.mark.parametrize("what", ["model", "ver"])
def test_a_new_model_or_version_of_the_service_speaks_the_older_lines_again(say, one, what):
    say(script="0:00 First line.\n")
    setattr(one, what, "m2")
    say()
    assert one.spoken == ["First line.", "Second line.", "First line."]
    one.spoken.clear()
    say()
    assert not one.spoken  # and only once


@pytest.mark.parametrize("what", ["program", "variable", "model"])
def test_a_program_that_changed_behind_its_command_speaks_every_line_again(say, tmp_path, monkeypatch, what):
    program = tmp_path / "speak.py"
    text = (
        "import os, sys, numpy as np, soundfile as sf\n"
        "hz = float(os.environ.get('MY_VOICE') or open(sys.argv[3].split('=')[1]).read())\n"
        "sf.write(sys.argv[1], 0.3 * np.sin(2 * np.pi * hz * np.arange(24000) / 24000), 24000)\n"
    )
    program.write_text(text)
    model = tmp_path / "voice.model"
    model.write_text("440")
    command = [sys.executable, str(program), "{output}", "{text}", f"--model={model}"]
    table = {"capability": "voice", "command": command, "env": ["MY_VOICE"]}
    settings = {"provider": "cli:mine", "providers": {"cli:mine": table}}
    try:
        say(script="0:00 First line.\n", **settings)
        if what == "program":
            program.write_text(text.replace("hz = ", "hz = 110 or "))
        elif what == "model":
            model.write_text("110.0")
        else:
            monkeypatch.setenv("MY_VOICE", "110")
        assert tones(tmp_path / "take", say(**settings)) == [110, 110]
        program.unlink()  # every line is there, in one voice: nobody has to speak
        assert tones(tmp_path / "take", say(**settings)) == [110, 110]
    finally:
        GP.unregister("cli:mine")


def test_older_lines_that_cannot_be_spoken_again_stop_the_narration(say, one):
    say(script="0:00 First line.\n")
    one.model, one.mute = "m2", "First"
    with pytest.raises(RuntimeError, match="another voice"):
        say()


def test_a_service_that_never_speaks_twice_with_one_voice_stops(say, one):
    real = one.generate

    def other(request):
        one.model += "x"
        return real(request)

    one.generate = other
    with pytest.raises(RuntimeError, match="more than one voice"):
        say()


def test_another_command_is_another_voice(say, tmp_path):
    """The voice can be a word of the command: that a line was spoken before says nothing then."""
    program = tmp_path / "speak.py"
    program.write_text(
        "import sys, numpy as np, soundfile as sf\n"
        "hz, out, text = float(sys.argv[1]), sys.argv[2], sys.argv[3]\n"
        "if 'Second' in text and hz == 110: sys.exit(3)\n"
        "sf.write(out, 0.3 * np.sin(2 * np.pi * hz * np.arange(24000) / 24000), 24000)\n"
    )

    def table(hz):
        command = [sys.executable, str(program), hz, "{output}", "{text}"]
        return {"provider": "cli:mine", "providers": {"cli:mine": {"capability": "voice", "command": command}}}

    try:
        say(script="0:00 First line.\n", **table("440"))
        with pytest.raises(RuntimeError, match="no voice provider could speak"):
            say(**table("110"))
        assert tones(tmp_path / "take", say(**table("330"))) == [330, 330]
    finally:
        GP.unregister("cli:mine")


def test_a_voice_line_of_unknown_settings_is_not_used_when_the_service_is_gone(one, tmp_path):
    ctx = {"generate": {"enabled": True, "providers": {one.id: {"url": "http://one:1", "voice": "anna"}}}}
    got = generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path)
    side = got.path.with_name(got.path.name + ".json")
    side.write_text(json.dumps({k: v for k, v in json.loads(side.read_text()).items() if k not in ("asked_settings", "speaker")}))
    one.there = False
    ctx["generate"]["providers"][one.id] = {"voice": "ben"}
    assert generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path).path is None


def test_a_program_that_writes_a_log_speaks_with_one_voice(say, tmp_path):
    program, notes = tmp_path / "speak.py", tmp_path / "said.log"
    program.write_text(
        "import sys, numpy as np, soundfile as sf\n"
        "open(sys.argv[2], 'a').write(sys.argv[3])\n"
        "sf.write(sys.argv[1], 0.3 * np.sin(2 * np.pi * 440 * np.arange(24000) / 24000), 24000)\n"
    )
    command = [sys.executable, str(program), "{output}", str(notes), "{text}"]
    table = {"provider": "cli:mine", "providers": {"cli:mine": {"capability": "voice", "command": command}}}
    try:
        say(script="0:00 First line.\n", **table)
        generate._WRITTEN.clear()  # the next day
        doc = say(**table)
        assert [r["cached"] for r in doc["lines"]] == [True, False] and notes.read_text() == "First line.Second line."
    finally:
        GP.unregister("cli:mine")


def test_a_line_whose_record_is_not_its_own_is_spoken_again(one, tmp_path):
    """Rushes was stopped after it had written the sound and before it wrote whose voice it is."""
    ctx = {"generate": {"enabled": True}}
    got = generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path)
    old = got.path.with_name(got.path.name + ".json").read_text()
    one.hz, one.ver = 550, "2"
    generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path, fresh=True)
    got.path.with_name(got.path.name + ".json").write_text(old)
    again = generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path)
    assert not again.cached and again.version == "2"


def test_a_service_that_breaks_never_takes_away_the_line_of_another_run(one, tmp_path):
    ctx, real = {"generate": {"enabled": True}}, one.generate
    made = []

    def meanwhile(request):  # the other run speaks this very line and is done, then the service breaks for this one
        one.generate = real
        made.append(generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path).path)
        raise RuntimeError("HTTP 500")

    one.generate = meanwhile
    generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path)
    assert made[0].is_file()


def test_lines_from_before_the_voices_were_told_apart_are_spoken_again(one, tmp_path, monkeypatch):
    ctx = {"generate": {"enabled": True}}
    monkeypatch.setattr(generate, "VOICE_RECIPE", 1)
    generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path)
    monkeypatch.undo()
    assert not generate.voice("Hello.", ctx=ctx, cache_dir=tmp_path).cached


def test_the_command_says_what_to_do(tmp_path, one, capsys, monkeypatch):
    from rushes.cli import main

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    _recording(tmp_path / "rec.mp4", 3.0)
    (tmp_path / "s.txt").write_text(SCRIPT)
    (tmp_path / "p.toml").write_text('extends = "talking-head"\n[generate]\nenabled = true\n')
    args = ["voiceover", str(tmp_path / "rec.mp4"), "--script", str(tmp_path / "s.txt"), "--out", str(tmp_path / "t")]
    args += ["--profile", str(tmp_path / "p.toml"), "--json"]
    one.mute = "Second"
    assert main(args) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert "Second line." in error["message"] and "answers" in error["fix"] and "configure" not in error["fix"]
    one.there = False
    generate.unregister(one.id)
    assert main(args) == 1
    assert "configure a voice provider" in json.loads(capsys.readouterr().out)["error"]["fix"]
