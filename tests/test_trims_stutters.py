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
    pytest.param("I c- can't do this today.", "I can't do this today.", id="one-letter"),
    pytest.param("There was one st- student there.", "There was one student there.", id="after-a-number"),
    pytest.param("The re- result was clear.", "The result was clear.", id="like-a-prefix"),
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


# A recogniser writes "T- shirt" for "T-shirt": half a word before a hyphen is a word of its own here, never a stumble.
# In each sentence a later word begins with the same letters.
WORDS_WITH_A_HYPHEN = [
    "I got a C- in chemistry class.",
    "He got an A- at school and a B- but was happy.",
    "She drove a C- class car.",
    "They landed on D- Day at dawn.",
    "We ran a t- test on the data.",
    "The e- economy is growing.",
    "I got a C- uh, in chemistry.",
    "I wore a T- shirt that was too big.",
    "The A- team at work won.",
    "An X- ray of the xylophone.",
    "The co- founder of the company left.",
    "The co- founder uh, of the company left.",
    "She met the co- uh, founder of it.",
    "An anti- war film about antique ships.",
    "She is very pro- She protests a lot.",
    "I like the car- they carried it here.",
    "We asked Rob- he robbed nobody.",
    "I love my car- It carries five people.",
    "This is a car- It carries five people.",
    "That was the end- It was the ending we wanted.",
    "We bought the house- the household was happy.",
    "She was in the play- in the playground.",
    "He is old- he is older than me.",
    "Das ist gut- das ist gute Arbeit.",
    "Es la casa- La casada vino.",
    "It was a no- nonsense approach.",
    "It is a day- to- day job in daylight.",
    "It is user- uh, friendly.",
    "Turn on the Wi- uh, Fi.",
    "The S- Series phones are new.",
    "He lives in the EU- It is European law.",
    "I met Jo- She joined last year.",
    "We do PR- It's pretty hard.",
    "I have a TV- It has a tvset.",
    "He has a PhD- He has a phdthesis.",
    "Coca- uh, Cola is sweet.",
    "It is AI- uh, powered.",
    "Wir nutzen KI- Es ist kinderleicht.",
    "Das ist Öl- Das ist ölig.",
    "Ich bin da- Ich bin dabei.",
    "Lui lo sa- lui lo sapeva già.",
    "Es para ti- Es para tiempos mejores.",
    "Jag vill få- jag vill fånga den.",
    "Dat is een ei- Dat is een eigen huis.",
    "Мы любим мир- мы любим мирную жизнь.",
    "Bu kız- bu kızı tanırım.",
    "Ez a nő- ez a nővér.",
    "Han är på en ö- han är på en öde strand.",
    "Ele é- ele élite.",
    "Кто я- кто ясно.",
    "Il a pu- il a publié son livre.",
    "Det är en ko- Det är en kompis.",
    "Dit is een ui- dit is een uitje.",
    "Eu disse oi- eu disse oito.",
    "Er sagt nö- er sagt nötig.",
    "It is 10 mb- it is 10 mbps.",
    "It took 24 h- it took 24 hours.",
    "We need two l- we need two litres.",
    "I love sci- fi- It's fiction.",
    "Hon har fin hy- hon har fin hylla.",
    "We had to re- record it.",
    "The pre- press work is done.",
    "The ex- the only one, was an expert.",
    "She is twenty- five and in her twenties.",
    "He won by forty- uh, two points.",
    "It was a well- uh, known place.",
    "My mother- in- law and her motherhood.",
    "We flew to New- uh, York that day.",
    "Jean- Pierre lives in the Jeanne building.",
    "Anne- Marie and the Annes met.",
    "They play in Baden- Württemberg, not in Badenweiler.",
    "Das sind die Vor- und Nachteile von Vorschlägen.",
    "Das sind die Vor- äh, und Nachteile von Vorschlägen.",
    "Es geht um die Nach- und Vor- und Vorsorge.",
    "Im Ein- oder Einzelhandel ist das so.",
    "Die Schr- und Schreibweise.",
    "We saw the and th- and there.",
    "It was about you fi- it was the fifth.",
    "Die Hin- bzw. Hinterseite ist blau.",
    "Er ist fünf- bis fünfzehnmal gefahren.",
    "Die U- Bahn und die Uhr.",
    "För- och nackdelar med förslag.",
    "In- en uitgang is hier.",
    "De voor- en nadelen van een voordeel.",
    "Le vice- président et ses vices.",
    "C'est un ex- ministre très expert.",
    "El vice- presidente y el vicio.",
    "Un ex- alumno muy experto.",
    "Il vice- direttore e i suoi vicini.",
    "O pré- natal e o preço.",
]


@pytest.mark.parametrize("said", WORDS_WITH_A_HYPHEN)
def test_a_word_with_a_hyphen_is_never_a_broken_start(said):
    words = take(said)
    fillers = {"uh", "äh", "er", "um"}  # the last two are words in German and sounds in English
    for lang in ("en", "de", "fr", "es", "it", "pt", "nl", "sv"):
        if lang == "en" and " er " in said:
            continue  # the sound "er" in English: a piece in front of it is broken off
        sent_of = {k: s["id"] for s in sentences_from_words(words) for k in range(s["w0"], s["w1"] + 1)}
        gone = {w for t in trims.detect(words, lang, sent_of=sent_of) for w in t["words"]}
        assert {trims.norm(w) for w in gone} <= fillers, lang
        assert trims.broken_words(words, lang) == set(), lang


@pytest.mark.parametrize(
    "said",
    [
        "I got a C- in chemistry class.",
        "Das sind die Vor- und Nachteile von Vorschlägen.",
        "I wore a T- shirt that was too big.",
        "The co- founder of the company left.",
        "An anti- war film about antique ships.",
        "She is twenty- five and in her twenties.",
        "The A- team at work won.",
    ],
)
def test_a_word_with_a_hyphen_is_heard_and_written(tmp_path, said):
    edl, heard, shown, r = edit(tmp_path, said)
    assert heard == shown == said and "caption_dropped_words" not in edl
    assert all(r.gates.values())


@pytest.mark.parametrize(
    ("said", "kept", "lang"),
    [
        ("It's a fi- it's the fifth of them.", "it's the fifth of them.", "en"),
        ("He lives in the st- in the street.", "He lives in the street.", "en"),
        ("He gave it a fi- uh, a fifth time.", "He gave it a fifth time.", "en"),
        ("We went to the st- we went to the store.", "we went to the store.", "en"),
        ("They had a re- so this is it.", "They had a re- so this is it.", "en"),
        ("I love th- the sea.", "I love the sea.", "en"),
        ("I w- want to go.", "I want to go.", "en"),
        ("W- We went home.", "We went home.", "en"),
        ("It fell a fi- So it's the fifth time.", "It fell So it's the fifth time.", "en"),
        ("Er wohnt in der Sch- in der Schule.", "Er wohnt in der Schule.", "de"),
        ("Das ist ein fü- Es ist der fünfte Tag.", "Das ist Es ist der fünfte Tag.", "de"),
        ("Das ist die neue Sch- die neue Schule.", "Das ist die neue Schule.", "de"),
        ("On va à la m- à la maison.", "On va à la maison.", "fr"),
        ("Vamos en la pl- en la plaza.", "Vamos en la plaza.", "es"),
        ("Hij zit in de sch- in de school.", "Hij zit in de school.", "nl"),
        # nothing is lost with it: what was said once stays
        ("What do I live for a fi- It's the fifth.", "What do I live for It's the fifth.", "en"),
        ("This is for you a fi- It's the fifth of them.", "This is for you It's the fifth of them.", "en"),
        ("It's not a fi- it's the fifth of them.", "It's not it's the fifth of them.", "en"),
        ("He gave it to you in a fi- It has a fifth.", "He gave it to you in It has a fifth.", "en"),
        ("He gave it to you fi- it has a fifth.", "He gave it to you fi- it has a fifth.", "en"),
        ("That was a fi- It was the fifth.", "It was the fifth.", "en"),
        ("It was about a fi- It was the fifth.", "It was about It was the fifth.", "en"),
        ("That was it, a fi- It was the fifth.", "That was it, It was the fifth.", "en"),
        ("I saw that fi- It's the fifth.", "I saw that It's the fifth.", "en"),
    ],
)
def test_a_broken_start_goes_and_nothing_else(said, kept, lang):
    words = take(said)
    sent_of = {k: s["id"] for s in sentences_from_words(words) for k in range(s["w0"], s["w1"] + 1)}
    gone = {k for t in trims.detect(words, lang, sent_of=sent_of) for k in range(t["w0"], t["w1"] + 1)}
    assert " ".join(w["w"] for k, w in enumerate(words) if k not in gone) == kept


TABLE = (Path(__file__).parent / "data" / "broken-words.txt").read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize("captions", [False, True], ids=["sound", "captions"])
def test_the_table_of_broken_words(captions):
    """Over 300 sentences: every stutter goes, and no word with a hyphen."""
    rows = [r.removeprefix("captions ") for r in TABLE if r and r[0] != "#" and captions >= r.startswith("captions ")]
    assert len(rows) > 300
    wrong = []
    for row in rows:
        lang, said = row.split("|", 1)
        words = take(said.replace("[", "").replace("]", ""))
        want = {k for k, w in enumerate(said.split()) if w[0] == "["}
        sent_of = {k: s["id"] for s in sentences_from_words(words) for k in range(s["w0"], s["w1"] + 1)}
        found = trims.detect(words, lang, sent_of=sent_of)
        gone = {k for t in found for k in range(t["w0"], t["w1"] + 1)}
        if captions:
            gone |= trims.broken_words(words, lang, guess=True)
        gone -= {k for k, w in enumerate(words) if trims.norm(w["w"]) in {"uh", "um", "äh"}}
        if gone != want:
            wrong.append((said, [words[k]["w"] for k in sorted(gone)]))
    assert wrong == []


def test_a_single_letter_before_a_dash_needs_a_second_witness():
    """ "r-" may be the letter the speaker names: only a storyboard that did not hear it says that it is none."""
    for said in ("The radius is r- It's really simple.", "The sum is r- the sum is really small."):
        assert found_in(said) == [] and trims.broken_words(take(said)) == set()
        assert "r-" in found_in(said, unsure=True)[0][1]


def test_a_known_form_goes_only_with_a_second_witness():
    assert found_in("We ran a t- test on it.") == []
    assert found_in("We ran a t- test on it.", unsure=True) == [("false_start", "t-")]


def test_an_english_start_has_four_words_to_be_completed():
    near = take("It was an inte- It is an interesting one.")
    far = take("It was an inte- It is also an interesting one.")
    assert 3 in trims.broken_words(near) and not trims.lost_negations(near, {3})
    assert trims.lost_negations(near, {3}, "sv") == {3}
    assert 3 not in trims.broken_words(far) and trims.lost_negations(far, {3}) == {3}


def test_a_piece_that_could_be_a_word_goes_only_with_a_second_witness():
    """Nothing in the words tells "the scho- the school" from "my car- It carries five": the approved storyboard does."""
    for said, gone in (("He is in the scho- in the school.", "in the scho-"), ("I love my car- It carries five.", "my car-")):
        assert found_in(said) == []
        assert found_in(said, unsure=True) == [("false_start", gone)]


@pytest.mark.parametrize(
    ("said", "gone"),
    [
        ("I do not- uh, eat meat.", '"not-"'),
        ("I do not- uh, not everyone agrees.", '"not-"'),
        ("It is not- it is notable.", '"not-"'),
        ("It is not- nothing.", '"not-"'),
        ("That was a sin- It was a single word.", '"sin-"'),
    ],
)
def test_a_negation_that_is_cut_is_reported(tmp_path, said, gone):
    """The cut of a piece the speaker went on from stays as it was, but nobody has to find out by listening."""
    edl, heard, _, _ = edit(tmp_path, said)
    assert gone.strip('"') not in heard
    (note,) = [w for w in edl["warnings"] if "opposite" in w]
    assert gone in note and "keep_trims" in note


@pytest.mark.parametrize(
    "said",
    [
        "I did no- not see it.",
        "No- Nobody knew.",
        "The cli- climate is not warm.",
        "It is inte- interesting.",
        "I do not- not see it.",
        "I'm not- I'm not sure.",
        "We never- we never went.",
        "We drove no- north.",
    ],
)
def test_a_stutter_in_front_of_the_negation_is_no_news(tmp_path, said):
    edl, heard, _, _ = edit(tmp_path, said)
    assert "- " not in heard and not [w for w in edl["warnings"] if "opposite" in w]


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
