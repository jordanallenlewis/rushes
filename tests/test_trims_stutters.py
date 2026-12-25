"""#692: word stutters, self-corrections and long filled pauses leave the sound; lists and emphasis stay; the captions
and QA never hide a repeat that is still heard."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from rushes import trims
from rushes.stages.transcribe import sentences_from_words

RATE = 16000


def take(text: str) -> list[dict]:
    """Aligned words, 0.3 s each, 0.12 s apart; ``<1.8>`` is a longer pause."""
    t, out = 0.6, []
    for tok in text.split():
        if tok.startswith("<"):
            t += float(tok[1:-1])
            continue
        out.append({"i": len(out), "w": tok, "t0": round(t, 3), "t1": round(t + 0.3, 3), "aligned": True})
        t += 0.42
    return out


def found_in(text: str, **kw) -> list[tuple[str, str]]:
    words = take(text)
    sent_of = {k: s["id"] for s in sentences_from_words(words) for k in range(s["w0"], s["w1"] + 1)}
    return [(t["reason"], " ".join(t["words"])) for t in trims.detect(words, "en", sent_of=sent_of, **kw)]


def edit(tmp_path, text: str, **values):
    """Cut ``text`` (tone under every word) with the talking-head profile as it ships -> (edl, heard, captions, qa)."""
    import soundfile as sf

    from rushes.pipeline import Ctx
    from rushes.profiles import load
    from rushes.stages import qa
    from rushes.stages.captions import caption_skip, output_words
    from rushes.stages.cut import build_edl

    prof = load("talking-head", hardware="cpu")
    prof.values.update(values)
    ctx = Ctx(take=tmp_path, outdir=tmp_path / "run", profile=prof)
    words = take(text)
    dur = words[-1]["t1"] + 1.0
    docs = {
        "words": {"schema": "rushes.words/1", "words": words},
        "sentences": {"schema": "rushes.sentences/1", "sentences": sentences_from_words(words)},
        "ingest": {"main": str(tmp_path / "take.mp4"), "duration": dur, "fps": 30.0},
        "transcribe": {"schema": "rushes.transcribe/1", "engine": "whisper.cpp", "timing": "aligned"},
    }
    for name, doc in docs.items():
        ctx.w(f"{name}.json").write_text(json.dumps(doc))
    t = np.arange(int(dur * RATE)) / RATE
    x = 0.002 * np.random.default_rng(0).standard_normal(len(t))
    for w in words:
        m = (t >= w["t0"]) & (t < w["t1"])
        x[m] = 0.3 * np.sin(2 * np.pi * 140 * t[m])
    sf.write(ctx.w("voice.wav"), x.astype(np.float32), RATE)
    edl = build_edl(ctx)
    heard = output_words(words, edl["pieces"], set(edl.get("trimmed_words") or []))
    shown = output_words(words, edl["pieces"], caption_skip(edl))
    ctx.w("words_out.json").write_text(json.dumps({"schema": "rushes.words_out/1", "words": shown}))
    r = qa.QARun(ctx=ctx, Q={}, master=Path("unused.mp4"), probe={})
    qa.disfluency_family(r)
    return edl, " ".join(w[2] for w in heard), " ".join(w[2] for w in shown), r


# --- what the cut removes -------------------------------------------------------------------------------------------

PATTERNS = [
    pytest.param(
        "And today we're, we're, we're still seeing that change.", "And today we're still seeing that change.", id="stutter"
    ),
    pytest.param(
        "We take data from other, uh... uh... other sources of data.", "We take data from other sources of data.", id="filled"
    ),
    pytest.param(
        "We take data from other, uh... <1.8> uh... <1.8> other sources of data.",
        "We take data from other sources of data.",
        id="long-filled",
    ),
    pytest.param(
        "People use the, the weather product, or, or the model data.",
        "People use the weather product, or the model data.",
        id="two-doubles",
    ),
    pytest.param(
        "I think we were the first person, we were the first people to do it.",
        "I think we were the first people to do it.",
        id="correction",
    ),
    pytest.param("She lived in New- uh, Washington for a while.", "She lived in Washington for a while.", id="cut-off-word"),
    pytest.param("It measures the cli- climate from space.", "It measures the climate from space.", id="word-fragment"),
    pytest.param(
        "It rose 2 degrees a fi- It's the fifth of an ice age.",
        "It rose 2 degrees It's the fifth of an ice age.",
        id="broken-start",
    ),
    pytest.param("This is a fi- It's the fifth of them.", "It's the fifth of them.", id="broken-sentence"),
    pytest.param("We need about a fi- a fifth of it.", "We need about a fifth of it.", id="broken-article"),
    pytest.param("The probe is, is sitting on the surface.", "The probe is sitting on the surface.", id="auxiliary"),
]


@pytest.mark.parametrize(("said", "kept"), PATTERNS)
def test_the_default_trims_cut_it_from_the_sound_and_the_captions(tmp_path, said, kept):
    edl, heard, shown, r = edit(tmp_path, said)
    assert not edl["reject"]
    assert heard == kept and shown == kept
    assert "caption_dropped_words" not in edl
    assert r.gates and all(r.gates.values()), r.info["disfluency"]


# --- what stays -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "The day before, and the year before, and the year before that were warm.",
        "We saw heat, we saw rain, we saw wind.",
        "We saw heat, we saw rain, and we saw wind.",
        "It was a very, very, very good day.",
        "It is much, much warmer now.",
        "No, no, no that is fine.",
        "It happened again and again and again.",
        "The code is 5 5 5 1 2.",
        "Both pre- and post-war houses.",
        "It is a well- known thing.",
        "What it is is that I had had enough.",
    ],
)
def test_lists_and_emphasis_are_not_stutters(said):
    assert found_in(said) == []
    assert trims.leftovers(take(said)) == {k: [] for k in ("fillers", "repeated", "false_starts", "repeats", "doubles")}


def test_a_stutter_inside_a_list_is_still_found():
    assert found_in("We saw heat, we saw the, the rain, we saw wind.") == [("repeat", "the,")]


def qa_again(r):
    from rushes.stages import qa

    again = qa.QARun(ctx=r.ctx, Q={}, master=r.master, probe={})
    qa.disfluency_family(again)
    return again


def test_restarts_with_nothing_but_function_words_are_not_a_list():
    got = found_in("We saw the, we saw a, we saw the first storm.")
    assert got == [("false_start", "We saw the,"), ("false_start", "we saw a,")]


# --- sentences ------------------------------------------------------------------------------------------------------


def test_a_hesitation_the_speaker_resumes_from_does_not_end_the_sentence():
    assert len(sentences_from_words(take("We take data from other, uh... <1.8> uh... <1.8> other sources."))) == 1
    assert len(sentences_from_words(take("We take data from, uh... satellites."))) == 1


def test_real_sentence_ends_stay():
    assert len(sentences_from_words(take("We take data from space. Uh, we like it."))) == 2
    assert len(sentences_from_words(take("We take data from space uh... The next part is new."))) == 2
    assert len(sentences_from_words(take("We take data from space <1.8> we like it."))) == 2


# --- never hidden ---------------------------------------------------------------------------------------------------


def test_a_repeat_the_cut_must_keep_is_captioned_and_reported(tmp_path):
    """No clean cut (here: every removal is under ``cut.min_trim``): the stutter stays in the sound, so the captions show
    it and QA says so in a notice with the reason: no setting or second run would change it."""
    edl, heard, shown, r = edit(tmp_path, "People use the, the weather product.", **{"cut.min_trim": 9.0})
    assert heard == shown == "People use the, the weather product."
    assert r.gates["edit_no_doubles"] is True
    assert [(k["words"], k["why"]) for k in r.info["disfluency"]["kept"]] == [("the,", "tight")]
    assert any('"the,"' in n and "no room for a clean cut" in n for n in r.notices)


def test_qa_judges_the_repeats_that_are_heard_not_the_captions(tmp_path):
    """With captions.clean_repeats a profile may show a kept phrase once; QA still hears it twice."""
    said = "It was in the, in the late seventies."
    edl, heard, shown, r = edit(tmp_path, said, **{"cut.min_trim": 9.0, "captions.clean_repeats": True})
    assert heard == said and shown == "It was in the late seventies."
    assert [k["words"] for k in r.info["disfluency"]["kept"]] == ["in the,"]  # the cut refused it: said, not failed
    doc = json.loads(r.ctx.w("trims.json").read_text())
    r.ctx.w("trims.json").write_text(json.dumps({**doc, "items": []}))  # one the cut never saw is a fault
    r = qa_again(r)
    assert r.gates["edit_no_repeats"] is False


def test_profiles_cut_stutters_by_default_and_captions_show_what_is_heard():
    from rushes.profiles import load

    for name, want in (("talking-head", "remove"), ("short-vertical", "remove"), ("screen-tutorial", "remove"), ("vlog", "keep")):
        p = load(name, hardware="cpu")
        assert p.get("cut.repeats") == want, name
        assert p.get("captions.clean_repeats") is False, name


@pytest.mark.parametrize(
    "said",
    [
        "Ice cores in Greenland, in the Alps, in Antarctica.",
        "We have satellites, we have lots of weather monitoring.",
        "About energy, about climate, and about our place.",
        "What we might expect, what we might need to be planning for.",
        "To evaluate those models, to evaluate those conclusions.",
        "There were weather stations, there were efforts.",
        "Through the last 2 ,000 years, through the Holocene.",
        "We saw 12 birds, we saw 13 birds.",
        "We visited May, we visited June.",
    ],
)
def test_parallel_content_survives_and_is_reviewable(tmp_path, said):
    from rushes.review_pack import build

    assert found_in(said) == []
    _, heard, shown, run = edit(tmp_path, said)
    assert heard == shown == said
    pack = build(run.ctx.outdir, take=tmp_path)
    assert any(t["action"] == "keep" and t["why"] == "parallel_list" for t in pack["trims"])


def test_only_the_next_phrase_can_supply_the_missing_content():
    assert found_in("We saw 12 birds, we saw 13 birds, we saw 12 birds.") == []
    assert found_in("We saw one, we saw two.") == []
    assert found_in("We saw 12 birds, we saw those 12 birds.") == [("false_start", "We saw 12 birds,")]


@pytest.mark.parametrize(
    ("said", "cut"),
    [
        ("We can open the, we can build the model.", "We can open the,"),
        ("You need to open the, you need to click the button.", "You need to open the,"),
        ("We should probably start with, we should start by looking at the data.", "We should probably start with,"),
    ],
)
def test_a_phrase_that_trails_off_is_no_list_item(said, cut):
    assert found_in(said) == [("false_start", cut)]


def test_a_number_or_name_stays_even_when_the_phrase_trails_off():
    assert found_in("We saw 12 of the, we saw a few birds.") == []
    assert found_in("We flew to Greenland with the, we flew to the coast.") == []
