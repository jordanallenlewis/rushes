"""Two versions of Rushes, each frozen as it is now, and what each of them makes of a recording.

A version is a folder or a commit. Its code is copied aside first, so somebody may go on editing the folder meanwhile.
Both versions get the same everything else: recording, transcript, profile, model, settings, packages and weights. Each
works on its own copy of the recording, because Rushes keeps what it read beside the take.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rushes import procs, settings
from rushes.cache import file_lock

from . import views
from .clean import Clean
from .recordings import digest, load, store

HERE = Path(__file__).resolve().parents[2]
PARTS = ("src/rushes", "skills", "components", "pyproject.toml", "uv.lock")  # what running a version needs
SKIP = {"__pycache__", "node_modules", ".git"}
RECIPE = 2  # raise it when what is kept of a result changes
WHAT = ("storyboards", "thumbnails", "edits")


@dataclass(frozen=True)
class Version:
    given: str  # as it was typed
    name: str  # as the report calls it
    folder: Path  # the frozen copy
    key: str  # checksum of its code
    python: str  # the interpreter that runs it


def _digest(folder: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(p.relative_to(folder).as_posix().encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _commit(given: str, repo: Path) -> str | None:
    for name in (given, f"origin/{given}"):
        cmd = ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout.strip()
    return None


def _copy(given: str, repo: Path, into: Path) -> str:
    """Put the code of ``given`` into ``into`` and return the name for the report."""
    folder = Path(given).expanduser()
    if (folder / "src" / "rushes" / "cli.py").is_file():
        for part in PARTS:
            src, dst = folder / part, into / part
            if src.is_dir():
                shutil.copytree(src, dst, ignore=lambda _d, names: SKIP & set(names))
            elif src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
        return f"the folder {folder.resolve().name}"
    sha = _commit(given, repo)
    if sha is None:
        raise SystemExit(
            f"{given!r} is neither a folder with the Rushes source nor a commit this repository has. "
            "A branch from elsewhere has to be fetched first: git fetch origin NAME:NAME"
        )
    got = subprocess.run(["git", "-C", str(repo), "ls-tree", "--name-only", sha, "--", *PARTS], capture_output=True, text=True)
    there = got.stdout.split()
    if "src/rushes" not in there:
        raise SystemExit(f"{given!r} has no src/rushes: that is not a version of Rushes")
    tar = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", sha, "--", *there], capture_output=True, check=True)
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as t:
        t.extractall(into, filter="data")
    return f"commit {sha[:9]}" + (f" ({given})" if not sha.startswith(given) else "")


def _packages(folder: Path) -> dict:
    project = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8")).get("project") or {}
    return {k: project.get(k) for k in ("dependencies", "optional-dependencies", "requires-python")}


def _extras_here() -> list[str]:
    """The optional parts of Rushes installed for this interpreter: the other version gets the same."""

    def there(requirement: str) -> bool:
        try:
            importlib.metadata.version(re.split(r"[\s\[<>=!~;@]", requirement, maxsplit=1)[0])
        except importlib.metadata.PackageNotFoundError:
            return False
        return True

    optional = _packages(HERE)["optional-dependencies"] or {}
    return sorted(k for k, needs in optional.items() if needs and all(there(n) for n in needs))


def _python(folder: Path, work: Path, tell: Callable[[str], None]) -> str:
    """This interpreter when the version asks for the same packages, else one with the packages of the version."""
    wanted = _packages(folder)
    if wanted == _packages(HERE):
        return sys.executable
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("one version needs other packages than are installed here; install uv, which sets them up aside")
    extras = [e for e in _extras_here() if e in (wanted["optional-dependencies"] or {})]
    lock = (folder / "uv.lock").read_bytes() if (folder / "uv.lock").is_file() else b""
    name = hashlib.sha256(json.dumps([wanted, extras]).encode() + lock).hexdigest()[:12]
    env = work / "envs" / name
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    with file_lock(env.with_name(f"{name}.lock")):
        if not (env / "ready").is_file():
            tell(f"{folder.name[:8]}: setting up the packages this version asks for")
            cmd = [uv, "sync", "--project", str(folder), "--no-install-project", "--no-dev", *(["--frozen"] if lock else [])]
            cmd += [x for e in extras for x in ("--extra", e)]
            r = subprocess.run(cmd, env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(env)}, capture_output=True, text=True)
            if r.returncode:
                raise SystemExit(f"the packages of one version could not be set up: {r.stderr.strip()[-400:]}")
            (env / "ready").touch()
    return str(python)


def freeze(given: str, work: Path, tell: Callable[[str], None] = print, repo: Path = HERE) -> Version:
    """The version as it is now, copied into the work folder and able to start."""
    root = work / "versions"
    root.mkdir(parents=True, exist_ok=True)
    part = root / f".part-{os.getpid()}"
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir()
    try:
        name = _copy(given, repo, part)
        key = _digest(part)
        folder = root / key[:16]
        with file_lock(root / f"{key[:16]}.lock"):
            if not folder.is_dir():
                part.rename(folder)
    finally:
        shutil.rmtree(part, ignore_errors=True)
    version = Version(given, name, folder, key, _python(folder, work, tell))
    with tempfile.TemporaryDirectory(dir=root) as config:
        cmd = [version.python, "-c", "import rushes.cli; print(rushes.__file__)"]
        r = subprocess.run(cmd, env=_env(version, Path(config)), cwd=work, capture_output=True, text=True)
    if r.returncode or not Path(r.stdout.strip()).is_relative_to(folder):
        raise SystemExit(f"{name} does not start: {(r.stderr.strip() or r.stdout.strip())[-400:]}")
    return version


def _env(version: Version, config: Path) -> dict[str, str]:
    """The version's own code, the person's AI service and weights, and nothing learned from earlier projects."""
    config.mkdir(parents=True, exist_ok=True)
    kept = config / "settings.toml"
    if settings.exists():
        shutil.copy(settings.path(), kept)  # with its rights: it may hold the address of a service
    else:
        kept.unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP")}
    return env | {
        "PYTHONPATH": str(version.folder / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "RUSHES_CONFIG_DIR": str(config),
        "RUSHES_SETTINGS": str(kept),
        "DO_NOT_TRACK": "1",  # a comparison is nobody's use of Rushes
    }


STAGES = """
import sys
from rushes.pipeline import stage_graph
from rushes.profiles import load
from rushes.sched import ancestors
print(*sorted({"thumbnails"} | ancestors(stage_graph(load(sys.argv[1], overrides=sys.argv[2:])), "thumbnails")))
"""


def _command(what: str, version: Version, take: Path, run: Path, profile: str, options: list[str], env: dict) -> list[str]:
    """How this version is asked. Thumbnails: only the steps they depend on, by the version's own account. Sound, captions
    and the finished film cost minutes and change nothing about them; a version that needs the film says so itself."""
    head = [version.python, "-P", "-m", "rushes"]
    tail = [str(take), "-p", profile, "--out", str(run), "--json", *options]
    if what == "storyboards":
        return [*head, "storyboard", "make", *tail]
    if what == "edits":
        return [*head, "run", *tail]
    sets = [v for k, v in zip(options, options[1:], strict=False) if k == "--set"]
    cmd = [version.python, "-P", "-c", STAGES, profile, *sets]
    said = subprocess.run(
        cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    steps = said.stdout.split() if said.returncode == 0 else []
    return [*head, "run", *tail, *(["--only", *steps] if "thumbnails" in steps else ["--to", "thumbnails"])]


def _own_pictures(beats: Any, run: Path) -> dict[str, Path]:
    """{as a beat names it: file} of the pictures and clips a version made itself for its storyboard."""
    if isinstance(beats, (dict, list)):
        values = beats.values() if isinstance(beats, dict) else beats
        return {k: v for part in values for k, v in _own_pictures(part, run).items()}
    if not isinstance(beats, str) or Path(beats).suffix.lower() not in views.SHOWABLE or len(beats) > 500:
        return {}
    inside = run.resolve()
    for base in (run, run / "work" / "storyboard", run / "work", run / "out"):
        try:
            path = (base / beats).resolve()  # an absolute path stays what it is
            if path.is_file() and path.is_relative_to(inside):
                return {beats: path}
        except (OSError, ValueError):  # a name no file can have
            return {}
    return {}


def _kept_storyboard(run: Path, folder: Path) -> dict:
    doc = load(run / "work" / "storyboard" / "proposal.json")
    if not isinstance(doc, dict) or not doc.get("beats"):
        return {}
    store(folder / "storyboard.json", doc)
    for name, path in _own_pictures(doc["beats"], run).items():
        (folder / "shown").mkdir(exist_ok=True)
        shutil.copyfile(path, folder / "shown" / views.own_name(name))
    by = doc["made"].get("by") if isinstance(doc.get("made"), dict) else None
    return {"files": ["storyboard.json"], "by": str(by or "rules")}


def _who(creative: Any) -> str:
    """The model that wrote a thumbnail, or "rules". A signed-in program answers without naming its model."""
    if not isinstance(creative, dict):
        return "rules"
    tries = [a for a in creative.get("attempts") or [] if isinstance(a, dict) and a.get("ok")]
    return str(creative.get("model") or (tries and creative.get("tier")) or "rules")


def _kept_thumbnails(run: Path, folder: Path) -> dict:
    files, by = [], set()
    doc = load(run / "out" / "thumbnails.json")
    items = doc.get("items") if isinstance(doc, dict) else None
    for item in [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []:
        src = run / "out" / Path(str(item.get("file") or "")).name
        if src.is_file() and len(files) < 3:  # the three a person is shown
            files.append(f"thumbnail-{len(files) + 1}{src.suffix.lower()}")
            shutil.copyfile(src, folder / files[-1])
            by.add(_who(item.get("creative")))
    return {"files": files, "by": ", ".join(sorted(by))} if files else {}


MOST_PARTS = 24  # of a finished edit: more pictures than that nobody looks at one by one


def _kept_edits(run: Path, folder: Path) -> dict:
    """The finished video as a viewer meets it: stretches of it in order, each with what is heard and one or two stills."""
    film, edl, words = run / "out" / "master.mp4", load(run / "work" / "edl.json"), load(run / "work" / "words.json")
    if not film.is_file() or not isinstance(edl, dict) or not edl.get("pieces"):
        return {}
    words = words.get("words") if isinstance(words, dict) else words
    gone, whole = set(edl.get("trimmed_words") or ()), float(edl["pieces"][-1]["out1"])
    said = [
        (p["out0"] + (w["t0"] + w["t1"]) / 2 - p["src0"], w["w"])
        for p in edl["pieces"]
        for w in words or []
        if p["src0"] <= (w["t0"] + w["t1"]) / 2 < p["src1"] and w.get("i") not in gone
    ]
    ends, start = [], 0.0
    for p in edl["pieces"]:
        if p["out1"] - start >= whole / MOST_PARTS or p["out1"] == whole:
            ends.append((start, float(p["out1"])))
            start = float(p["out1"])
    long = [(a + k * (b - a) / n, a + (k + 1) * (b - a) / n) for a, b in ends for n in [max(1, round((b - a) / 20))] for k in range(n)]
    lead = float(edl.get("master_offset_s") or 0.0)
    (folder / "shown").mkdir(exist_ok=True)
    parts = []
    for n, (a, b) in enumerate(long, 1):
        stills = []
        for k, t in enumerate([(a + b) / 2] if b - a < 8 else [a + (b - a) / 4, a + 3 * (b - a) / 4]):
            to = folder / "shown" / f"{n:03d}-{k}.jpg"
            cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-ss", f"{t + lead:.3f}", "-i", str(film), "-frames:v", "1"]
            subprocess.run([*cmd, "-vf", "scale='min(1280,iw)':-2", "-q:v", "3", str(to)], capture_output=True, timeout=120)
            stills += [to.name] if to.is_file() else []
        parts.append({"s": round(b - a, 3), "heard": " ".join(w for t, w in said if a <= t < b), "stills": stills})
    if not all(p["stills"] for p in parts):
        return {}
    store(folder / "edit.json", {"parts": parts})
    for name in ("looks.json", "out/qa.json"):  # what it did itself, for whoever reads the result; never shown to a judge
        if (run / name).is_file():
            shutil.copyfile(run / name, folder / Path(name).name)
    asked = (load(run / "out" / "qa.json") or {}).get("copilot")  # a co-pilot nobody answered is an edit by the rules
    alone = isinstance(asked, dict) and not any(isinstance(asked.get(k), dict) for k in ("loop", "loop_after"))
    return {"files": ["edit.json"], "by": "rules" if alone else "the run"}


KEPT = {"storyboards": _kept_storyboard, "thumbnails": _kept_thumbnails, "edits": _kept_edits}


def _error(r: subprocess.CompletedProcess) -> dict:
    """What a version said about its failure: ``{kind, message}``."""
    try:
        said = json.loads(r.stdout[r.stdout.index("{") :])["error"]
        return said if isinstance(said, dict) else {"message": said}
    except (ValueError, KeyError, TypeError, RecursionError):
        return {}


def _why(r: subprocess.CompletedProcess) -> str:
    """The reason a version gave for making nothing, in one line."""
    if r.returncode < 0 or r.returncode in (128 + 9, 128 + 15) or r.returncode >= 0xC0000000:
        return f"this computer stopped it (code {r.returncode}); often there was too little memory: try --jobs 1"
    said = _error(r).get("message") or (r.stderr.strip() or r.stdout.strip() or "it said nothing").splitlines()[-1]
    return " ".join(str(said).split())[:240]


REFUSES = 2  # the exit code for a call or a setting that a version does not know: asking again changes nothing


def make(
    what: str,
    version: Version,
    take: Path,
    profile: str,
    options: list[str],
    work: Path,
    minutes: float,
    model: bool = False,
    twin: str = "",
    clean: Clean = str,
) -> dict:
    """``{ok, files, folder, seconds, by, error}`` of one version on one recording. Made once, then reused.

    A version that ended with an error is asked once more. After that there is no result: a crash, too little memory, a
    setting it does not know or a time limit say nothing about taste, so nobody wins by them. What it had written until
    then is not used, it may be half done. ``model``: a model is connected; what was made without it is not remembered,
    so that the next start tries again. ``twin``: keeps two results of the same code apart. ``clean`` takes passwords
    out of what is kept of its words."""
    given = [RECIPE, what, version.key, version.python, digest(take), profile, options, twin]
    given.append(settings.path().read_text(encoding="utf-8") if settings.exists() else "")
    key = hashlib.sha256(json.dumps(given).encode()).hexdigest()[:20]
    folder = work / "made" / key
    nothing = {"ok": False, "files": [], "folder": str(folder), "seconds": None, "by": None}
    with file_lock(folder.with_name(f"{key}.lock")):
        old = load(folder / "made.json")
        if old and all((folder / f).is_file() for f in old["files"]) and not (model and "rules" in old["by"].split(", ")):
            return {**old, "folder": str(folder)}
        for last in (False, True):
            shutil.rmtree(folder, ignore_errors=True)
            try:
                r, kept, seconds = _once(what, version, take, profile, options, folder, minutes)
            except subprocess.TimeoutExpired:
                return {**nothing, "error": f"it was not done after {minutes:g} minutes (--minutes)"}
            finally:  # the copy of the settings may hold the address of a service
                shutil.rmtree(folder / "work" / "config", ignore_errors=True)
            whole = r.returncode == 0 or _error(r).get("kind") == "gate_failed"  # a check it did not pass: all is made
            if whole and kept:
                doc = {"ok": True, "seconds": seconds, "error": None, **kept}
                shutil.rmtree(folder / "work", ignore_errors=True)  # the edit itself is not needed any more
                store(folder / "made.json", doc)
                return {**doc, "folder": str(folder)}
            (folder / "output.txt").write_text(clean(f"{r.stdout}\n{r.stderr}"), encoding="utf-8")
            if whole or last or r.returncode == REFUSES:
                break
        if whole:
            where = {"storyboards": "work/storyboard/proposal.json", "thumbnails": "out/thumbnails.json"}.get(what, "out/master.mp4")
            return {**nothing, "seconds": seconds, "error": f"it ended well, but its result is not in {where}"}
        return {**nothing, "seconds": seconds, "error": clean(_why(r))}  # not remembered: the next start tries again


def _once(
    what: str, version: Version, take: Path, profile: str, options: list[str], folder: Path, minutes: float
) -> tuple[subprocess.CompletedProcess, dict, float]:
    """(how the version ended, what is kept of its result, its seconds) for one try in a folder of its own."""
    copy, run = folder / "work" / "recording", folder / "work" / "run"
    if what == "edits":
        run = copy / "_rushes" / "bench"  # the co-pilot only works on a run inside its project
    copy.mkdir(parents=True)
    for p in take.iterdir():
        if p.is_file():
            shutil.copyfile(p, copy / p.name)
    env = _env(version, folder / "work" / "config")
    cmd = _command(what, version, copy, run, profile, options, env)
    started = time.monotonic()
    r = procs.run_group(cmd, timeout=minutes * 60, env=env, cwd=str(folder), encoding="utf-8", errors="replace")
    seconds = round(time.monotonic() - started, 1)
    return r, KEPT[what](run, folder), seconds
