"""graphics: spoken-phrase cards (#298): the key phrase of a section, its word groups arriving as they are spoken."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from rushes.engines.graphics import GraphicsReq, prepare_project
from rushes.templates import BUILTIN_DIR, resolve
from rushes.templates.lint import lint_template

FPS = 30.0
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs node")

# A tiny DOM: enough of it for rushes-motion.js to split a phrase into word spans and move them.
_DOM = """
global.window = {addEventListener() {}};
class El {
  constructor(attrs = {}) { this.attrs = attrs; this.style = {}; this.children = []; this.className = ""; this._t = ""; }
  get textContent() { return this._t; }
  set textContent(v) { this._t = String(v); this.children = []; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  hasAttribute(k) { return k in this.attrs; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  querySelector() { return null; }
}
const card = new El({"data-part": "normal", "data-surface": "", "data-onset": "first"});
const labels = (typeof LABELS === "undefined" ? ["title"] : LABELS).map(key => {
  const el = new El({"data-var": key});
  if (typeof LABELS === "undefined") el.setAttribute("data-split", "light");
  el.parentElement = new El({"data-part": "heavy"});
  if (typeof WIDTHS !== "undefined") [el.parentElement.scrollWidth, el.parentElement.clientWidth] = WIDTHS;
  return el;
});
const wordParts = () => labels.flatMap(el => el.children).filter(c => c.attrs && c.attrs["data-part"]);
const group = new El({"data-exit": ""});
global.document = {
  documentElement: {style: {setProperty() {}}},
  createElement: () => new El(),
  createTextNode: t => ({text: t}),
  querySelector: s => s === "[data-exit]" ? group : null,
  querySelectorAll: s => s === "[data-var]" ? labels
    : s === "[data-part]" ? [card, ...wordParts()] : [],
};
require("./vars.js");
require("./rushes-motion.js");
const words = wordParts().filter(c => c.attrs["data-word"] !== undefined);
const at = t => { window.__rushesRenderAt(t);
  return {card: {...card.style}, words: words.map(w => ({...w.style, text: w.textContent, cls: w.className})),
    lines: labels.map(l => ({...l.parentElement.style}))}; };
console.log(JSON.stringify(TIMES.map(at)));
"""


def _run(tmp_path, params: dict, times: list[float], duration: float = 2.0, style: str = "clean") -> list[dict]:
    req = GraphicsReq(resolve(f"phrase-card/{style}"), params, duration, FPS, 1152, 648 if style == "night" else 118)
    project = tmp_path / f"card-{params.get('entrance', 'words')}"
    prepare_project(req, project)
    script = _DOM.replace("TIMES", json.dumps(times))
    return json.loads(subprocess.check_output(["node", "-e", script], cwd=project))


def _blur(style: dict) -> float:
    f = style.get("filter") or "none"
    return 0.0 if f == "none" else float(f.removeprefix("blur(").removesuffix("px)"))


def test_phrase_card_template_lints_clean():
    assert lint_template(BUILTIN_DIR / "phrase-card" / "clean") == []


@needs_node
@pytest.mark.parametrize("style", ["clean", "night"])
def test_each_word_group_arrives_at_its_onset_in_its_final_place(tmp_path, style):
    params = {"title": "one small step forward", "onsets": "0,0.1,0.1,0.3", "accent": "2"}
    rows = _run(tmp_path, params, [0.0, 0.05, 0.12, 0.29, 0.31], style=style)
    assert [w["text"] for w in rows[0]["words"]] == ["one", "small", "step", "forward"]
    seen = [[w["visibility"] for w in r["words"]] for r in rows]
    assert seen[0] == seen[1] == ["visible", "hidden", "hidden", "hidden"]
    assert seen[2] == seen[3] == ["visible", "visible", "visible", "hidden"]  # one group: two words, one onset
    assert seen[4] == ["visible"] * 4
    assert rows[0]["card"]["visibility"] == "visible"  # the plate comes with the first word, never before it
    assert [w["cls"] for w in rows[0]["words"]] == ["", "", "accent", ""]  # one accent word


@pytest.mark.node
def test_night_landscape_uses_the_spoken_timing(tmp_path):
    import numpy as np

    from rushes import tools
    from rushes.engines.graphics import hyperframes
    from rushes.engines.ports import EngineCtx

    from .conftest import has_ffmpeg
    from .test_graphics import _rgba

    if not tools.hyperframes_status()["ok"] or not has_ffmpeg():
        pytest.skip("needs the pinned HyperFrames and ffmpeg")
    params = {"title": "Good night", "onsets": "0,0.6", "accent": "1"}
    req = GraphicsReq(resolve("phrase-card/night"), params, 1.5, 24, 480, 270)
    result = hyperframes.run(req, EngineCtx("cpu", tmp_path, {}, lambda _: None))
    assert result.frames == 36
    early, late = (_rgba(result.clip, n) for n in (11, 24))
    assert early[..., 3].min() == 255
    assert np.abs(early[:150, :, 2].astype(int) - late[:150, :, 2]).mean() > 2
    # The second half of the reading line stays empty until the second word is said.
    assert (early[165:205, :240, 2] > 220).sum() > 50
    assert (early[165:205, 240:, 2] > 220).sum() < 25
    assert (late[165:205, 240:, 2] > 220).sum() > 50


@needs_node
def test_a_word_rises_and_sharpens_with_a_half_life_of_about_two_and_a_half_frames(tmp_path):
    rows = _run(tmp_path, {"title": "liftoff", "onsets": "0.5"}, [0.5, 0.5 + 2.5 / FPS, 0.5 + 0.3])
    peak, half, settled = (_blur(r["words"][0]) for r in rows)
    assert peak > 0 and half == pytest.approx(peak / 2, rel=0.2)
    assert settled == 0.0
    y0 = float(rows[0]["words"][0]["transform"].split(",")[1].removesuffix("px"))
    assert 0.01 * 118 / 0.11 <= y0 <= 0.02 * 118 / 0.11  # rises 1-2 % of the frame height (scale from the box)


@needs_node
def test_the_settled_frame_equals_the_static_card(tmp_path):
    t = 1.2
    moving = _run(tmp_path, {"title": "one small step", "onsets": "0,0.1,0.25", "entrance": "words"}, [t])[0]
    still = _run(tmp_path, {"title": "one small step", "onsets": "0,0.1,0.25", "entrance": "none"}, [0.0, t])
    assert still[0] == still[1] == moving  # settled: the same styles, the same pixels


@needs_node
def test_line_entrance_brings_every_word_at_the_first_onset(tmp_path):
    rows = _run(tmp_path, {"title": "one small step", "onsets": "0.2,0.3,0.4", "entrance": "line"}, [0.1, 0.21])
    assert [w["visibility"] for w in rows[0]["words"]] == ["hidden"] * 3
    assert [w["visibility"] for w in rows[1]["words"]] == ["visible"] * 3


# ------------------------------------------------------------------------------------------------- cues (the stage)
def _phrase_ctx(ctx_factory, words, sents, *, chapters=(), salience=None, **values):  # noqa: ANN001, ANN003
    from rushes.artifacts import write_artifact

    from .test_graphics import _ctx

    vals = {"graphics.phrase_cards": True, "graphics.type": {"entrance": "words", "accent": "none"}, **values}
    ctx = _ctx(ctx_factory, words=words, sentences=sents, chapters=chapters, runtime=60.0, **vals)
    if salience is not None:
        rows = [{"id": sid, "score": sc, "reason": "key_point", "cues": [], "source": "rules"} for sid, sc in salience.items()]
        write_artifact(ctx.w("salience.json"), "salience", {"source": "rules", "why": "", "dropped": [], "sentences": rows})
    return ctx


def _sent(sid: int, words: list[dict]) -> dict:
    return {"id": sid, "t0": words[0]["t0"], "t1": words[-1]["t1"], "text": " ".join(w["w"] for w in words)}


def test_group_onsets_follow_the_spoken_words():
    from rushes.phrase_cards import group_frames, timing

    assert group_frames([10, 11, 13, 14, 20]) == [10, 10, 13, 13, 20]  # groups at least 3 frames apart
    words = [[1.00, 1.20, "the"], [1.05, 1.30, "James"], [1.40, 1.70, "Webb"], [1.90, 2.40, "telescope."]]
    f0, onsets, f1 = timing(words, FPS, 0.3, 0.233)
    for (t0, _t1, _w), on in zip(words, onsets):
        assert abs((f0 + on) - t0 * FPS) <= 2  # every word shows within 2 frames of being said
    assert onsets == [0, 0, 12, 27] and f1 == round(2.40 * FPS) + 7  # holds to the last word, leaves in 7 frames


def _webb(t0: float = 8.0) -> list[dict]:
    from .test_graphics import _said

    return _said("The James Webb telescope sees infrared light", t0)


def test_one_phrase_card_per_section_at_its_most_salient_sentence(ctx_factory):
    from rushes.stages.graphics import _cues

    from .test_graphics import _said

    a = _said("Hello and welcome to the show", 2.0)
    b = _webb()
    c = _said("Now we look at the budget", 32.0)
    d = _said("Total mission costs reached ten billion dollars", 40.0)
    sents = [_sent(0, a), _sent(1, b), _sent(2, c), _sent(3, d)]
    chapters = [{"t": 0.0, "title": "Intro"}, {"t": 30.0, "title": "Budget"}]
    ctx = _phrase_ctx(ctx_factory, a + b + c + d, sents, chapters=chapters, salience={0: 0.1, 1: 0.8, 2: 0.2, 3: 0.9})
    out, skipped = _cues(ctx)
    cards = [x for x in out if x["kind"] == "phrase-card"]
    assert len(cards) == 2, (out, skipped)
    first, second = cards
    assert first["template"] == "phrase-card/clean"
    assert 8.0 <= first["out0"] < 30.0 <= 40.0 <= second["out0"]
    for card, said in ((first, b), (second, d)):
        shown = card["params"]["title"].split()
        assert 2 <= len(shown) <= 5 and card["params"]["title"] in " ".join(w["w"] for w in said)
        times = {w["w"]: w["t0"] for w in said}
        onsets = [float(x) for x in card["params"]["onsets"].split(",")]
        assert len(onsets) == len(shown)
        for word, on in zip(shown, onsets):
            assert abs(card["f0"] + on * FPS - times[word] * FPS) <= 2 + 1e-6
        assert card["params"]["accent"] == "" and card["params"]["entrance"] == "words"
        assert "salience" in card["why"]


def test_phrase_cards_are_off_by_default_and_take_one_accent_word(ctx_factory):
    from rushes.stages.graphics import _cues

    b = _webb()
    off = _phrase_ctx(ctx_factory, b, [_sent(1, b)], **{"graphics.phrase_cards": False})
    assert not [x for x in _cues(off)[0] if x["kind"] == "phrase-card"]
    on = _phrase_ctx(ctx_factory, b, [_sent(1, b)], **{"graphics.type": {"entrance": "line", "accent": 1}})
    (card,) = [x for x in _cues(on)[0] if x["kind"] == "phrase-card"]
    assert card["params"]["accent"] == "1" and card["params"]["entrance"] == "line"


def test_a_phrase_that_would_overlap_another_card_waits_for_the_next_sentence(ctx_factory):
    from rushes.stages.graphics import _cues

    from .test_graphics import _said

    b = _webb()
    d = _said("Its golden mirror unfolds in space", 20.0)
    lt = {"template": "lower-third/clean", "at": "first_sentence", "title": "Webb", "subtitle": ""}
    sal = {1: 0.9, 2: 0.5}
    ctx = _phrase_ctx(ctx_factory, b + d, [_sent(1, b), _sent(2, d)], salience=sal, **{"graphics.lower_third": lt})
    (card,) = [x for x in _cues(ctx)[0] if x["kind"] == "phrase-card"]
    assert card["out0"] >= 20.0  # the lower third holds the first sentence


def test_phrase_card_gate():
    from rushes.stages.graphics import graphics_gates

    cue = {"id": "gfx-001-phrase-card", "kind": "phrase-card", "params": {"title": "James Webb telescope", "accent": "1"}}
    cue |= {"box": {"x": 0.2, "y": 0.06, "w": 0.6, "h": 0.11}, "out0": 8.0, "out1": 10.0}
    cue |= {"phrase": {"faces": [[0.4, 0.3, 0.2, 0.4]], "band": [0.1, 0.79, 0.8, 0.15]}}
    assert graphics_gates({"cues": [cue], "skipped": []})[0] == {"phrase_cards": True}
    bad = [
        cue | {"params": {"title": "one two three four five six", "accent": ""}},  # more than five words
        cue | {"params": {"title": "James Webb", "accent": "1,0"}},  # more than one accent word
        cue | {"box": {"x": 0.2, "y": 0.3, "w": 0.6, "h": 0.11}},  # over the face
        cue | {"box": {"x": 0.2, "y": 0.80, "w": 0.6, "h": 0.11}},  # in the caption band
        cue | {"box": {"x": 0.0, "y": 0.06, "w": 0.6, "h": 0.11}},  # outside the safe area
    ]
    for c in bad:
        g, info = graphics_gates({"cues": [c], "skipped": []})
        assert g == {"phrase_cards": False}, c
        assert info["phrase_cards"]["bad"][0]["id"] == "gfx-001-phrase-card"
    assert graphics_gates({"cues": [], "skipped": []})[0] == {}  # no phrase card: no gate


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_the_stage_draws_a_phrase_card_clear_of_the_face_and_the_gate_passes(ctx_factory):
    from rushes.artifacts import read_artifact
    from rushes.engines.graphics import GRAPHICS, fake_engine
    from rushes.pipeline import load_stages, run_stage
    from rushes.stages.graphics import graphics_gates

    eng = fake_engine()
    GRAPHICS.register(eng)
    try:
        b = _webb()
        ctx = _phrase_ctx(ctx_factory, b, [_sent(1, b)], face=[0.4, 0.05, 0.2, 0.5])
        assert run_stage(ctx, load_stages()["graphics"])
    finally:
        GRAPHICS._engines.pop(eng.manifest.id, None)  # noqa: SLF001
    doc = read_artifact(ctx.w("graphics.json"), "graphics")
    (card,) = [c for c in doc["cues"] if c["kind"] == "phrase-card"]
    assert card["phrase"]["faces"] and card["box"]["y"] > 0.5  # the face holds the top: the card sits low
    assert graphics_gates(doc)[0]["phrase_cards"] is True


@pytest.mark.node
def test_hyperframes_settled_phrase_card_equals_the_static_render_pixel_for_pixel(tmp_path):
    from rushes import tools
    from rushes.engines.graphics import hyperframes
    from rushes.engines.ports import EngineCtx

    from .test_graphics import _rgba

    st = tools.hyperframes_status()
    if not st["ok"] or not shutil.which("ffmpeg"):
        pytest.skip("HyperFrames or ffmpeg is not installed: rushes tools install hyperframes")
    base = {"title": "one small step", "onsets": "0,0.1,0.2", "accent": "1", "scale": 0.5}
    clips = {}
    for entrance in ("words", "none"):
        req = GraphicsReq(resolve("phrase-card/clean"), base | {"entrance": entrance}, 1.0, FPS, 576, 60, end_settled=True)
        ctx = EngineCtx(backend="cpu", scratch=tmp_path / entrance, params={}, log=lambda s: None)
        clips[entrance] = hyperframes.run(req, ctx).clip
    early = _rgba(clips["words"], 1)  # the second word has not arrived
    settled = _rgba(clips["words"], 25)  # 0.2 s + 0.3 s arrival later, every word has settled
    still = _rgba(clips["none"], 25)
    assert (settled == still).all()
    assert (_rgba(clips["none"], 0) == still).all()
    assert early[..., 3].sum() < settled[..., 3].sum()


def test_fractional_word_start_does_not_group_more_than_two_frames_early():
    from rushes.phrase_cards import timing

    words = [[1, 1.06, "ice"], [1.08, 1.3, "cap"]]
    first, starts, _ = timing(words, FPS, 0.3, 0.233)
    assert starts[1] >= 3
    assert abs(first + starts[1] - words[1][0] * FPS) <= 2


@needs_node
@pytest.mark.parametrize("template", ["lower-third/clean", "lower-third/bar", "stat-card/clean", "chapter-card/clean"])
def test_grouped_card_copy_has_fixed_slots_and_one_accent(tmp_path, template):
    labels = ["eyebrow", "title"] if template.startswith("chapter") else ["title", "subtitle"]
    script = f"const LABELS = {json.dumps(labels)};\n" + _DOM.replace("TIMES", "[0,0.1,0.2,1]")

    def frames(entrance):
        copy = dict(zip(labels, ["Ice cap", "Sea level"], strict=True))
        req = GraphicsReq(resolve(template), copy, 2, FPS, 800, 220, typography={"entrance": entrance, "accent": 1})
        project = tmp_path / entrance
        prepare_project(req, project)
        return json.loads(subprocess.check_output(["node", "-e", script], cwd=project))

    moving = frames("words")
    assert [w["cls"] for w in moving[0]["words"]] == ["", "accent", "", ""]
    for i, row in enumerate(moving):
        assert [w["visibility"] for w in row["words"]] == ["visible"] * (i + 1) + ["hidden"] * (3 - i)
    assert moving[-1] == frames("none")[0]
    assert all(w["visibility"] == "visible" for w in frames("line")[0]["words"])


@needs_node
@pytest.mark.parametrize(("widths", "overflow"), [([500, 700], "visible"), ([900, 700], "clip visible")])
def test_a_rising_word_is_not_cut_off_by_its_line(tmp_path, widths, overflow):
    """A line that fits is not clipped while its words rise; one too long is clipped sideways only (its ellipsis)."""
    req = GraphicsReq(resolve("lower-third/clean"), {"title": "Ice cap"}, 2, FPS, 800, 220, typography={"entrance": "words"})
    prepare_project(req, tmp_path / "p")
    script = f"const WIDTHS = {widths};\n" + _DOM.replace("TIMES", "[0,1]")
    rows = json.loads(subprocess.check_output(["node", "-e", script], cwd=tmp_path / "p"))
    assert [row["lines"][0]["overflow"] for row in rows] == [overflow] * 2


def test_single_content_word_can_carry_a_section(ctx_factory):
    from rushes.stages.graphics import _cues

    from .test_graphics import _said

    words = _said("Liftoff!", 8.0)
    cards, _ = _cues(_phrase_ctx(ctx_factory, words, [_sent(1, words)]))
    assert [c["params"]["title"] for c in cards if c["kind"] == "phrase-card"] == ["Liftoff"]


@needs_node
def test_generated_onsets_do_not_round_into_the_next_frame(ctx_factory, tmp_path):
    from rushes.stages.graphics import _cues

    from .test_graphics import _said

    words = _said("Mountain glaciers", 8, step=5 / FPS)
    cues, _ = _cues(_phrase_ctx(ctx_factory, words, [_sent(0, words)]))
    (card,) = [c for c in cues if c["kind"] == "phrase-card"]
    before, at = _run(tmp_path, card["params"], [4 / FPS, 5 / FPS])
    assert before["words"][1]["visibility"] == "hidden"
    assert at["words"][1]["visibility"] == "visible"


def test_wide_phrase_shortens_to_whole_words_before_timing(ctx_factory):
    from PIL import ImageFont

    from rushes.fonts import BOLD
    from rushes.stages.graphics import _cues

    from .test_graphics import _said

    words = _said("WIDESPREAD WARMING WORLDWIDE", 8)
    ctx = _phrase_ctx(ctx_factory, words, [_sent(1, words)], **{"render.width": 1080, "render.height": 1080})
    cues, _ = _cues(ctx)
    (card,) = [c for c in cues if c["kind"] == "phrase-card"]
    title = card["params"]["title"]
    assert ImageFont.truetype(str(BOLD), 50).getlength(title) <= 1080 * 0.6 - 60
    assert len(title.split()) == len(card["params"]["onsets"].split(","))
    assert title in _sent(1, words)["text"]


def test_grouped_word_accent_must_read_against_the_surface():
    from rushes.stages.graphics import _extra_for

    cue = {"id": "card", "template": "lower-third/clean", "template_dir": resolve("lower-third/clean")}
    extra = {"colors": {"accent": "#15181d"}}
    assert _extra_for(cue, extra, accent_text=True).get("colors", {}).get("accent") is None
    assert _extra_for(cue, extra) == extra
