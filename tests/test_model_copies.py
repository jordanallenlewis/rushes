"""Local installs are only visible when complete and removal never follows a link or touches a personal folder."""

import hashlib
import io
import os
from types import SimpleNamespace

import pytest

from rushes import copies, model_choices, model_copies, models, readiness
from rushes.contract import RushesError


@pytest.fixture
def package(monkeypatch):
    items = models.load()
    entry = next(m for m in items if m["id"] == "ced-base-onnx")
    data = [b"weights", b"labels"]
    for f, b in zip(entry["files"], data, strict=True):
        f.update(size=len(b), sha256=hashlib.sha256(b).hexdigest())
    monkeypatch.setattr(models, "load", lambda: items)
    sources = {f["url"]: b for f, b in zip(entry["files"], data, strict=True)}
    requests = []

    def opened(request, timeout):
        requests.append(request)
        return io.BytesIO(sources[request.full_url])

    monkeypatch.setattr(models.urllib.request, "build_opener", lambda *a: SimpleNamespace(open=opened))
    return entry, requests


def test_verify_helpers_on_reuse_even_at_same_size(package, monkeypatch):
    entry, requests = package
    p = models.fetch(entry["id"]) / entry["files"][1]["name"]
    stamp = p.stat()
    p.write_bytes(b"broken")
    if os.name != "nt":  # there the change time gives it away; Windows only tells when the file was made
        os.utime(p, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    with pytest.raises(RushesError, match="not downloaded"):
        models.model_path(entry["id"])
    models.fetch(entry["id"])
    assert len(requests) == 3
    assert p.read_bytes() == b"labels"
    assert p.with_name(p.name + ".damaged").read_bytes() == b"broken"


def test_moved_revision_never_appends_and_disk_is_checked_again(package, monkeypatch):
    entry, requests = package
    path = models._files(entry)[0]
    path.parent.mkdir(parents=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(b"wei")
    models._identity(part).write_text(models._pin(entry, entry["files"][0]))
    assert models.remaining(entry["id"]) == 10
    entry["pinned_version"] = "new"
    assert models.remaining(entry["id"]) == 13
    with monkeypatch.context() as mp:
        mp.setattr(copies, "disk_room", lambda p: (12, 100))
        with pytest.raises(RushesError, match="space") as err:
            models.fetch(entry["id"])
        assert readiness.disk_full(err.value)
    assert not requests
    models.fetch(entry["id"])
    assert all(not r.has_header("Range") for r in requests)


def test_remove_only_reviewed_bytes_never_choice_or_other_files(package):
    entry, _ = package
    mid = entry["id"]
    folder = models.fetch(mid)
    own = folder / "keep.txt"
    own.write_text("mine")
    m = next(m for m in model_choices.catalogue() if m.model == mid)
    model_choices.save(m.job, m, "local")
    (preview,) = model_copies.previews({mid: m.revision})
    assert preview["jobs"] == ["Recognize sounds"] and preview["space"] >= 13
    with models._one_at_a_time(mid), pytest.raises(RushesError, match="using"):
        model_copies.remove(mid, m.revision, preview["space"])
    with pytest.raises(RushesError, match="changed"):
        model_copies.remove(mid, m.revision, 1)
    model_copies.remove(mid, m.revision, preview["space"])
    assert list(folder.iterdir()) == [own]
    assert model_choices.read()["choices"][m.job] == m.choice("local")


def test_personal_links_and_shared_helpers_are_preserved(package, tmp_path):
    entry, _ = package
    mid = entry["id"]
    p = models._files(entry)[0]
    p.parent.mkdir(parents=True)
    own = tmp_path / "keep"
    own.write_bytes(b"mine")
    p.symlink_to(own)
    with pytest.raises(RushesError, match="link"):
        models.fetch(mid)
    assert own.read_bytes() == b"mine"
    shared = [models._entry(i, None) for i in ("face-landmarker", "mediapipe-face-landmarker")]
    assert models._files(shared[0]) == models._files(shared[1])
    assert model_copies._files(shared[1]) == []


def test_auto_fetch_never_adds_a_plugin_model(package, ctx_factory):
    entry, requests = package
    entry["tier"] = "plugin"
    ctx = ctx_factory(**{"models.auto_fetch_core": True})
    assert not models.degraded(ctx, [entry["id"]], "Optional tool")
    assert requests == []


def test_a_bad_helper_never_publishes_any_new_files(package):
    entry, _ = package
    entry["files"][1]["sha256"] = "b" * 64
    with pytest.raises(RushesError, match="sha256"):
        models.fetch(entry["id"])
    assert all(not p.exists() for p in models._files(entry))
    assert models.remaining(entry["id"]) == len(b"labels")
    with pytest.raises(RushesError, match="not downloaded"):
        models.model_path(entry["id"])
