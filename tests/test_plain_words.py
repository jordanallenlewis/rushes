"""Nothing that a person reads in the program calls itself a stub or a spike, and each style says what it does."""

from __future__ import annotations

import re

import pytest

from rushes.contract import contract_markdown
from rushes.profiles import BUILTIN, load

UNFINISHED = re.compile(r"\b(?:stubs?|spikes?|v0\.1)\b|on the roadmap|coming soon", re.I)
STYLES = sorted(p.stem for p in BUILTIN.glob("*.toml"))


def test_no_command_calls_itself_a_stub_or_a_spike():
    from rushes import cli

    texts = {"rushes --help": cli.__doc__ or "", "commands": contract_markdown(cli.build_parser())}
    assert {k: UNFINISHED.findall(v) for k, v in texts.items() if UNFINISHED.search(v)} == {}


@pytest.mark.parametrize("name", STYLES)
def test_a_built_in_style_says_what_it_does(name):
    text = (BUILTIN / f"{name}.toml").read_text(encoding="utf-8")
    assert UNFINISHED.findall(text) == []
    assert name == "base" or load(name).get("description")


def test_the_podcast_style_promises_only_what_it_does():
    """One camera for the whole video: the one with "wide" in its name; no other camera is taken in."""
    p = load("podcast-2cam")
    assert (p.get("ingest.main"), p.get("ingest.cam"), p.get("ingest.audio")) == ("*wide*", "", "*recorder*")
    assert "wide camera for the whole video" in p.get("description") and p.get("sound.music") == "none"


def test_the_gameplay_style_promises_only_what_it_does():
    """Cut by the sound, with captions and the camera in a corner."""
    p = load("gameplay")
    assert (p.get("cut.engine"), p.get("picture.layout"), p.get("ingest.cam")) == ("silence", "pip", "*cam*")
    said = p.get("description")
    assert "silent stretches taken out" in said and "captions" in said and "camera in a corner" in said
    assert p.get("captions.mode") == "running" and p.get("retakes.enabled") is False
