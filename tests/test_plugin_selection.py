"""Selection never turns an installer test into permission, even after a successful edit."""

import pytest

from rushes import plugin_inventory, plugin_render
from rushes.engines import EngineError, select
from rushes.engines.graphics import GRAPHICS
from rushes.engines.graphics_cinetic import cinetic

EID = "graphics/cinetic"


def test_grant_is_local_to_one_selection(ctx_factory, monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    marker = plugin_inventory.receipt_path(EID)
    marker.parent.mkdir(parents=True)
    marker.touch()
    monkeypatch.setattr(cinetic, "probe", lambda _: False)
    monkeypatch.setattr(plugin_render, "status", lambda _: {"ready": True, "files_sha256": "a" * 64})

    def choose(ids):
        ctx = ctx_factory(**{"graphics.engine": EID, "plugins.allow": ids})
        return select("graphics", ctx, remote="off")

    with pytest.raises(EngineError):
        choose([])
    engine = choose([EID])
    assert engine.manifest.isolation == "subprocess" and engine.manifest.licence == "MIT"
    assert GRAPHICS.engines()[EID] is cinetic
    monkeypatch.setattr(plugin_render, "status", lambda _: {"ready": True, "files_sha256": "b" * 64})
    assert choose([EID]).fingerprint() != engine.fingerprint()
    with pytest.raises(EngineError, match="verified plugin changed"):
        engine.engine._recheck()
    with pytest.raises(EngineError):
        choose(["graphics/hyperframes"])


def test_plugin_changed_since_sample(ctx_factory, monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_DATA", str(tmp_path / "data"))
    marker = plugin_inventory.receipt_path(EID)
    marker.parent.mkdir(parents=True)
    marker.write_text("{}")
    monkeypatch.setattr(cinetic, "probe", lambda _: pytest.fail("a personal copy replaced the chosen plugin"))
    ctx = ctx_factory(**{"graphics.engine": "cinetic", "plugins.allow": [EID]})
    with pytest.raises(EngineError):
        select("graphics", ctx, remote="off")


def test_no_path_substitute(monkeypatch):
    from rushes.engines import subprocess_adapter

    monkeypatch.setattr(subprocess_adapter.shutil, "which", lambda *_a, **_kw: pytest.fail("looked for a personal copy"))
    assert not subprocess_adapter.discover({"graphics/bloodshot"})
