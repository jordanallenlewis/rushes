"""A voice for the tests of ideas: tones, one length per word, written by a small Python program like any voice program."""

from __future__ import annotations

import sys
from pathlib import Path

from rushes import profiles
from rushes.pipeline import Ctx

LOAD = profiles.load  # a test may put its own in this place
VOICE = """
import sys, wave, math, struct, pathlib
text, out = sys.argv[1], sys.argv[2]
log = pathlib.Path(sys.argv[3])
with log.open("a", encoding="utf-8") as f: f.write(text + "\\n")
if "CANNOT" in text: sys.exit(3)
n = int(22050 * 0.28 * len(text.split()))
w = wave.open(out, "wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
def sample(k):  # a buzz in the pitch of a voice, one swell per word: peaks stand over its level as in speech
    t = k / 22050
    buzz = sum(math.exp(-600 * p) * math.sin(6.283 * f * p) for p in [t % (1 / 110)] for f in (500, 1500))
    return int(14000 * buzz * abs(math.sin(math.pi * t / 0.28)))
w.writeframes(b"".join(struct.pack("<h", sample(k)) for k in range(n)))
w.close()
"""


def profile(tmp_path: Path, name: str = "idea", voice: bool = True, **values):
    """The style ``idea`` with the test's voice program, or with none; small pictures, no model."""
    program = tmp_path / "voice.py"
    program.write_text(VOICE, encoding="utf-8")
    prof = LOAD(name)
    size = (360, 640) if name.endswith("-tall") else (640, 360)
    prof.values.update({
        "llm.provider": "none", "render.width": size[0], "render.height": size[1],
        "generate.preference": ["cli:test"] if voice else [],
        "generate.providers": {
            "cli:test": {"capability": "voice", "command": [sys.executable, str(program), "{text}", "{output}", str(tmp_path / "said.txt")]}
        } if voice else {},
        **values,
    })  # fmt: skip
    return prof


def ctx_of(take: Path, prof) -> Ctx:
    return Ctx(take=take, outdir=take / "_rushes" / prof.name / "work" / "storyboard", profile=prof)


def said(tmp_path: Path) -> list[str]:
    """What the voice program was asked to say."""
    log = tmp_path / "said.txt"
    return log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
