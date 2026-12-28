"""Local text detectors for secrets and personal data: the built-in patterns (``rushes.secrets``, e-mail addresses,
phone numbers, Luhn-checked card numbers), words the profile adds, and gitleaks (MIT) when it is installed.

A leaf: the scan stage and the disclosure check (``rushes.privacy``) both use it, without pulling in any stage."""

from __future__ import annotations

import json
import os
import re
import subprocess

from .secrets import SECRETS
from .util import which

PII = [
    ("email", r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ("phone", r"(?<!\d)(\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"),
    ("card-number", r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)"),
]


def luhn(digits: str) -> bool:
    d = [int(c) for c in re.sub(r"\D", "", digits)]
    if len(d) < 13:
        return False
    s = sum(d[-1::-2]) + sum(sum(divmod(2 * x, 10)) for x in d[-2::-2])
    return s % 10 == 0


def scan_text(text: str, secrets: bool = True, pii: bool = True, words: list[str] | None = None) -> list[dict]:
    hits = []
    for kind, pats in (("secret", SECRETS if secrets else []), ("pii", PII if pii else [])):
        for name, p in pats:
            for m in re.finditer(p, text, re.I if name == "spoken-password" else 0):
                if name == "card-number" and not luhn(m.group(0)):
                    continue
                hits.append({"kind": kind, "rule": name, "match": m.group(0)})
    for p in words or []:
        for m in re.finditer(p, text, re.I):
            hits.append({"kind": "word", "rule": p, "match": m.group(0)})
    return hits


def gitleaks_scan(text: str) -> tuple[list[dict], str]:
    """gitleaks over ``text``: (hits, state). State ``absent`` (not installed), ``ran`` or ``failed`` (the process or its
    report failed validation): ``failed`` is never read as "nothing found"."""
    if not which("gitleaks"):
        return [], "absent"
    try:
        r = subprocess.run(
            # in the home folder: gitleaks takes rules and exceptions from the folder it starts in
            # --ignore-gitleaks-allow: the text is what a viewer reads, so an allow comment on screen excuses nothing
            ["gitleaks", "stdin", "--no-banner", "--report-format", "json", "--report-path", "-", "--exit-code", "0"]
            + ["--ignore-gitleaks-allow"],
            input=text,
            cwd=os.path.expanduser("~"),
            capture_output=True,
            text=True,
            encoding="utf-8",  # gitleaks reads and writes UTF-8, whatever the system's locale
        )
        if r.returncode != 0:
            return [], "failed"
        report = json.loads(r.stdout)
        if not isinstance(report, list) or any(
            not isinstance(f, dict)
            or not isinstance(f.get("RuleID"), str)
            or not f["RuleID"]
            or not isinstance(f.get("Secret"), str)
            for f in report
        ):
            return [], "failed"
        found = [{"kind": "secret", "rule": f"gitleaks:{f['RuleID']}", "match": f["Secret"][:8] + "..."} for f in report]
    except (OSError, ValueError):
        return [], "failed"
    return found, "ran"


def gitleaks(text: str) -> list[dict]:
    return gitleaks_scan(text)[0]
