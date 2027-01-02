"""Compare a run with a recorded example using semantic tolerances rather than bytes."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from .contract import RushesError
from .util import jload

Status = Literal["match", "close", "differs"]
Times = tuple[float, float] | None
Word = tuple[str, Times]
_Score = tuple[int, int, int, float]
_WORD_DRIFT_MS = 80  # Same tolerance as QA for a word highlight.
_DECISION_ID = re.compile(r"^[a-z][a-z0-9_-]*(?::[a-z][a-z0-9_-]*)*:[0-9a-f]{10,}(?:-[0-9]+)?$")


@dataclass(frozen=True)
class StageResult:
    stage: str
    status: Status
    delta: dict[str, Any]
    cause: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _load(root: Path, candidates: tuple[str, ...]) -> Any | None:
    for relative in candidates:
        path = root / relative
        if not path.is_file():
            continue
        try:
            return jload(path)
        except (OSError, ValueError) as exc:
            raise RushesError("bad_input", f"{path}: invalid JSON ({exc})", fix="rebuild or fix the recorded run") from None
    return None


def _payload(value: Any, key: str) -> Any:
    return value.get(key, value) if isinstance(value, dict) else value


def _edl(root: Path) -> Any | None:
    return _load(root, ("edl.json", "work/edl.json", "edits.json", "work/edits.json"))


def _boundaries(doc: Any) -> tuple[list[int], float]:
    if not isinstance(doc, dict):
        return [], 30.0
    fps = float(doc.get("out_fps") or doc.get("fps") or 30)
    pieces = doc.get("pieces")
    if isinstance(pieces, list):
        values = [round(float(piece[key]) * fps) for piece in pieces for key in ("src0", "src1") if key in piece]
        return values, fps
    values: list[int] = []
    for item in doc.get("cut") or doc.get("cuts") or []:
        if not isinstance(item, dict):
            continue
        for key in ("t0", "t1", "from", "to", "start", "end"):
            value = item.get(key)
            if isinstance(value, int | float) and not isinstance(value, bool):
                values.append(round(float(value) * fps))
    return values, fps


def _cut_result(expected: Path, run: Path) -> StageResult | None:
    want, got = _edl(expected), _edl(run)
    if want is None:
        return None
    a, _fps = _boundaries(want)
    b, _ = _boundaries(got)
    if len(a) != len(b) or not a:
        return StageResult("cut", "differs", {"expected": len(a), "actual": len(b)}, "cut boundary count changed")
    deltas = [abs(x - y) for x, y in zip(a, b, strict=True)]
    maximum = max(deltas, default=0)
    status: Status = "match" if maximum == 0 else "close" if maximum <= 2 else "differs"
    cause = (
        "same cut boundaries"
        if status == "match"
        else "cut boundaries are within two frames"
        if status == "close"
        else "cut boundaries moved by more than two frames"
    )
    return StageResult("cut", status, {"max_frames": maximum, "changed": sum(delta > 0 for delta in deltas)}, cause)


def _word_values(doc: Any) -> list[Word]:
    """Keep output times when present. Older examples may have just the spelling."""
    values = _payload(doc, "words")
    out: list[Word] = []
    for item in values if isinstance(values, list) else []:
        if isinstance(item, list) and len(item) >= 3:
            start, end, value = item[:3]
        elif isinstance(item, dict):
            value = item.get("word", item.get("text", item.get("w")))
            start, end = item.get("t0", item.get("start")), item.get("t1", item.get("end"))
        else:
            value, start, end = item, None, None
        if isinstance(value, str):
            timed = all(type(t) in (int, float) and math.isfinite(t) for t in (start, end))
            out.append((unicodedata.normalize("NFC", value.lower()), (start, end) if timed else None))
    return out


def _tokens(words: list[Word]) -> list[Word]:
    """Split punctuation as before, keeping combining marks such as vowel signs."""
    out = []
    for text, times in words:
        line = "".join(c if c.isalnum() or c == "'" or unicodedata.category(c).startswith("M") else " " for c in text)
        out.extend((token, times) for token in line.split())
    return out


def _extend(score: _Score, x: Times, y: Times) -> _Score:
    """Maximise ordered matches, then timed pairs. Negate missing counts and drift so smaller wins ties."""
    matched, timed, missing, drift = score
    if x is None:
        return matched + 1, timed, missing, drift
    if y is None:
        return matched + 1, timed, missing - 1, drift
    return matched + 1, timed + 1, missing, min(drift, -abs(x[0] - y[0]), -abs(x[1] - y[1]))


def _ordered(a: list[Word], b: list[Word]) -> _Score:
    """Longest common subsequence, keeping one row of scores for the part that changed."""
    fixed: _Score = (0, 0, 0, 0.0)
    if len(a) == len(b) and all(x[0] == y[0] for x, y in zip(a, b)):
        for x, y in zip(a, b):
            fixed = _extend(fixed, x[1], y[1])
        return fixed
    lo, n, m = 0, len(a), len(b)
    while lo < min(n, m) and a[lo] == b[lo]:
        fixed = _extend(fixed, a[lo][1], b[lo][1])
        lo += 1
    while lo < min(n, m) and a[n - 1] == b[m - 1]:
        n -= 1
        m -= 1
        fixed = _extend(fixed, a[n][1], b[m][1])
    row = [fixed] * (m + 1)
    for i in range(lo, n):
        diagonal = fixed
        for j in range(lo, m):
            above = row[j + 1]
            best = max(above, row[j])
            if a[i][0] == b[j][0]:
                best = max(best, _extend(diagonal, a[i][1], b[j][1]))
            row[j + 1], diagonal = best, above
    return row[m]


def _example_words_python(a: list[Word], b: list[Word]) -> tuple[int, int, int, int, int, float]:
    a, b = _tokens(a), _tokens(b)
    matched, timed, missing, drift = _ordered(a, b)
    return len(a), len(b), matched, timed, -missing, abs(float(drift))


def _words_result(expected: Path, run: Path) -> StageResult | None:
    want = _load(expected, ("words_out.json", "work/words_out.json"))
    if want is None:
        return None
    from .native.exact import example_words, pick  # noqa: PLC0415

    got = _load(run, ("work/words_out.json", "words_out.json"))
    a, b = _word_values(want), _word_values(got)
    n, m, matched, timed, missing, drift = pick(
        "example_words", lambda: example_words(a, b), lambda: _example_words_python(a, b), strict=True
    )
    total = max(n, m)
    overlap = matched / total if total else 0.0
    drift_ms = round(drift * 1000, 3)  # Output times are stored to microseconds.
    delta = {
        "overlap": round(overlap, 4) if total <= 10_000 else overlap,  # Never round a lost word up to 100%.
        "expected": n,
        "actual": m,
        "matched": matched,
        "timed": timed,
        "missing_times": missing,
        "max_drift_ms": drift_ms if timed else None,
    }
    if not total:
        if _payload(want, "words") == _payload(got, "words") == []:
            return StageResult("words", "match", delta, "both word lists are empty")
        return StageResult("words", "differs", delta, "no words to compare. Check words_out.json")
    if overlap < 0.98:
        return StageResult("words", "differs", delta, f"{matched} of {total} words match in order. Check words_out.json")
    if missing:
        return StageResult("words", "differs", delta, "word times are missing. Check words_out.json")
    if drift_ms:
        status: Status = "close" if drift_ms <= _WORD_DRIFT_MS else "differs"
        return StageResult("words", status, delta, f"word timing moved by up to {drift_ms:g} ms. Check words_out.json")
    if overlap < 1:
        return StageResult("words", "close", delta, "at least 98% of words match in order")
    return StageResult("words", "match", delta, "same kept words and times" if timed else "same kept words")


def _qa(root: Path) -> Any | None:
    return _load(root, ("qa.json", "out/qa.json"))


def _qa_result(expected: Path, run: Path) -> StageResult | None:
    want = _qa(expected)
    if want is None:
        return None
    got = _qa(run)
    failed = []
    if isinstance(got, dict):
        required = set(want.get("gates") or {})
        gates = got.get("gates") or {}
        failed = sorted(
            set(got.get("failed") or [])
            | {key for key in required | gates.keys() if gates.get(key) is not True}
            | (required & set(got.get("warned") or []))
        )
    if not isinstance(got, dict) or got.get("pass") is not True or failed:
        return StageResult("qa", "differs", {"failed": failed or ["qa report missing"]}, "one or more QA gates did not pass")
    return StageResult("qa", "match", {"failed": []}, "all QA gates pass")


def _thumbnails_result(expected: Path, run: Path) -> StageResult | None:
    want = _load(expected, ("thumbnails.json", "out/thumbnails.json"))
    if want is None:
        return None
    report = _load(run, ("out/thumbnails.json", "thumbnails.json"))
    items = report.get("items") if isinstance(report, dict) else None
    if not isinstance(items, list) or not items:
        return StageResult("thumbnails", "differs", {}, "no thumbnail candidates")
    failed = {}
    for index, item in enumerate(items, 1):
        gates = item.get("gates") if isinstance(item, dict) else None
        missing = [key for key in want["gates"] if not isinstance(gates, dict) or gates.get(key) is not True]
        if missing:
            failed[str(index)] = missing
    if failed:
        return StageResult("thumbnails", "differs", {"failed": failed}, "thumbnail gates did not pass")
    return StageResult("thumbnails", "match", {"count": len(items)}, "all required thumbnail gates pass")


def _loudness(qa: Any) -> float | None:
    if not isinstance(qa, dict):
        return None
    value = ((qa.get("info") or {}).get("loudness") or {}).get("I")
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _audio_result(expected: Path, run: Path) -> StageResult | None:
    want = _loudness(_qa(expected))
    if want is None:
        return None
    got = _loudness(_qa(run))
    if got is None:
        return StageResult("audio", "differs", {"loudness_lu": None}, "integrated loudness was not measured")
    delta = round(abs(got - want), 3)
    status: Status = "match" if delta == 0 else "close" if delta <= 0.5 else "differs"
    cause = (
        "same integrated loudness"
        if status == "match"
        else "integrated loudness is within 0.5 LU"
        if status == "close"
        else "integrated loudness differs by more than 0.5 LU"
    )
    return StageResult("audio", status, {"loudness_lu": delta, "expected_lufs": want, "actual_lufs": got}, cause)


def _decision_ids(value: Any) -> set[str]:
    out: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("id", "decision_id") and isinstance(item, str) and _DECISION_ID.fullmatch(item):
                out.add(item)
            elif isinstance(item, dict | list):
                out |= _decision_ids(item)
    elif isinstance(value, list):
        for item in value:
            out |= _decision_ids(item)
    return out


def _decisions_result(expected: Path, run: Path) -> StageResult | None:
    want = _load(expected, ("decisions.json", "decision-log.json", "decision_log.json", "review.json", "work/draft/review.json"))
    if want is None:
        return None
    got = _load(
        run,
        (
            "work/decisions.json",
            "decisions.json",
            "work/decision-log.json",
            "decision-log.json",
            "work/draft/review.json",
            "review.json",
        ),
    )
    a, b = _decision_ids(want), _decision_ids(got)
    missing, added = sorted(a - b), sorted(b - a)
    status: Status = "match" if not missing and not added else "differs"
    cause = "same deterministic decision ids" if status == "match" else "deterministic decision ids changed"
    return StageResult("decisions", status, {"missing": missing, "added": added}, cause)


def _model_text(value: Any) -> list[str]:
    out: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ("title", "name") and isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict | list):
                out.extend(_model_text(item))
    elif isinstance(value, list):
        for item in value:
            out.extend(_model_text(item))
    return out


def _text_result(expected: Path, run: Path) -> StageResult | None:
    want = _load(expected, ("chapters.json", "plan.json", "work/plan.json", "meta.json", "out/meta.json"))
    if want is None:
        return None
    got = _load(run, ("work/chapters.json", "chapters.json", "work/plan.json", "plan.json", "out/meta.json", "meta.json"))
    a, b = _model_text(want), _model_text(got)
    changed = sum(x != y for x, y in zip(a, b)) + abs(len(a) - len(b))
    cause = "model-tier text matches" if changed == 0 else "model-tier text changed; reported only, never failed"
    return StageResult("model_text", "match", {"changed": changed, "expected": a, "actual": b}, cause)


def compare(expected_dir: Path, run_dir: Path) -> list[StageResult]:
    """Return per-stage tolerance results for a recorded expected folder and one run folder."""
    expected, run = Path(expected_dir), Path(run_dir)
    if not expected.is_dir():
        raise RushesError("usage", f"expected example folder not found: {expected}")
    if not run.is_dir():
        raise RushesError("usage", f"run folder not found: {run}")
    results = [
        _cut_result(expected, run),
        _words_result(expected, run),
        _qa_result(expected, run),
        _thumbnails_result(expected, run),
        _audio_result(expected, run),
        _decisions_result(expected, run),
        _text_result(expected, run),
    ]
    return [result for result in results if result is not None]


def overall(results: list[StageResult]) -> Status:
    return (
        "differs"
        if any(result.status == "differs" for result in results)
        else "close"
        if any(result.status == "close" for result in results)
        else "match"
    )


def example_for_run(run_dir: Path) -> str | None:
    from . import examples  # noqa: PLC0415

    run = Path(run_dir).resolve()
    state = _load(run, ("state.json",)) or {}
    known = set(examples.known_slugs())
    named = state.get("example") if isinstance(state, dict) else None
    if isinstance(named, str) and named in known:
        return named
    take = Path(str(state.get("take") or "")).name if isinstance(state, dict) else ""
    for candidate in (take, run.name, *(part for part in run.parts if part in known)):
        if candidate in known:
            return candidate
    return None


def example_hint(run_dir: Path) -> dict[str, str] | None:
    slug = example_for_run(run_dir)
    if slug is None:
        return None
    run = Path(run_dir).resolve()
    return {"slug": slug, "command": f"rushes examples check {slug} {run}"}
