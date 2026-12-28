"""Automatic headlines must keep the meaning of the original sentence."""

from __future__ import annotations

import json

import pytest

from rushes.artifacts import write_artifact
from rushes.llm import TierAnswer
from rushes.stages import thumbnails as stage
from rushes.thumbs import concept, creative
from rushes.thumbs.band import fallback_headlines, headline_words
from rushes.thumbs.creative import CreativeRequest
from rushes.thumbs.said import fault, own_words_fault

from .test_thumbs import _stage_ctx, ffmpeg_only
from .test_thumbs_concept import _concept

TALK = (
    "The results went in the other direction. We start from a higher baseline than before. The climate warmed a fifth faster. "
    "It is only 10 degrees between us and the last ice age. We can't stop the melting ice. "
    "So the moon mission works, and everybody knows it. Ice is melting. The crew never returned 12 samples from the moon. "
    "Apollo returned 40 rocks in July. Why does the ice melt? Nobody knows why ice melts. If the ice melts, we lose the coast. "
    "Um, the river um rose 2 meters. Some say the earth is flat. There are more than 20 rivers here. Stop burning coal. "
    "Higher baseline. Climate change. It could have warmed 9 degrees."
)


# ---- words


@pytest.mark.parametrize(
    "scrap",
    "other direction|higher baseline|warmed a fifth|melting ice|the moon mission|the results went|results went other direction|"
    "climate change|20 rivers|10 degrees|lose the coast|the ice melts|earth is flat|crew never returned|only 10|ice".split("|"),
)
def test_a_scrap_of_a_sentence_is_refused(scrap):
    """The first two stood on the thumbnails of a finished interview; "20 rivers" and "10 degrees" lost their "only"."""
    assert fault(scrap.upper(), [TALK])


@pytest.mark.parametrize(
    "line",
    ["Ice is melting", "Why does the ice melt?", "Stop burning coal", "We can't stop the melting ice"],
)
def test_words_that_say_something_pass(line):
    assert fault(line.upper(), [TALK]) is None


@pytest.mark.parametrize(
    "line", ["WE CAN STOP", "ICE WARMED CLIMATE", "ROCKS RETURNED", "RETURNED 12 SAMPLES", "WARMED 9 DEGREES"]
)
def test_words_that_are_not_said_are_refused(line):
    """Every word of "we can stop" was found in "we can't stop", and 12 samples were never returned."""
    assert fault(line, [TALK])


@pytest.mark.parametrize(
    ("talk", "line"),
    [
        ("The bridge did not kill 20 people.", "20 people"),
        ("We don't have 5 cats.", "5 cats"),
        ("Only one in 5 people is ill.", "5 people"),
        ("There are between 5 and 10 rivers.", "10 rivers"),
        ("It is only 10 percent warmer.", "only 10 percent"),
        ("The ice will vanish, if we do nothing.", "ice will vanish"),
        ("It is a rumor that the storm killed 20 people.", "killed 20 people"),
        ("He denied that Apollo returned 12 samples.", "returned 12 samples"),
        ("The moon landing was faked, according to some people.", "moon landing was faked"),
        ("The engine exploded, but only in the simulation.", "engine exploded"),
        ("My daughter asked me, why don't you stop it?", "my daughter asked me"),
        ("It is dangerous to stop taking your medicine.", "stop taking your medicine"),
        ("Why do you build rockets?", "build rockets"),
        ("The crew collected and returned 40 rocks.", "crew collected"),
        ("Ice is melting and cracking.", "ice is melting"),
        ("Many people want and need water.", "many people want"),
        ("We visited the united states, and it rained.", "the united states"),
        ("You need flour, water and salt.", "you need flour water"),
        ("Rent has doubled since 2015.", "rent has doubled since"),
        ("In the 1990s we had 12 stations.", "1990s we had 12 stations"),
        ("The river um lands on a rock.", "lands on a rock"),
        ("The crew quickly returned 12 samples.", "crew returned 12 samples"),
        ("The flour, water works.", "flour water works"),
        ("They say the storm killed 20 people.", "killed 20 people"),
        ("My daughter asked me, and she wanted ice cream.", "my daughter asked me"),
        ("3 trees, if any, survived.", "3 trees"),
        ("The ice is old. It is melting.", "it is melting"),
        ("Why ice melts at sea is known.", "why ice melts"),
        ("Stop burning coal near rivers.", "stop burning coal"),
        ("1969 rocks were found.", "1969 rocks"),
        ("We saw 2 million people.", "million people"),
        ("The climate class change.", "climate class change"),
        ("About 90% of the heat stays.", "90 of the heat"),
        ("The ice will vanish this year, if we do nothing.", "ice will vanish"),
        ("The bridge never collapsed during the night, but in the morning.", "bridge never collapsed"),
        ("The moon landing was faked in 1969, they claim.", "moon landing was faked"),
        ("Nobody works on Sunday.", "nobody works"),
        ("They claim the storm killed 20 people.", "killed 20 people"),
        ("Supposedly the storm killed 20 people.", "killed 20 people"),
        ("The storm killed 20 people, which is a lie.", "killed 20 people"),
        ("The storm killed 20 people, they claim.", "20 people"),
        ("The crew survived and that is a lie.", "crew survived"),
        ("It was -20 degrees.", "20 degrees"),
        ("Did the storm kill 20 people?", "20 people"),
        ("The storm could have killed 20 people.", "20 people"),
        ("We nearly lost 20 people.", "20 people"),
        ("In the film the storm killed 20 people.", "killed 20 people"),
    ],
)
def test_a_line_that_leaves_out_what_changes_it_is_refused(talk, line):
    """Denied, doubted, told by others, bound to a condition, or without its object."""
    assert fault(line, [talk])


def test_in_another_language_only_a_whole_sentence_passes():
    talk = "Das Eis schmilzt schnell. Der Winter kommt wieder zurück und alle frieren sehr. Wir haben das Haus gebaut. " * 3
    assert fault("Das Eis schmilzt schnell", [talk]) is None
    assert fault("der Winter", [talk]) and fault("Eis schmilzt", [talk])


def test_every_word_is_a_whole_word():
    """Letters outside A to Z were dropped: "Café" became "CAF" and "Zürich" "ZRICH"."""
    assert fallback_headlines([], "Café Zürich closes")[0][0] == ["CAFÉ", "ZÜRICH", "CLOSES"]
    assert headline_words([], "Don’t *stop*")[0] == ["DON'T", "STOP"]
    assert creative._title_words("Why the Café can't open") == []
    assert creative._title_words("The Café can't open") == ["THE", "CAFÉ", "CAN'T", "OPEN"]
    # the fonts have no such letters: half of a line is worse than none
    assert fallback_headlines([], "Die Brücke von Київ") == [([], set())]
    assert not headline_words([], "Folge 3 → Київ")[0]


def _request(**changes):
    values = dict(title="What the ice tells us", transcript_excerpt=TALK, onscreen_text=[], frame_notes="", canvas={})
    return CreativeRequest(**{**values, **changes})


def _option(*lines, claim="ice"):
    rows = [{"text": line, "emphasis": i == 0, "color": "white"} for i, line in enumerate(lines)]
    return {"lines": rows, "claim": claim, "subject_side": "left", "mood": "cool"}


def _reply(*options):
    options = [options[i % len(options)] for i in range(6)]
    return {"schema": creative.SCHEMA_ID, "plate_topic": "frozen landscape", "options": options}


def test_an_excerpt_that_starts_in_mid_sentence_makes_no_sentence():
    whole = "Nobody ever said that ice is melting. Right."
    cut = _request(transcript_excerpt="ice is melting. Right.", spoken=whole)
    assert creative.validate_creative(_reply(_option("ICE IS", "MELTING")), cut)
    assert not creative.validate_creative(_reply(_option("ICE IS", "MELTING")), _request())


def _doc(ctx) -> dict:  # noqa: ANN001
    return json.loads(ctx.o("thumbnails.json").read_text())


def _title(ctx, title: str, tier: str = "profile") -> None:  # noqa: ANN001
    ctx.o("meta.json").parent.mkdir(parents=True, exist_ok=True)
    ctx.o("meta.json").write_text(json.dumps({"snippet": {"title": title}}))
    ctx.w("copy.json").write_text(json.dumps({"title_source": {"tier": tier, "why": "", "title": title}}))


def _says(ctx, text: str, every: float = 0.1) -> None:  # noqa: ANN001
    rows = [{"w": w, "t0": i * every, "t1": (i + 0.8) * every} for i, w in enumerate(text.split())]
    write_artifact(ctx.w("words.json"), "words", rows)


def test_a_folders_name_that_a_person_gave_only_has_to_be_clear(ctx_factory):
    ctx = ctx_factory()
    _title(ctx, "Iceland Road Trip", "folder")
    assert stage._title_needs_context(ctx, "Iceland Road Trip", []) is None


def test_a_title_keeps_its_signs():
    assert fallback_headlines([], "Why 3×3 wins")[0][0] == ["WHY", "3×3", "WINS"]
    assert fallback_headlines([], "C# for $100")[0][0] == ["C#", "FOR", "$100"]
    assert headline_words([], "5 µm accuracy")[0] == ["5", "µM", "ACCURACY"]
    for title in ("Why 3×3 wins", "50% off", "Living at -40 degrees", "10,000 people came", "5:30 morning routine"):
        assert not creative.fits_plain(title), title  # its lines have no signs


@pytest.mark.parametrize(
    ("line", "talk"),
    [
        ("20 people died", "Zero of the 20 people died."),
        ("The Bridge Is Safe", "The bridge is hardly safe."),
        ("I Quit My Job", "I refused to quit my job."),
        ("I Quit My Job", "I left without having to quit my job."),
        ("The Bridge Is Safe", "The bridge is not safe. A car is safe."),
        ("The Bridge Is Safe", "The bridge is new. The train is safe."),
        ("20 people died", "20 people died, or so we thought."),
        ("20 people died", "It is unlikely that 20 people died."),
        ("I Quit My Job", "You quit my job."),
        ("The Bridge Is Safe", "The bridge is possibly safe."),
        ("The Bridge Is Safe", "The bridge is unsafe, but the road is safe."),
    ],
)
def test_missing_qualifiers_and_changed_subjects_are_refused(line, talk):
    assert fault(line, [talk])
    assert own_words_fault(line, talk)


def test_face_lettering_preserves_units_or_declines_the_line():
    assert not creative.fits_plain("5 µm accuracy")
    assert not creative.fits_plain("5 μm accuracy")


def test_a_pause_cannot_detach_a_denial():
    words = [
        {"w": word, "t0": i * 0.2 + (i >= 3), "t1": i * 0.2 + (i >= 3) + 0.14}
        for i, word in enumerate("Zero of the 20 people died".split())
    ]
    assert fault("20 people died", [stage._all_said(words)])


@ffmpeg_only
def test_a_rejected_title_cannot_be_its_own_proof(ctx_factory, tmp_path, monkeypatch):
    ctx = _stage_ctx(
        ctx_factory,
        tmp_path,
        face=True,
        **{"thumbnails.style": "band", "thumbnails.count": 1, "thumbnails.creative.provider": "auto"},
    )
    _title(ctx, "The Bridge Is Safe", "local")
    _says(ctx, "The bridge is hardly safe.")
    checked = []

    def ask(cfg, request):
        checked.append(creative.said_fault("The Bridge Is Safe", request))
        return stage.CreativeResult(None, "fallback")

    monkeypatch.setattr(stage, "write_creative", ask)
    stage.thumbnails(ctx)
    assert checked and all(checked)
    assert not _doc(ctx)["items"][0]["text"]


@pytest.mark.parametrize(
    ("line", "talk"),
    [
        ("The bridge is safe", "The bridge is safe?"),
        ("I quit my job", "I quit my job?"),
        ("10 people", "In my dreams 10 people arrived."),
        ("20 people died", "The report that 20 people died was a hoax."),
        ("20 people died", "We dispute that 20 people died."),
        ("The ice melts", "The ice melts only if the temperature rises."),
    ],
)
def test_automatic_words_cannot_turn_a_question_or_report_into_a_fact(line, talk):
    assert fault(line, [talk])
    assert own_words_fault(line, talk)


def test_a_short_measurement_keeps_its_qualifier():
    talk = "We are only 10 degrees away from an ice age."
    assert fault("only 10 degrees", [talk])
    assert fault("10 degrees", [talk])


def test_a_title_question_keeps_the_sign_that_makes_it_a_question():
    assert not creative.fits_plain("Ice melts?")
    assert not creative.fits_plain("The bridge is safe?")
    assert fault("The bridge is safe?", ["The bridge is safe?"]) is None


@pytest.mark.parametrize(
    ("before", "after", "line"),
    [
        ("20 people died", "is false", "20 people died"),
        ("20 people died", "they say", "20 people died"),
        ("We have only", "10 degrees", "10 degrees"),
        ("The bridge is safe", "according to a rumour", "the bridge is safe"),
    ],
)
def test_a_pause_cannot_drop_a_qualification(before, after, line):
    rows = []
    for start, part in enumerate((before, after)):
        for i, word in enumerate(part.split()):
            t = start * 2 + i / 5
            rows.append({"w": word, "t0": t, "t1": t + 0.1})
    talk = stage._all_said(rows)
    assert fault(line, [talk])
    assert own_words_fault(line, talk)


@pytest.mark.parametrize(
    "talk",
    [
        "I wonder whether 20 people died.",
        "We asked whether 20 people died.",
        "That 20 people died is incorrect.",
        "The idea that 20 people died was debunked.",
        "It is questionable that 20 people died.",
    ],
)
def test_a_disputed_count_cannot_become_a_claim(talk):
    assert fault("20 people died", [talk])
    assert own_words_fault("20 people died", talk)


@pytest.mark.parametrize(
    ("talk", "line"),
    [
        ("The myth: ice is melting.", "Ice is melting"),
        ("20 people died — or so we thought.", "20 people died"),
        ("The bridge is safe... or so we thought.", "The bridge is safe"),
        ("The bridge is safe… only in simulations.", "The bridge is safe"),
        ("Only 1 out of 20 people.", "20 people"),
        ("Ice melts in summer.", "Ice melts"),
        ("The volcano erupted.", "The volcano erupts"),
        ("The bridge is safe?", "The bridge is safe"),
        ("We paid ≥5 dollars.", "We paid 5 dollars"),
        ("We lost 20%.", "We lost 20"),
        ("We saw −40 degrees.", "We saw 40 degrees"),
    ],
)
def test_only_a_whole_sentence_can_support_a_headline(talk, line):
    assert fault(line, [talk])
    assert own_words_fault(line, talk)


@pytest.mark.parametrize("talk", ["The myth: ice is melting.", "The bridge is safe... or so we thought."])
def test_transcript_fallback_keeps_qualifications(talk):
    request = CreativeRequest("", talk, [], "", {})
    assert creative.transcript_headline(request, taken=lambda _: False) is None


def test_a_pause_is_not_a_sentence_boundary():
    rows = [
        {"w": word, "t0": i / 5 + (i >= 4), "t1": i / 5 + (i >= 4) + 0.1}
        for i, word in enumerate("The bridge is safe only in simulations".split())
    ]
    request = stage._staged_request("", rows, {}, (1280, 720))
    assert creative.said_fault("The bridge is safe", request)
    assert own_words_fault("The bridge is safe", request.transcript_excerpt)
    assert creative.transcript_headline(request, taken=lambda _: False) is None


@pytest.mark.parametrize(
    "line", ["Dogs bark.", "Birds migrate.", "The sun sets.", "Clouds form.", "Glass shatters.", "The moon orbits Earth."]
)
def test_short_statements_need_no_verb_list(line):
    assert fault(line, [line]) is None
    assert own_words_fault(line, line) is None
    brief = creative.transcript_headline(CreativeRequest("", line, [], "", {}), taken=lambda _: False)
    assert " ".join(row["text"] for row in brief["lines"]) == line.rstrip(".").upper()


@pytest.mark.parametrize(
    "title",
    [
        "Living at −40 degrees",
        "Costs fell 10–20%",
        "Hold for ≥5 minutes",
        "Wait <5 minutes",
        "Save 10–20 dollars",
        "Why 3*3 wins",
    ],
)
def test_a_line_that_loses_a_sign_is_skipped(title):
    assert fallback_headlines([], title) == [([], set())]
    assert not creative.fits_plain(title)
    assert not headline_words([], title)[0]
    assert not headline_words([{"text": title}])[0]


def test_a_rejected_concept_logs_no_candidate_text(monkeypatch):
    messages = []
    monkeypatch.setattr(concept, "log", messages.append)
    data = {"concepts": [_concept(words="river mission")]}
    assert concept.valid_concepts(data, _request())[0]["words"] == ""
    assert "river mission" not in " ".join(messages)


def test_a_cut_cannot_remove_a_denial(ctx_factory):
    rows = [{"w": w, "t0": i, "t1": i + 0.5} for i, w in enumerate("The bridge is not safe. Dogs bark.".split())]
    kept = stage._headline_words(ctx_factory(), rows, [(0, 7)], [(3, 4)])
    request = stage._staged_request("", kept, {}, (1280, 720))
    assert creative.said_fault("The bridge is safe", request)
    assert not creative.said_fault("Dogs bark", request)


@pytest.mark.parametrize("style", ["poster", "band"])
def test_a_spoken_title_is_not_shortened_into_a_claim(ctx_factory, style):
    ctx = ctx_factory(**{"thumbnails.style": style})
    title = "The bridge is safe only in simulations"
    _title(ctx, title, "rules")
    assert stage._title_needs_context(ctx, title, [{"w": title + "."}])


@pytest.mark.parametrize("writer", [concept, creative])
def test_provider_log_messages_omit_rejected_words(monkeypatch, writer):
    def reject(*args, check, **kwargs):
        if writer is creative:
            data = _reply(_option("UNLISTED", "WORD"))
        else:
            data = {"schema": concept.SCHEMA_ID, "concepts": [_concept(words="UNLISTED WORD")]}
        errors = check(data)
        assert errors and "UNLISTED" not in str(errors)
        return TierAnswer(None, None, "refused", [])

    monkeypatch.setattr(writer, "ask_tiers", reject)
    write = concept.write_concepts if writer is concept else creative.write_creative
    write({}, _request())


def test_the_cache_distinguishes_a_given_title_from_a_quote(ctx_factory):
    from rushes.pipeline import cache_key, load_stages

    ctx = ctx_factory(**{"thumbnails.count": 1, "thumbnails.style": "band"})
    thumbnails = load_stages()["thumbnails"]
    _says(ctx, "The bridge is safe.")
    _title(ctx, "The bridge is safe", "profile")
    before = cache_key(ctx, thumbnails)
    _title(ctx, "The bridge is safe", "rules")
    assert cache_key(ctx, thumbnails) != before


@pytest.mark.parametrize("title", ["Living at -40 degrees", "Costs fell 10-20%", "Save 25%"])
def test_supported_signs_survive_in_the_displayed_words(title):
    assert " ".join(fallback_headlines([], title)[0][0]) == title.upper()
    assert " ".join(headline_words([], title)[0]) == title.upper()


@pytest.mark.parametrize("talk", ["It is false that Dr. Smith stole money.", "Nobody says that J. Smith stole money."])
def test_a_title_or_an_initial_ends_no_sentence(talk):
    from rushes.thumbs import said

    assert said.fault("Smith stole money", [talk])
    assert not said.ends_sentence(talk.split()[4 if "Dr." in talk else 3])
    assert said.ends_sentence("money.")


@pytest.mark.parametrize(
    "line",
    [
        "Sensors draw 5mW.",
        "Sensors draw 5 mW.",
        "The answer is 2×(3+4)",
        "Contact zoë@example.org",
        "Project /" + "Users/Zoë/raw",
        "Open C:/" + "Users/Zoë/raw",
    ],
)
def test_a_line_that_capitals_change_or_that_names_a_person_is_no_headline(line):
    from rushes.thumbs.band import fallback_headlines, headline_words

    assert headline_words([], "", line) == ([], set())
    assert not any(words for words, _ in fallback_headlines([], line))


@pytest.mark.parametrize("line", ["5 km AND 10 km", "24/7 support", "Ask @getrushes"])
def test_ordinary_signs_stay(line):
    from rushes.thumbs.band import headline_words

    assert headline_words([], "", line)[0]
