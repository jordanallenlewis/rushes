"""scripts/scrub_check.sh: the maintainer personal-brand guard catches planted assets (run on a throwaway repository)."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from .programs import bash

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
    return subprocess.run([bash(), "scripts/scrub_check.sh"], cwd=repo, env=env, capture_output=True, text=True, timeout=60)


def test_a_clean_repository_passes(tmp_path):
    r = run_scrub(tmp_path, {"style.css": ".accent { color: #ededef; }\n"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert "scrub check passed" in r.stdout


@pytest.mark.parametrize("what", sorted(PLANTED))
def test_a_planted_personal_brand_asset_fails(tmp_path, what):
    r = run_scrub(tmp_path, {"style.css": ".accent { color: #ededef; }\n", "notes.md": PLANTED[what]})
    assert r.returncode == 1, r.stdout + r.stderr
    assert "notes.md:" in r.stdout and "style.css:" not in r.stdout


OWNER = "jor" + "danallenlewis"
OWNER_CELL = (
    f'<td align="center" valign="top" width="20%"><a href="https://github.com/{OWNER}"><img src="https://github.com/{OWNER}.png?size=100" width="100px;" alt="{OWNER}"/>'
    f"<br /><sub><b>Jor" + 'dan Allen Lewis</b></sub></a><br /><a href="https://github.com/' + OWNER + "/rushes/pulls"
    f'?q=is%3Apr+is%3Amerged+author%3A{OWNER}" title="Code">code</a></td>\n'
)


def test_the_owners_contributor_cell_passes_in_the_readme(tmp_path):
    r = run_scrub(tmp_path, {"README.md": OWNER_CELL})
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("notes.md", OWNER_CELL),
        ("README.md", f"{OWNER} wrote this\n"),
        ("README.md", f'<a href="https://github.com/{OWNER}/private-repo">x</a>\n'),
        ("README.md", f'<a href="https://github.com/{OWNER}">x</a>\n'),
        ("README.md", OWNER_CELL.replace("</td>", f" {OWNER}@example.com</td>")),
        ("README.md", OWNER_CELL.replace("</td>", " /ho" + "me/someone/x</td>")),
        ("README.md", f"https://example.com/?q=is%3Apr+is%3Amerged+author%3A{OWNER}2\n"),
        ("README.md", f'<a href="https://example.com/?q=is%3Apr+is%3Amerged+author%3A{OWNER}" title="Code">x</a>\n'),
        ("README.md", OWNER_CELL[OWNER_CELL.index("<img") :]),
        ("README.md", OWNER_CELL.replace(f"{OWNER}/rushes/pulls", "someone/else/pulls")),
    ],
)
def test_the_owners_handle_fails_anywhere_else(tmp_path, name, text):
    r = run_scrub(tmp_path, {name: text})
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"{name}:" in r.stdout
