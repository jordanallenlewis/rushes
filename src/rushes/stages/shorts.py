"""shorts: find self-contained vertical clips in the passed master and render them for 9:16 platforms (DESIGN 10.17).

When Shorts are on, saved choices (``edits.json`` ``shorts``, `rushes.shorts_choice`) set the order and number of clips,
regardless of score and length settings; a choice that cannot be made is left out with a message
(``not_made`` in shorts.json, a warning event). Without a choice the window finder picks.

Window finder (deterministic): runs of whole kept sentences between min_s and max_s of output time that start on a
strong opener (not a connective), end on a full stop, avoid back-references ("as I said") and are low on filler.

Picture (``shorts.fit``):

- ``reframe`` (default): built from the master's own picture, not the raw source. The render's window path composes the
  Short's frames: mezzanine pieces (bokeh, skin) or source pieces with redaction and the picture plan. Then a
  face-centred 9:16 crop (`shorts_reframe`: static per sentence group, eased or cut between groups, the face inside on
  every frame) and one lanczos scale. The long-form overlays are laid out again for vertical (`shorts_layout`): text
  cards at a readable size, inserts across the width clear of the face, the presenter cut-out left out, and qa's text
  size and overlap checks run on the result (``layout_gates`` in shorts.json). The vertical word-highlight captions are burned last, in the caption
  band above the platforms' bottom UI zone and clear of the right-hand buttons. Lossless FFV1 parts, one delivery
  encode. Applying the crop path with ``sendcmd`` on a ``crop`` is this stage's own small renderer: the moves stage's
  renderer (``render.camera``) crops at the frame's own aspect, not 9:16. Shorts ignore work/moves.json (no second
  move on top of the reframe). The base is the speaker (``shorts.base``, `short_base`): on a screen + camera take the
  camera rush (skin's retouched camera pieces where there are some, the camera's own grade and redaction boxes, its
  face track), so the picture-in-picture is the picture rather than dropped; else the main rush.
- ``blur`` / ``crop`` / ``pad``: the v0.1 single pass from the source (letterbox on a blurred fill, centre crop, bars).

Audio: the finished mix for the window, with 50 ms / 250 ms fades, renormalised to ``shorts.target_lufs`` /
``shorts.true_peak`` through the audio chain's gain solver with the limiter in the loop (`short_audio`).

Every Short carries a review id (``short:<h>``, anchored on the take time it starts at) and its crop path's groups
(``crop:<h>``), so the review pack lists them and feedback can name one.

Invariants:
- The picker and the upload see only the edited words. Test: tests/test_shorts_choice.py::test_only_kept_words_reach_the_picker_and_the_upload
- Turning Shorts off keeps the choices but makes no clips. Test: tests/test_shorts_choice.py::test_off_makes_no_shorts_and_keeps_the_choices
- On a screen + camera take a reframed Short crops the speaker's camera, not the screen. Test: tests/test_shorts.py::test_a_screen_and_camera_short_reframes_the_speaker_not_the_screen
- Reframing a Short must ignore the master punch-in. Test: tests/test_shorts.py::test_punched_in_master_short_keeps_the_face_and_never_moves_twice
- Shifting the same sentences in output time must preserve the Short ID. Test: tests/test_shorts.py::test_short_id_anchors_on_take_time_not_output_time
- Preserve channel count and respect the true peak ceiling when mastering a Short. Test: tests/test_shorts.py::test_short_audio_hits_target_loudness_and_true_peak
- A Short's captions are one line inside the safe width as drawn. Test: tests/test_shorts_captions_fit.py::test_drawn_captions_stay_in_the_safe_width
- A Short carries the credit of every picture of others it shows. Test: tests/test_credit_everywhere.py::test_a_rendered_short_names_whom_it_owes
- A build that stops never leaves a Short with the entry or the credit text of another. Test: tests/test_credit_everywhere.py::test_a_build_that_stops_at_the_second_short_loses_no_credit
- A build that stops never leaves a Short with half of its entry: credit, note on generated media and id come at once,
  and no two Shorts share an id. Test: tests/test_join_kill.py::test_shorts_stopped_after_every_file_step
- A Short burns its captions with the brand's faces and the bundled Inter, as the master does. Test: tests/contracts/test_captions.py::test_a_short_burns_with_the_brand_face_and_inter
"""

from __future__ import annotations

import dataclasses
import math
import re
import shutil
from pathlib import Path

import numpy as np
import pysubs2

from .. import credit as CR
from .. import exposure_match, made_facts, mezzanine, roles, shorts_choice, subtitles
from .. import overlays as overlays_mod
from .. import redact as redact_mod
from ..artifacts import read_artifact, write_artifact
from ..cache import atomic_write
from ..captions_place import BOX_PAD
from ..contract import RushesError
from ..footage import owed
from ..hardware import mezzanine_encoder, mezzanine_pix_fmt
from ..media import audio_streams, count_frames, fps_rational, output_colour, probe, source_frame, video_stream
from ..pipeline import MEZZANINE_KEYS, Ctx, StageFailed, mezzanine_writer, stage
from ..render.compose import (
    Source,
    WindowSources,
    _esc,
    ass_filter,
    compose_window,
    concat_windows,
    encode_delivery,
    held_runs,
    run_chain,
)
from ..render.fastpath import cut_chain, delivery_choices, encode
from ..render.windows import limit_runs, overlay_frames, split_windows
from ..shorts_layout import caption_band, layout_gates, place_overlays, safe_box
from ..shorts_reframe import crop_path, crop_y, sendcmd_lines
from ..timeline import from_dicts, intro_frame_range, output_fps, to_take, video_offset_s, video_tail_clone_frames
from ..util import cut_mark, log, norm_words, put_in_place
from .captions import (
    HIGHLIGHTS,
    Reading,
    build_emphasis_subs,
    build_subs,
    caption_cfg,
    chunk_words,
    display_case,
    faces_in_output,
    reading_rules,
    row_width,
)
from .cut import out_time
from .picture import fit_chain
from .render import burn_fontsdir

CONN = re.compile(r"^(and|so|but|this|that|it|which|also|then|or|because)\b", re.I)
REFS = re.compile(r"\b(as i said|earlier|like i mentioned|that one|this one|these|those)\b", re.I)
PAD_IN, PAD_OUT = 0.2, 0.35  # s of the master kept before the first and after the last word of a window
FADE_IN, FADE_OUT = 0.05, 0.25  # s
CAP_SIZE = 0.056  # caption font, a share of the Short's height
CAP_CHARS = 18  # characters per caption line in a Short
MIN_CHARS = 8  # a line is never cut shorter than this to fit: longer words are drawn smaller instead
BOUNCE_PEAK = 1.12  # `captions.animate = "bounce"` passes this share of the full size (`captions.entrance`)
EMPHASIS_BOX, EMPHASIS_SOFT = 0.2, 0.14  # an emphasis card's box and its soft edge past the letters, of the font size
FONTS_DIR = "short-fonts"  # work/short-fonts/: the burn's font folder, apart from the render's (the two run side by side)
MAX_RUNS = 8  # pieces (open decoders) per window part, as the master's render
PIP_DROPPED = (
    "picture.layout = pip: the camera picture-in-picture is not carried into a reframed Short "
    "(use the camoverlay stage, whose camera card is re-placed for vertical)"
)


def short_base(ctx: Ctx, ing: dict, analysis: dict | None) -> str:
    """The rush a reframed Short crops (``shorts.base``): on auto, ``cam`` (the speaker) on a take with a separate
    camera whose face track has a face, else ``main``. A 9:16 crop of a landscape screen recording shows neither the
    screen nor the speaker, so on a screen + camera take the speaker layer is the base (#385)."""
    setting = str(ctx.p("shorts.base", "auto") or "auto")
    if setting == "main" or not ing.get("cam"):
        return "main"
    if setting == "cam":
        return "cam"
    faces = (((analysis or {}).get("rushes") or {}).get("cam") or {}).get("faces") or []
    return "cam" if any(s.get("box") for s in faces) else "main"


def short_highlight(ctx: Ctx) -> str:
    """What a Short's running captions emphasise: ``captions.highlight`` when the profile sets it; ``auto`` follows the
    speech word by word there (the vertical highlight style)."""
    h = str(ctx.p("captions.highlight", "auto") or "auto")
    return h if h in HIGHLIGHTS else "auto"


def find_windows(spans: list[dict], min_s: float, max_s: float, count: int, cfg: dict | None = None) -> list[dict]:
    """spans: [{id, t0, t1, text}] in output time, in order. Returns non-overlapping best windows."""
    cands = []
    for i, a in enumerate(spans):
        if CONN.match(a["text"]):
            continue
        for b in spans[i:]:
            dur = b["t1"] - a["t0"]
            if dur > max_s:
                break
            if dur < min_s or not re.search(r"[.!]$", b["text"].strip()):
                continue
            txt = " ".join(s["text"] for s in spans if a["t0"] <= s["t0"] and s["t1"] <= b["t1"])
            nw = len(norm_words(txt))
            fill = len(re.findall(r"\b(um|uh|like|kind of|sort of)\b", txt, re.I)) / max(nw, 1)
            hook = 1.0 if re.match(r"^(I|I'm|I've|my|here'?s|the|\d|you|what|why|how)\b", a["text"], re.I) else 0.5
            score = round(
                hook * 2
                + (1 - fill * 5)
                - 0.3 * len(REFS.findall(txt))
                + (0.5 if (min_s + max_s) / 2 - 10 <= dur <= (min_s + max_s) / 2 + 10 else 0),
                3,
            )
            cands.append(
                {"from": a["id"], "to": b["id"], "t0": a["t0"], "t1": b["t1"], "dur": round(dur, 2), "score": score, "text": txt}
            )
    cands.sort(key=lambda c: -c["score"])
    pick: list[dict] = []
    for c in roles.pick(cfg or {}, cands):
        if all(c["t1"] <= u["t0"] or c["t0"] >= u["t1"] for u in pick):
            pick.append(c)
        if len(pick) == count:
            break
    return sorted(pick, key=lambda c: c["t0"])


def short_audio(mix: Path, t0: float, t1: float, dst: Path, target: float, tp: float) -> dict:
    """The finished mix from ``t0`` to ``t1`` (s), faded in and out, renormalised to ``target`` LUFS with the master
    limiter at ``tp`` dBTP (the chain's gain solver: limiter in the loop). Writes float WAV; returns what it measured."""
    import soundfile as sf  # noqa: PLC0415

    from ..audio.chain import master_limit, solve_gain  # noqa: PLC0415
    from ..audio.dsp import integrated_loudness, true_peak_db, undb  # noqa: PLC0415

    sr = sf.info(str(mix)).samplerate
    a, b = max(0, round(t0 * sr)), max(0, round(t1 * sr))
    x, _ = sf.read(str(mix), start=a, stop=b, dtype="float32")
    if len(x) < b - a:  # the mix ends early: silence to the end, so the picture and the sound last as long
        x = np.concatenate([x, np.zeros((b - a - len(x), *x.shape[1:]), np.float32)])
    env = np.ones(len(x), np.float32)
    fi, fo = min(len(x), round(FADE_IN * sr)), min(len(x), round(FADE_OUT * sr))
    if fi:
        env[:fi] = np.linspace(0, 1, fi, dtype=np.float32)
    if fo:
        env[len(x) - fo :] = np.minimum(env[len(x) - fo :], np.linspace(1, 0, fo, dtype=np.float32))
    x = x * (env[:, None] if x.ndim > 1 else env)
    g = solve_gain(x, sr, target, tp)
    y, _ = master_limit(x * np.float32(undb(g)), sr, tp)
    y = y.astype(np.float32)
    sf.write(str(dst), y, sr, subtype="FLOAT")
    return {
        "target": target,
        "gain_db": round(float(g), 2),
        "lufs": round(integrated_loudness(y, sr), 2),
        "true_peak": round(true_peak_db(y, sr), 2),
    }


def sentence_bounds(spans: list[dict], t0: float, fps: float, n: int, group_s: float) -> list[int]:
    """Frames of the Short (starting at output time ``t0``) where a sentence group starts: consecutive sentences are
    joined until a group lasts at least ``group_s``."""
    out, start = [0], None
    for s in spans:
        if start is None:
            start = s["t0"]
        if s["t1"] - start >= group_s:
            f = round((s["t1"] - t0) * fps)
            if 0 < f < n:
                out.append(f)
            start = None
    return sorted(set(out))


def _ids(win: dict, sents: dict, crop: dict | None, fit: str, taken: set[str] | None = None) -> dict:
    """The Short's review id (``short:<h>``: the take time of its first sentence) and one per crop group. ``taken``: the
    ids so far; two chosen Shorts can start on the same sentence, so a later one adds where it ends."""
    from ..review_pack import decision_key, ms, rev_of  # noqa: PLC0415

    s = sents.get(int(win["from"]))
    key = ["short", ms(float(s["t0"])) if s else ms(float(win["t0"]))]
    more = [int(win["to"]), *range(1, 1000)]
    while taken is not None and decision_key("short", key) in taken:
        key.append(more.pop(0))
    holds = [[g.get("take_ms"), g.get("x")] for g in (crop or {}).get("groups") or []]  # what a person could change
    moves = [[m.get("kind"), m.get("f0"), m.get("f1")] for m in (crop or {}).get("moves") or []]
    out = {"id": decision_key("short", key), "key": key, "rev": rev_of([win["from"], win["to"], fit, holds, moves])}
    for g in (crop or {}).get("groups") or []:
        g["id"] = decision_key("crop", [*key, g["take_ms"]])
    return out


def vertical_captions(ctx: Ctx) -> dict:
    """Apply portrait dimensions only to settings inherited from the built-ins."""
    from ..profiles import BUILTIN  # noqa: PLC0415

    defaults = {"style": "highlight", "max_chars": CAP_CHARS, "size": CAP_SIZE, "position": 0.708, "outline": 0.018}
    # one line whatever the wide video uses; `short_caption_subs` also shortens it to what the upright picture can hold
    sources = ctx.profile.source
    overrides = {
        key: ctx.p("captions." + key, value)
        if sources.get("captions." + key) and Path(sources["captions." + key]).parent != BUILTIN
        else value
        for key, value in defaults.items()
    }
    return overrides | {"highlight": short_highlight(ctx), "lines": 1}


def vertical_platforms(ctx: Ctx) -> list[dict]:
    """The profile's 9:16 platforms; the built-in ``shorts`` one when it lists none (a Short is always vertical)."""
    from ..profiles import ProfileError, _read, find  # noqa: PLC0415

    got = [p for p in ctx.profile.platforms.values() if p.get("aspect") == "9:16"]
    if got:
        return got
    try:
        return [_read(find("shorts", sub="platforms"))]
    except (ProfileError, OSError):
        return []


def _inputs(ctx: Ctx) -> list[Path]:
    fixed = [
        "edl.json",
        "ingest.json",
        "words.json",
        "words_out.json",
        "audio.json",
        "captions.json",
        "mix.wav",
        "picture.json",
        "sentences.json",
        "redact.json",
    ]
    fixed.append("analysis.json")
    if mezzanine_writer(ctx):
        fixed.append(mezzanine.MANIFEST)
    if ctx.p("skin.enabled", False):  # a camera base shows skin's camera pieces (skin.json is keyed on them)
        fixed.append("skin.json")
    try:
        clips = [Path(o["clip"]) for o in overlays_mod.composited(overlays_mod.load(ctx)) if o.get("clip")]
    except Exception:  # noqa: BLE001 - a broken manifest is reported by the stage itself
        clips = []
    intro = [Path(str(ctx.p("render.intro"))).expanduser()] if ctx.p("render.intro") else []
    if _credited(ctx):
        fixed.append("broll.json")  # only while there is somebody to credit: every other Short keeps its key
    intro += owed.notes(ctx.outdir, {"render.intro": ctx.p("render.intro")}.get)
    return [ctx.w(f) for f in fixed] + overlays_mod.files(ctx) + clips + intro + [ctx.take / "edits.json"]


def _broll(ctx: Ctx) -> dict:
    p = ctx.w("broll.json")
    return read_artifact(p, "broll") if p.exists() else {}


def _credited(ctx: Ctx) -> bool:
    """Whether a picture laid over the voice asks for credit: by its source, or tagged in the profile (rushes.credit)."""
    doc = _broll(ctx)
    return bool(doc.get("sources")) or any((v or {}).get("credit") for v in (doc.get("inserts") or {}).values())


def caption_values(ctx: Ctx, values: dict) -> dict:
    """The same caption settings for the cache and the publish check."""
    values.pop("captions.burn", None)  # only the master uses this
    if values.get("captions.mode") != "off" and not subtitles.in_shorts(ctx.profile):
        values["captions.subtitles"] = "off"  # captions.burn says it for the wide video only
    return {**values, "vertical_captions": vertical_captions(ctx)}


def _key_values(ctx: Ctx, values: dict) -> dict:
    if _credited(ctx):
        values["graphics.credit"] = ctx.p("graphics.credit")
    return caption_values(ctx, values)


@stage(
    "shorts",
    edits=("shorts", "redact?"),
    version=12,
    key_values=_key_values,
    reads=[
        "llm",
        "scan.words",
        "scan.secrets",
        "scan.pii",
        *("shorts", "captions", "brand_values", "picture", "platforms"),
        *("hardware.accel", "hardware.encode", "hardware.codec", "hardware.quality", "render.audio_bitrate"),
        *(
            "cache.range_max_gb",
            "camoverlay.enabled",
            "graphics.enabled",
            "render.intro",
            *MEZZANINE_KEYS,
        ),
    ],
    inputs=_inputs,
    outputs=["out/shorts.json"],
    tool="ffmpeg",
    # the reframe reads the layers the master is built from (mezzanine, overlays), never the master: Shorts run beside
    # the render (docs/explanation/pipeline-order.md); the runner removes the mezzanine after the run
    needs=[
        *(
            f"work/{f}"
            for f in (
                "edl.json",
                "ingest.json",
                "words.json",
                "words_out.json",
                "captions.json",
                "mix.wav",
                "picture.json",
                "sentences.json",
            )
        ),
        *("work/redact.json", "work/analysis.json", "work/mezz.json", "work/mezz/**", "work/overlays/*.json", "work/pins/*.json"),
        *("work/camoverlay/**", "work/graphics/**", "work/broll/**", "work/layout/**"),
        *("work/audio.json", "work/broll.json", "work/cards.json"),  # what was generated in it, and whose pictures it shows
        *("work/skin.json", "work/skin/**"),  # skin's camera pieces: the base of a screen + camera take's Short
    ],
    writes=[
        "work/short*.ass",
        "work/short*.wav",
        "work/short*.crop",
        "work/short*/**",
        "work/short-credits/**",
        "work/short_*.filter",
        "out/short_*.part.sound/**",
        "out/short_*.mp4",
        "out/short_*.part.mp4",
        "out/short_*.txt",
    ],
)
def shorts(ctx: Ctx) -> None:
    """Find stand-alone 9:16 clips (whole sentences, strong opener) and render them from the master's picture."""
    S = ctx.profile.section("shorts")
    if not ctx.shorts_enabled:
        _drop_after(ctx, 0)
        write_artifact(ctx.o("shorts.json"), "shorts", [])
        return
    ing = read_artifact(ctx.w("ingest.json"), "ingest")
    try:
        edl = read_artifact(ctx.w("edl.json"), "edl")
        sents = read_artifact(ctx.w("sentences.json"), "sentences")
        words = shorts_choice.edited_words(ctx.w("words.json").parent, edl)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RushesError) as e:
        raise StageFailed("Rushes could not read the edited words, so it left the Shorts alone.") from e
    choices = ctx.edits().get("shorts") or []
    lost: list[dict] = []
    if choices:
        where = shorts_choice.places(edl, sents, words)
        got = shorts_choice.windows(choices, where, sents)
        wins, lost = [w for w in got if "message" not in w], [w for w in got if "message" in w]
        spans = [p for p in where if not p["opening"] or any(w["t0"] <= p["t0"] and p["t1"] <= w["t1"] for w in wins)]
        for w in lost:
            log(f"WARNING: shorts: {w['message']} (fix: {w['fix']})")
            ctx.events.notice("warning", w["message"], fix=w["fix"])
        for w in wins:
            if "note" in w:
                log(f"shorts: {w['from']}-{w['to']}: {w['note']}")
    else:
        spans = []
        for s in sents:
            if s["id"] not in edl["kept_sentences"]:
                continue
            a, b = out_time(edl["pieces"], s["t0"]), out_time(edl["pieces"], s["t1"])
            if a is not None and b is not None:
                a, b = round(a, 3), round(b, 3)
                spans.append({"id": s["id"], "t0": a, "t1": b, "text": shorts_choice.text_in(words, a, b)})
        wins = find_windows(spans, float(S["min_s"]), float(S["max_s"]), int(S["count"]), ctx.profile.section("llm"))
    for win in wins:
        win["text"] = shorts_choice.text_in(words, win["t0"], win["t1"])
        if not win["text"]:
            raise StageFailed("Rushes could not find the words for a Short, so it left the Shorts alone.")
        win["title"] = shorts_choice.title_of(win["text"])
    fps = output_fps(edl, ing)
    f = float(fps_rational(fps))
    by_id = {int(s["id"]): s for s in sents}
    cut_hash = cut_mark(edl)
    if wins and _sound_of(ctx) not in (None, cut_hash):
        raise StageFailed("The sound belongs to an older cut, so Rushes left the Shorts alone.", fix="Run the edit again.")
    res: list[dict] = []
    ids: set[str] = set()
    old = _made_before(ctx)

    def listed(items: list[dict]) -> list[dict] | dict:
        """``out/shorts.json`` with these Shorts: beside a choice, also what was chosen and could not be made."""
        return {"items": items, "chosen": choices, "not_made": lost} if choices else items

    for k, win in enumerate(wins, 1):
        a, b = win["t0"] - PAD_IN, win["t1"] + PAD_OUT
        if choices:
            a, b = shorts_choice.room(words, win["t0"], win["t1"], PAD_IN, PAD_OUT)
        S0 = round(max(0.0, a) * f)
        S1 = round(min(float(edl["runtime"]), b) * f)
        T0, T1 = S0 / f, S1 / f
        aud = ctx.w(f"short{k}.wav")
        loud = short_audio(ctx.w("mix.wav"), T0, T1, aud, float(S["target_lufs"]), float(S["true_peak"]))
        try:
            if S["fit"] == "reframe":
                info = render_reframe(ctx, k, win, S0, S1, spans, aud)
            else:
                info = render_fit(ctx, k, T0, T1, aud)
            item = dict(win, **info, audio=loud, fit=S["fit"], cut_hash=cut_hash)
            item.update(_ids(win, by_id, item.get("crop"), S["fit"], ids))
            ids.add(str(item["id"]))
            item["generated"] = _generated(ctx, edl, item, S0, S1).record(_new(ctx, k))
            _owe(ctx, item, (T0, T1))
            old = [_apart(o, ids) for o in old if Path(str(o.get("file"))).name != f"short_{k}.mp4"]
            _put(ctx, k, item, listed([*res, *old]))
        finally:
            _new(ctx, k).unlink(missing_ok=True)
        res.append(item)
        write_artifact(ctx.o("shorts.json"), "shorts", listed([*res, *old]))
        log(
            f"shorts: short_{k}.mp4 {T1 - T0:.1f}s ({'chosen' if choices else 'score ' + str(win['score'])}, {S['fit']}, {loud['lufs']:.1f} LUFS)"
        )
    if not wins and not choices:
        log(f"shorts: no window of whole sentences between {S['min_s']} and {S['max_s']} s")
    _drop_after(ctx, len(res))
    write_artifact(ctx.o("shorts.json"), "shorts", listed(res))


def _sound_of(ctx: Ctx) -> str | None:
    """The cut the mix was made from; empty when its report does not say, None without a report."""
    path = ctx.w("audio.json")
    return str(read_artifact(path, "audio").get("cut_hash") or "") if path.exists() else None


def _drop_after(ctx: Ctx, made: int) -> None:
    """The clips of an earlier choice with a higher number than this run made: left there they would pass for one of it.
    Each goes before its text, and the list still names it: whenever the build is stopped, none is left without them."""
    for kind in (".mp4", ".txt"):
        for f in ctx.o("shorts.json").parent.glob(f"short_*{kind}"):
            if (m := re.fullmatch(r"short_(\d+)", f.stem)) and int(m[1]) > made:
                f.unlink(missing_ok=True)


def _generated(ctx: Ctx, edl: dict, item: dict, f0: int, f1: int) -> made_facts.Facts:
    """What the Short of output frames ``[f0, f1)`` shows and plays that was generated."""

    def find() -> made_facts.Facts:
        laid = {o["id"] for o in item.get("overlays") or []}  # what `render_reframe` drew; the other fits lay nothing over
        overlays = [o for o in overlays_mod.composited(overlays_mod.load(ctx)) if o["id"] in laid] if laid else []
        sting = _intro_run(ctx, edl, f0, f1)
        pieces = [p for p in edl["pieces"] if "f0" not in p or (int(p["f0"]) < f1 and f0 < int(p["f1"]))]
        return made_facts.in_video(ctx, overlays, *([Path(sting[1].path)] if sting else []), pieces=pieces)

    return made_facts.safely(find)


def _made_before(ctx: Ctx) -> list[dict]:
    """The Shorts of the last build: each stays listed until its file is replaced or the build is finished."""
    try:
        return read_artifact(ctx.o("shorts.json"), "shorts")
    except (OSError, ValueError, RushesError):
        return []


def _apart(old: dict, ids: set[str]) -> dict:
    """An entry of the last build beside the new ones. The same passage can have another number now: until its file goes,
    the older one takes an id of its own, so that no two Shorts of the list share one."""
    from ..review_pack import decision_key  # noqa: PLC0415

    if old.get("id") not in ids:
        return old
    crop, key = old.get("crop") or {}, [*(old.get("key") or []), "earlier", Path(str(old.get("file"))).name]
    groups = [{**g, "id": decision_key("crop", [*key, g.get("take_ms")])} for g in crop.get("groups") or []]
    return {**old, "id": decision_key("short", key), "key": key, **({"crop": {**crop, "groups": groups}} if groups else {})}


def _put(ctx: Ctx, k: int, item: dict, others: list[dict] | dict) -> None:
    """Put the finished Short in its place, with the text for a person who uploads it by hand where it owes a credit.
    The build can stop at any moment: an old entry or text never stands beside a new video, and the new entry has the
    credit, the note on generated media and the id at once. ``others``: the list without this one."""
    video, said = ctx.o(f"short_{k}.mp4"), ctx.o(f"short_{k}.txt")
    was = said.read_bytes() if said.is_file() else None
    write_artifact(ctx.o("shorts.json"), "shorts", others)
    said.unlink(missing_ok=True)
    try:
        put_in_place(_new(ctx, k), video)
    except BaseException:
        if was is not None and _new(ctx, k).exists():  # the old one is still there
            said.write_bytes(was)
        raise
    if "description" in item:
        with atomic_write(said) as tmp:
            tmp.write_text(f"{item['title']}\n\n{item['description']}\n", encoding="utf-8")


def _new(ctx: Ctx, k: int) -> Path:
    """Where a Short is made and checked before it takes its place."""
    return ctx.o(f"short_{k}.part.mp4")


def _owe(ctx: Ctx, item: dict, window: tuple[float, float] | None = None) -> None:
    """Note whom the Short owes a credit."""
    shown = owed.of_short(ctx.outdir, item, ctx.p, window=window)
    item["shown"] = shown
    own = _own_credit(ctx, item)
    if not own and not any(d is None or owed.S.wants_credit(d) for d in shown.values()):
        return
    item["credits"] = [*([own] if own else []), *owed.lines(shown)]
    item["description"] = owed.short_text(item, shown, own)


def _own_credit(ctx: Ctx, item: dict) -> str:
    """The profile's credit line, when the Short shows footage it is for (``credit = true``, ``graphics.credit.main``)."""
    cfg = CR.config(ctx.p("graphics.credit", {}))
    doc, kept = _broll(ctx), {str(o["id"]) for o in item.get("overlays") or []}
    tagged = {n for n, v in (doc.get("inserts") or {}).items() if (v or {}).get("credit")}
    shows = any(str(sp.get("overlay")) in kept and sp.get("insert") in tagged for sp in doc.get("spans") or [])
    return cfg["text"] if cfg["main"] or cfg["when"] == "always" or shows else ""


def _credit_inserts(ctx: Ctx, k: int, placed: list[dict], W: int, min_text_px: float) -> None:
    """Every insert the Short shows keeps its credit on the picture where the video has one: a line that was laid out with
    it, else one drawn into a corner of the insert. An insert without room for it is left out. Changes ``placed``."""
    cfg, doc = CR.config(ctx.p("graphics.credit", {})), _broll(ctx)
    spans = {str(sp.get("overlay")): sp for sp in doc.get("spans") or []}
    px, gap = math.ceil(min_text_px * W / 1080), 8
    for o in [o for o in placed if o.get("insert") and o["px"] and str(o["id"]) in spans]:
        name = str(spans[str(o["id"])]["insert"])
        text = CR.line_of(name, doc.get("sources") or {}, doc.get("within")) if cfg["found"] else ""
        wants: list[dict | None] = [{"insert": name, "text": text}] if text else []
        if cfg["text"] and ((doc.get("inserts") or {}).get(name) or {}).get("credit"):
            wants.append(None)  # the profile's own line
        for n, credit in enumerate(wants):
            has = [(c["out0"], c["out1"]) for c in placed if c.get("kind") == CR.KIND and c["px"] and c.get("credit") == credit]
            if not CR.uncovered([(o["out0"], o["out1"], (name,))], has, 0.05):
                continue
            x, y, w, h = o["px"]
            text = CR.wrap(credit["text"] if credit else cfg["text"], px, w - 2 * gap)
            tw, th = CR.measure(text, px)
            spots = [(cx, cy) for cy in (y + h - th - gap, y + gap) for cx in (x + w - tw - gap, x + gap)]
            taken = [
                c["px"] for c in placed if c["px"] and not c.get("insert") and c["out0"] < o["out1"] and o["out0"] < c["out1"]
            ]
            free = [
                s
                for s in spots
                if all(s[0] >= t[0] + t[2] or t[0] >= s[0] + tw or s[1] >= t[1] + t[3] or t[1] >= s[1] + th for t in taken)
            ]
            if th > h - 2 * gap or tw > w - 2 * gap or not free:
                o |= {"px": None, "skipped": "no room for the credit its terms ask for"}
                break
            clip = ctx.w(FONTS_DIR).parent / "short-credits" / f"{k}-{o['id']}-{n}.png"
            CR.draw(text, px, clip)
            placed.append(
                {
                    **{"id": f"credit-{o['id']}-{n}", "kind": CR.KIND, "owner": "shorts", "clip": str(clip), "z": CR.Z},
                    **{"out0": o["out0"], "out1": o["out1"], "px": (*free[0], tw, th), "host": o["id"]},
                    **{"text_px": px, "short_text_px": float(px), "box": {}, "credit": credit},
                    **({"fade": o["fade"]} if o.get("fade") else {}),
                }
            )


def _face_band(samples: list[dict], sh: int, ch: int, H: int, y0: int = 0) -> tuple[int, int] | None:
    """The face's vertical extent in the Short (px), from the 5th percentile of its top to the 95th of its bottom;
    ``y0`` is the crop's top in the source."""
    if not samples:
        return None
    tops = [(float(s["box"][1]) * sh - y0) * H / ch for s in samples]
    bots = [(float(s["box"][1] + s["box"][3]) * sh - y0) * H / ch for s in samples]
    return int(np.percentile(tops, 5)), int(np.ceil(np.percentile(bots, 95)))


def _caption_words(ctx: Ctx, T0: float, T1: float) -> list[list]:
    edl = read_artifact(ctx.w("edl.json"), "edl")
    words = shorts_choice.edited_words(ctx.w("words.json").parent, edl)
    return [[a - T0, b - T0, w] for a, b, w in words if T0 <= a and b <= T1]


def caption_reach(C: dict, fs: float) -> float:
    """How far (px) a caption's outline, shadow or box is drawn past its letters on each side."""
    if float(C.get("box", 0.0) or 0.0) > 0:
        return fs * BOX_PAD + 2
    return fs * (float(C.get("outline", 0.0)) + float(C.get("shadow", 0.0))) + 2


def fit_chunks(
    words: list[list], cfg: dict, room: float, fs: int, rules: Reading, joins: list[float], runtime: float
) -> list[list[list]]:
    """One-line captions whose letters take at most ``room`` px at font size ``fs``, measured in the font that draws
    them: the longest line length at which every caption fits; one that is still too wide (words joined because they
    are spoken too fast to be shown apart) is split. Only a single word can stay wider (`build_subs` draws it smaller)."""
    C, B = cfg["captions"], cfg["brand"]

    def wide(c: list[list]) -> bool:
        text = " ".join(w[2] for w in display_case([c], C)[0])
        return len(c) > 1 and row_width(C, B, text, fs) > room

    best: tuple[int, list[list[list]]] | None = None
    for n in range(int(C["max_chars"]), MIN_CHARS - 1, -1):
        chunks = chunk_words(words, n, 1, rules, joins, runtime)
        over = sum(map(wide, chunks))
        if best is None or over < best[0]:
            best = over, chunks
        if not over:
            break
    out: list[list[list]] = []
    todo = list(best[1]) if best else chunk_words(words, int(C["max_chars"]), 1, rules, joins, runtime)
    while todo:
        c = todo.pop(0)
        if wide(c):
            j = max((j for j in range(1, len(c)) if not wide(c[:j])), default=1)
            todo[0:0] = [c[:j], c[j:]]
        else:
            out.append(c)
    return out


def _shown_cues(ctx: Ctx, cues: list, T0: float, usual: bool, own: list[dict]) -> list:
    """The cues of a Short (cards, or lists of words, in its own time) whose part of the video shows subtitles."""
    if not own:
        return cues
    edl = read_artifact(ctx.w("edl.json"), "edl")
    pieces = from_dicts(edl["pieces"], output_fps(edl))
    middle = lambda c: (c["t0"] + c["t1"]) / 2 if isinstance(c, dict) else (c[0][0] + c[-1][1]) / 2  # noqa: E731
    seen = [to_take(pieces, T0 + middle(c)) for c in cues]
    return [c for c, t in zip(cues, seen) if (usual if t is None else subtitles.shown_at(t, usual, own))]


def short_caption_subs(
    ctx: Ctx,
    T0: float,
    T1: float,
    cfg: dict,
    W: int,
    H: int,
    joins: list[float],
    runtime: float,
    *,
    rules=None,  # noqa: ANN001
    cx: int | None = None,
) -> pysubs2.SSAFile:
    """Caption events for one Short, respecting the long-form caption mode and using Short-local times."""
    mode = str(ctx.p("captions.mode", "running"))
    own, usual = subtitles.parts(ctx.profile), subtitles.in_shorts(ctx.profile)
    if mode == "off" or not (usual or any(p["show"] for p in own)):
        return pysubs2.SSAFile()
    C, B = cfg["captions"], cfg["brand"]
    x0, _, x1, _ = safe_box(W, H, vertical_platforms(ctx))
    mid = W // 2 if cx is None else cx
    safe_w = 2 * min(mid - x0, x1 - mid)  # the lines are centred: as far as the nearer side of the safe box allows
    if mode == "emphasis":
        report = read_artifact(ctx.w("captions.json"), "captions") if ctx.w("captions.json").exists() else {}
        cards = []
        for cue in report.get("cues") or []:
            if float(cue["t0"]) >= T1 or float(cue["t1"]) <= T0 or not cue.get("words"):
                continue
            words = [[float(w[0]) - T0, float(w[1]) - T0, str(w[2])] for w in cue["words"]]
            cards.append(
                {
                    **cue,
                    "t0": max(0.0, float(cue["t0"]) - T0),
                    "t1": min(runtime, float(cue["t1"]) - T0),
                    "words": words,
                    "accent_i": int(cue.get("accent_i", 0)),
                }
            )
        cards = _shown_cues(ctx, cards, T0, usual, own)
        local_cfg = {**cfg, "captions": {**cfg["captions"], "emphasis_position": cfg["captions"]["position"]}}
        full = build_emphasis_subs(cards, local_cfg, W, H, cx=cx)
        fs = int(full.styles["Emphasis"].fontsize)
        placed = []
        for card in cards:
            text = " ".join(str(w[2]).upper() for w in card["words"])
            width = row_width(C, B, text, fs, bold=True) + 2 * EMPHASIS_BOX * fs
            # the soft edge keeps its size however small the card is drawn
            placed.append({"baseline": float(C["position"]), "scale": min(1.0, (safe_w - 4 - 2 * EMPHASIS_SOFT * fs) / width)})
        return build_emphasis_subs(cards, local_cfg, W, H, placed, cx=cx)
    rules = rules or reading_rules(cfg["captions"])
    words = _caption_words(ctx, T0, T1)
    fs = int(round(H * C["size"]))
    room = safe_w - 2 * caption_reach(C, fs)
    if C.get("animate") == "bounce":  # it grows past its size on the way in
        room /= BOUNCE_PEAK
    chunks = fit_chunks(words, cfg, room, fs, rules, joins, runtime)
    chunks = _shown_cues(ctx, chunks, T0, usual, own)
    # the row is settled here: no later step may wrap it again
    one = {**cfg, "captions": {**C, "lines": 1, "max_chars": max((len(" ".join(w[2] for w in c)) for c in chunks), default=1)}}
    return build_subs(chunks, one, W, H, rules=rules, runtime=runtime, cx=cx, text_w=room)


def _check(dst: Path, frames: int, fps: float) -> None:
    """The frame-exact and A/V gates of the master, on the Short."""
    got = count_frames(dst)
    if got != frames:
        raise StageFailed(
            f"{dst.name} has {got} frames, the window needs exactly {frames}",
            kind="gate_failed",
            detail="A processed clip no longer matches the length of the original.",
            reportable=True,
        )
    a = (audio_streams(probe(dst)) or [{}])[0]
    da, dv = float(a.get("duration") or 0), frames / float(fps_rational(fps))
    if abs(dv - da) > 1 / fps:
        raise StageFailed(
            f"{dst.name}: audio lasts {da:.3f} s, the picture {dv:.3f} s",
            kind="gate_failed",
            detail="The sound and picture end at different times.",
        )


def _intro_run(ctx: Ctx, edl: dict, f0: int, f1: int) -> tuple[int, Source] | None:
    """The part of an after-hook sting intersecting ``[f0, f1)``, in that window's frame coordinates."""
    span = intro_frame_range(edl)
    if span is None:
        return None
    clip = Path(str(ctx.p("render.intro") or "")).expanduser()
    if not clip.is_file():
        raise StageFailed(
            f"intro clip not found: {clip}",
            fix="fix render.intro or set it to an empty string",
            detail="Check that the selected intro clip is in the project folder.",
        )
    a, b = max(f0, span[0]), min(f1, span[1])
    if b <= a:
        return None
    return a - f0, Source(str(clip), a - span[0], b - a)


def _fit_redactions(
    boxes: list[dict], t0: float, t1: float, f0: int, f1: int, intro: tuple[int, int] | None, fps: float
) -> tuple[list[dict], float]:
    """Map output-time redactions onto the legacy fit path's A-roll-only stream.

    That stream has an intersecting after-hook sting removed until the fitted A-roll and sting are joined. Split a
    box at the removed span and shift its post-sting frames left; source-frame box coordinates stay unchanged.
    """
    if intro is None:
        return boxes, t1
    n = f1 - f0
    a, b = max(0, intro[0] - f0), min(n, intro[1] - f0)
    if b <= a:
        return boxes, t1
    gap = b - a
    mapped = []
    for box in boxes:
        q0 = max(0, round((float(box["t0"]) - t0) * fps))
        q1 = min(n, round((float(box["t1"]) - t0) * fps))
        for x0, x1, shift in ((q0, min(q1, a), 0), (max(q0, b), q1, gap)):
            if x1 > x0:
                hit = dict(box)
                hit["t0"], hit["t1"] = t0 + (x0 - shift) / fps, t0 + (x1 - shift) / fps
                mapped.append(hit)
    return mapped, t0 + (n - gap) / fps


def render_fit(ctx: Ctx, k: int, T0: float, T1: float, aud: Path) -> dict:
    """The v0.1 single pass from the source: ``shorts.fit`` blur (letterbox on a blurred fill), crop or pad."""
    S = ctx.profile.section("shorts")
    edl, ing = read_artifact(ctx.w("edl.json"), "edl"), read_artifact(ctx.w("ingest.json"), "ingest")
    plan = read_artifact(ctx.w("picture.json"), "picture")
    W, H = int(S["width"]), int(S["height"])
    colour = output_colour(video_stream(probe(ing["main"])))
    boxes = redact_mod.load(ctx)
    src_size = redact_mod.frame_size(ing["main"]) if boxes else (0, 0)
    fps = output_fps(edl, ing)
    f = float(fps_rational(fps))
    F0, F1 = round(T0 * f), round(T1 * f)
    main_off = video_offset_s(ing, "main")
    joins, runs, sp = set(), [], []
    length = 0
    for p in from_dicts(edl["pieces"], fps):
        for edge in (p.out0, p.out1):
            if T0 < edge < T1:
                joins.add(edge - T0)
        a, b = max(p.f0, F0), min(p.f1, F1)
        if b <= a:
            continue
        # Slice the master's runs, preserving the donor even when it lies outside the Short.
        start = source_frame(p.src0, main_off, fps)
        for at, src in held_runs(p.f0, ing["main"], start, p.frames, p.hold):
            x, y = max(at, a), min(at + src.frames, b)
            if y > x:
                runs.append((src.start if src.hold else src.start + x - at, y - x, src.hold))
        # Exposure uses the same original holds on the collapsed A-roll grid.
        shift = length - a
        sp.append(dataclasses.replace(p, f0=p.f0 + shift, f1=p.f1 + shift))
        length += b - a
    cfg = caption_cfg(ctx, W, H, vertical_captions(ctx))
    ass = ctx.w(f"short{k}.ass")
    rules, rt = reading_rules(cfg["captions"], f), T1 - T0
    short_caption_subs(ctx, T0, T1, cfg, W, H, sorted(joins), rt, rules=rules).save(str(ass))
    intro = _intro_run(ctx, edl, F0, F1)
    fit_boxes, fit_t1 = _fit_redactions(boxes, T0, T1, F0, F1, intro_frame_range(edl), f)
    blur = redact_mod.short_graph(fit_boxes, "bin", "bout", *src_size, T0, fit_t1, fps)
    pre = "".join("," + x for x in plan["pre"])
    pre += exposure_match.filters(exposure_match.timeline(plan, "main", sp, fps), 0, length)
    graph = (  # redaction blurs run on the source frame, before the plan and the fit
        cut_chain(
            "0:v",
            runs,
            fps,
            "cut",
            "m",
            tail_clone=video_tail_clone_frames(ing, "main", fps),
        )
        + (f";[cut]{colour.tag()}[bin];{';'.join(blur)};[bout]null{pre}[in];" if blur else f";[cut]{colour.tag()}{pre}[in];")
        + fit_chain(S["fit"], W, H)
    )
    inputs = [["-i", ing["main"]]]
    last = "out"
    if intro is not None:
        at, src = intro
        before, after = at, length - at
        labels = []
        if before:
            if after:
                graph += f";[out]split=2[ar0][ar1];[ar0]trim=end_frame={before},setpts=PTS-STARTPTS[before]"
            else:
                graph += f";[out]trim=end_frame={before},setpts=PTS-STARTPTS[before]"
            labels.append("[before]")
        graph += ";" + run_chain("1:v", src.start, src.frames, fps, "sting_in", colour)
        graph += ";" + fit_chain("pad", W, H).replace("[in]", "[sting_in]").replace("[out]", "[sting]")
        labels.append("[sting]")
        if after:
            if before:
                graph += f";[ar1]trim=start_frame={before},setpts=PTS-STARTPTS[after]"
            else:
                graph += ";[out]null[after]"
            labels.append("[after]")
        graph += f";{''.join(labels)}concat=n={len(labels)}:v=1:a=0[joined]"
        last = "joined"
        inputs.append(["-i", src.path])
    graph += f";[{last}]{ass_filter(ass, burn_fontsdir(ctx, ctx.w(FONTS_DIR)))},format=yuv420p[v]"
    dst = _new(ctx, k)
    frames = F1 - F0
    used = encode(ctx, graph, inputs, aud, fps, frames, dst, colour)
    _check(dst, frames, fps)
    return {"file": str(ctx.o(f"short_{k}.mp4")), "encoder": used, "frames": frames}


def render_reframe(ctx: Ctx, k: int, win: dict, S0: int, S1: int, spans: list[dict], aud: Path) -> dict:
    """Output frames ``[S0, S1)`` of the master as a 9:16 Short: the master's base picture (mezzanine or source,
    redaction, plan) cropped on the face path and scaled once, the overlays re-placed, vertical captions last."""
    from ..engines.face import display_size  # noqa: PLC0415

    S = ctx.profile.section("shorts")
    edl, ing = read_artifact(ctx.w("edl.json"), "edl"), read_artifact(ctx.w("ingest.json"), "ingest")
    plan = read_artifact(ctx.w("picture.json"), "picture")
    W, H = int(S["width"]), int(S["height"])
    fps = output_fps(edl, ing)
    r = fps_rational(fps)
    f = float(r)
    N = S1 - S0
    T0 = S0 / f
    pieces = from_dicts(edl["pieces"], fps)
    analysis = read_artifact(ctx.w("analysis.json"), "analysis") if ctx.w("analysis.json").exists() else None
    role = short_base(ctx, ing, analysis)
    rush = ing[role]
    colour = output_colour(video_stream(probe(rush)))
    off = video_offset_s(ing, role)
    rush_tail = video_tail_clone_frames(ing, role, fps)
    writer = mezzanine_writer(ctx) if role == "main" else None  # the mezzanine is the main rush's picture
    fallback = None
    try:
        mezz = mezzanine.resolve(ctx, writer, pieces, fps) if writer else {}
    except RushesError as e:  # pruned from the range cache, or cleaned up: the source, loudly, rather than no Short
        mezz, fallback = {}, f"{e.message}; the Short is built from the source pieces, without the {writer} stage's look"
        log(f"WARNING: shorts: {fallback} (fix: {e.fix})")
        ctx.events.notice("warning", f"short {k}: {fallback}", fix=e.fix)  # the run's event stream shows it
    if role == "cam":  # skin's retouched camera where it has one, as the camera card shows it; else the camera rush
        from .skin import skinned_piece  # noqa: PLC0415

        skinned = ((i, skinned_piece(ctx, "cam", mezzanine.piece_name(i))) for i, p in enumerate(pieces) if p.frames > 0)
        mezz = {i: m for i, m in skinned if m is not None}
    base: list[tuple[int, Source]] = []
    for i, p in enumerate(pieces):
        a, b = max(p.f0, S0), min(p.f1, S1)
        if b <= a:
            continue
        m = mezz.get(i)
        runs = (
            held_runs(p.f0, str(m), 0, p.frames, p.held(role))
            if m
            else held_runs(p.f0, rush, source_frame(p.src0, off, fps), p.frames, p.held(role), rush_tail)
        )
        for at, src in runs:  # the part of each run inside the Short (a held still stays the same frame)
            x, y = max(at, a), min(at + src.frames, b)
            if y > x:
                start = src.start if src.hold else src.start + x - at
                base.append((x - S0, Source(src.path, start, y - x, src.tail_clone, src.hold)))
    intro = _intro_run(ctx, edl, S0, S1)
    if intro is not None:
        base.append(intro)
        base.sort(key=lambda item: item[0])
    sw, sh = display_size(Path(rush))
    sw, sh = sw // 2 * 2, sh // 2 * 2
    # the crop path: the base rush's face track in Short time, sentence groups, the edit's cuts
    samples = [
        {"t": s["t"] - T0, "box": s["box"]}
        for s in faces_in_output(analysis, pieces, role=role)["samples"]
        if -1.0 <= s["t"] - T0 <= N / f + 1.0
    ]
    inside = [s for s in spans if win["t0"] <= s["t0"] and s["t1"] <= win["t1"]]
    bounds = sentence_bounds(inside, T0, f, N, float(S["group_s"]))
    # every piece boundary near the Short (the face samples reach 1 s past its ends): no face is read across one
    reach = round(f)
    cuts = sorted({b - S0 for p in pieces for b in (p.f0, p.f1) if -reach <= b - S0 <= N + reach})
    safe = safe_box(W, H, vertical_platforms(ctx))
    aim = (safe[0] + safe[2]) / 2 / W  # the face goes to the middle of the safe width, clear of the buttons
    path = crop_path(N, f, sw, sh, samples, bounds, cuts, float(S["move_s"]), float(S["max_speed"]), centre=aim)
    cw, ch = path.crop
    cy = crop_y(samples, sh, ch)  # a source taller than 9:16: the crop's top on the face (static)
    cmds = ctx.w(f"short{k}.crop")
    cmds.write_text(sendcmd_lines(path.x, f, "crop@rf"), encoding="utf-8")
    post = [
        "format=yuv444p",
        f"sendcmd=f='{_esc(cmds)}'",
        f"crop@rf=w={cw}:h={ch}:x={int(path.x[0])}:y={cy}",
        f"scale={W}:{H}:flags=lanczos",
        "setsar=1",
    ]
    # the layout: safe zones of the vertical platforms, the caption band, the overlays re-placed
    portrait = vertical_captions(ctx)
    size, lines = float(portrait["size"]), int(portrait["lines"])
    band = caption_band(safe, W, H, size, lines)
    band["baseline"] = min(band["baseline"], float(portrait["position"]))
    band["top"] = max(safe[1], round(H * (band["baseline"] - lines * size * 1.25)))
    master = (int(plan["width"]), int(plan["height"]))
    shown = []
    for o in overlays_mod.composited(overlays_mod.load(ctx)):
        if o.get("owner") in (
            "chapterstrip",
            "scenes",
            "spokentype",
        ):  # made for the long form\'s frame: never carried into a Short
            continue
        if role == "cam" and o.get("kind") == "face":  # layout's full-frame camera beats: the camera is the base
            continue
        a, b = overlay_frames(o, f, round(float(edl["runtime"]) * f))
        if min(b, S1) > max(a, S0):
            shown.append({**o, "out0": float(o["out0"]) - T0, "out1": float(o["out1"]) - T0})
    shown.sort(key=lambda o: (int(o.get("z", 0) or 0), o["out0"], str(o["id"])))
    pip_dropped = bool(plan.get("pip")) and role == "main"  # a camera base is the picture-in-picture's own camera
    if pip_dropped:
        log(f"shorts: {PIP_DROPPED}")
    face = _face_band(samples, sh, ch, H, cy)
    min_text = float(ctx.p("qa.min_text_px", 30.0))
    placed = place_overlays(shown, master, W, H, safe, band["top"], avoid=face, min_text_px=min_text)
    _credit_inserts(ctx, k, placed, W, min_text)
    ovs, skipped = {}, []
    for o in placed:
        if o["px"] is None:
            skipped.append({"id": o["id"], "kind": o.get("kind"), "owner": o.get("owner"), "reason": o.get("skipped")})
            log(f"shorts: overlay {o['id']} left out of short_{k} ({o.get('skipped')})")
            continue
        x, y, w, h = o.pop("px")
        ovs[str(o["id"])] = {**o, "box": {"x": x / W, "y": y / H, "w": w / W, "h": h / H}, "px": [x, y, w, h]}
    gates, gate_info = layout_gates(placed, safe, band["top"], face)
    from .qa import overlay_gates as qa_overlap_gates  # noqa: PLC0415
    from .qa import overlay_text_gate  # noqa: PLC0415

    cards = [{**o, "text_px": o["short_text_px"], "box": o["box"]} for o in ovs.values() if o.get("short_text_px") is not None]
    # qa's own text-size gate, held at the Short's width (a phone's width: 1080 px of width = the 1080 lines it is stated at)
    text_gate, text_info = overlay_text_gate(cards, W, min_text)
    loose = [
        o for o in ovs.values() if not o.get("host") and not o.get("insert")
    ]  # full-bleed inserts are exempt, as a full-frame overlay is in qa
    over_gate, over_info = qa_overlap_gates(loose, [], W, H, 0.05, vertical_platforms(ctx))
    gates = {**gates, **text_gate, **{k: v for k, v in over_gate.items() if k == "overlay_overlap"}}
    if not all(gates.values()):
        bad = sorted(k for k, v in gates.items() if not v)
        log(f"WARNING: shorts: short_{k} layout checks failed: {', '.join(bad)}")
        ctx.events.notice("warning", f"short {k}: layout checks failed ({', '.join(bad)})", fix="see layout_gates in shorts.json")
    band_clear = all(o["px"][1] + o["px"][3] <= band["top"] for o in ovs.values())  # nothing enters the caption band
    if shown:
        ctx.events.decided(
            f"short {k}: {len(ovs)} overlay(s) re-placed clear of the caption band, {len(skipped)} left out",
            "a Short keeps its captions in one fixed band above the platform UI; overlays move or shrink above it "
            "(or under the top safe zone), never the captions",
            chosen=[{"id": i, "px": o["px"]} for i, o in ovs.items()],
            rejected=[s_["id"] for s_ in skipped],
            criteria=["caption band reserved", "captions never move", "clear of the face"],
        )
    # captions: the vertical style, in Short time, in the caption band
    cfg = caption_cfg(ctx, W, H, portrait)
    cfg["captions"]["position"] = band["baseline"]
    ass = ctx.w(f"short{k}.ass")
    rules, rt = reading_rules(cfg["captions"], f), N / f  # cue edges on the Short's own (output) frames
    joins = [c / f for c in cuts if 0 < c < N]  # the edit's cuts inside the Short
    subs = short_caption_subs(ctx, T0, S1 / f, cfg, W, H, joins, rt, rules=rules, cx=band["cx"])
    subs.save(str(ass))
    src_pix = video_stream(probe(rush)).get("pix_fmt")
    enc = mezzanine_encoder("ffv1", mezzanine_pix_fmt(src_pix))
    sources = WindowSources(
        warn=lambda text: ctx.events.notice("warning", text),
        fps=fps,
        rate=f"{r.numerator}/{r.denominator}",
        width=W,
        height=H,
        pix_fmt=enc.pix_fmt or "yuv420p",
        base=base,
        overlays=ovs,
        # the camera keeps its own measured grade, as in the master's picture-in-picture
        pre=list(plan.get("pre" if role == "main" else "cam_pre") or []),
        match=exposure_match.timeline(plan, role, pieces, fps, S0),
        fit="pad",
        fontsdir=burn_fontsdir(ctx, ctx.w(FONTS_DIR)),
        colour=colour,
        base_size=(sw, sh),  # no camera moves: Shorts ignore work/moves.json (the base picture, reframed here)
        post=post,
    )
    boxes = [b for b in redact_mod.load(ctx) if (b.get("rush", "main") in redact_mod.MAIN_NAMES) == (role == "main")]
    sources.base_rush = role  # only the base rush's own boxes, on its own frame size
    sources.src_size = redact_mod.frame_size(rush) if boxes else (0, 0)
    blur = [
        {**o, "out0": float(o["out0"]) - T0, "out1": float(o["out1"]) - T0}
        for o in redact_mod.as_windows(boxes, *sources.src_size)
    ]
    sources.redact = {str(o["id"]): o for o in blur}
    windows = split_windows(N / f, f, [*ovs.values(), *blur])
    windows = limit_runs(windows, [a for a, _ in base], f, MAX_RUNS)
    rd = ctx.w(f"short{k}")
    rd.mkdir(parents=True, exist_ok=True)
    parts = []
    try:
        for i, w in enumerate(windows):
            dst = rd / f"window_{i:04d}.mkv"
            compose_window(w, sources, ass, enc, dst)
            parts.append((dst, w.frames))
        listing = rd / "joined.ffconcat"
        concat_windows(parts, f, listing)
        dst, used, last = _new(ctx, k), None, None
        for choice in delivery_choices(ctx):
            try:
                encode_delivery(
                    listing,
                    aud,
                    choice,
                    dst,
                    fps=fps,
                    frames=N,
                    audio_bitrate=ctx.p("render.audio_bitrate", "384k"),
                    colour=colour,
                )
                used = {"accel": choice.accel, "encoder": choice.encoder}
                break
            except StageFailed as e:
                last = e
                log(
                    f"shorts: {choice.encoder} failed; "
                    + ("falling back to CPU" if choice.accel != "cpu" else "no fallback left")
                )
        if used is None:
            raise last or StageFailed("delivery encode failed", detail="A short video could not be saved.")
    finally:
        shutil.rmtree(rd, ignore_errors=True)  # window parts and the concat list (it names absolute paths)
    _check(dst, N, fps)
    from ..review_pack import Anchors, ms  # noqa: PLC0415

    an = Anchors(pieces, fps)
    groups = []
    for g in path.groups:
        at = an.src_of_frame(S0 + g["f0"])
        groups.append({**g, "take_ms": ms(at[1]) if at else None, "out0": round((S0 + g["f0"]) / f, 3)})
    crop = {
        "size": [cw, ch],
        "y": cy,
        "source": [sw, sh],
        "groups": groups,
        "moves": path.moves,
        "faces": len(samples),
        "path": cmds.relative_to(ctx.outdir).as_posix(),
    }
    return {
        "file": str(ctx.o(f"short_{k}.mp4")),
        "encoder": used,
        "frames": N,
        "windows": len(windows),
        "base": role,
        "mezzanine_writer": writer,
        **({"mezzanine_fallback": fallback} if fallback else {}),
        "safe": list(safe),
        "captions": {"baseline": band["baseline"], "cx": band["cx"], "top": band["top"], "band_clear": band_clear},
        "overlays": [
            {
                "id": i,
                "kind": o.get("kind"),
                "owner": o.get("owner"),
                "px": o["px"],
                **{k: o[k] for k in ("short_text_px", "host", "insert") if k in o},
            }
            for i, o in ovs.items()
        ],
        "overlays_skipped": skipped,
        "layout_gates": {"gates": gates, **gate_info, **text_info, **over_info},
        **({"pip": PIP_DROPPED} if pip_dropped else {}),
        "crop": crop,
    }
