"""`rushes skills list | install`: the agent skills bundled with Rushes, copied into an agent's skills folder.

Where the skills come from: the copy packaged in the wheel (``rushes/data/skills``), else the source checkout's
``skills/``. A skill is a folder holding a ``SKILL.md`` (open agent-skills format: YAML front matter with ``name`` and
``description``).

- First-party: ``skills/<name>/SKILL.md`` in a folder without ``UPSTREAM.md``. ``install`` with no names installs these.
- Vendored (third-party): ``skills/<set>/<name>/SKILL.md`` where ``skills/<set>/UPSTREAM.md`` exists. Listed, but
  installed only when named, by the skill's own name or by its set's name (every skill in the set). Each installed
  vendored folder gets the set's ``LICENSE`` and ``UPSTREAM.md`` copied in beside its ``SKILL.md``.

Invariants:
- An existing folder at the destination is never overwritten without ``force``; any clash stops the whole install
  before anything is copied (exit 2), and the clashes are listed.
- A skill is there whole or not at all: it is copied beside its place and then renamed (``rushes.folders``). An install that
  is cut short leaves an older skill as it was. Test: tests/test_skills_install.py::test_an_interrupted_copy_leaves_no_half_skill.
- ``dry_run`` copies nothing and reports the same plan.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import yaml

from .contract import RushesError
from .folders import left_behind, make_folder

# Default skills folder per agent (user level); --dest overrides it.
AGENT_DIRS: dict[str, str] = {
    "claude": "~/.claude/skills",
    "codex": "~/.codex/skills",
    "cursor": "~/.cursor/skills",
    "gemini": "~/.gemini/skills",
}


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    path: Path
    vendored_from: str | None = None  # the set folder for a vendored skill
    licence_dir: Path | None = None  # where its LICENSE and UPSTREAM.md live

    def as_dict(self) -> dict:
        return {"name": self.name, "description": self.description, "vendored": self.vendored_from}


def skills_root(*, pkg_dir: Path | None = None) -> Path:
    """The bundled skills: ``rushes/data/skills`` in an installed wheel, else ``<checkout>/skills``. ``pkg_dir`` (default:
    this package's folder) is for tests."""
    pkg = (pkg_dir or Path(__file__).resolve().parent).resolve()
    for p in (pkg / "data" / "skills", pkg.parents[1] / "skills"):
        if p.is_dir():
            return p
    raise RushesError("missing_tool", "no bundled skills found", fix="reinstall rushes (the wheel ships them)")


def _description(skill_md: Path) -> str:
    m = re.match(r"---\n(.*?)\n---\n", skill_md.read_text(encoding="utf-8"), re.S)
    front = yaml.safe_load(m.group(1)) if m else None
    return str((front or {}).get("description") or "").strip() if isinstance(front, dict) else ""


def discover(root: Path | None = None) -> list[Skill]:
    """Every bundled skill: first-party ones first, then vendored ones by set, each sorted by name."""
    root = root or skills_root()
    ours, theirs = [], []
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        if (d / "UPSTREAM.md").exists():
            for s in sorted(d.glob("*/SKILL.md")):
                theirs.append(Skill(s.parent.name, _description(s), s.parent, vendored_from=d.name, licence_dir=d))
        elif (d / "SKILL.md").exists():
            ours.append(Skill(d.name, _description(d / "SKILL.md"), d))
    return ours + theirs


def select(skills: list[Skill], names: list[str]) -> list[Skill]:
    """The skills ``names`` asks for (a skill's name, or a vendored set's name); no names: the first-party ones."""
    if not names:
        return [s for s in skills if s.vendored_from is None]
    out: list[Skill] = []
    for n in names:
        hit = [s for s in skills if s.name == n or s.vendored_from == n]
        if not hit:
            known = ", ".join(sorted({s.name for s in skills} | {s.vendored_from for s in skills if s.vendored_from}))
            raise RushesError("usage", f"no bundled skill {n!r}", fix=f"one of: {known} (see `rushes skills list`)")
        out += [s for s in hit if s not in out]
    return out


def destination(agent: str = "claude", dest: str | None = None) -> Path:
    if dest:
        return Path(dest).expanduser()
    if agent not in AGENT_DIRS:
        raise RushesError("usage", f"unknown agent {agent!r}", fix=f"one of: {', '.join(AGENT_DIRS)}, or pass --dest")
    return Path(AGENT_DIRS[agent]).expanduser()


def _copy(skill: Skill, extra: list[str], target: Path, to: Path) -> None:
    """The whole skill into the empty folder ``to``, which then takes the place of ``target``. ``SKILL.md`` comes last: a
    copy that is cut short has none, so no agent takes it for a skill."""
    head = skill.path / "SKILL.md"

    def later(folder: str, _names: list[str]) -> set[str]:
        return {"__pycache__", head.name} if Path(folder) == skill.path else {"__pycache__"}

    shutil.copytree(skill.path, to, dirs_exist_ok=True, ignore=later)
    for p in (to, *to.rglob("*")):  # a package may be read-only; the next install has to be able to replace this one
        p.chmod(p.stat().st_mode | (0o700 if p.is_dir() else 0o200))
    for f in extra:
        shutil.copy2(skill.licence_dir / f, to / f)  # type: ignore[operator]
    shutil.copy2(head, to / head.name)
    if target.is_file() and not target.is_symlink():
        target.unlink()  # a link is moved aside with what was there, never followed


def _lock(target: Path) -> Path | None:
    """One install of a skill at a time. The lock is not kept in the agent's folder, which people sync and version, unless
    nothing can be written elsewhere (None)."""
    from .util import user_cache_dir  # noqa: PLC0415

    lock = user_cache_dir() / "locks" / f"skill-{hashlib.sha256(str(target.absolute()).encode()).hexdigest()[:16]}.lock"
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()
    except OSError:
        return None
    return lock


def install(
    names: list[str],
    *,
    agent: str = "claude",
    dest: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    root: Path | None = None,
) -> dict:
    """Copy the selected skill folders into the destination. Returns ``{dest, dry_run, installed: [...]}``, one row per
    skill with ``name``, ``to``, ``replaced`` and ``licence`` (the files copied in for a vendored skill)."""
    available = discover(root)
    chosen = select(available, names)
    to = destination(agent, dest)
    clashes = [str(to / s.name) for s in chosen if (to / s.name).exists() or (to / s.name).is_symlink()]
    if clashes and not force:
        raise RushesError(
            "bad_input",
            "already there, not overwritten: " + ", ".join(clashes),
            fix="pass --force to replace them, or --dest for another folder",
        )
    rows = []
    for s in chosen:
        target = to / s.name
        extra = [f for f in ("LICENSE", "UPSTREAM.md") if s.licence_dir and (s.licence_dir / f).exists()]
        rows.append({"name": s.name, "to": str(target), "replaced": str(target) in clashes, "licence": extra})
        if dry_run:
            continue
        # an older skill that a killed install had moved aside comes back first, and is then replaced as it was meant to be
        over = force or bool(left_behind(target, "old"))
        make_folder(
            target, lambda there, over=over: not over and there.exists(), partial(_copy, s, extra, target), lock=_lock(target)
        )
    offered = [s.name for s in editing_skills(available) if s.vendored_from] if not names else []
    return {"dest": str(to), "dry_run": dry_run, "installed": rows, "offered": offered}


def editing_skills(skills: list[Skill]) -> list[Skill]:
    from .skill_guides import JOBS  # noqa: PLC0415

    used = {name for names in JOBS.values() for name in names}
    return [s for s in skills if not s.vendored_from or s.name in used]


def check_installed() -> dict:
    """Compare installed content, including local changes. Never replace anything during a check."""
    skills = discover()
    defaults = editing_skills(skills)
    result = {}
    for agent in AGENT_DIRS:
        root = destination(agent)
        if not root.is_dir():
            continue
        missing, outdated = [], []
        for skill in skills:
            target = root / skill.name
            try:
                if not (target / "SKILL.md").is_file():
                    if skill in defaults or target.exists():
                        missing.append(skill.name)
                    continue
            except OSError:  # Windows: a link that this session may not follow
                outdated.append(skill.name)
                continue
            files = [p for p in skill.path.rglob("*") if p.is_file()]
            if skill.licence_dir:
                files.extend(skill.licence_dir / f for f in ("LICENSE", "UPSTREAM.md"))
            try:
                for src in files:
                    rel = src.relative_to(skill.path) if src.is_relative_to(skill.path) else src.name
                    if src.read_bytes() != (target / rel).read_bytes():
                        outdated.append(skill.name)
                        break
            except OSError:
                outdated.append(skill.name)
        result[agent] = {"missing": missing, "outdated": outdated}
    return result
