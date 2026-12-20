"""sfx: subtle sound design on picture events, mixed after the picture layers exist (PLAN v0.3 SC3).

The audio stage runs before moves and graphics (and the draft tier shares it), so it cannot hear their events. This
pass runs after captions: it reads the events the run placed, keeps only the event groups allowed by
``sound.sfx_on`` (graphics only by default), then applies the cap (``soundscape.cap_events``), places each SFX
centred under the voice, never on a word (``soundscape.clear_of_speech``: moved into a pause near its event or
dropped), and re-applies the master's true-peak limiter,
and writes ``work/mix_sfx.wav``. ``work/sfx.json`` (``rushes.sfx/1``) records every SFX with its R2 decision id
(``sfx:<h>``: event kind + rush + the take time of the event), the asset with its licence, and ``mix``: the master
audio the render muxes. With nothing placed ``mix`` is ``work/mix.wav`` itself, so ``sound.sfx = "off"`` delivers
exactly the audio of a run without this stage. Plain cuts never get a sound.

With a sound-effect generator installed (``sound.sfx_source``: ``auto`` uses a local one such as the optional earshot
provider; docs/generate.md) each placed sound is generated from its plain-words prompt (``soundscape.SFX_PROMPTS``) in
the profile's ``sound.sfx_character``: as long as the pack sound, or shorter to fit the pause around its event
(``soundscape.fit_length``), and placed inside that pause. Its provenance (provider, version, prompt, seed, length,
cache key) is recorded on the event and in ``assets``. A generator failure keeps the pack sound for that event.

Invariants:
- Disabled effects leave the original mix selected and create no effects mix. Test: tests/test_sound_stage.py::test_sfx_off_leaves_the_mix_untouched
- Place sounds only at eligible picture events within the configured rate limit. Test: tests/test_sound_stage.py::test_sfx_on_picture_events_within_the_cap_never_on_a_cut
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import soundfile as sf

from .. import generate
from ..artifacts import artifact_names, read_artifact, write_artifact
from ..audio import soundrun
from ..audio import soundscape as ss
from ..audio.chain import master_limit
from ..decision_id import assign_ids, ms, rev_of
from ..pipeline import Ctx, stage
from ..timeline import from_dicts, output_fps
from ..util import jload, log

GENERATED_KEYS = ("provider", "model", "version", "prompt", "seed", "length_s", "cache_key")

OUT = "mix_sfx.wav"


def _opt(ctx: Ctx, name: str, key: str) -> list[dict]:
    p = ctx.w(f"{name}.json")
    if not p.exists():
        return []
    doc = read_artifact(p, name) if name in artifact_names() else jload(p)  # moves.json: the moves stage's schema
    return list((doc or {}).get(key) or [])


def _inputs(ctx: Ctx) -> list[Path]:
    fixed = ["mix.wav", "audio.json", "words.json", "edl.json", "graphics.json", "camoverlay.json", "moves.json"]
    return [ctx.w(f) for f in fixed] + soundrun.library_files(ctx, kinds=("sfx",))


def _anchor(pieces: list, t: float) -> tuple[str, int] | None:
    for i, p in enumerate(pieces):
        last = i == len(pieces) - 1
        if p.out0 - 1e-6 <= t and (t < p.out1 or (last and t <= p.out1 + 1e-6)):
            return p.rush, ms(min(p.src1, max(p.src0, p.src0 + (t - p.out0))))
    return None


@stage(
    "sfx",
    version=3,
    reads=[
        "sound.sfx",
        "sound.sfx_on",
        "sound.sfx_max_per_min",
        "sound.sfx_mute",
        "sound.sfx_source",
        "sound.sfx_character",
        "generate.preference",
        "generate.providers",
        "sound.library",
        "plugins.allow",
        "audio.true_peak",
    ],
    inputs=_inputs,
    outputs=["work/sfx.json"],  # and work/mix_sfx.wav when SFX are placed (state "made": missing = re-run)
    needs=[
        f"work/{f}" for f in ("mix.wav", "audio.json", "words.json", "edl.json", "graphics.json", "camoverlay.json", "moves.json")
    ],
    writes=["work/mix_sfx.wav"],
)
def sfx(ctx: Ctx) -> None:
    """Rare SFX on the picture-event groups allowed by ``sound.sfx_on``; never on a plain cut."""
    style = str(ctx.p("sound.sfx", "off") or "off")
    ctx.w(OUT).unlink(missing_ok=True)
    ctx.state.setdefault("stages", {}).setdefault("sfx", {})["made"] = []  # set when the SFX master is written
    doc: dict = {"style": style, "cap": 0, "mix": "work/mix.wav", "reason": None, "events": [], "skipped": [], "assets": []}
    if style not in ss.SFX_STYLES:
        write_artifact(ctx.w("sfx.json"), "sfx", doc | {"reason": f"sound.sfx = {style}"})
        log(f"sfx: off (sound.sfx = {style})")
        return
    P = ss.SFX_STYLES[style]
    cap = int(ctx.p("sound.sfx_max_per_min", 1) or 0) or int(P["cap"])
    doc["cap"] = cap
    edl = read_artifact(ctx.w("edl.json"), "edl")
    pieces = from_dicts(edl["pieces"], output_fps(edl))
    cams = [o for o in _opt(ctx, "camoverlay", "overlays") if float(o["out0"]) > 0.05]  # an entrance, not the opening
    on = {str(x) for x in (ctx.p("sound.sfx_on") or [])}
    cands = ss.sfx_candidates(_opt(ctx, "graphics", "cues"), cams, _opt(ctx, "moves", "moves"), style, on)
    for e in cands:
        at = _anchor(pieces, e["t"])
        e["key"] = [e["kind"], at[0], at[1]] if at else [e["kind"], "out", ms(e["t"])]
        e["rev"] = rev_of([e["kind"], e["ref"]])
        e["_ord"] = [e["t"], e["ref"]]
    assign_ids(cands, lambda e: "sfx")
    mute = {str(x) for x in ctx.p("sound.sfx_mute") or []}
    live = [e for e in cands if e["id"] not in mute]
    kept, dropped = ss.cap_events(live, cap)
    dropped += [{**e, "reason": "muted (sound.sfx_mute)"} for e in cands if e["id"] in mute]
    ctx.events.considering(
        f"sounds on {len(cands)} picture event(s), at most {cap} a minute",
        [{"id": e["id"], "kind": e["kind"], "t": round(e["t"], 3)} for e in cands],
        criteria=[
            "a picture event (never a plain cut)",
            "priority graphic > transition > punch-in > move",
            f"{ss.SFX_SPACING:g} s apart",
        ],
    )
    cat = {a.id: a for a in soundrun.catalogue(ctx) if a.kind == "sfx"} if kept else {}
    placed = []
    for e in kept:
        aid = P["kinds"][e["kind"]]
        a = cat.get(aid)
        if a is None:
            dropped.append({**e, "reason": f"no {aid} sound in the pack or the library"})
            continue
        placed.append({**e, "asset": aid})
    clean = [{k: v for k, v in e.items() if k not in ("_ord", "rev")} for e in placed]
    doc["skipped"] = sorted(({k: v for k, v in e.items() if k not in ("_ord", "rev")} for e in dropped), key=lambda e: e["t"])
    if not placed:
        doc["reason"] = "no picture event to sound" if not cands else "every event was capped or muted"
        write_artifact(ctx.w("sfx.json"), "sfx", doc)
        log(f"sfx: nothing placed ({doc['reason']})")
        return
    mix, sr = sf.read(str(ctx.w("mix.wav")), dtype="float32", always_2d=True)
    aj = read_artifact(ctx.w("audio.json"), "audio") if ctx.w("audio.json").exists() else {}
    ref = ((aj.get("stages") or {}).get("voice_bus") or {}).get("M_p95")
    ref = float(ref) if ref is not None else float(np.percentile(ss.momentary(mix, sr), 95))
    sounds = {aid: sf.read(str(cat[aid].path), dtype="float32", always_2d=True)[0] for aid in {e["asset"] for e in clean}}
    from .audio import _words_out

    words = _words_out(ctx, edl["pieces"], set(edl.get("trimmed_words") or []))
    made = _generated(ctx, clean, sounds, sr, words, len(mix) / sr)
    clean, off_speech = ss.clear_of_speech(clean, sounds, sr, words, len(mix) / sr)  # never on the dialogue
    doc["skipped"] = sorted([*doc["skipped"], *off_speech], key=lambda e: e["t"])
    if not clean:
        doc["reason"] = "every sound would land on speech"
        write_artifact(ctx.w("sfx.json"), "sfx", doc)
        log(f"sfx: nothing placed ({doc['reason']})")
        return
    out, recs = ss.mix_sfx(mix, sr, clean, sounds, ref, float(P["under_db"]), words)
    for rec in recs:
        rec["span"] = [round(v, 4) for v in ss.sfx_span(float(rec["t"]), sounds[rec["asset"]], sr)]
    y, gr = master_limit(out, sr, float(ctx.p("audio.true_peak", -1.5)))
    sf.write(str(ctx.w(OUT)), y, sr, subtype="FLOAT")
    for r in recs:
        ctx.events.decided(
            f"{r['asset']} on the {r['kind']} at {r['t']:.2f} s",
            f"a {style} sound on a {r['kind']} ({r['ref'] or 'event'})",
            chosen=r["asset"],
            decision_id=r["id"],
            rejected=["none"],
            confidence=0.8,
        )
    doc |= {
        "mix": f"work/{OUT}",
        "events": [{**r, "t": round(r["t"], 4)} for r in recs],
        "assets": [cat[aid].record() for aid in sorted({e["asset"] for e in clean} - set(made))]
        + [made[key] for key in sorted(made) if key in {e["asset"] for e in clean}],
        "limiter_max_db": round(float(gr.max()), 2),
        "ref_m": round(ref, 1),
        "under_db": float(P["under_db"]),
    }
    write_artifact(ctx.w("sfx.json"), "sfx", doc)
    ctx.state.setdefault("stages", {}).setdefault("sfx", {})["made"] = [f"work/{OUT}"]  # missing later = a re-run
    log(f"sfx: {len(recs)} sound(s) placed ({style}, cap {cap}/min), {len(doc['skipped'])} skipped")


def _seed(event_id: str) -> int:
    """A stable seed for one event, within 0..2**31-1: the sound-effect generator takes a signed 32-bit integer."""
    return int(hashlib.sha256(event_id.encode()).hexdigest()[:8], 16) & 0x7FFFFFFF


def _generated(ctx: Ctx, placed: list[dict], sounds: dict, sr: int, words: list[tuple[float, float]], end: float) -> dict:
    """Swap each placed pack sound for a generated one where a sound-effect provider is installed and allowed
    (``sound.sfx_source``), sized to the pause around its event; updates ``placed`` and ``sounds`` in place and returns
    the generated assets' provenance records by asset key. No provider: nothing changes."""
    source = str(ctx.p("sound.sfx_source", "auto") or "auto")
    if not any(p.available() for p in generate.sound_providers(source, generate.profile_settings(ctx))):
        return {}
    character = str(ctx.p("sound.sfx_character", "neutral") or "neutral")
    made: dict[str, dict] = {}
    for e in placed:
        aid = e["asset"]
        prompt = ss.SFX_PROMPTS.get(aid)
        if prompt is None:
            continue
        pack = sounds[aid]
        native = len(pack) / sr
        on_speech = ss.sound_on_speech(float(e["t"]), pack, sr, words)
        length, gap = ss.fit_length(float(e["t"]), native, words, end) if on_speech else (native, None)
        res = generate.sound(prompt, length, ctx=ctx, seed=_seed(e["id"]), provider=source, character=character, sample_rate=sr)
        for notice in res.notices:
            log(f"sfx: {notice}")
        if res.path is None or res.record is None:
            continue
        key = f"{aid}@{res.record['cache_key'][:12]}"
        y = sf.read(str(res.path), dtype="float32", always_2d=True)[0]
        sounds[key] = y
        if gap is not None:
            t = ss.place_in(float(e["t"]), y, sr, gap)
            if abs(t - float(e["t"])) > 1e-6:
                e["moved_s"] = round(t - float(e["t"]), 4)
                e["t"] = t
        e["asset"] = key
        e["generated"] = {k: res.record.get(k) for k in GENERATED_KEYS} | {"fit_to_pause": gap is not None}
        made[key] = {
            "id": key,
            "kind": "sfx",
            "origin": "generated",
            "file": res.path.name,
            "licence": res.record.get("licence"),
            "source": f"generated by {res.provider} ({res.record.get('model')})",
            "author": None,
            "title": prompt,
            "licensed": True,
            "generated": e["generated"],
        }
    return made
