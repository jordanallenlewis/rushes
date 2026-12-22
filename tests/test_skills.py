"""First-party agent skills (skills/<name>/SKILL.md without an UPSTREAM.md): the front matter is the open agent-skills
format, the file stays short, and every `rushes ...` command it names parses with the real CLI."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import pytest
import yaml

from rushes.cli import build_parser
from rushes.contract import RushesError

SKILLS = Path(__file__).resolve().parents[1] / "skills"
OURS = sorted(p.parent.name for p in SKILLS.glob("*/SKILL.md") if not (p.parent / "UPSTREAM.md").exists())


def _front(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md starts with YAML front matter between --- lines"
    return yaml.safe_load(m.group(1))


def commands(text: str) -> list[str]:
    """Every `rushes ...` command line in a fenced block or an inline code span, without its trailing comment."""
    out = []
    for block in re.findall(r"```(?:bash|sh)?\n(.*?)```", text, re.S):
        out += [ln.split("  #")[0].strip() for ln in block.splitlines() if ln.strip().startswith("rushes ")]
    out += [c.strip() for c in re.findall(r"`(rushes [^`]+)`", text)]
    return out


def test_the_first_party_skills_are_found():
    assert {"rushes", "talking-head"} <= set(OURS)


@pytest.mark.parametrize("name", OURS)
def test_front_matter_and_length(name):
    text = (SKILLS / name / "SKILL.md").read_text()
    front = _front(text)
    assert front["name"] == name
    assert len(front["description"]) > 40
    assert len(text.splitlines()) <= 120 or name == "rushes"


@pytest.mark.parametrize("name", OURS)
def test_every_rushes_command_it_names_parses(name):
    parser = build_parser()
    cmds = commands((SKILLS / name / "SKILL.md").read_text())
    assert cmds
    for cmd in cmds:
        try:
            parser.parse_args(shlex.split(cmd)[1:])
        except (SystemExit, RushesError) as e:  # RushesError once a --json main() set the parser's json mode
            pytest.fail(f"{name}: `{cmd}` does not parse ({e})")


def test_a_wrong_command_fails_the_check():
    with pytest.raises((SystemExit, RushesError)):
        build_parser().parse_args(shlex.split("rushes qa ./take --verdict")[1:])
    assert commands("```bash\nrushes run ./t  # note\n```\nthen `rushes qa ./t`") == ["rushes run ./t", "rushes qa ./t"]


SCHEMAS = SKILLS.parent / "src" / "rushes" / "data" / "schema"


def named_keys(text: str) -> tuple[set[str], set[str]]:
    """(edits.json top-level fields, dotted profile keys) a skill names in code spans."""
    spans = re.findall(r"`([^`\n]+)`", text)
    edits = {m.group(1) for s in spans if (m := re.match(r'"(\w+)":', s))}
    profile = {f"{a}.{b}" for s in spans for a, b in re.findall(r"\[(\w+)\] (\w+)", s)}
    files = (".json", ".md", ".txt", ".jpg")
    envelope = ("data.", "error.")  # fields of the --json envelope, not profile keys
    profile |= {
        k
        for s in spans
        for k in re.findall(r"\b([a-z_]+\.[a-z_]+)\b(?!/)", s)
        if not k.endswith(files) and not k.startswith(envelope)
    }
    return edits, profile


def test_every_key_the_review_skill_names_exists():
    edits, profile = named_keys((SKILLS / "review-and-apply-notes" / "SKILL.md").read_text())
    fields = set(json.loads((SCHEMAS / "artifacts" / "edits.json").read_text())["properties"])
    sections = json.loads((SCHEMAS / "profile.schema.json").read_text())["properties"]
    assert {"cut", "keep", "captions", "profile"} <= edits and {"cut.max_pause"} <= profile
    assert edits - {"schema"} <= fields, edits - fields
    for key in profile:
        sec, name = key.split(".")
        assert name in sections.get(sec, {}).get("properties", {}), key


def test_a_wrong_key_fails_the_key_check():
    edits, profile = named_keys('`"cuts": [1]` and `cut.max_pauses` and `[audio] lufs`')
    assert edits == {"cuts"} and profile == {"cut.max_pauses", "audio.lufs"}


def test_review_skill_steps_are_in_order():
    text = (SKILLS / "review-and-apply-notes" / "SKILL.md").read_text()
    steps = [
        "rushes qa",
        "work/plan.json",
        "## 2. Map each note",
        "## 3. Write and check",
        "rushes run",
        "notes-after",
        "## 6. Report",
    ]
    at = [text.index(s) for s in steps]
    assert at == sorted(at)


def test_talking_head_says_when_to_use_it_and_stays_private():
    text = (SKILLS / "talking-head" / "SKILL.md").read_text()
    desc = _front(text)["description"]
    assert "Use when" in desc and "Do not use" in desc
    steps = [
        "rushes doctor --json",
        "rushes profile explain talking-head",
        "rushes run ./take --profile talking-head",
        "rushes qa ./take --profile talking-head",
        '`./take/edits.json`: `{"cut"',
        "re-run\n`rushes run ./take --profile talking-head --json`",
        "rushes publish ./take --profile talking-head --dry-run",
    ]
    at = [text.index(s) for s in steps]
    assert at == sorted(at), "the steps are in order"
    assert "private" in text and "--dry-run" in text and "approve" in text
