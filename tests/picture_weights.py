"""Tiny stand-ins with the same required file names as each reviewed picture model."""

import hashlib

from rushes import picture_models


def checkpoint(monkeypatch, root, mid, *, repo=None, hub=False):
    monkeypatch.setenv("RUSHES_MODELS", str(root))
    pin = picture_models._PINS[mid]
    folder = root / "snapshots" / pin["revision"] if hub else root / mid
    files = {}
    for name in pin["files"]:
        path = folder / name
        path.parent.mkdir(exist_ok=True, parents=True)
        data = name.encode()
        path.write_bytes(data)
        files[name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    monkeypatch.setitem(picture_models._PINS, mid, dict(pin, files=files, repo=repo or pin["repo"]))
    return folder
