#!/usr/bin/env python3
"""Prepare the exact bytes for minisign or assemble a verified public catalogue. Never reads a private key."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from rushes import update_catalogue as catalogue


def prepare(source: Path, output: Path, signature: Path | None = None) -> None:
    doc = json.loads(source.read_bytes())
    catalogue.validate(doc)
    data = catalogue.canonical(doc)
    if signature:
        if data != source.read_bytes():
            raise ValueError("Sign the canonical file from the first step.")
        lines = signature.read_text(encoding="utf-8").splitlines()
        if len(lines) != 4 or not lines[0].startswith("untrusted comment: "):
            raise ValueError("Expected a detached minisign signature.")
        envelope = {"catalogue": doc, "signature": lines[1]}
        catalogue.verify(envelope)
        data = catalogue.canonical(envelope)
    if len(data) > catalogue.LIMIT:
        raise ValueError("The signed list exceeds the download limit.")
    output.write_bytes(data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--signature", type=Path)
    args = parser.parse_args()
    prepare(args.source, args.output, args.signature)


if __name__ == "__main__":
    main()
