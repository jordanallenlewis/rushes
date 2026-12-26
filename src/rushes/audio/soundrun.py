"""The soundscape inside a run: profile keys (``[sound]``) -> the audio stage's beds and the sfx stage's events,
decision records with R2 ids (``music:``, ``ambience:``, ``sfx:``), the agent-mind events and the asset provenance.

Pure planning lives in ``soundscape``; this module reads the run's profile and files.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .. import privacy
from ..artifacts import read_artifact
from ..contract import RushesError
from ..decision_id import decision_key
from ..redact import to_output_windows
from ..timeline import from_dicts
from . import soundpack
from . import soundscape as ss
from .library import FOLDER_LICENCE, TAGS

if TYPE_CHECKING:
    from ..pipeline import Ctx

ROOMTONE_RECORD = {
    "id": "roomtone",
    "kind": "ambience",
    "origin": "take",
    "file": None,
    "sha256": None,
    "licence": "the take's own recording",
    "source": "the take's pauses (chain.room_tone)",
    "author": None,
    "title": "Room tone",
    "licensed": True,
}


def transcript(path: Path) -> list[dict] | None:
    """Keep unknown timing distinct from a confirmed empty transcript."""
    try:
        words = read_artifact(path, "words")
    except (OSError, RushesError, UnicodeError):
        return None
    return words if isinstance(words, list) else None


def no_speech(source: list[dict] | None, edited: list) -> bool:
    return source == [] and not edited


def mute(voice: Path) -> bool:
    """Whether a voice track holds no sound at all: the words are read, not heard (a video from an idea without a voice)."""
    import soundfile as sf  # noqa: PLC0415

    return not any(block.any() for block in sf.blocks(str(voice), blocksize=1 << 18, dtype="float32"))


def has_music(rep: dict) -> bool:
    """Whether the audio stage's mix (``work/audio.json``) holds a music bed, explicit or from the soundscape."""
    chosen = any(d.get("kind") == "music" and d.get("chosen") for d in (rep.get("sound") or {}).get("decisions") or [])
    simple = any(str(s).startswith("music bed ") for s in rep.get("steps") or [])  # the simple chain's bed is only a step
    return chosen or simple or "music" in (rep.get("stages") or {})


def section(ctx: Ctx) -> dict:
    try:
        return dict(ctx.profile.section("sound") or {})
    except Exception:  # noqa: BLE001 - a profile without the section: everything off
        return {}


PLACE_UP_DB, PLACE_LEAST_DB, PLACE_MOST_DB = 10.0, -48.0, -40.0  # dB: how far the sound of the place is raised between the words
PLACE_HEARD_DB = 3.0  # dB over the usual level (sound.ambience_db): less than this nobody hears
SHIFT_DB = {"up": 6.0, "down": -18.0}  # dB further under the place's sound, where nobody speaks (down: in front of it)


def asked(ctx: Ctx, step: str = "audio") -> dict:
    """What somebody decided about the sound of this one video: ``{music: none | a mood, place: up | down}``, each only when
    decided (``pins``, key ``sound``). {} without an approved storyboard."""
    from ..storyboard import pins  # noqa: PLC0415 - most runs have none

    row = next((a for a in pins.asks(ctx, step) if a["key"] == "sound"), {})
    return {k: row[k] for k in ("music", "place") if row.get(k)}


def settings(ctx: Ctx, step: str = "audio") -> tuple[dict, dict]:
    """``([audio], [sound])`` as they hold for this video: the profile's, with the music somebody decided on in their place.
    A mood is chosen for as ``sound.music_mood`` is, whatever track the profile names."""
    A, S = dict(ctx.profile.section("audio") or {}), section(ctx)
    if music := asked(ctx, step).get("music"):
        A |= {"music": "", "music_generate": ""}
        S |= {"music": "none" if music == "none" else "auto", "music_start": -1.0}
        if music != "none":
            S["music_mood"] = music
    return A, S


def allowed_plugins(ctx: Ctx) -> set[str]:
    return {str(x) for x in (ctx.p("plugins.allow") or [])}


def library(ctx: Ctx) -> Path | None:
    lib = str(section(ctx).get("library") or "").strip()
    return Path(lib).expanduser() if lib else None


def wants_assets(S: dict) -> bool:
    return (
        S.get("music", "none") != "none" or S.get("ambience", "none") not in ("none", "roomtone") or S.get("sfx", "off") != "off"
    )


def library_files(ctx: Ctx, kinds: tuple[str, ...] = ("music", "ambience"), step: str = "audio") -> list[Path]:
    """The library files a stage depends on (audio, licences and tags), for its input fingerprint."""
    A, S = settings(ctx, step) if "music" in kinds else ({}, section(ctx))
    lib = library(ctx)
    files: list[Path] = []
    if lib and lib.is_dir() and wants_assets(S):
        files += sorted(
            p
            for p in lib.rglob("*")
            if p.is_file()
            and (p.suffix.lower() in ss.AUDIO_EXT or p.name.endswith(".licence.json") or p.name in (FOLDER_LICENCE, TAGS))
        )
    if A.get("music"):
        mp = Path(str(A["music"])).expanduser()
        files += [p for p in (mp, ss.licence_file(mp)) if p.exists()]
    return files


def catalogue(ctx: Ctx) -> list[ss.Asset]:
    return ss.catalogue(soundpack.materialise(), library(ctx), allowed_plugins(ctx))


def mood_key(values: dict) -> dict:
    """``values`` of a stage whose music this module picks, as they enter its key: a mood that a person chose picks by
    that mood's own tempo range since then, so those runs, and no others, choose again."""
    mood = values.get("sound.music_mood", "auto")
    if values.get("sound.music") != "auto" or mood == "auto":
        return values
    return {**values, "sound.music_mood": f"{mood}, at its own tempo"}


def choose_music(
    S: dict, cat: list[ss.Asset], runtime: float, words: list[tuple[float, float]], chapters: list[float], whole: bool = False
) -> list[dict]:
    """The one rule that picks the music (``sound.music``, ``music_mood``, ``music_where``): one decision per section.
    ``whole``: one section, so one track, for the whole edit."""
    music, where = str(S.get("music", "none")), str(S.get("music_where", "all"))
    book = where == "bookends"
    split = not whole and (book or bool(S.get("music_sections", True)))
    secs = ss.sections(runtime, words, chapters, split=split, max_end=float(S.get("bookend_max_s", 20.0)) if book else None)
    return ss.choose(cat, secs, str(S.get("music_mood", "auto")), None if music == "auto" else music, where=where, words=words)


# ------------------------------------------------------------------------------------------------ cuts on the beat
MUSIC_FILE = "music.json"  # the cut stage's: the track the edit was cut on, where it starts and its beats
ON_BEAT_HEAD_S = 0.01  # s: a track that starts on a downbeat is not faded in over it
# What the cut reads to choose the music as the audio stage would.
MUSIC_READS = (
    *("audio.chain", "audio.music", "audio.music_generate"),
    *("sound.library", "sound.music", "sound.music_mood", "sound.music_where", "sound.music_start", "plugins.allow"),
)


@dataclass
class EditMusic:
    """The track an edit's cuts can be laid on."""

    asset: ss.Asset
    pick: dict | None  # the ``sound.music`` decision; None for an ``audio.music`` bed
    y: np.ndarray  # (n, 2) at SR
    cycle_s: float  # how long it plays before it starts again, as the audio stage loops it


SR = 48000


def edit_music(ctx: Ctx, runtime: float, words: list[tuple[float, float]]) -> tuple[EditMusic | None, str]:
    """``(the music the whole edit gets, "")`` by the rule the audio stage uses, or ``(None, why there is none)``."""
    from . import chain  # noqa: PLC0415

    A, S = settings(ctx, "cut")
    allowed = allowed_plugins(ctx)
    if A.get("music"):
        path = Path(str(A["music"])).expanduser()
        if not path.is_file():
            return None, "the music file of audio.music is missing"
        asset, pick = ss.read_asset(path, "path", allowed, kind="music"), None
    elif str(A.get("music_generate") or "").strip():
        return None, "the music is generated after the cut"
    elif str(S.get("music", "none")) == "none":
        return None, ""
    elif ctx.p("audio.chain") == "simple" and words:
        return None, "audio.chain = simple plays no soundscape music under speech"
    else:
        cat = catalogue(ctx)
        pick = choose_music(S, cat, runtime, words, [], whole=True)[0]
        if pick["chosen"] is None:
            return None, f"no music under the edit ({pick['reason']})"
        asset = next(a for a in cat if a.id == pick["chosen"])
    y = chain._load_stereo(asset.path, SR)
    if not len(y):
        return None, f"{asset.path.name} is empty"
    return EditMusic(asset, pick, y, cycle_s(asset, len(y), pick is None)), ""


def cycle_s(asset: ss.Asset, samples: int, plain: bool) -> float:
    """How long one pass of the track lasts in the mix: the pack's loops and an ``audio.music`` bed repeat as they are
    (``plain``); any other track gives up the crossfade at its seam (``soundscape.seam_cycle``)."""
    k = round(ss.LOOP_XFADE * SR)
    return (samples if plain or asset.origin == "pack" or samples <= 4 * k else samples - k) / SR


def planned_track(ctx: Ctx, doc: dict) -> np.ndarray | None:
    """The samples (at ``SR``) of the track ``work/music.json`` names, or None when that file is gone or another one."""
    from . import chain  # noqa: PLC0415

    want = doc["asset"]
    if doc["bed"] == "audio.music":
        paths = [Path(str(ctx.p("audio.music") or "")).expanduser()]
    else:
        paths = [a.path for a in catalogue(ctx) if a.id == want["id"]]
    for p in paths:
        if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == want["sha256"]:
            return chain._load_stereo(p, SR)
    return None


def on_beat_music(ctx: Ctx) -> dict | None:
    """``work/music.json`` when the cut was laid on its beats, else None."""
    f = ctx.w(MUSIC_FILE)
    doc = read_artifact(f, "music") if f.exists() else {}
    return doc if doc.get("on_beat") else None


def own_bed(ctx: Ctx) -> bool:
    """The music is a file of the person's (``audio.music``) or a generated one, not a track of the sound library."""
    A = settings(ctx)[0]
    return bool(A.get("music") or str(A.get("music_generate") or "").strip())


def music_start(ctx: Ctx) -> float:
    """Where in its track the music starts (s): where the cut counted the beats from, else ``audio.music_start_s`` for a bed
    of one's own, else ``sound.music_start``."""
    if doc := on_beat_music(ctx):
        return float(doc["start_s"])
    own = float(settings(ctx)[0].get("music_start_s", -1.0))
    if own >= 0 and own_bed(ctx):
        return own
    return max(0.0, float(settings(ctx)[1].get("music_start", -1.0)))


def did(kind: str, key: list) -> str:
    return decision_key(kind, key)


# ------------------------------------------------------------------------------------------------ beds (audio stage)
def plan_beds(ctx: Ctx, A: dict, words: list[tuple[float, float]], edl: dict) -> tuple[Any, dict]:
    """``(beds_fn or None, report)`` for ``chain.finish``. None when music and ambience are off (the mix is then
    bit-identical to a run without the soundscape). Emits the music ``considering`` / ``decided`` events."""
    from . import chain  # noqa: PLC0415

    own, S = settings(ctx)
    ask = asked(ctx)
    place = ask.get("place", "")
    music, amb = str(S.get("music", "none")), str(S.get("ambience", "none"))
    if place == "down" and words:
        amb = "none"
    rep: dict = {"music": music, "ambience": amb, "decisions": [], "assets": [], "skipped": []}
    if ask:
        rep["asked"] = ask
    if own.get("music"):  # the PF8 explicit bed: used as it is, its licence recorded and gated
        a = ss.read_asset(Path(str(own["music"])).expanduser(), "path", allowed_plugins(ctx), kind="music")
        rep["assets"].append(a.record())
        if music != "none":
            rep["skipped"].append("sound.music: audio.music is set, that bed is used")
            music = "none"
    elif A.get("music") and music != "none":  # a generated bed (audio.music_generate, rushes#259) is the bed
        rep["skipped"].append("sound.music: audio.music_generate made the bed, that bed is used")
        music = "none"
    raised = place == "up" and bool(words)
    if music == "none" and amb == "none" and not raised:
        return None, rep
    cat = catalogue(ctx)
    by_id = {a.id: a for a in cat}
    runtime = float(edl.get("runtime") or 0.0)
    chapters = [float(c["t"]) for c in edl.get("chapters") or []]
    picks: list[dict] = []
    planned = on_beat_music(ctx)  # the cut was laid on this track: it is played, and started where the cut counted from
    if music != "none":
        if planned and "pick" in planned:
            pick = {k: v for k, v in planned["pick"].items() if k != "fade"}
            picks = [pick | {"t0": 0.0, "t1": round(runtime, 4)}]
            if pick["chosen"] not in by_id:
                raise RushesError(
                    "stage_failed",
                    f"the video was cut on the beat of {pick['chosen']}, which is no longer in the sound library",
                    fix="put the track back, or run again from the cut",
                )
        else:
            picks = choose_music(S, cat, runtime, words, chapters)
        main = ss.say_section("body")
        for p in picks:
            p["id"] = did("music", p["key"])
            cands = [c["id"] for c in p["candidates"]]
            under = f"music under {ss.say_section(p['section'])}"
            ctx.events.considering(
                f"{under} ({p['t0']:.1f}-{p['t1']:.1f} s)",
                cands,
                criteria=[f"mood {p['mood']}", "tempo for the section", "licence on file", f"continuity with {main}"],
                scores=[c["score"] for c in p["candidates"]],
            )
            ctx.events.decided(
                under,
                p["reason"],
                chosen=p["chosen"] or "none",
                decision_id=p["id"],
                rejected=[c for c in cands if c != (p["chosen"] or "none")],
                confidence=p["confidence"],
            )
            rep["decisions"].append(
                {"kind": "music", **{k: v for k, v in p.items() if k != "candidates"}, "candidates": p["candidates"]}
            )
        for aid in dict.fromkeys(p["chosen"] for p in picks if p["chosen"]):
            rep["assets"].append(by_id[aid].record())
    under_db, gap_db = float(S.get("music_under_db", 20.0)), float(S.get("music_gap_db", 12.0))
    if under_db < gap_db:  # the duck would raise the bed under speech: clamp, say so
        rep.setdefault("notices", []).append(
            f"sound.music_gap_db {gap_db:g} is more than sound.music_under_db {under_db:g}: the gap level is clamped to "
            f"{under_db:g} dB (no duck); set music_under_db >= music_gap_db"
        )
        gap_db = under_db
    if place and not words:  # the recording's own sound is what the music sits under
        under_db, gap_db = under_db + SHIFT_DB[place], gap_db + SHIFT_DB[place]
    pack_amb = next((a for a in cat if a.kind == "ambience" and a.licensed), None)
    level = float(S.get("ambience_db", -58.0))

    def beds_fn(vbus: np.ndarray, sr: int, w: list[tuple[float, float]] | None) -> tuple[list[np.ndarray], dict]:
        out: list[np.ndarray] = []
        info: dict = {}
        if any(p["chosen"] for p in picks):
            loaded = {p["chosen"]: chain._load_stereo(by_id[p["chosen"]].path, sr) for p in picks if p["chosen"]}
            act = chain.speech_activity(vbus, sr, w)
            bed, info["music"] = ss.music_bed(
                picks,
                loaded,
                by_id,
                vbus,
                sr,
                act,
                w or [],
                under_db=under_db,
                gap_db=gap_db,
                attack=float(A.get("duck_attack", 0.05)),
                release=float(A.get("duck_release", 0.5)),
                hold=float(A.get("duck_hold", 1.2)),
                beat_align=bool(S.get("beat_align", False)),
                start_s=music_start(ctx),
                head_s=ON_BEAT_HEAD_S if planned else None,
                ref=float(A["target_lufs"]) if w == [] else None,  # confirmed no speech: no voice to sit under
            )
            if dip := A.get("peak_dip"):  # the dip before the top-salience moment (rushes#665)
                bed, info["music"]["dip"] = chain.dip_bed(bed, sr, dip)
            out.append(bed)
        if amb != "none" or raised:
            pa = chain._load_stereo(pack_amb.path, sr) if pack_amb is not None and amb in ("auto", "pack") else None
            pieces = from_dicts(edl["pieces"])
            exclude = [window for a, b in privacy.prohibited_spans(ctx) for window in to_output_windows(pieces, a, b)]
            b = None
            if raised:
                b, info["ambience"], rep["place"] = _louder_place(vbus, sr, w, level, exclude)
                rep["ambience"] = "roomtone" if b is not None else amb
            if b is None and amb != "none":
                b, info["ambience"] = ss.ambience_bed(amb, vbus, sr, w, level, pa, exclude=exclude)
            if b is not None:
                out.append(b)
        return out, info

    rep["pack_ambience"] = pack_amb.record() if pack_amb is not None and amb in ("auto", "pack") else None
    return beds_fn, rep


def _louder_place(vbus: np.ndarray, sr: int, words: Any, level: float, exclude: list) -> tuple[Any, dict, str]:
    """The take's own room tone, clearly louder between the words than the profile has it: ``(bed or None, info, why not)``."""
    want = min(PLACE_MOST_DB, max(level + PLACE_UP_DB, PLACE_LEAST_DB))
    b, info = ss.ambience_bed("roomtone", vbus, sr, words, want, None, exclude=exclude)
    if b is None or info.get("roomtone_pool_s", 0.0) < ss.ROOMTONE_MIN_POOL:
        return None, info, "the recording has too little of the place without a voice to raise it"
    if info["measured_db"] < level + PLACE_HEARD_DB:
        return None, info, "the place is too quiet in the recording to raise it without raising the noise"
    return b, info, ""


def finish_report(ctx: Ctx, rep: dict, stages_sound: dict | None) -> dict:
    """Fill the beds' measurements and the ambience decision (resolved while mixing) into the sound report."""
    info = stages_sound or {}
    rep["levels"] = {k: v for k, v in info.items()}
    am = info.get("ambience")
    pack_rec = rep.pop("pack_ambience", None)
    if rep.get("ambience", "none") != "none":
        src = (am or {}).get("source")
        if src == "roomtone":
            rep["assets"].append(dict(ROOMTONE_RECORD))
        elif src == "pack" and pack_rec:
            rep["assets"].append(pack_rec)
        if am is None:
            why = "no ambience was made"
        elif src == "roomtone":
            why = f"the take's own room tone, raised {am.get('roomtone_gain_db')} dB to {am.get('level_db')} dBFS"
        elif src == "pack":
            why = am.get("fallback") or "sound.ambience = pack"
            why = f"the pack's room air ({why})"
        else:
            why = "no licensed ambience in the pack or the library"
        d = {
            "kind": "ambience",
            "id": did("ambience", ["ambience"]),
            "key": ["ambience"],
            "chosen": src or "none",
            "candidates": [{"id": c, "score": None} for c in ("roomtone", "pack", "none")],
            "reason": why,
            "confidence": 0.9 if src else 0.5,
            "t0": 0.0,
            "t1": None,
        }
        rep["decisions"].append(d)
        ctx.events.considering(
            "room ambience under the voice",
            ["roomtone", "pack", "none"],
            criteria=["the take's own room first", "level reachable"],
        )
        ctx.events.decided(
            "room ambience",
            why,
            chosen=d["chosen"],
            decision_id=d["id"],
            rejected=[c for c in ("roomtone", "pack", "none") if c != d["chosen"]],
            confidence=d["confidence"],
        )
    return rep
