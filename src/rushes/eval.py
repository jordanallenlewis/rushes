"""``rushes eval``: run a corpus of takes and report a criteria vector per clip, plus a summary.

A corpus file (``rushes.corpus/1``, TOML) lists the clips::

    schema = "rushes.corpus/1"
    name = "public"
    profile_path = ["profiles"]        # optional, relative to the corpus file

    [[clip]]
    id = "sample"                      # [a-z0-9][a-z0-9._-]*, unique
    take = "../sample-take"            # the take folder, relative to the corpus file
    profile = "talking-head"
    hardware = "cpu"                   # optional
    set = ['captions.style="clean"']   # optional profile overrides
    sha256 = { "take.mp4" = "..." }    # optional: pinned hashes of the take's files, checked before the run

Each clip runs the normal pipeline into ``<out>/<clip id>/`` (the stage cache applies). The vector is today's QA gates
(``out/qa.json``), one state per criterion: ``verified``, ``failed``, ``unavailable`` (the run stopped before QA) or
``unmeasured`` (under ``--replay`` a model reply was not in the cache, so the decisions are not the recorded ones).
``eval.json`` holds no timestamps or absolute paths: two replayed evals of the same corpus write the same bytes.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import llm_release
from .contract import RushesError

CORPUS_SCHEMA = "rushes.corpus/1"
SCHEMA = "rushes.eval/1"
STATES = ("verified", "failed", "unavailable", "unmeasured")
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_CLIP_KEYS = {"id", "take", "profile", "hardware", "set", "sha256"}
_CORPUS_KEYS = {"schema", "name", "profile_path", "clip"}


@dataclass
class Clip:
    id: str
    take: str  # as written in the corpus (reported), resolved by Corpus.take_dir
    profile: str = "talking-head"
    hardware: str | None = None
    set: list[str] = field(default_factory=list)
    sha256: dict[str, str] | None = None  # file name in the take -> its pinned sha256


@dataclass
class Corpus:
    path: Path
    name: str
    clips: list[Clip]
    profile_path: list[str] = field(default_factory=list)

    def take_dir(self, clip: Clip) -> Path:
        return (self.path.parent / clip.take).resolve()


def _bad(path: Path, msg: str) -> RushesError:
    return RushesError(
        "bad_input", f"corpus {path.name}: {msg}", file=str(path), fix="see docs/how-to/eval.md for the corpus format"
    )


def load_corpus(path: Path) -> Corpus:
    try:
        doc = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise RushesError("usage", f"corpus file not found: {path}", fix="pass a rushes.corpus/1 TOML file") from e
    except tomllib.TOMLDecodeError as e:
        raise _bad(path, f"not valid TOML ({e})") from e
    if doc.get("schema") != CORPUS_SCHEMA:
        raise _bad(path, f'schema must be "{CORPUS_SCHEMA}"')
    if extra := set(doc) - _CORPUS_KEYS:
        raise _bad(path, f"unknown keys {sorted(extra)}")
    clips: list[Clip] = []
    for i, c in enumerate(doc.get("clip") or []):
        if not isinstance(c, dict) or (extra := set(c) - _CLIP_KEYS):
            raise _bad(path, f"clip {i + 1}: unknown keys {sorted(extra) if isinstance(c, dict) else c!r}")
        cid, take = c.get("id"), c.get("take")
        if not isinstance(cid, str) or not _ID.match(cid):
            raise _bad(path, f"clip {i + 1}: id must match {_ID.pattern}")
        if any(x.id == cid for x in clips):
            raise _bad(path, f"duplicate clip id {cid}")
        if not isinstance(take, str) or not take:
            raise _bad(path, f"clip {cid}: take must name a folder")
        pins = c.get("sha256") or {}
        if not isinstance(pins, dict) or not all(isinstance(v, str) and len(v) == 64 for v in pins.values()):
            raise _bad(path, f"clip {cid}: sha256 must be a table of file name = 64-hex-digit hash")
        sets = c.get("set") or []
        if not isinstance(sets, list) or not all(isinstance(s, str) for s in sets):
            raise _bad(path, f"clip {cid}: set must be a list of KEY=VALUE strings")
        clips.append(Clip(cid, take, str(c.get("profile") or "talking-head"), c.get("hardware"), sets, pins))
    if not clips:
        raise _bad(path, "no [[clip]] entries")
    pp = doc.get("profile_path") or []
    corpus = Corpus(path.resolve(), str(doc.get("name") or path.stem), clips, [str((path.parent / p).resolve()) for p in pp])
    for clip in clips:
        if not corpus.take_dir(clip).is_dir():
            raise _bad(path, f"clip {clip.id}: take folder not found: {clip.take}")
    return corpus


def check_sha(corpus: Corpus, clip: Clip) -> None:
    """Every file the corpus pins (``sha256 = {"take.mp4" = "<hex>"}``) must exist in the take and hash to its value."""
    for name, want in sorted((clip.sha256 or {}).items()):
        f = corpus.take_dir(clip) / name
        h = hashlib.sha256()
        try:
            with f.open("rb") as fh:
                for block in iter(lambda: fh.read(1 << 22), b""):
                    h.update(block)
        except OSError as e:
            raise _bad(corpus.path, f"clip {clip.id}: pinned file {name} cannot be read ({e.strerror})") from e
        if h.hexdigest() != want:
            raise _bad(corpus.path, f"clip {clip.id}: {name} sha256 {h.hexdigest()[:12]} is not the pinned {str(want)[:12]}")


def run_clip(corpus: Corpus, clip: Clip, outdir: Path, replay: str, force: bool) -> dict:
    """Run one clip's pipeline; return {"ok", "failed" (stage), "qa" (out/qa.json of this run, or None), "replay"}."""
    from .artifacts import read_artifact  # noqa: PLC0415
    from .pipeline import Ctx, run  # noqa: PLC0415
    from .profiles import load  # noqa: PLC0415
    from .reply_cache import ReplyStore  # noqa: PLC0415

    check_sha(corpus, clip)
    prof = load(clip.profile, corpus.profile_path, clip.hardware, clip.set)
    ctx = Ctx(take=corpus.take_dir(clip), outdir=outdir, profile=prof, no_signoff=True)
    store = ReplyStore(ctx.work / "reply-cache", replay)
    ctx._shared["reply_cache"] = store
    try:
        ok = run(ctx, force=force)
        failed = ctx.failed
    except RushesError as e:
        ok, failed = False, e.stage or "run"
    if replay == "strict" and store.misses:
        raise RushesError(
            "stage_failed",
            f"clip {clip.id}: {len(store.misses)} model replies are not in the reply cache and --replay=strict",
            fix="run the eval once without --replay=strict to record them",
        )
    qa_file = ctx.outdir / "out" / "qa.json"
    # out/qa.json is this run's when the run passed, or when QA itself was the stage that failed (a failing gate)
    qa = read_artifact(qa_file, "qa") if qa_file.exists() and (ok or failed == "qa") else None
    return {"ok": ok, "failed": failed, "qa": qa, "replay": store.summary()}


def clip_vector(res: dict, replay: str) -> dict:
    """{"pass", "criteria": {gate: state}, "warned", "reason"} of one clip's run result."""
    qa = res.get("qa")
    misses = (res.get("replay") or {}).get("misses", 0)
    if qa is None:
        return {"pass": False, "criteria": {}, "warned": [], "reason": f"no QA report: the run stopped at {res.get('failed')}"}
    if replay != "record" and misses:
        crit = dict.fromkeys(sorted(qa["gates"]), "unmeasured")
        return {"pass": None, "criteria": crit, "warned": [], "reason": f"{misses} model replies not in the reply cache"}
    crit = {g: ("verified" if ok else "failed") for g, ok in sorted(qa["gates"].items())}
    return {"pass": bool(qa["pass"]), "criteria": crit, "warned": sorted(qa.get("warned") or []), "reason": None}


def summary(clips: dict[str, dict]) -> dict:
    per: dict[str, dict[str, int]] = {}
    for v in clips.values():
        for g, s in v["criteria"].items():
            per.setdefault(g, dict.fromkeys(STATES, 0))[s] += 1
    totals = dict.fromkeys(STATES, 0)
    for counts in per.values():
        for s, n in counts.items():
            totals[s] += n
    return {
        "clips": len(clips),
        "passed": sum(1 for v in clips.values() if v["pass"] is True),
        "unavailable": sorted(c for c, v in clips.items() if not v["criteria"]),
        "states": totals,
        "failing": sorted(g for g, c in per.items() if c["failed"]),
        "criteria": dict(sorted(per.items())),
    }


def evaluate(corpus: Corpus, out: Path, replay: str = "record", force: bool = False, only: list[str] | None = None) -> dict:
    """Run every clip (one at a time) and write ``<out>/eval.json``; returns its content."""
    if only and (unknown := set(only) - {c.id for c in corpus.clips}):
        raise RushesError("usage", f"unknown clip ids {sorted(unknown)}", fix="use ids from the corpus file")
    clips: dict[str, dict] = {}
    todo = [c for c in corpus.clips if not only or c.id in only]
    with llm_release.in_a_row() as row:
        for clip in todo:
            row.more = clip is not todo[-1]  # a local model stays in memory for the clips that follow
            res = run_clip(corpus, clip, out / clip.id, replay, force)
            v = clip_vector(res, replay)
            clips[clip.id] = {"take": clip.take, "profile": clip.profile, **v, "replay": res["replay"]}
    doc = {"schema": SCHEMA, "corpus": corpus.name, "replay": replay, "clips": clips, "summary": summary(clips)}
    out.mkdir(parents=True, exist_ok=True)
    (out / "eval.json").write_text(json.dumps(doc, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    return doc


def table(doc: dict) -> str:
    rows = [f"{'clip':<24} {'pass':<5} {'verified':>8} {'failed':>6} {'unmeas.':>7}  failing"]
    for cid, v in doc["clips"].items():
        states = list(v["criteria"].values())
        p = {True: "yes", False: "no", None: "?"}[v["pass"]]
        bad = ", ".join(g for g, s in v["criteria"].items() if s == "failed") or v["reason"] or ""
        rows.append(
            f"{cid:<24} {p:<5} {states.count('verified'):>8} {states.count('failed'):>6} {states.count('unmeasured'):>7}  {bad}"
        )
    s = doc["summary"]
    rows.append(
        f"{s['passed']}/{s['clips']} clips passed; criteria: "
        + ", ".join(f"{n} {k}" for k, n in s["states"].items() if n)
        + (f"; unavailable clips: {', '.join(s['unavailable'])}" if s["unavailable"] else "")
    )
    return "\n".join(rows)


def default_out(corpus: Corpus) -> Path:
    return corpus.path.parent / "_eval" / corpus.name
