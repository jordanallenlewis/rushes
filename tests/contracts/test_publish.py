"""Layer-1 contract of the publish family (DESIGN 8.3): the YouTube Data API calls made through
google-api-python-client are the ones components/registry.yaml states."""

from __future__ import annotations

import sys
import types

import pytest

from rushes import contracts
from rushes.publish import youtube

CONTRACT = contracts.invocation("google-api-python-client")


class _Req:
    def __init__(self, resp):
        self.resp = resp

    def next_chunk(self):
        return None, self.resp

    def execute(self):
        return self.resp


class _YT:
    """Records every videos() call; reports the requested privacy back as stored."""

    def __init__(self):
        self.calls: list = []

    def videos(self):
        return self

    def insert(self, **kw):
        self.calls.append(("insert", kw))
        return _Req({"id": "vid1"})

    def list(self, **kw):
        self.calls.append(("list", kw))
        stored = self.calls[0][1]["body"]["status"]["privacyStatus"]
        return _Req({"items": [{"status": {"privacyStatus": stored}}]})


@pytest.fixture
def capture(monkeypatch, tmp_path):
    """Runs youtube.upload with a recorder in place of the API client and of MediaFileUpload."""
    media: list = []
    http = types.ModuleType("googleapiclient.http")
    http.MediaFileUpload = lambda path, **kw: media.append(kw) or kw  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "googleapiclient", types.ModuleType("googleapiclient"))
    monkeypatch.setitem(sys.modules, "googleapiclient.http", http)
    video = tmp_path / "x.mp4"
    video.write_bytes(b"0" * 10)
    yt = _YT()
    youtube.upload(
        {"video": str(video), "snippet": {"title": "A title", "description": "d"}, "status": {"containsSyntheticMedia": False}},
        service=yt,
    )
    return yt.calls, media


def test_the_upload_honours_the_contract(capture):
    calls, media = capture
    (op, insert), (op2, listed) = calls
    want = CONTRACT["insert"]
    assert (op, op2) == ("insert", "list") and insert["part"] == want["part"]
    assert contracts.kwarg_mismatches(insert["body"]["status"], want["status"]) == []
    assert insert["body"]["paidProductPlacementDetails"] == want["paidProductPlacementDetails"]
    assert contracts.kwarg_mismatches(media[0], CONTRACT["media"]) == []
    assert listed == {"part": CONTRACT["read_back"]["part"], "id": "vid1"}
    assert youtube.SCOPES == CONTRACT["scopes"]


@pytest.mark.parametrize("key", ["privacyStatus", "selfDeclaredMadeForKids", "containsSyntheticMedia"])
def test_a_mutated_status_fails_the_contract(capture, key):
    calls, _ = capture
    status = calls[0][1]["body"]["status"]
    want = CONTRACT["insert"]["status"]
    assert contracts.kwarg_mismatches({k: v for k, v in status.items() if k != key}, want) == [
        f"{key}: missing (contract: {want[key]!r})"
    ]
    assert contracts.kwarg_mismatches(dict(status, **{key: "public" if key == "privacyStatus" else True}), want)
