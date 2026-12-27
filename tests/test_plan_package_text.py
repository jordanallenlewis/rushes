"""plan and package text: rules give real phrases; the model tier proposes, validators decide, tiers are recorded."""

import json
import time

import pytest

from rushes import llm
from rushes.artifacts import read_artifact, write_artifact
from rushes.phrases import NEUTRAL_TITLE, is_function, tokens
from rushes.pipeline import Ctx
from rushes.profiles import load
from rushes.stages.package import fallback_title, package
from rushes.stages.plan import plan, rule_chapters
from tests.fake_llm import FakeLLM, closed_port_url

SENTS = [
    "So the way that we keep track of what's going on is we use temperature anomalies.",
    "And it turns out that if you have a weather station in New York City and you compare it to a weather station in "
    "Montreal, they tell very different stories about the absolute temperature.",
    "So Montreal is colder, New York is often warmer.",
    "But when there's a warm month, it's basically the same in all three locations.",
    "So by looking at the anomalies at all those different points, you can average those.",
    "It turns out that you can fill out the gaps in the temperature record much more effectively.",
]


def _ctx(tmp_path, name="take", **values):
    prof = load("talking-head", hardware="cpu")
    prof.values.update(values)
    take = tmp_path / name
    take.mkdir(exist_ok=True)
    return Ctx(take=take, outdir=take / "_rushes" / "t", profile=prof)


def _sentences(ctx, texts=SENTS, step=30.0):
    sents = [{"id": i, "t0": i * step, "t1": i * step + step - 1, "text": t} for i, t in enumerate(texts)]
    write_artifact(ctx.w("sentences.json"), "sentences", sents)
    return sents


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    llm.reset_probes()
    f = FakeLLM()
    yield f
    f.close()
    llm.reset_probes()


def _decided(ctx, monkeypatch):
    seen = []
    monkeypatch.setattr(ctx.events, "decided", lambda msg, reason, **k: seen.append({"message": msg, "reason": reason, **k}))
    return seen


# ----------------------------------------------------------------------------------------------------- plan, rules
def test_rules_topic_and_chapters_are_phrases(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, **{"plan.chapter_every": 40.0})
    _sentences(ctx)
    seen = _decided(ctx, monkeypatch)
    plan(ctx)
    p = read_artifact(ctx.w("plan.json"), "plan")
    ws = tokens(p["topic"])
    assert 3 <= len(ws) <= 8 and not is_function(ws[0]) and not is_function(ws[-1]), p["topic"]
    assert p["topic_source"] == "rules" and p["text_tier"]["tier"] == "rules"
    assert "detection off" in p["text_tier"]["why"]  # plan.llm is on by default; the test session turns detection off
    assert p["chapters"][0]["title"] == "Intro" and len(p["chapters"]) >= 3
    for c in p["chapters"][1:]:
        cw = tokens(c["title"])
        assert c["title"].startswith("Part ") or (not is_function(cw[0]) and not is_function(cw[-1])), c
    assert all(not is_function(k) for k in p["keywords"])
    assert [d["message"] for d in seen] == ["chapter titles", "topic line"]
    assert seen[1]["chosen"]["tier"] == "rules"


def test_rules_chapter_title_never_a_keyword_bag():
    sents = [{"id": i, "t0": i * 60.0, "t1": i * 60.0 + 59, "text": t} for i, t in enumerate(
        ["Hello there.", "What do we have? We have agents, what agents have is what we have.", "And so on and so on."]
    )]  # fmt: skip
    chs = rule_chapters(sents, set(), 60.0)
    for c in chs[1:]:
        cw = tokens(c["title"])
        assert c["title"].startswith("Part ") or (not is_function(cw[0]) and not is_function(cw[-1])), c


def test_no_phrase_gives_empty_topic(tmp_path):
    ctx = _ctx(tmp_path)
    _sentences(ctx, ["Um, uh.", "So yeah, it is what it is."])
    plan(ctx)
    p = read_artifact(ctx.w("plan.json"), "plan")
    assert p["topic"] == "" and p["topic_source"] == "none"


# ------------------------------------------------------------------------------------------------ plan, model tier
def test_plan_local_proposal_accepted(tmp_path, fake, monkeypatch):
    fake.replies = [json.dumps({"topic": "How stations track temperature anomalies",
                                "chapters": [{"id": 0, "title": "Intro"}, {"id": 2, "title": "Why stations disagree"},
                                             {"id": 4, "title": "Averaging the anomalies"}]})]  # fmt: skip
    ctx = _ctx(tmp_path, **{"llm.base_url": fake.url, "llm.local_urls": []})
    _sentences(ctx)
    seen = _decided(ctx, monkeypatch)
    plan(ctx)
    p = read_artifact(ctx.w("plan.json"), "plan")
    assert p["source"] == "llm" and p["text_tier"]["tier"] == "local" and p["topic_source"] == "local"
    assert [c["title"] for c in p["chapters"]] == ["Intro", "Why stations disagree", "Averaging the anomalies"]
    assert p["topic"] == "How stations track temperature anomalies"
    assert read_artifact(ctx.w("plan_llm.json"), "plan_llm")["tier"] == "local"
    assert seen[0]["chosen"]["tier"] == "local" and "local endpoint answered" in seen[0]["reason"]


def test_plan_bad_proposal_rejected_keeps_rules(tmp_path, fake):
    bad = {"topic": "have agents what", "chapters": [{"id": 0, "title": "Intro"}, {"id": 3, "title": "the of"}]}
    fake.replies = [json.dumps(bad)]
    ctx = _ctx(tmp_path, **{"llm.base_url": fake.url, "llm.local_urls": [], "plan.chapter_every": 40.0})
    _sentences(ctx)
    plan(ctx)
    p = read_artifact(ctx.w("plan.json"), "plan")
    assert len(fake.completions) == 2  # rejected, repaired once, rejected again
    assert p["source"] == "rules" and p["text_tier"]["tier"] == "rules" and p["topic_source"] == "rules"
    assert p["topic"] != "have agents what" and "dangling" in p["text_tier"]["attempts"][0]["error"]
    assert not ctx.w("plan_llm.json").exists()


def test_plan_endpoint_down_falls_back_without_delay(tmp_path, monkeypatch):
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    ctx = _ctx(tmp_path, **{"llm.provider": "openai-compatible", "llm.base_url": closed_port_url(), "llm.timeout": 300})
    _sentences(ctx)
    t0 = time.perf_counter()
    plan(ctx)
    assert time.perf_counter() - t0 < 2.0
    p = read_artifact(ctx.w("plan.json"), "plan")
    assert p["source"] == "rules" and "endpoint down" in p["text_tier"]["attempts"][0]["error"]


def test_plan_key_follows_the_local_endpoint(tmp_path, fake):
    from rushes.pipeline import cache_key, load_stages

    st = load_stages()["plan"]
    ctx = _ctx(tmp_path, **{"llm.base_url": closed_port_url(), "llm.local_urls": []})
    _sentences(ctx)
    down = cache_key(ctx, st)
    ctx2 = _ctx(tmp_path, **{"llm.base_url": fake.url, "llm.local_urls": []})
    assert cache_key(ctx2, st) != down
    vals = ctx2.profile.subset(st.reads)
    assert st.key_values(ctx2, vals)["llm.local_endpoint"] == fake.url
    assert "llm.local_endpoint" not in st.key_values(ctx2, {**vals, "plan.llm": False})  # off: never probed


# --------------------------------------------------------------------------------------------- package fallbacks
@pytest.mark.parametrize(
    ("folder", "topic", "want_tier"),
    [
        ("Project test", "Use temperature anomalies", "rules"),
        ("take_03", "", "rules"),
        ("Nasa gavin", "Use temperature anomalies", "rules"),  # finding 49: content wins over a folder name
        ("How Weather Stations Agree", "", "folder"),  # only when the transcript has no phrase
        ("untitled", "", "neutral"),
    ],
)
def test_fallback_title_never_a_label(tmp_path, folder, topic, want_tier):
    ctx = _ctx(tmp_path, name=folder)
    sents = SENTS if want_tier == "rules" else ["Um.", "It is what it is."]
    title, tier, why = fallback_title(ctx, topic, sents)
    assert tier == want_tier, why
    assert "test" not in title.lower() and "take" not in title.lower() and "gavin" not in title.lower()
    if tier == "neutral":
        assert title == NEUTRAL_TITLE


def _pkg_ctx(take, out, **values):
    prof = load("talking-head", hardware="cpu", overrides=["render.width=640", "render.height=360"])
    prof.values.update(values)
    return Ctx(take=take, outdir=out, profile=prof)


def test_package_without_model_uses_a_transcript_title(sample_run, tmp_path, monkeypatch):
    take = tmp_path / "Project test"
    take.mkdir()
    ctx = _pkg_ctx(take, sample_run.out)
    seen = _decided(ctx, monkeypatch)
    package(ctx)
    meta = read_artifact(ctx.o("meta.json"), "meta")
    title = meta["snippet"]["title"]
    assert "Project test" not in title and title != NEUTRAL_TITLE
    copy = read_artifact(ctx.w("copy.json"), "copy")
    assert copy["title_source"]["tier"] == "rules" and copy["text_tier"]["tier"] == "rules"
    assert all("tier" in t for t in read_artifact(ctx.w("titles.json"), "titles"))
    assert [d["message"] for d in seen] == ["video title"]


def test_package_local_proposal_accepted_and_bad_titles_dropped(sample_run, tmp_path, fake):
    fake.replies = [json.dumps({
        "titles": ["A short sample take about this pipeline and its parts", "Watch what happens when the", "x <b>"],
        "lead": "A short sample take. It shows the pipeline.", "tags": ["sample"],
    })]  # fmt: skip
    take = tmp_path / "Project test"
    take.mkdir()
    ctx = _pkg_ctx(take, sample_run.out, **{"llm.base_url": fake.url, "llm.local_urls": []})
    package(ctx)
    copy = read_artifact(ctx.w("copy.json"), "copy")
    assert copy["text_tier"]["tier"] == "local"
    assert copy["titles"] == ["A short sample take about this pipeline and its parts"]
    assert set(copy["dropped_titles"]) == {"Watch what happens when the", "x <b>"}
    titles = read_artifact(ctx.w("titles.json"), "titles")
    assert {t["tier"] for t in titles} <= {"local", "rules"}
    meta = read_artifact(ctx.o("meta.json"), "meta")
    assert meta["snippet"]["title"] == "A short sample take about this pipeline and its parts"
    assert copy["title_source"]["tier"] == "local"


def _said_ctx(sample_run, tmp_path, fake, text: str):
    """Package on a copy of the sample run whose speech is ``text``."""
    out = tmp_path / "run"
    for name in ("edl", "words", "plan"):
        (out / "work").mkdir(parents=True, exist_ok=True)
        (out / "work" / f"{name}.json").write_text((sample_run.out / "work" / f"{name}.json").read_text())
    (tmp_path / "Project test").mkdir()
    ctx = _pkg_ctx(tmp_path / "Project test", out, **{"llm.base_url": fake.url, "llm.local_urls": []})
    words = [{"w": w, "t0": round(i * 0.2, 2), "t1": round(i * 0.2 + 0.18, 2), "i": i} for i, w in enumerate(text.split())]
    write_artifact(ctx.w("words.json"), "words", words)
    return ctx


def test_package_copy_carries_no_prompt_labels(sample_run, tmp_path, fake):
    fake.replies = [json.dumps({
        "titles": [{"angle": "plain", "title": "Plain: A short sample take about this pipeline and its parts"},
                   {"angle": "curiosity", "title": "2. Curiosity: \"what a short sample take shows about the pipeline\""}],
        "lead": "Description: A short sample take. It shows the pipeline.", "tags": ["#sample", "Tags: pipeline"], "names": [],
    })]  # fmt: skip
    ctx = _said_ctx(sample_run, tmp_path, fake, "This is a short sample take about the pipeline and its parts.")
    package(ctx)
    copy = read_artifact(ctx.w("copy.json"), "copy")
    assert copy["titles"] == [
        "A short sample take about this pipeline and its parts",
        "What a short sample take shows about the pipeline",
    ]
    assert copy["lead"].startswith("A short sample take.") and copy["tags"] == ["sample", "pipeline"]
    title = read_artifact(ctx.o("meta.json"), "meta")["snippet"]["title"]
    assert title in copy["titles"]
    from rushes.projects import video_title  # what the studio shows as the project's name

    assert video_title(ctx.outdir) == title


def test_package_drops_names_nobody_said(sample_run, tmp_path, fake):
    fake.replies = [json.dumps({
        "titles": [{"angle": "plain", "title": "A short sample take about the pipeline in Ottawa"},
                   {"angle": "search", "title": "Sample take about the pipeline and its many parts"}],
        "lead": "A short sample take. It was made in Ottawa.", "tags": ["ottawa", "sample take", "Pipeline"],
        "names": ["Ottawa"],
    })]  # fmt: skip
    ctx = _said_ctx(sample_run, tmp_path, fake, "This is a short sample take about the pipeline and its parts.")
    package(ctx)
    meta = ctx.o("meta.json").read_text() + ctx.o("description.txt").read_text() + ctx.w("titles.json").read_text()
    assert "ottawa" not in meta.lower()
    copy = read_artifact(ctx.w("copy.json"), "copy")
    assert copy["titles"] == ["Sample take about the pipeline and its many parts"]
    assert copy["tags"] == ["sample take", "Pipeline"] and copy["unsaid_names"] == ["Ottawa"]


def test_plan_titles_are_clean_and_only_name_what_was_said(tmp_path, fake):
    fake.replies = [json.dumps({"topic": "Topic: how stations track temperature anomalies", "chapters": [
        {"id": 0, "title": "1. Intro"}, {"id": 2, "title": "Chapter 2: Why stations disagree"},
        {"id": 4, "title": "Stations in Ottawa"}]})]  # fmt: skip
    ctx = _ctx(tmp_path, **{"llm.base_url": fake.url, "llm.local_urls": []})
    _sentences(ctx)
    plan(ctx)
    p = read_artifact(ctx.w("plan.json"), "plan")
    assert p["source"] == "llm" and p["topic"] == "How stations track temperature anomalies"
    titles = [c["title"] for c in p["chapters"]]
    assert titles[:2] == ["Intro", "Why stations disagree"]
    assert "Ottawa" not in titles[2] and titles[2]


def test_package_uses_one_model_pass_without_a_network_server(sample_run, tmp_path, monkeypatch):
    """Exercise the package model pass without relying on a loopback socket."""
    from rushes.llm import TierAnswer
    from rushes.stages import package as package_mod

    calls = []

    def ask(_cfg, _system, _user, _schema, check, **kwargs):
        calls.append(kwargs)
        return TierAnswer(
            {
                "titles": ["Why production pipelines hide their slowest failures"],
                "lead": "A practical pipeline walkthrough. It exposes expensive handoffs.",
                "tags": ["pipeline"],
            },
            "local",
            "test tier",
        )

    monkeypatch.setattr(package_mod, "ask_tiers", ask)
    take = tmp_path / "take"
    take.mkdir()
    ctx = _pkg_ctx(take, sample_run.out)
    package_mod.package(ctx)
    copy = read_artifact(ctx.w("copy.json"), "copy")
    assert copy["text_tier"]["tier"] == "local"
    assert [item["label"] for item in calls] == ["package"]


def test_package_endpoint_down_falls_back_without_delay(sample_run, tmp_path, monkeypatch):
    monkeypatch.setenv(llm.DETECT_ENV, "1")
    take = tmp_path / "take"
    take.mkdir()
    ctx = _pkg_ctx(take, sample_run.out, **{"llm.provider": "openai-compatible", "llm.base_url": closed_port_url()})
    t0 = time.perf_counter()
    package(ctx)
    assert time.perf_counter() - t0 < 3.0
    copy = read_artifact(ctx.w("copy.json"), "copy")
    assert copy["text_tier"]["tier"] == "rules" and "endpoint down" in copy["text_tier"]["attempts"][0]["error"]


# ------------------------------------------------------------------------- topic-shift chapters (finding 49)
TOPICS = [
    ("ocean buoys measure sea surface temperature and the buoys drift with ocean currents.", 9),
    ("satellites orbit the planet and satellite sensors scan the atmosphere every day.", 22),
    ("glaciers retreat in the mountains and glacier ice melts into mountain rivers.", 13),
]


def _topic_sents(pause_between=2.5, dur=9.0):
    """Three topics of unequal length (81 s, 198 s, 117 s of speech), a pause before each new topic."""
    sents, t, i = [], 0.0, 0
    for k, (text, n) in enumerate(TOPICS):
        if k:
            t += pause_between
        for _ in range(n):
            sents.append({"id": i, "t0": t, "t1": t + dur, "text": text[0].upper() + text[1:]})
            t += dur + 0.3
            i += 1
    return sents


def test_chapters_start_at_topic_shifts_not_every_n_seconds():
    from rushes.stages.plan import rule_chapters

    sents = _topic_sents()
    chs = rule_chapters(sents, set(), 120.0, min_gap=10.0)
    assert [c["id"] for c in chs] == [0, 9, 31], chs  # the first sentence of each topic
    assert "Buoy" not in chs[1]["title"] and any(w in chs[1]["title"].lower() for w in ("satellite", "orbit", "sensor"))
    assert any(w in chs[2]["title"].lower() for w in ("glacier", "ice", "mountain"))


def test_chapter_rules_hold_for_any_spacing():
    from hypothesis import given, settings
    from hypothesis import strategies as st

    from rushes.stages.plan import rule_chapters

    @settings(max_examples=60, deadline=None)
    @given(st.floats(30, 400), st.floats(5, 40), st.floats(0, 4))
    def prop(every, min_gap, pause):
        sents = _topic_sents(pause_between=pause)
        chs = rule_chapters(sents, set(), every, min_gap=min_gap)
        assert chs[0]["id"] == 0 and chs[0]["title"] == "Intro"
        starts = {s["id"]: s["t0"] for s in sents}
        ts = [starts[c["id"]] for c in chs]
        assert ts == sorted(ts) and len(set(ts)) == len(ts)
        assert all(b - a >= min_gap for a, b in zip(ts, ts[1:]))
        if len(chs) > 1:
            assert sents[-1]["t1"] - ts[-1] >= min_gap  # the last chapter is long enough too

    prop()


# --------------------------------------------------------------- profile [llm] reaches plan and package (finding 49)
def _profile_with_llm(tmp_path, url):
    d = tmp_path / "profiles"
    d.mkdir(exist_ok=True)
    (d / "mine.toml").write_text(
        f'extends = "talking-head"\n[llm]\nprovider = "openai-compatible"\nbase_url = "{url}"\n[plan]\nchapter_every = 40.0\n'
    )
    return load("mine", extra=[str(d)], hardware="cpu")


def test_profile_llm_reaches_the_planner_and_package(tmp_path, sample_run, monkeypatch):
    """The rc1 finding: a profile [llm] with a local base_url was ignored. Detection stays off here: the profile names it."""
    from rushes.stages import package as pkg_mod
    from rushes.stages import plan as plan_mod

    lines = []
    monkeypatch.setattr(plan_mod, "log", lambda *a: lines.append(" ".join(map(str, a))))
    monkeypatch.setattr(pkg_mod, "log", lambda *a: lines.append(" ".join(map(str, a))))
    f = FakeLLM(
        [
            json.dumps({"topic": "How stations track temperature anomalies", "chapters": [
                {"id": 0, "title": "Intro"}, {"id": 2, "title": "Why stations disagree"},
                {"id": 4, "title": "Averaging the anomalies"}]}),
            json.dumps({"titles": ["How weather stations agree on global warming"], "lead": "A short sample take here.",
                        "tags": ["climate"]}),
        ],
        model="profile-model",
    )  # fmt: skip
    try:
        prof = _profile_with_llm(tmp_path, f.url)
        assert prof.get("plan.llm") is True and prof.get("package.llm") is True  # inherited defaults
        ctx = Ctx(take=tmp_path / "take", outdir=tmp_path / "take" / "_rushes" / "t", profile=prof)
        (tmp_path / "take").mkdir()
        _sentences(ctx)
        plan(ctx)
        p = read_artifact(ctx.w("plan.json"), "plan")
        assert p["text_tier"]["tier"] == "local" and p["source"] == "llm"
        assert any(f.url in x and "profile-model" in x for x in lines if x.startswith("plan:")), lines
        pctx = Ctx(take=tmp_path / "take", outdir=sample_run.out, profile=prof)
        package(pctx)
        cp = read_artifact(pctx.w("copy.json"), "copy")
        assert cp["text_tier"]["tier"] == "local" and cp["title_source"]["tier"] == "local"
        assert any(f.url in x and "profile-model" in x for x in lines if x.startswith("package:")), lines
    finally:
        f.close()


def test_fallback_to_rules_says_why(tmp_path, monkeypatch):
    from rushes.stages import plan as plan_mod

    lines = []
    monkeypatch.setattr(plan_mod, "log", lambda *a: lines.append(" ".join(map(str, a))))
    ctx = _ctx(tmp_path, **{"llm.provider": "openai-compatible", "llm.base_url": closed_port_url()})
    _sentences(ctx)
    plan(ctx)
    assert any("rules" in x and "endpoint down" in x for x in lines), lines


# ------------------------------------------- a model proposal with too few chapters (every chapter would be dropped)
def test_plan_reasks_a_proposal_with_fewer_chapters_than_published(tmp_path, fake):
    """cut drops every chapter when fewer than ``plan.min_chapters`` remain (YouTube needs 3), which also removes the
    chapter strip. A model that proposed two chapters for a take that holds three passed validation and the run lost
    both; the proposal is now re-asked, and the repaired one with three chapters is used."""
    two = {"topic": "How stations track temperature anomalies",
           "chapters": [{"id": 0, "title": "Intro"}, {"id": 3, "title": "Why stations disagree"}]}  # fmt: skip
    three = {**two, "chapters": [*two["chapters"], {"id": 5, "title": "Filling the record gaps"}]}
    fake.replies = [json.dumps(two), json.dumps(three)]
    ctx = _ctx(tmp_path, **{"llm.base_url": fake.url, "llm.local_urls": [], "plan.min_chapters": 3})
    _sentences(ctx)
    plan(ctx)
    p = read_artifact(ctx.w("plan.json"), "plan")
    assert len(fake.completions) == 2
    assert "need at least 3" in fake.completions[1]["body"]["messages"][-1]["content"]
    assert p["source"] == "llm" and [c["id"] for c in p["chapters"]] == [0, 3, 5]


def test_plan_accepts_fewer_chapters_when_the_take_cannot_hold_more(tmp_path, fake):
    """Only as many chapters as fit ``plan.chapter_min_gap`` apart are asked for: a short take is not re-asked."""
    two = {"topic": "How stations track temperature anomalies",
           "chapters": [{"id": 0, "title": "Intro"}, {"id": 2, "title": "Why stations disagree"}]}  # fmt: skip
    fake.replies = [json.dumps(two)]
    ctx = _ctx(tmp_path, **{"llm.base_url": fake.url, "llm.local_urls": [], "plan.min_chapters": 3})
    _sentences(ctx, SENTS[:3], step=8.0)  # 24 s: two chapters 10 s apart fit, three do not
    plan(ctx)
    p = read_artifact(ctx.w("plan.json"), "plan")
    assert len(fake.completions) == 1 and p["source"] == "llm" and len(p["chapters"]) == 2


def test_plan_checks_chapter_gaps_on_the_compressed_output_timeline(tmp_path, monkeypatch):
    """Source starts 20 s apart become 5 s apart after cuts; that three-chapter proposal must be repaired."""
    from rushes.stages import plan as plan_mod

    three = {
        "chapters": [
            {"id": 0, "title": "Intro"},
            {"id": 1, "title": "Second point"},
            {"id": 2, "title": "Final point"},
        ]
    }
    one = {"chapters": [{"id": 0, "title": "Intro"}]}
    checked = []

    class Answer:
        data = one
        tier = "test"
        why = "repaired"

        def record(self):
            return {"tier": self.tier, "why": self.why, "attempts": []}

        def where(self):
            return "test repair"

    def ask(_profile, _system, _prompt, _schema, check, **_kwargs):
        checked.extend(check(three))
        assert check(one) == []
        return Answer()

    monkeypatch.setattr(plan_mod, "ask_tiers", ask)
    ctx = _ctx(tmp_path, **{"plan.min_chapters": 3})
    sents = _sentences(ctx, SENTS[:3], step=20.0)
    for sent in sents:
        sent["t1"] = sent["t0"] + 5.0
    write_artifact(ctx.w("sentences.json"), "sentences", sents)

    plan(ctx)

    p = read_artifact(ctx.w("plan.json"), "plan")
    assert any("at least 10 s apart" in error for error in checked)
    assert p["source"] == "llm" and p["chapters"] == one["chapters"]


def test_description_quotes_only_complete_sentences_in_the_cut():
    from rushes.stages.package import description_lead

    words = [{"w": w} for w in "First line. Missing middle word. Another line! An unfinished".split()]
    src = [0, 1, 2, 4, 5, 6, 7, 8]
    assert description_lead(words, src, "Missing word.") == "First line. Another line!"
    assert description_lead(words, src, "Another line!") == "Another line!"
    assert description_lead(words, [5, 6, 0, 1]) == "Another line! First line."
    assert description_lead([{"w": "x" * 301 + "."}], [0]) == ""


@pytest.mark.parametrize(
    "short", "Dr. Mr. Mrs. Ms. Prof. Rev. Capt. Sgt. Lt. Col. Gen. Hon. Sr. Jr. St. J. A.B. U.S. e.g. i.e.".split()
)
def test_description_does_not_end_at_an_abbreviation(short):
    from rushes.stages.package import description_lead

    first = f"I met {short} Lee last winter."
    words = [{"w": w} for w in (first + " We walked home.").split()]
    assert description_lead(words, list(range(len(words)))) == first + " We walked home."
    for missing in range(6):
        src = [i for i in range(len(words)) if i != missing]
        assert description_lead(words, src, f"I met {short}") == "We walked home."


def test_a_short_answer_can_stand_alone_beside_a_number():
    from rushes.stages.package import description_lead

    words = [{"w": w} for w in "No. I took bus No. 4 home.".split()]
    assert description_lead(words, [0, 1, 2, 3, 4, 6]) == "No."


@pytest.mark.parametrize(
    "first",
    [
        *(
            f"I met Dr. Lee on {month} 12 last year."
            for month in "Jan. Feb. Mar. Apr. Jun. Jul. Aug. Sep. Sept. Oct. Nov. Dec.".split()
        ),
        "We counted approx. 12 birds.",
        "The sign said est. 1920 in gold letters.",
        "I read ch. 12 last night.",
        "Turn to p. 12 for the map.",
        "We checked pp. 12 to 14.",
        "We checked sec. 12 of the code.",
        "The rule is in art. 12 of the charter.",
        "I worked in dept. 12 last year.",
    ],
)
def test_description_keeps_a_number_with_its_abbreviation(first):
    from rushes.stages.package import description_lead

    words = [{"w": w} for w in (first + " We walked home.").split()]
    assert description_lead(words, list(range(len(words)))) == first + " We walked home."
    for missing in range(len(first.split())):
        src = [i for i in range(len(words)) if i != missing]
        assert description_lead(words, src, first.rsplit(".", 2)[0] + ".") == "We walked home."
