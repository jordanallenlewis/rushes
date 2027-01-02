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

``sound.sfx_family`` (`rushes.audio.sfxfamily`, #1056) gives the sounds one family instead: one sound per kind of moment,
louder for what matters more, on their frame, with planned quiet. It also reads the changes of the drawn scenes and of the
large spoken words (``scenes`` and ``type`` in ``sound.sfx_on``). Its sweeps arrive when the picture does, measured on the
drawn clips (`rushes.audio.landing`). A moment without a pause gets its sound under the words, at least 12 dB below each and
off the beginning of the stressed ones; punchlines and laughter keep to a pause. The sounds are written to ``work/sfx/``.

``jokes`` in ``sound.sfx_on`` adds content events: each punchline of ``work/salience.json`` at the end of the line, so
its sound lands in the pause after it. ``sound.sfx_density`` sets the cap and the minimum gap
(``soundscape.SFX_DENSITY``); ``sparse`` keeps ``sound.sfx_max_per_min`` and the 1.5 s gap and writes the same record.

Invariants:
- A rejected sound leaves its place empty. Test: tests/test_sound_stage.py::test_rejecting_a_sound_leaves_its_frame_empty
- Kept moments peak on their output frame or are dropped for speech. Test: tests/test_sfx_content.py::test_moment_peaks_follow_kept_frames_and_skip_words
- A family's sweep arrives with its card, not when the card starts to move. Test: tests/test_sfx_family.py::test_a_sweep_arrives_when_the_drawn_card_does
- A family's sound under words is 12 dB below the voice alone. Test: tests/test_sfx_family.py::test_a_family_needs_the_voice_alone_even_without_a_music_dip
- A family's sound stays off the first frames of a stressed word. Test: tests/test_sfx_family.py::test_a_run_puts_sounds_under_the_words_and_passes
- A punchline's sound starts on the frame after the line, off the words. Test: tests/test_sfx_content.py::test_a_pop_lands_in_the_pause_right_after_each_punchline
- Without a family the stage has the key, the record and the mix it had before. Test: tests/test_sfx_family.py::test_without_a_family_nothing_changes
- The sparse density keeps the record and the mix from before the presets. Test: tests/test_sfx_content.py::test_sparse_is_the_record_from_before_the_presets
- Disabled effects leave the original mix selected and create no effects mix. Test: tests/test_sound_stage.py::test_sfx_off_leaves_the_mix_untouched
- Place sounds only at eligible picture events within the configured rate limit. Test: tests/test_sound_stage.py::test_sfx_on_picture_events_within_the_cap_never_on_a_cut
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import numpy as np
import soundfile as sf

from .. import generate
from ..artifacts import artifact_names, read_artifact, write_artifact
from ..audio import landing, sfxfamily, soundrun
from ..audio import soundscape as ss
from ..audio.chain import master_limit
from ..decision_id import assign_ids, ms, rev_of
from ..pipeline import Ctx, stage
from ..timeline import from_dicts, output_fps, to_output
from ..util import jload, log

FAMILY_FILES = ("scenes.json", "type.json", "salience.json", "sentences.json")  # read only with a family
SILENT_LUFS = -60.0
FADES = "overlays/graphics.json"  # the fades the render lays over a full-frame card
GENERATED_KEYS = ("provider", "model", "version", "prompt", "seed", "length_s", "cache_key")

OUT = "mix_sfx.wav"
SOUNDS = "sfx"  # work/sfx/: the sounds of a family, one file each


def _opt(ctx: Ctx, name: str, key: str) -> list[dict]:
    p = ctx.w(f"{name}.json")
    if not p.exists():
        return []
    doc = read_artifact(p, name) if name in artifact_names() else jload(p)  # moves.json: the moves stage's schema
    return list((doc or {}).get(key) or [])


JOKES = ("salience.json", "sentences.json")  # read only with sound.sfx_on "jokes", so other runs keep their key


def _family(ctx: Ctx) -> str:
    """The family of ``sound.sfx_family``; empty when it is off."""
    name = str(ctx.p("sound.sfx_family", "off") or "off")
    return "" if name == "off" else name


def _key_values(ctx: Ctx, values: dict) -> dict:
    """Without a family the key is the one from before there were families."""
    if values.pop("llm.provider", None) == "none":
        values["generate.no_ai"] = True
    if values.get("sound.sfx_family", "off") in ("off", None, ""):
        values = {k: v for k, v in values.items() if k != "sound.sfx_family"}
        if values.get("sound.sfx_source", "auto") in ("auto", "local:earshot", "earshot"):
            return {**values, "earshot": ctx._shared.get("tool_ready", {}).get("earshot")}
        return values
    return {**values, "family_version": sfxfamily.VERSION}


def _inputs(ctx: Ctx) -> list[Path]:
    fixed = ["mix.wav", "audio.json", "words.json", "edl.json", "graphics.json", "camoverlay.json", "moves.json"]
    fixed += list(JOKES) if "jokes" in (ctx.p("sound.sfx_on") or []) else []
    if {"moments", "jokes"}.intersection(ctx.p("sound.sfx_on") or []):
        fixed.append("moments.json")
    own: list[Path] = []
    if _family(ctx):
        fixed += [f for f in (*FAMILY_FILES, "voice_bus.wav", FADES) if f not in fixed]
        own = _clips(ctx)
    return [ctx.w(f) for f in fixed] + own + soundrun.library_files(ctx, kinds=("sfx",))


def _clips(ctx: Ctx) -> list[Path]:
    """The drawn clips whose movements a family's sounds arrive with."""
    on = set(ctx.p("sound.sfx_on") or [])
    rows = [c for c in _opt(ctx, "graphics", "cues") if "graphics" in on and sfxfamily.graphic(c)[0] not in sfxfamily.HITS]
    rows += _opt(ctx, "camoverlay", "overlays") if "transitions" in on else []
    rows += _opt(ctx, "scenes", "scenes") if "scenes" in on else []
    return [p for c in rows if c.get("clip") and (p := ctx.outdir / str(c["clip"])).is_file()]


def _jokes(ctx: Ctx, pieces: list) -> list[dict]:
    """The punchlines (``work/salience.json`` reason ``punchline``) as events at the end of the line in output time;
    a line whose end was cut is left out."""
    sal = _opt(ctx, "salience", "sentences")
    if not sal or not ctx.w("sentences.json").exists():
        return []
    sents = {int(s["id"]): s for s in read_artifact(ctx.w("sentences.json"), "sentences")}
    out = []
    for x in sal:
        s = sents.get(int(x["id"]))
        if x.get("reason") != "punchline" or s is None:
            continue
        t = to_output(pieces, float(s["t1"]))
        if t is not None:
            text = " ".join(str(s.get("text", "")).split())
            out.append({"t": t, "ref": f"sentence-{s['id']}", "reason": f"punchline: {text[:60]}"})
    return out


def _moments(ctx: Ctx, pieces: list, on: set[str]) -> list[dict]:
    """Map optional take-time marks through the kept edit once. Laughter belongs to jokes."""
    events = []
    for m in _opt(ctx, "moments", "moments"):
        kind = str(m.get("kind", ""))
        if kind not in ss.MOMENT_SOUNDS or ("jokes" if kind == "laughter" else "moments") not in on:
            continue
        at = m.get("t", m.get("t0"))
        if not isinstance(at, (float, int)):
            continue
        t = to_output(pieces, at)
        if t is None:
            continue
        events.append(
            {
                "kind": kind,
                "t": t,
                "ref": str(m.get("id", f"{kind}-{ms(at)}")),
                "reason": str(m.get("reason") or kind),
            }
        )
    return events


def _anchor(pieces: list, t: float) -> tuple[str, int] | None:
    for i, p in enumerate(pieces):
        last = i == len(pieces) - 1
        if p.out0 - 1e-6 <= t and (t < p.out1 or (last and t <= p.out1 + 1e-6)):
            return p.rush, ms(min(p.src1, max(p.src0, p.src0 + (t - p.out0))))
    return None


@stage(
    "sfx",
    version=5,
    reads=[
        "sound.sfx",
        "sound.sfx_on",
        "sound.sfx_density",
        "sound.sfx_max_per_min",
        "sound.sfx_mute",
        "sound.sfx_family",
        "sound.sfx_source",
        "sound.sfx_character",
        "llm.provider",
        "generate.preference",
        "generate.providers",
        "sound.library",
        "plugins.allow",
        "audio.true_peak",
    ],
    key_values=_key_values,
    inputs=_inputs,
    outputs=["work/sfx.json"],  # and work/mix_sfx.wav when SFX are placed (state "made": missing = re-run)
    needs=[
        f"work/{f}"
        for f in (
            "mix.wav",
            "audio.json",
            "words.json",
            "edl.json",
            "graphics.json",
            "camoverlay.json",
            "moves.json",
            "moments.json",
            "scenes.json",
            "type.json",
            "voice_bus.wav",
            FADES,
            "graphics/**",
            "camoverlay/**",
            "scenes/**",
            *JOKES,
        )
    ],
    writes=["work/mix_sfx.wav", "work/sfx/**"],
)
def sfx(ctx: Ctx) -> None:
    """Rare SFX on the picture-event groups allowed by ``sound.sfx_on``; never on a plain cut."""
    style = str(ctx.p("sound.sfx", "off") or "off")
    ctx.w(OUT).unlink(missing_ok=True)
    shutil.rmtree(ctx.w(SOUNDS), ignore_errors=True)
    ctx.state.setdefault("stages", {}).setdefault("sfx", {})["made"] = []  # set when the SFX master is written
    doc: dict = {"style": style, "cap": 0, "mix": "work/mix.wav", "reason": None, "events": [], "skipped": [], "assets": []}
    if style not in ss.SFX_STYLES:
        write_artifact(ctx.w("sfx.json"), "sfx", doc | {"reason": f"sound.sfx = {style}"})
        log(f"sfx: off (sound.sfx = {style})")
        return
    P = ss.SFX_STYLES[style]
    density = str(ctx.p("sound.sfx_density", "sparse") or "sparse")
    cap, gap = ss.sfx_limits(density, int(ctx.p("sound.sfx_max_per_min", 1) or 0) or int(P["cap"]))
    doc["cap"] = cap
    if density != "sparse":  # sparse writes the record it always did
        doc |= {"density": density, "min_gap_s": gap}
    edl = read_artifact(ctx.w("edl.json"), "edl")
    fps = output_fps(edl)
    pieces = from_dicts(edl["pieces"], fps)
    cams = [o for o in _opt(ctx, "camoverlay", "overlays") if float(o["out0"]) > 0.05]  # an entrance, not the opening
    on = {str(x) for x in (ctx.p("sound.sfx_on") or [])}
    jokes = _jokes(ctx, pieces) if "jokes" in on else []
    cands = ss.sfx_candidates(_opt(ctx, "graphics", "cues"), cams, _opt(ctx, "moves", "moves"), style, on, jokes)
    if on & {"jokes", "moments"}:
        cands += _moments(ctx, pieces, on)
    if family := _family(ctx):
        cands = _roles(ctx, cands, on, fps)
    for e in cands:
        at = _anchor(pieces, e["t"])
        e["key"] = [e["kind"], at[0], at[1]] if at else [e["kind"], "out", ms(e["t"])]
        if e["kind"] in ss.MOMENT_SOUNDS:
            # Anchor Studio mutes to the mark before snapping playback to the output frame grid.
            e["t"] = round(e["t"] * fps) / fps
        e["rev"] = rev_of([e["kind"], e["ref"]])
        e["_ord"] = [e["t"], e["ref"]]
    assign_ids(cands, lambda e: "sfx")
    mute = {str(x) for x in ctx.p("sound.sfx_mute") or []}
    if family:
        return _family_mix(ctx, doc, family, cands, mute, edl, fps, cap, gap)
    kept, dropped = ss.cap_events(cands, cap, gap)
    dropped += [{**e, "reason": "muted (sound.sfx_mute)"} for e in kept if e["id"] in mute]
    kept = [e for e in kept if e["id"] not in mute]
    ctx.events.considering(
        f"sounds on {len(cands)} event(s), at most {cap} a minute",
        [{"id": e["id"], "kind": e["kind"], "t": round(e["t"], 3)} for e in cands],
        criteria=[
            "an enabled picture or content event (never a plain cut)",
            "priority graphic > content or transition > punch-in > move",
            f"{gap:g} s apart",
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
    if density != "sparse" or "moments" in on or any(e["kind"] == "laughter" for e in clean):
        # Sliding a picture accent into a pause can close the gap to the next accent.
        clean, crowded = ss.cap_events(clean, cap, gap)
        off_speech += crowded
        for e in clean:
            e["frame"] = round(e["t"] * fps)
            e.setdefault("reason", f"{e['kind']} ({e['ref']})")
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
            r.get("reason") or f"a {style} sound on a {r['kind']} ({r['ref'] or 'event'})",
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


def _roles(ctx: Ctx, cands: list[dict], on: set[str], fps: float) -> list[dict]:
    """The events with the role, the weight and the time they land in a family, and the changes of the scenes and large
    words."""
    cues = {str(g.get("id", "")): g for g in _opt(ctx, "graphics", "cues")}
    cams = {str(o.get("id", "")): o for o in _opt(ctx, "camoverlay", "overlays")}
    moves = {str(m.get("id", "")): m for m in _opt(ctx, "moves", "moves")}
    shown = (jload(ctx.w(FADES)) or {}).get("overlays") or [] if ctx.w(FADES).exists() else []
    fades = {str(o.get("id", "")): float((o.get("fade") or {}).get("in") or 0.0) for o in shown}
    out = []
    for e in cands:
        own = cues.get(e["ref"], {}) if e["kind"] == "graphic" else cams.get(e["ref"], {}) if e["kind"] == "transition" else {}
        role, weight = sfxfamily.graphic(own) if e["kind"] == "graphic" else sfxfamily.MOMENT[e["kind"]]
        e = {**e, "role": role, "weight": weight}
        if own and role not in sfxfamily.HITS:
            e["clip"] = str(own.get("clip") or "")
            e["shape"] = e["kind"] == "transition"
        elif e["kind"] in ("punch-in", "push-in", "ken-burns"):
            e["lands"] = e["t"] + sfxfamily.zoomed(moves.get(e["ref"], {}), fps) / fps
        out.append(e)
    if "scenes" in on:
        out += sfxfamily.scene_events(_opt(ctx, "scenes", "scenes"), fps)
    if "type" in on:
        doc = read_artifact(ctx.w("type.json"), "type") if ctx.w("type.json").exists() else {}
        out += sfxfamily.type_events(list(doc.get("groups") or []), list(doc.get("scenes") or []), fps)
    for e in out:
        clip, shape, first, clear = (e.pop(k, None) for k in ("clip", "shape", "first", "clear"))
        if clip is not None and not e.pop("opens", False) and e["role"] not in sfxfamily.HITS:
            path = ctx.outdir / clip if clip else None
            stands = landing.frames(path, fps, max(0, int(first or 0)), clear, bool(shape))
            stands = max(stands, round(0.8 * fades.get(e["ref"], 0.0) * fps))  # nine tenths of a smooth fade
            e["lands"] = e["t"] + stands / fps
    return out


def _main_message(ctx: Ctx, edl: dict) -> tuple[float, float] | None:
    """When the most important kept sentence is said (output s)."""
    if not ctx.w("salience.json").exists() or not ctx.w("sentences.json").exists():
        return None
    sents = read_artifact(ctx.w("sentences.json"), "sentences")
    m = ss.peak_moment(sents, _opt(ctx, "salience", "sentences"), edl["pieces"])
    if m is None:
        return None
    s = next(s for s in sents if int(s["id"]) == m["sid"])
    end = to_output(from_dicts(edl["pieces"]), float(s["t1"]))
    return m["t"], max(m["t"], end if end is not None else m["t"] + float(s["t1"]) - float(s["t0"]))


def _family_mix(
    ctx: Ctx, doc: dict, family: str, live: list[dict], mute: set[str], edl: dict, fps: float, cap: int, gap: float
) -> None:
    """The sounds of a family on ``live``, into work/mix_sfx.wav and work/sfx.json."""
    from .audio import _words_out

    def clean(es: list[dict]) -> list[dict]:
        return [{k: v for k, v in e.items() if k not in ("_ord", "rev")} for e in es]

    mix, sr = sf.read(str(ctx.w("mix.wav")), dtype="float32", always_2d=True)
    said = [(a, b) for a, b, *_ in _words_out(ctx, edl["pieces"], set(edl.get("trimmed_words") or []))]
    main = _main_message(ctx, edl)
    for e in live:
        if e["kind"] == "punchline":  # its moment is the first frame after the line
            e["t"] = np.ceil((e["t"] + sfxfamily.GUARD_S + 0.003) * fps - 1e-6).item() / fps
    doc |= {"family": family, "main": main and [round(v, 4) for v in main]}
    ctx.events.considering(
        f"sounds of the {family} family on {len(live)} event(s), at most {cap} a minute",
        [{"id": e["id"], "kind": e["kind"], "t": round(e["t"], 3)} for e in live],
        criteria=["one sound for each kind of moment", "what matters more comes first and is louder", "speech stays first"],
    )
    aj = read_artifact(ctx.w("audio.json"), "audio") if ctx.w("audio.json").exists() else {}
    ref = ((aj.get("stages") or {}).get("voice_bus") or {}).get("M_p95")
    gain, keep = None, None
    if live and (bus := ctx.w("voice_bus.wav")).exists():
        voice, vsr = sf.read(str(bus), dtype="float32", always_2d=True)
        voice = voice.mean(1)
        if vsr == sr and (gain := sfxfamily.voice_gain(mix, voice, said, sr)) is not None:
            keep = voice * np.float32(gain)
    stress = [False] * len(said)
    if keep is not None:
        from ..native.exact import pick_arrays
        from ..native.music import sfx_tops

        power = pick_arrays("sfx_tops", lambda: sfx_tops(said, keep, sr), lambda: sfxfamily._tops_python(said, keep, sr))
        stress = sfxfamily._stress(said, power)
    words = [(*w, s) for w, s in zip(said, stress, strict=True)]
    if ref is None:
        ref = np.percentile(ss.momentary(keep if keep is not None else mix, sr), 95)
    ref = float(ref)
    under = float(ss.SFX_STYLES[doc["style"]]["under_db"])
    dropped = []
    if ref < SILENT_LUFS:  # no voice and no sound to lie under
        dropped, live = [{**e, "reason": "the video is silent there"} for e in live], []
    out, recs, hushes, left = sfxfamily.compose(
        clean(live), words, fps, cap, gap, main, mix, sr, family, ref, under, keep, mute, compiled=True
    )
    doc["skipped"] = sorted([*clean(dropped), *left], key=lambda e: e["t"])
    if not recs:
        doc["reason"] = "no picture event to sound" if not live and not dropped else "no event has room for a sound"
        if len(doc["skipped"]) == 1:
            doc["reason"] = doc["skipped"][0]["reason"]
        write_artifact(ctx.w("sfx.json"), "sfx", doc)
        log(f"sfx: nothing placed ({doc['reason']})")
        return
    y, gr = master_limit(out, sr, float(ctx.p("audio.true_peak", -1.5)))
    sf.write(str(ctx.w(OUT)), y, sr, subtype="FLOAT")
    ctx.w(SOUNDS).mkdir(parents=True, exist_ok=True)
    for n, r in enumerate(recs, 1):
        r["file"] = f"{n:02d}-{r['asset']}.wav"  # the timeline export places it with its gain
        one, _ = sfxfamily.sound(family, r["role"], sr, r["lead_s"], r["tail_s"], r["semis"])
        sf.write(str(ctx.w(SOUNDS) / r["file"]), one, sr, subtype="FLOAT")
        r["span"], r["t"], r["at"] = [round(v, 4) for v in r["span"]], round(r["t"], 4), round(r["at"], 4)
        if "quiet" in r:
            r["quiet"] = [round(v, 4) for v in r["quiet"]]
        r.setdefault(
            "reason", f"{sfxfamily.SAY[r['role']]} for the {r['kind']}" + (", the main message" if r.get("main") else "")
        )
        ctx.events.decided(
            f"{r['asset']} on the {r['kind']} at {r['t']:.2f} s",
            r["reason"],
            chosen=r["asset"],
            decision_id=r["id"],
            rejected=["none"],
            confidence=0.8,
        )
    doc |= {
        "mix": f"work/{OUT}",
        "events": recs,
        "assets": [sfxfamily.record(family, role) for role in sorted({r["role"] for r in recs})],
        "hushes": hushes,
        **({"voice_gain": round(gain, 6)} if gain is not None else {}),
        "limiter_max_db": round(float(gr.max()), 2),
        "ref_m": round(ref, 1),
        "under_db": under,
    }
    write_artifact(ctx.w("sfx.json"), "sfx", doc)
    ctx.state.setdefault("stages", {}).setdefault("sfx", {})["made"] = [f"work/{OUT}"]
    log(f"sfx: {len(recs)} sound(s) of the {family} family, {len(doc['skipped'])} left out")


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
    from bisect import bisect_left, bisect_right

    starts, ends = [a for a, _ in words], [b for _, b in words]
    ordered = starts == sorted(starts) and ends == sorted(ends)
    made: dict[str, dict] = {}
    for e in placed:
        aid = e["asset"]
        prompt = ss.SFX_PROMPTS.get(aid)
        if prompt is None:
            continue
        pack = sounds[aid]
        native = len(pack) / sr
        t = float(e["t"])
        nearby = words
        if ordered:
            # Include the nearest word on either side of the entire possible span for pause_at.
            reach = native + ss.SFX_SPEECH_GUARD_S
            nearby = words[max(0, bisect_left(ends, t - reach) - 1) : bisect_right(starts, t + reach) + 1]
        on_speech = ss.sound_on_speech(t, pack, sr, nearby)
        length, gap = ss.fit_length(t, native, nearby, end) if on_speech else (native, None)
        res = generate.sound(prompt, length, ctx=ctx, seed=_seed(e["id"]), provider=source, character=character, sample_rate=sr)
        for notice in res.notices:
            log(f"sfx: {notice}")
        if res.path is None or res.record is None:
            e["generation_failure"] = "; ".join(res.notices) or "no sound returned"
            continue
        key = f"{aid}@{res.record['cache_key'][:12]}"
        y = sf.read(str(res.path), dtype="float32", always_2d=True)[0]
        if not np.all(np.isfinite(y)) or not np.any(y):
            e["generation_failure"] = f"{res.provider} returned silent or invalid audio"
            continue
        sounds[key] = y
        if gap is not None and e["kind"] not in ss.MOMENT_SOUNDS:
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
