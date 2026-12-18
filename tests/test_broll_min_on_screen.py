"""B-roll stays on screen long enough to take in (#407): the on-screen floor, phrase snapping, merge or drop, qa."""

from __future__ import annotations

from rushes import broll as B
from rushes.stages.broll import broll_gates
from rushes.timeline import frame_pieces

FPS = 30.0
SHORT = {"kind": "footage", "phrases": ["sea level"], "min_s": 0.8, "max_s": 1.4}  # a profile asking for a flash


def _words(text: str, step: float = 0.4, start: float = 0.0) -> list[dict]:
    return [{"w": w, "t0": start + k * step, "t1": start + k * step + 0.3, "i": k} for k, w in enumerate(text.split())]


def _sents(words: list[dict]) -> list[dict]:
    """One sentence per '.'-terminated run of words."""
    out, a = [], 0
    for k, w in enumerate(words):
        if w["w"] == "." or k == len(words) - 1:
            out.append({"id": len(out), "w0": a, "w1": k})
            a = k + 1
    return out


def _plan(words, inserts, chapters=None, runtime=30.0, sents=None, **cfg):  # noqa: ANN001
    pieces = frame_pieces([(0.0, runtime)], FPS)
    details = cfg.pop("details", None)
    c = {"max_per_min": 10, "min_gap_s": 0.0, "lead_s": 0.0, "join_guard_s": 0.0} | cfg
    s = _sents(words) if sents is None else sents
    return B.plan(words, s, pieces, chapters or [], runtime, FPS, inserts, c, details=details)


def _secs(sp: dict) -> float:
    return (sp["f1"] - sp["f0"]) / FPS


def test_floor_holds_a_short_insert_up_and_respects_the_stricter_min_s():
    # the sentence is about 1 s and max_s 1.4 s: before the floor this showed for about a second
    w = _words("sea level rise ." + " x" * 40)
    [sp] = _plan(w, {"globe": SHORT}).spans
    assert _secs(sp) >= 2.5 - 1 / FPS
    assert sp["min_on_screen_s"] == 2.5 and "min_on_screen_s (2.5 s)" in sp["reason"]
    assert "max_s 1.4 s raised" in sp["reason"]
    # a busy, detailed picture is held longer: the full BUSY_EXTRA_S at DATA_DETAIL
    [busy] = _plan(w, {"globe": SHORT}, details={"globe": B.DATA_DETAIL}).spans
    assert busy["min_on_screen_s"] == 2.5 + B.BUSY_EXTRA_S and _secs(busy) >= 4.0 - 1 / FPS
    assert B.on_screen_floor(2.5, 0.0) == 2.5 and B.on_screen_floor(0.0, 1.0) == 0.0
    # an insert's own larger min_s is the stricter floor and wins
    [own] = _plan(w, {"globe": {**SHORT, "min_s": 3.5, "max_s": 6.0}}).spans
    assert own["min_on_screen_s"] == 3.5 and abs(_secs(own) - 3.5) <= 1 / FPS
    # 0 turns the floor off: the profile's own min_s / max_s alone
    [off] = _plan(w, {"globe": SHORT}, min_on_screen_s=0.0).spans
    assert _secs(off) <= 1.4 + 1 / FPS


def test_a_short_span_ends_on_a_phrase_boundary_not_mid_phrase():
    # sentence 1 ends at 1.5 s; sentence 2 ends at 3.5 s: past the 2.5 s floor, inside max_s
    w = _words("sea level rise . it keeps going up . and more words follow here in a long run of talk .")
    [sp] = _plan(w, {"globe": {**SHORT, "max_s": 6.0}}).spans
    assert abs(sp["out1"] - w[8]["t1"]) <= 1 / FPS, (sp["out1"], w[8]["t1"])  # the end of "it keeps going up ."
    assert "phrase boundary" in sp["reason"]
    # a long next sentence with a pause after "up" (3.5 s): the pause is the boundary
    w2 = _words("sea level rise . and it keeps going up")
    w2 += _words("then the talk goes on and on and on without a stop .", start=w2[-1]["t1"] + 0.6)
    for k, x in enumerate(w2):
        x["i"] = k
    [sp2] = _plan(w2, {"globe": {**SHORT, "max_s": 6.0}}).spans
    assert abs(sp2["out1"] - w2[8]["t1"]) <= 1 / FPS, (sp2["out1"], w2[8]["t1"])
    # no boundary in reach of max_s: padded to the floor exactly
    [sp3] = _plan(_words("sea level rise ." + " x" * 40), {"globe": SHORT}).spans
    assert abs(_secs(sp3) - 2.5) <= 1 / FPS and "padded to min_on_screen_s" in sp3["reason"]


def test_short_inserts_merge_or_drop_instead_of_flashing_by():
    # two mentions of one insert 1.6 s apart: one span, not two flashes
    w = _words("sea level rise . sea level again . " + " x" * 40)
    p = _plan(w, {"globe": SHORT})
    assert len(p.spans) == 1 and p.spans[0]["merged"] and _secs(p.spans[0]) >= 2.5 - 1 / FPS
    # another insert spoken 1.2 s after, in a profile that spaces its pictures: the earlier one cannot stay up its
    # floor, so it is left out (the later one keeps its place: narration order never moves)
    w2 = _words("sea level and ice sheets melt ." + " x" * 40)
    ice = {"kind": "footage", "phrases": ["ice sheets"], "min_s": 0.8, "max_s": 3.0}
    p2 = _plan(w2, {"globe": SHORT, "ice": ice}, min_gap_s=0.5)
    assert [s["insert"] for s in p2.spans] == ["ice"]
    gone = next(d for d in p2.dropped if d["insert"] == "globe")
    assert "would flash by" in gone["reason"] and "'ice'" in gone["reason"]
    # a chapter starting 1 s in: the span cannot reach its floor inside its phrase, so it is dropped, not cut short
    p3 = _plan(_words("sea level rise ." + " x" * 40), {"globe": SHORT}, chapters=[{"t": 0.0}, {"t": 1.0}])
    assert p3.spans == [] and "cannot stay up min_on_screen_s" in p3.dropped[0]["reason"]


def test_a_montage_of_quick_inserts_keeps_every_shot_and_cuts_picture_to_picture():
    """A montage (pictures back to back, min_gap_s 0) is quick cuts on purpose: the floor never drops its shots."""
    w = _words("it adds captions b-roll camera moves and sound . then the talk goes on here for a while longer now .")
    quick = {"kind": "footage", "min_s": 0.9, "max_s": 1.4, "min_read_s": 0}
    ins = {
        "captions": quick | {"phrases": ["adds captions"]},
        "broll": quick | {"phrases": ["b-roll"]},
        "moves": quick | {"phrases": ["camera moves"]},
        "sound": quick | {"phrases": ["and sound"]},
    }
    p = _plan(w, ins, merge_gap_s=0.3)
    assert [s["insert"] for s in p.spans] == ["captions", "broll", "moves", "sound"], [d["reason"] for d in p.dropped]
    assert not any("flash" in d["reason"] or "cannot stay up" in d["reason"] for d in p.dropped)
    for a, b in zip(p.spans, p.spans[1:]):  # every montage shot cuts straight to the next picture
        assert a["montage"] and a["min_on_screen_s"] == 0.0 and a["f1"] == b["f0"] and a["join_out"] == b["id"]
        assert _secs(a) < 2.5 and "a montage shot" in a["reason"]
    # the last shot returns to the speaker, so it keeps the floor
    assert not p.spans[-1].get("montage") and _secs(p.spans[-1]) >= 2.5 - 1 / FPS
    gates, info = broll_gates({"fps": FPS, "min_on_screen_s": 2.5, "spans": p.spans})
    assert gates["broll_min_on_screen"] is True and len(info["broll_insert_durations"]) == 4


def test_qa_flags_an_insert_under_its_floor_and_lists_every_duration():
    sp = lambda i, f0, f1, **k: {"id": f"broll:{i:010x}", "insert": f"i{i}", "f0": f0, "f1": f1, **k}  # noqa: E731
    doc = {"fps": FPS, "min_on_screen_s": 2.5, "spans": [sp(1, 0, 33), sp(2, 300, 420, min_on_screen_s=4.0)]}
    gates, info = broll_gates(doc)
    assert gates["broll_min_on_screen"] is False
    assert [r["seconds"] for r in info["broll_insert_durations"]] == [1.1, 4.0]
    assert [r["id"] for r in info["broll_too_short"]] == [sp(1, 0, 0)["id"]]
    ok, info = broll_gates({**doc, "spans": [sp(1, 0, 75), sp(2, 300, 420, min_on_screen_s=4.0)]})
    assert ok["broll_min_on_screen"] is True and "broll_too_short" not in info
    # a span's own recorded floor is the bar, not just the profile's
    assert broll_gates({**doc, "spans": [sp(2, 300, 390, min_on_screen_s=4.0)]})[0]["broll_min_on_screen"] is False
    # a montage shot has no floor
    assert broll_gates({**doc, "spans": [sp(1, 0, 33, montage=True, min_on_screen_s=0.0)]})[0]["broll_min_on_screen"]
    # the floor off, or a broll.json from before it: not judged on it
    assert broll_gates({**doc, "min_on_screen_s": 0.0, "spans": [sp(1, 0, 33)]})[0]["broll_min_on_screen"] is True
    assert "broll_min_on_screen" not in broll_gates({"fps": FPS, "spans": [sp(1, 0, 33)]})[0]
