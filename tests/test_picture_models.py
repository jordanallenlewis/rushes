"""Offline loading of reviewed scene and shot-search model files."""

import sys
from types import SimpleNamespace

import pytest

from rushes import footage_log, models, picture_models, tools
from rushes.contract import RushesError
from rushes.generate.builtin import DiffusersProvider
from rushes.generate.providers import Capability, Request
from rushes.picture_models import FLUX, SIGLIP

from .picture_weights import checkpoint


@pytest.mark.parametrize(("mid", "helper"), [(FLUX, "tokenizer/vocab.json"), (SIGLIP, "preprocessor_config.json")])
def test_a_bad_helper_blocks_loading(monkeypatch, tmp_path, mid, helper):
    folder = checkpoint(monkeypatch, tmp_path, mid)
    (folder / "unlisted.bin").write_bytes(b"ignored")
    (folder / "chat_template.jinja").write_bytes(b"ignored")
    with picture_models.verified(mid) as view:
        assert not (view / "unlisted.bin").exists() and not (view / "chat_template.jinja").exists()
        assert (view / helper).read_bytes() == helper.encode()
    (folder / helper).write_bytes(b"x" * len(helper))
    if mid == SIGLIP:
        with pytest.raises(RushesError, match="failed verification"):
            footage_log._shot_scorer("test")
    else:
        request = Request(Capability.IMAGE, "test", (64, 32), tmp_path / "out.png", settings={"model": str(folder)})
        with pytest.raises(RuntimeError, match="failed verification"):
            DiffusersProvider().generate(request)
    assert (folder / helper).read_bytes() == b"x" * len(helper)
    (folder / helper).unlink()
    assert not picture_models.present(mid)


def test_unknown_name_cannot_start_a_download(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "diffusers", SimpleNamespace(DiffusionPipeline=None))
    request = Request(Capability.IMAGE, "test", (64, 32), tmp_path / "out.png", settings={"model": "unreviewed/example"})
    with pytest.raises(RuntimeError, match="reviewed"):
        DiffusersProvider().generate(request)


def test_setup_fetches_just_the_pinned_pipeline(monkeypatch, tmp_path):
    monkeypatch.setenv("RUSHES_MODELS", str(tmp_path))
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(try_to_load_from_cache=lambda *a, **kw: None))
    monkeypatch.setattr(tools, "_packages", lambda *args: None)
    calls = []
    monkeypatch.setattr(models, "fetch", lambda mid, registry: calls.append((mid, registry)))
    tools._install_best_item(FLUX)
    assert calls == [(FLUX, [picture_models.entry(FLUX)])]
    for mid in (FLUX, SIGLIP):
        entry = picture_models.entry(mid)
        assert len(entry["pinned_version"]) == 40
        for f in entry["files"]:
            assert len(f["sha256"]) == 64 and f["size"] > 0
            assert f"/resolve/{entry['pinned_version']}/" in f["url"]
            assert f["name"].endswith((".safetensors", ".txt", ".json", ".model"))
    checkpoint(monkeypatch, tmp_path, FLUX)
    tools._install_best_item(FLUX)
    assert len(calls) == 1
