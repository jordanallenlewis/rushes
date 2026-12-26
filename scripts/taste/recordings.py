"""The recordings both versions work on: made by script (``made.py``) or cut from public-domain footage.

``examples/taste/recordings.toml`` lists the footage with its source, its licence and the checksum of the download;
``examples/taste/MANIFEST.md`` says the same for people. No footage is kept in the repository.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rushes import examples
from rushes.cache import atomic_write, file_lock

from . import made
from .clean import cleaner

DATA = Path(__file__).resolve().parents[2] / "examples" / "taste"
LIST = DATA / "recordings.toml"
RECIPE = 1  # raise it when the way footage is cut changes
KINDS_LEAST = 5


class Unavailable(Exception):
    """This recording cannot be had right now; the text says why."""


@dataclass(frozen=True)
class Recording:
    id: str
    kind: str
    profile: str
    about: str  # one plain sentence, read by the judge beside both sides
    source: str
    licence: str
    credit: str  # shown wherever a picture of it is
    raw: dict[str, Any]  # how to get it: {"made": name}, {"url": ...} or {"folder": ...}

    @property
    def own(self) -> bool:
        """Somebody's own recording: it never goes to a judge outside this computer. An address in a list of your own is
        yours too, unless its licence says that everybody may have it."""
        free = self.licence.lower().startswith(("cc0", "public domain"))
        return "folder" in self.raw or "url" in self.raw and not free


def _row(raw: Any, base: Path) -> Recording:
    if not isinstance(raw, dict):
        raise SystemExit("every recording in the list starts with a line [[recording]]")
    if wrong := [k for k, v in raw.items() if not isinstance(v, str) and k not in ("size", "parts")]:
        raise SystemExit(f"recording {raw.get('id', '?')!r}: {', '.join(wrong)} must be text in quotes")
    missing = [k for k in ("id", "kind", "profile", "about") if not str(raw.get(k) or "").strip()]
    if missing or not ("url" in raw or "folder" in raw):
        raise SystemExit(f"recording {raw.get('id', '?')!r} needs {', '.join(missing) or 'a url or a folder'}")
    if not all(c.isalnum() or c in "-_" for c in raw["id"]):
        raise SystemExit(f"recording {raw['id']!r}: the id may hold letters, digits, - and _ only")
    if "folder" in raw:
        folder = (base / Path(raw["folder"]).expanduser()).resolve()
        if not folder.is_dir():
            raise SystemExit(f"recording {raw['id']!r}: there is no folder {folder}")
        raw = {**raw, "folder": str(folder)}
    elif problem := _no_download(raw):
        raise SystemExit(f"recording {raw['id']!r} has a url, so it also needs {problem}")
    source = raw.get("page") or ("your own folder" if "folder" in raw else cleaner()(raw["url"]))
    return Recording(
        raw["id"], raw["kind"], raw["profile"], raw["about"], source, raw.get("licence", "yours"), raw.get("credit", ""), raw
    )


def _no_download(raw: dict) -> str | None:
    """What is missing to fetch, check and cut the footage."""
    size, parts, words = raw.get("size"), raw.get("parts"), str(raw.get("words") or "")
    if not isinstance(size, int) or size <= 0:
        return "size: the bytes of the file"
    if not re.fullmatch(r"[0-9a-f]{64}", str(raw.get("sha256") or "")):
        return "sha256: the checksum of the file"
    if not isinstance(parts, list) or not parts or not all(_is_span(p) for p in parts):
        return "parts: [[from, to]] in seconds"
    return None if words and (DATA / words).is_file() else f"words: a file below {DATA.name}/"


def _is_span(p: Any) -> bool:
    return isinstance(p, list) and len(p) == 2 and all(type(x) in (int, float) for x in p) and 0 <= p[0] < p[1] < 1e6


def listed(path: Path | None = None) -> list[Recording]:
    """The set that comes with Rushes, or the one a file of your own names."""
    try:
        rows = tomllib.loads((path or LIST).read_text(encoding="utf-8")).get("recording")
    except (OSError, ValueError) as e:  # also a file that is no text
        raise SystemExit(f"{path}: this list of recordings cannot be read: {str(e).splitlines()[0]}") from None
    if not isinstance(rows, list) or not rows:
        raise SystemExit(f"{path}: this list has no [[recording]]")
    rows = [_row(raw, (path or LIST).parent) for raw in rows]
    if path is None:
        by_script = "made by scripts/taste/made.py"
        rows += [Recording(k, m.kind, m.profile, m.about, by_script, "CC0-1.0", "", {"made": k}) for k, m in made.MADE.items()]
    if len({r.id for r in rows}) != len(rows):
        raise SystemExit("two recordings have the same id")
    return sorted(rows, key=lambda r: (r.kind, r.id))


def chosen(rows: list[Recording], only: list[str]) -> list[Recording]:
    """Those whose id or kind is in ``only``; all of them without a choice."""
    wanted = {w.strip().lower() for o in only for w in o.split(",") if w.strip()}
    known = {x.lower() for r in rows for x in (r.id, r.kind)}
    if unknown := wanted - known:
        raise SystemExit(f"no recording or kind is called {', '.join(sorted(unknown))}; there are: {', '.join(sorted(known))}")
    return [r for r in rows if not wanted or r.id.lower() in wanted or r.kind.lower() in wanted]


def digest(folder: Path) -> str:
    """One checksum over every file of a take folder, so that a changed recording is never taken for the old one."""
    h = hashlib.sha256()
    for p in sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")):
        h.update(p.name.encode() + b"\0")
        with p.open("rb") as f:
            h.update(hashlib.file_digest(f, "sha256").digest())
    return h.hexdigest()


BESIDE = {
    ".json",
    ".toml",
    ".txt",
    ".md",
    ".srt",
    ".vtt",
    ".csv",
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
    ".heic",
    ".svg",
}


SOUNDS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aif", ".aiff"}


def _films(folder: Path) -> dict[str, str]:
    """{checksum: name} of every film of a take, whatever the files are called; of its sounds when there is no film."""
    files = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix.lower() not in BESIDE]
    out = {}
    for p in [p for p in files if p.suffix.lower() not in SOUNDS] or files:
        with p.open("rb") as f:
            out[hashlib.file_digest(f, "sha256").hexdigest()] = p.name
    return out


def twice(takes: list[tuple[Recording, Path]]) -> str | None:
    """Why these are fewer recordings than they seem: one that is counted twice would be proof out of nothing. Which film
    of a folder is the recording nobody can tell for sure, so no film may be in two of them. A jingle may."""
    seen: dict[str, str] = {}
    for rec, folder in takes:
        for film, name in _films(folder).items():
            if seen.setdefault(film, rec.id) != rec.id:
                return (f"{seen[film]} and {rec.id} hold the same film ({name}), and a recording counts once: take one of them out of "
                        "the list, or the film out of one folder")  # fmt: skip
    return None


def ready(rec: Recording, work: Path, tell: Callable[[str], None] = print) -> Path:
    """The take folder of a recording, made or fetched the first time."""
    if "folder" in rec.raw:
        return Path(rec.raw["folder"])
    if "made" in rec.raw:
        recipe = f"{rec.raw['made']} {made.VERSION}"
    else:
        recipe = json.dumps(
            [RECIPE, rec.raw["url"], rec.raw["sha256"], rec.raw["parts"], (DATA / rec.raw["words"]).read_text(encoding="utf-8")]
        )
    root = work / "recordings"
    folder = root / f"{rec.id}-{hashlib.sha256(recipe.encode()).hexdigest()[:10]}"
    with file_lock(root / f"{folder.name}.lock"):
        if (folder / "take.mp4").is_file():
            return folder
        part = folder.with_name(folder.name + ".part")
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        tell(f"{rec.id}: {'drawing it' if 'made' in rec.raw else 'fetching the footage'}")
        if "made" in rec.raw:
            made.make(rec.raw["made"], part)
        else:
            _fetch(rec, part)
        part.rename(folder)
    return folder


def _fetch(rec: Recording, folder: Path) -> None:
    """Download the public file, check it, cut out the parts and put the words beside them."""
    raw = rec.raw
    source = folder / "source.tmp"
    file = examples.File(source.name, raw["url"], None, int(raw["size"]), raw["sha256"])
    try:
        examples._download(raw["url"], file, source, None)
    except Exception as e:  # noqa: BLE001 - offline, moved, changed: this recording is left out and the reason is shown
        raise Unavailable(f"the footage could not be fetched ({cleaner()(' '.join(str(e).split()))[:160]})") from e
    marks = "".join(
        f"[0:v]trim={a}:{b},setpts=PTS-STARTPTS,fps=30,scale=1280:720,setsar=1[v{k}];[0:a]atrim={a}:{b},asetpts=PTS-STARTPTS[a{k}];"
        for k, (a, b) in enumerate(raw["parts"])
    )
    joined = "".join(f"[v{k}][a{k}]" for k in range(len(raw["parts"])))
    graph = f"{marks}{joined}concat=n={len(raw['parts'])}:v=1:a=1[v][a]"
    out = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k"]
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(source), "-filter_complex", graph, "-map", "[v]", "-map", "[a]"]
    done = subprocess.run([*cmd, *out, "-ar", "48000", "-map_metadata", "-1", str(folder / "take.mp4")], capture_output=True)
    if done.returncode:
        raise Unavailable(f"the footage could not be cut: {done.stderr.decode(errors='replace')[-200:]}")
    source.unlink()
    for name in ("transcript.json", "take.json"):  # the full run reads the first, the storyboard the second
        shutil.copyfile(DATA / raw["words"], folder / name)


def store(path: Path, doc: Any) -> None:
    """Write JSON so that a stop half way never leaves half a file."""
    with atomic_write(path) as tmp:
        tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
