# ruff: noqa: F811  (pytest fixtures imported from test_serve_api and taken by name)
"""Steering a take from the Review screen, end to end through the real serve app (#602): drag a cut edge, Apply,
re-run the cut stage, drag it back, Apply, re-run. The final cut is the first one again, and edits.json is back to
what it was. The routes are the studio's own (GET review-pack, POST feedback, POST feedback/apply); the cut stage runs
in process on a synthetic take (words, sentences and a voice track), where `POST run` would run it in a subprocess."""

import json

import numpy as np
import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")

from .test_feedback_edges import STARTS, TEXT  # noqa: E402
from .test_serve_api import AUTH, make_client, root  # noqa: E402,F401

RUN = "take1/_rushes/talking-head"
Q = "?profile=talking-head"


def _take(root):
    """take1 with the work files the cut stage reads: four sentences of four words; edits.json cuts sentence 1."""
    import soundfile as sf

    from rushes.pipeline import Ctx
    from rushes.profiles import load

    from .test_edges import sentences_from_words, words_of

    spec = []
    for text, t in zip(TEXT, STARTS):
        spec += [(w, round(t + k * 0.375, 3), round(t + k * 0.375 + 0.3, 3)) for k, w in enumerate(text.split())]
    words = words_of(spec, True)
    sents = sentences_from_words(words, end_t=10.0)
    take = root / "take1"
    ctx = Ctx(take=take, outdir=root / RUN, profile=load("talking-head", hardware="cpu"))
    ctx.w("words.json").write_text(json.dumps({"schema": "rushes.words/1", "words": words}))
    ctx.w("sentences.json").write_text(json.dumps({"schema": "rushes.sentences/1", "sentences": sents}))
    ctx.w("ingest.json").write_text(json.dumps({"main": str(take / "take.mp4"), "duration": 10.0, "fps": 30.0}))
    ctx.w("transcribe.json").write_text(json.dumps({"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": "asr"}))
    rate = 16000
    t = np.arange(10 * rate) / rate
    x = 0.0005 * np.random.default_rng(0).standard_normal(len(t))
    for s in sents:
        m = (t >= s["t0"]) & (t < s["t1"])
        u = (t[m] - s["t0"]) / (s["t1"] - s["t0"])
        x[m] += 0.3 * np.sin(2 * np.pi * (t[m] - s["t0"]) * (150 - 30 * u))
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), rate)
    (take / "edits.json").write_text(json.dumps({"schema": "rushes.edits/2", "cut": [1]}, indent=2))


def _recut(root) -> dict:
    """Re-run the cut stage (a fresh Ctx, as a new run gets) and return the EDL it wrote."""
    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages.cut import cut

    ctx = Ctx(take=root / "take1", outdir=root / RUN, profile=load("talking-head", hardware="cpu"))
    cut(ctx)
    edl = json.loads(ctx.w("edl.json").read_text())
    return {"kept": edl["kept_sentences"], "pieces": [(p["src0"], p["src1"], p.get("sids")) for p in edl["pieces"]]}


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_drag_apply_rerun_then_drag_back_restores_the_cut_and_edits_json(root):
    _take(root)
    c = make_client(root)
    edits0 = (root / "take1" / "edits.json").read_text()
    first = _recut(root)
    assert first["kept"] == [0, 2, 3]

    # drag the end of the piece holding sentences 2 and 3 in past sentence 3's middle, save, Apply
    pack = _ok(c.get(f"/api/takes/take1/review-pack{Q}", headers=AUTH))
    piece = next(p for p in pack["cuts"] if 3 in p["sids"])
    s3 = next(s for s in piece["sentences"] if s["sid"] == 3)
    drag = {"id": piece["id"], "rev": piece["rev"], "action": "change", "edges": {"src1": round(s3["src0"], 3)}}
    _ok(c.post(f"/api/takes/take1/feedback{Q}", json={"schema": "rushes.feedback/1", "decisions": [drag]}, headers=AUTH))
    d = _ok(c.post(f"/api/takes/take1/feedback/apply{Q}", json={}, headers=AUTH))
    assert d["edits_changed"] and d["rerun_from"] == "cut" and "--from" not in d["next"]
    assert json.loads((root / "take1" / "edits.json").read_text())["cut"] == [1, 3]
    second = _recut(root)
    assert second["kept"] == [0, 2]

    # the re-run renamed the piece; drag its end back out to where it was. The file still holds the first drag (an
    # older studio kept it): save and apply skip it as applied, by the applied-log
    pack = _ok(c.get(f"/api/takes/take1/review-pack{Q}", headers=AUTH))
    again = next(p for p in pack["cuts"] if 2 in p["sids"])
    assert again["id"] != piece["id"]
    back = {"id": again["id"], "rev": again["rev"], "action": "change", "edges": {"src1": piece["src1"]}}
    _ok(c.post(f"/api/takes/take1/feedback{Q}", json={"schema": "rushes.feedback/1", "decisions": [drag, back]}, headers=AUTH))
    d = _ok(c.post(f"/api/takes/take1/feedback/apply{Q}", json={}, headers=AUTH))
    assert d["edits_changed"] and [a["id"] for a in d["already"]] == [drag["id"]]
    assert json.loads((root / "take1" / "edits.json").read_text()) == json.loads(edits0)
    assert _recut(root) == first

    # nothing new: Apply changes nothing and names no re-run
    d = _ok(c.post(f"/api/takes/take1/feedback/apply{Q}", json={}, headers=AUTH))
    assert not d["edits_changed"] and d["rerun_from"] is None and d["next"] is None
