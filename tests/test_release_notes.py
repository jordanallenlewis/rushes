"""scripts/release_notes.py: tag -> PEP 440 version, and the CHANGELOG section the GitHub Release uses."""

import importlib.util
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_notes", ROOT / "scripts" / "release_notes.py")
rn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rn)


@pytest.mark.parametrize(
    "tag,version",
    [
        ("v0.3.0", "0.3.0"),
        ("v0.4.7.1", "0.4.7.1"),
        ("v0.3.0-rc.1", "0.3.0rc1"),
        ("v1.10.2-beta.3", "1.10.2b3"),
        ("v2.0.0-alpha.12", "2.0.0a12"),
    ],
)
def test_tag_to_version(tag, version):
    assert rn.tag_to_version(tag) == version


@pytest.mark.parametrize("tag", ["0.3.0", "v0.3", "v0.3.0rc1", "v0.3.0-rc1", "v0.3.0-dev.1", "v0.3.0-rc.1\nx"])
def test_bad_tags(tag):
    with pytest.raises(ValueError):
        rn.tag_to_version(tag)


def test_prerelease():
    assert rn.is_prerelease("0.3.0rc1") and not rn.is_prerelease("0.3.0")


CL = """# Changelog

## [Unreleased]

- next

## [0.3.0rc1] - 2026-01-02

- one
- two

## [0.3.0] - 2026-01-01

- older
"""


def test_section():
    assert rn.changelog_section(CL, "0.3.0rc1") == "- one\n- two"
    assert rn.changelog_section(CL, "0.3.0") == "- older"


def test_section_missing_or_empty():
    with pytest.raises(ValueError):
        rn.changelog_section(CL, "0.4.0")
    with pytest.raises(ValueError):
        rn.changelog_section("## [1.0.0] - 2026-01-01\n\n## [0.9.0]\n- x\n", "1.0.0")


def test_real_changelog_has_current_version():
    import tomllib

    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert rn.changelog_section((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), version)


LOG = "## [{v}] - {d}\n\n{top}\n\n### {kind}\n\n- x\n\n## [0.4.7.1] - 2026-12-31\n\n- x\n\n## [0.4.0] - 2026-12-28\n\n- x\n"


def _problems(version, day, kind="Fixed", top="Text.", candidates=()):
    text = LOG.format(v=version, d=day, kind=kind, top=top)
    return rn.release_problems(text, version, [date.fromisoformat(c) for c in candidates])


@pytest.mark.parametrize(
    ("version", "day", "more", "word"),
    [
        ("0.4.7.2", "2027-02-01", {}, "four numbers"),
        ("0.4.8", "2027-02-01", {"kind": "Added"}, "fixes only"),
        ("0.4.8", "2027-02-01", {"kind": "Changed"}, "fixes only"),
        ("0.4.8", "2027-01-06", {}, "collect fixes"),
        ("0.5.0", "2027-01-17", {"kind": "Added", "candidates": ["2027-01-10"]}, "wait until"),
        ("0.5.0", "2027-02-01", {"kind": "Added"}, "no release candidate"),
        ("0.5.0", "2027-02-01", {"kind": "Added", "candidates": ["2027-01-30"]}, "no release candidate"),
    ],
)
def test_a_version_that_breaks_the_rules_is_refused(version, day, more, word):
    (problem,) = _problems(version, day, **more)
    assert word in problem


@pytest.mark.parametrize(
    ("version", "day", "more"),
    [
        ("0.4.8", "2027-01-07", {}),
        ("0.4.8", "2027-01-01", {"top": "Urgent fix: projects did not open."}),
        ("0.5.0", "2027-01-18", {"kind": "Added", "candidates": ["2027-01-15"]}),
        ("0.5.0", "2027-01-05", {"kind": "Security", "candidates": ["2027-01-02"]}),
        ("0.5.0rc1", "2027-01-02", {"kind": "Added"}),
    ],
)
def test_a_version_within_the_rules_passes(version, day, more):
    assert _problems(version, day, **more) == []
