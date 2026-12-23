"""The script that installs Ubuntu packages on a CI runner, with a made-up `sudo`: nothing is installed."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / ".github" / "scripts" / "apt-install.sh"
LIST = "http://azure.example.com/ubuntu/\tpriority:1\nhttps://main.example.com/ubuntu/\tpriority:2\nhttps://third.example.com/ubuntu/\tpriority:3\n"
SUDO = """#!/usr/bin/env bash
case "$1" in
  sed) exec "$@" ;;
  timeout) case "$*" in *" install "*) head -1 "$APT_MIRRORS" >> "$ASKED"; [ "$(wc -l < "$ASKED")" -ge "$GOOD_TRY" ] ;; esac ;;
esac
"""


@pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bash"), reason="the script runs on Ubuntu only")
@pytest.mark.parametrize(
    ("mirrors", "good_try", "asked", "left"),
    [
        (LIST, 1, ["azure"], 3),  # the usual case: nothing is changed
        (LIST, 2, ["azure", "main"], 2),  # the first one is too slow
        (LIST, 3, ["azure", "main", "third"], 1),
        (LIST, 9, ["azure", "main", "third"], 1),  # none works: it fails, and never empties the list
        (LIST.splitlines()[0] + "\n", 2, ["azure", "azure"], 1),  # the only one is kept
    ],
)
def test_a_slow_mirror_is_replaced_by_the_next(tmp_path, mirrors, good_try, asked, left):
    (tmp_path / "bin").mkdir()
    sudo = tmp_path / "bin" / "sudo"
    sudo.write_text(SUDO)
    sudo.chmod(0o755)
    listed, log = tmp_path / "mirrors.txt", tmp_path / "asked.txt"
    listed.write_text(mirrors)
    log.touch()
    env = os.environ | {
        "PATH": f"{sudo.parent}{os.pathsep}{os.environ['PATH']}",
        "APT_RETRY_WAIT": "0",
        "APT_MIRRORS": str(listed),
        "ASKED": str(log),
        "GOOD_TRY": str(good_try),
    }
    done = subprocess.run(["bash", str(SCRIPT), "ffmpeg"], env=env, capture_output=True, text=True, timeout=30)
    assert (done.returncode == 0) == (good_try <= 3), done.stderr
    assert [line.split("//")[1].split(".")[0] for line in log.read_text().splitlines()] == asked
    assert len(listed.read_text().splitlines()) == left
