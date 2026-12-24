"""A project kept off the device mesh: nothing of it reaches another device (`rushes.stays_here`)."""

from __future__ import annotations

import shutil
import threading
from pathlib import Path

import pytest

from rushes import stays_here
from rushes.engines import encode, processors
from rushes.engines import remote as rm
from rushes.engines.select import select
from rushes.engines.testing import FakeReq
from rushes.stays_here import Kept
from rushes.worker import Worker

from .test_remote import ENGINE, TOKEN, CopyReq, Running, cfg, ectx


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("RUSHES_SETTINGS", str(tmp_path / "config" / "settings.toml"))
    monkeypatch.setenv("RUSHES_WORKER_ISOLATE", "0")
    rm.reset_clients()
    yield tmp_path / "config"
    rm.reset_clients()


@pytest.fixture
def helper(monkeypatch):
    """What every helper of this process was asked and sent."""
    got = {"asked": 0, "pieces": 0, "jobs": 0}
    lock = threading.Lock()

    def count(name: str, key: str) -> None:
        real = getattr(Worker, name)

        def counted(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
            with lock:
                got[key] += 1
            return real(self, *a, **k)

        monkeypatch.setattr(Worker, name, counted)

    count("health", "asked")
    count("put_chunk", "pieces")
    count("run", "jobs")
    return got


def keep(take: Path, kept: bool = True) -> None:
    Kept(stays_here.folder()).set(take, kept)


# ------------------------------------------------------------------------------------------------ one request
@pytest.fixture
def one(tmp_path, helper):
    """``(client, ctx, footage)``: a request of a project to a helper that would take it."""
    take = tmp_path / "Videos" / "secret"
    take.mkdir(parents=True)
    footage = take / "take.mp4"
    footage.write_bytes(b"abc" * 1000)
    w = Running(
        Worker(token=TOKEN, root=tmp_path / "w", engines=["remotetest/copy"], type_prefixes=("rushes.", "tests.", "test_remote"))
    )
    ctx = ectx(tmp_path, "remote:cuda")
    yield rm.Client(cfg(w.url, chunk_bytes=1000)), ctx, footage
    w.stop()


def test_a_step_of_a_kept_project_is_planned_and_made_here(ctx_factory, tmp_path, monkeypatch, helper):
    w = Running(Worker(token=TOKEN, root=tmp_path / "w", engines=["fake/flaky-gpu"], type_prefixes=("rushes.", "tests.")))
    monkeypatch.setenv("RUSHES_REMOTE_URL", w.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    try:
        ctx = ctx_factory(**{"fake.engine": "fake/flaky-gpu", "hardware.remote": "on"})
        ctx.stage = "fake"
        keep(ctx.take)
        bound = select("fake", ctx)
        assert bound.backends == ("cuda", "cpu") and bound.run(FakeReq(value=2), ctx).backend == "cpu"
        assert helper == {"asked": 0, "pieces": 0, "jobs": 0}
        keep(ctx.take, False)
        bound = select("fake", ctx)
        keep(ctx.take)  # after the plan, before the work
        assert bound.backends[0] == "remote:cuda" and bound.run(FakeReq(value=2), ctx).backend == "cpu"
        assert helper["pieces"] == helper["jobs"] == 0
    finally:
        w.stop()


def refused(engine: rm.RemoteEngine, footage: Path, ctx) -> None:  # noqa: ANN001
    with pytest.raises(rm.EngineError) as e:
        engine.run(CopyReq(src=footage, times=1), ctx)
    assert e.value.message == stays_here.WHY and e.value.kind == "unavailable"  # the step then runs here


def test_the_footage_itself_is_known_whatever_the_folder_of_the_work(one, helper):
    client, ctx, footage = one
    keep(footage.parent)
    refused(rm.RemoteEngine(ENGINE, client), footage, ctx)
    assert helper["pieces"] == helper["jobs"] == 0


@pytest.mark.parametrize(("after", "sent"), [("put_blob", 0), ("piece", 1), ("upload", 3)])
def test_a_mark_during_a_run_stops_the_sending(one, helper, monkeypatch, after, sent):
    """The owner says so just before the upload, after its first piece, and between the upload and the job."""
    client, ctx, footage = one
    if after == "put_blob":
        real = client.has_blob
        monkeypatch.setattr(client, "has_blob", lambda sha: real(sha) or keep(footage.parent) or False)
    else:
        real_put = Worker.put_chunk

        def put(self, sha, offset, data, final):  # noqa: ANN001, ANN202
            got = real_put(self, sha, offset, data, final)
            if after == "piece" or final:
                keep(footage.parent)
            return got

        monkeypatch.setattr(Worker, "put_chunk", put)
    refused(rm.RemoteEngine(ENGINE, client), footage, ctx)
    assert helper["pieces"] == sent and helper["jobs"] == 0


def test_two_helpers_are_not_said_to_be_gone(one, helper, monkeypatch):
    client, ctx, footage = one
    said: list[str] = []
    second = rm.Client(client.cfg)
    for c in (client, second):
        monkeypatch.setattr(c, "has_blob", lambda sha: keep(footage.parent) or False)
    refused(rm.RemoteEngine(ENGINE, client, members=[second], warn=said.append), footage, ctx)
    assert helper["pieces"] == helper["jobs"] == 0 and not said


# ------------------------------------------------------------------------------------------------ the other ways there
def test_no_other_way_leads_to_a_helper(ctx_factory, monkeypatch, one, helper):
    client, _, footage = one
    monkeypatch.setenv("RUSHES_REMOTE_URL", client.cfg.url)
    monkeypatch.setenv("RUSHES_REMOTE_TOKEN", TOKEN)
    ctx = ctx_factory(**{"hardware.remote": "on", "hardware.where.render": "remote", "hardware.where.matte": "remote"})
    keep(ctx.take)
    asked = helper["asked"]
    for stage in (None, "matte", "render"):
        assert ctx.for_stage(stage).p("hardware.remote") == "off"
    assert processors.Processors.of(ctx.for_stage("matte"), "matte_finish/tiles", footage, 100) is None
    assert encode.lane(ctx.for_stage("render")) == (None, stays_here.WHY)
    inner = ctx.take / "_rushes" / "log" / "clip"  # a clip of the footage log is read in a folder of its own
    inner.mkdir(parents=True)
    from rushes.pipeline import Ctx

    assert Ctx(take=inner, outdir=inner, profile=ctx.profile).p("hardware.remote") == "off"
    elsewhere = Ctx(take=ctx.take, outdir=footage.parent, profile=ctx.profile)
    assert elsewhere.p("hardware.remote") == "off"
    assert helper["asked"] == asked
    keep(ctx.take, False)
    assert ctx.p("hardware.remote") == "on"


# ------------------------------------------------------------------------------------------------ the mark
def test_renamed_and_then_cleaned(tmp_path):
    before = tmp_path / "before"
    before.mkdir()
    keep(before)
    after = before.rename(tmp_path / "after")
    assert stays_here.holds([after])  # seen by its mark: from now on by its name, too
    shutil.rmtree(after / "_rushes")
    assert stays_here.holds([after]) and stays_here.holds([after / "take.mp4"])
    keep(after, False)
    assert not stays_here.holds([after])


def test_a_list_that_cannot_be_read_now_sends_nothing(tmp_path, monkeypatch):
    def locked(f):  # noqa: ANN001, ANN202
        raise PermissionError(f)

    assert not stays_here.holds([tmp_path])
    monkeypatch.setattr(stays_here.lan, "read_doc", locked)
    assert stays_here.holds([tmp_path])
