#!/usr/bin/env python3
"""What desktop-release.yml can sign, from which secrets exist (stdlib only). It never sees a secret's value.

The workflow sets HAS_<NAME> to true or false for every name below. Without any of a group's names that part is skipped:
forks and test builds work, unsigned. With some of them it fails, because a half-finished setup or a mistyped name must
not quietly ship unsigned installers. Writes apple, windows and updates (true or false) to $GITHUB_OUTPUT.

Only the update key decides whether a release gets the installers: an app without it could never be updated. Apple's and
Microsoft's certificates cost money and only change what the system says at the first start (docs/desktop.md).

What each name is and how to get it: docs/desktop.md, "Signing setup".
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path

CONF = Path(__file__).resolve().parents[1] / "desktop" / "src-tauri" / "tauri.conf.json"
GROUPS = {
    "apple": (
        "APPLE_CERTIFICATE",
        "APPLE_CERTIFICATE_PASSWORD",
        "APPLE_SIGNING_IDENTITY",
        "APPLE_API_ISSUER",
        "APPLE_API_KEY",
        "APPLE_API_KEY_P8",
    ),
    "windows": (
        "AZURE_TENANT_ID",
        "AZURE_CLIENT_ID",
        "AZURE_SIGNING_ENDPOINT",
        "AZURE_SIGNING_ACCOUNT",
        "AZURE_SIGNING_PROFILE",
        "AZURE_SIGNING_CLIENT_VERSION",
        "AZURE_SIGNING_CLIENT_SHA256",
    ),
    "updates": ("TAURI_SIGNING_PRIVATE_KEY", "TAURI_SIGNING_PRIVATE_KEY_PASSWORD"),
}


def plan(env: Mapping[str, str], pubkey: str) -> tuple[dict[str, bool], list[str]]:
    """What can be signed, and what is wrong with the setup."""
    signs, problems = {}, []
    for group, names in GROUPS.items():
        missing = [n for n in names if env.get(f"HAS_{n}") != "true"]
        signs[group] = not missing
        if missing and len(missing) < len(names):
            problems.append(f"{group}: {', '.join(missing)} missing, the others are set")
    if signs["updates"] and not pubkey:
        problems.append("updates: the private key is set, but plugins.updater.pubkey in tauri.conf.json is empty")
    return signs, problems


def main() -> int:
    pubkey = json.loads(CONF.read_text(encoding="utf-8"))["plugins"]["updater"]["pubkey"]
    signs, problems = plan(os.environ, pubkey)
    for p in problems:
        print(f"::error title=Signing setup::{p}")
    if problems:
        return 1
    lines = [f"{k}={'true' if v else 'false'}" for k, v in signs.items()]
    print("\n".join(lines))
    if not all(signs.values()):
        print(f"::notice title=Not signed::no secrets for: {', '.join(g for g in GROUPS if not signs[g])}")
    if not signs["updates"]:
        print("::notice title=Not released::without the update key the installers stay with this run")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
