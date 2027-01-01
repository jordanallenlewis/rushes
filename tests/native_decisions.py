"""Checks common to the exact, positional decision documents."""

import os
from types import SimpleNamespace

import pytest

from rushes import native
from rushes.contract import RushesError
from rushes.native.exact import pick

built = pytest.mark.skipif(not os.environ.get("RUSHES_NATIVE_LIB"), reason="build the Blood library first")


def same(got, want):
    assert got is not None
    assert repr(got) == repr(want)
    _types(got, want)


def _types(got, want):
    assert type(got) is type(want)
    if isinstance(want, dict):
        _types(list(got), list(want))
        _types(list(got.values()), list(want.values()))
    elif isinstance(want, (list, tuple)):
        for a, b in zip(got, want, strict=True):
            _types(a, b)


def modes(monkeypatch, name, run):
    class Trap:
        def blood_last_trap_code(self):
            return 7

        def __getattr__(self, attr):
            return lambda *_: 0

    def call():
        return pick(name, run, lambda: "reference", strict=True)

    with monkeypatch.context() as mp:
        mp.setenv("RUSHES_NATIVE", "off")
        mp.setattr(native, "_load", lambda _: pytest.fail("loaded when off"))
        assert call() == "reference"
    with monkeypatch.context() as mp:
        mp.setattr(native.ctypes, "CDLL", lambda _: SimpleNamespace(rushes_abi=lambda: native.ABI - 1))
        for path in ("", f"wrong-interface-{name}", "trap"):
            if path == "trap":
                mp.setattr(native, "_load", lambda _: Trap())
            mp.setenv("RUSHES_NATIVE_LIB", path)
            mp.setenv("RUSHES_NATIVE", "auto")
            assert call() == "reference"
            mp.setenv("RUSHES_NATIVE", "only")
            with pytest.raises(RushesError):
                call()
    with monkeypatch.context() as mp:
        mp.setenv("RUSHES_NATIVE", "only")
        with pytest.raises(RushesError, match="cannot handle"):
            pick(name, lambda: None, lambda: "reference", strict=True)
