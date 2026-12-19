"""scripts/scrub_check.sh: the maintainer personal-brand guard catches planted assets (run on a throwaway repository)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "scrub_check.sh"

# Built from fragments so this file does not match the check itself.
PLANTED = {
    "brand colour": ".accent { color: #2E86" + "FF; }\n",
    "brand colour, no hash": "palette = ['ffc9" + "14']\n",
    "logo file": "![logo](assets/ja" + "l-playground-512.png)\n",
    "brand name": "Intro sting by J" + "AL.\n",
}


def run_scrub(tmp_path: Path, files: dict[str, str]) -> subprocess.CompletedProcess:
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copy(SCRIPT, repo / "scripts" / "scrub_check.sh")
    for name, text in files.items():
        (repo / name).write_text(text)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    # Only the pattern scan is under test: a stub stands in for gitleaks whether or not it is installed.
    stub = tmp_path / "bin"
    stub.mkdir()
    (stub / "gitleaks").write_text("#!/bin/sh\nexit 0\n")
    (stub / "gitleaks").chmod(0o755)
    env = {**os.environ, "PATH": f"{stub}{os.pathsep}{os.environ['PATH']}"}
    env.pop("RUSHES_SCRUB_EXTRA", None)
    return subprocess.run(["bash", "scripts/scrub_check.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=60)


def test_a_clean_repository_passes(tmp_path):
    r = run_scrub(tmp_path, {"style.css": ".accent { color: #ededef; }\n"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "scrub check passed" in r.stdout


@pytest.mark.parametrize("what", sorted(PLANTED))
def test_a_planted_personal_brand_asset_fails(tmp_path, what):
    r = run_scrub(tmp_path, {"style.css": ".accent { color: #ededef; }\n", "notes.md": PLANTED[what]})
    assert r.returncode == 1, r.stdout + r.stderr
    assert "notes.md:" in r.stdout and "style.css:" not in r.stdout


def test_a_shields_badge_allows_only_exact_paths(tmp_path):
    handle = "jor" + "danallenlewis"
    ok = "![s](https://img.shields.io/github/stars/" + handle + "/rushes)\n"
    assert run_scrub(tmp_path / "ok", {"README.md": ok}).returncode == 0
    # A path segment outside the listed badge kinds must not hide a word the scan looks for.
    bad = "![s](https://img.shields.io/github/J" + "AL/" + handle + "/rushes)\n"
    assert run_scrub(tmp_path / "bad", {"README.md": bad}).returncode != 0
