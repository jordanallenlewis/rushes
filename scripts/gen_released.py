#!/usr/bin/env python3
"""Write src/rushes/data/released.json: the code of the steps in the versions that kept no record of it.

  python3 scripts/gen_released.py                      the releases, the states of main it has, and origin/main now
  python3 scripts/gen_released.py --main <commit>      another state of main as well

A project of such a version keeps its finished steps by it (rushes.open_edit). A version that writes ``open-edit.json``
needs no line here, so the list ends with the last one that does not. A step that two versions share is listed once. A step is left out once its ``version`` was raised:
its older results are wrong. Runs the code of each version, with the packages of this environment.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "src" / "rushes" / "data" / "released.json"
RELEASES = ("v0.3.0", "v0.3.1", "v0.4.0-beta.1", "v0.4.0-beta.2")
ASK = """
import json
from rushes import __version__, cache, pipeline
print(json.dumps({"version": __version__, "steps": {n: {"version": st.version, "code": cache.code_fingerprint(st.module or
"rushes.pipeline"), "reads": sorted(st.reads), "edits": sorted(getattr(st, "edits", ()))} for n, st in pipeline.load_stages().items()}}))
"""


def ask(src: Path) -> dict:
    env = {**os.environ, "PYTHONPATH": str(src), "PYTHONDONTWRITEBYTECODE": "1"}
    return json.loads(subprocess.run([sys.executable, "-c", ASK], env=env, check=True, capture_output=True, text=True).stdout)


def of(ref: str) -> dict:
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", ref, "src"], check=True, capture_output=True).stdout
    with tempfile.TemporaryDirectory() as d:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(d, filter="data")
        return ask(Path(d) / "src")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--main", default="origin/main", help="the last commit of main without a record (default: origin/main)")
    now = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--short=9", ap.parse_args().main], check=True, capture_output=True, text=True
    ).stdout.strip()
    known = [v.partition("+")[2] for v in json.loads(FILE.read_text(encoding="utf-8")) if "+" in v]
    here, found, listed = ask(ROOT / "src")["steps"], {}, set()
    for ref in (*RELEASES, *dict.fromkeys([*known, now])):
        got = of(ref)
        rows = {}
        for n, s in got["steps"].items():
            row = {k: s[k] for k in ("code", "reads", "edits")}
            if n in here and s["version"] == here[n]["version"] and (said := json.dumps([n, row])) not in listed:
                listed.add(said)
                rows[n] = row
        if rows:
            found[got["version"] + (f"+{ref}" if ref not in RELEASES else "")] = rows
    rows = []
    for name, steps in found.items():
        lines = ",\n  ".join(f"{json.dumps(n)}: {json.dumps(s)}" for n, s in steps.items())
        rows.append(f" {json.dumps(name)}: {{\n  {lines}\n }}")
    FILE.write_text("{\n" + ",\n".join(rows) + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
