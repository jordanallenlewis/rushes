#!/usr/bin/env python3
"""Do the README and the pages under docs/ say what the code does? Prints every place where they do not.

    uv run python scripts/docs_check.py                 every check on every page (what CI runs)
    uv run python scripts/docs_check.py docs/review.md  the same checks, these pages only
    uv run python scripts/docs_check.py --only link     one kind of check (repeat for more)
    uv run python scripts/docs_check.py --urls          also ask every outside link (needs the network)
    python3 scripts/docs_check.py --only url            outside links alone (nightly)

It reads the pages and asks the code itself, never a second list: the argument parser of the command line, the profile
schema, the base profile, the engine registry, the stage registry, the API description and the files on disk. Nothing
in a page is executed (the tutorial is, by tests/test_docs_tutorials.py).

Design records (docs/design/) and generated lists tell what was planned or decided on a day: there only links count.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import difflib
import functools
import importlib.util
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
import urllib.parse
from collections.abc import Callable, Generator, Iterable, Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from multiprocessing import get_context
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent

# Pages that are held to the code in full. Everything else in PAGES has its links checked.
HELD = ("README.md", "CONTRIBUTING.md", "AGENTS.md", "SECURITY.md", "SUPPORT.md", "docs/", "skills/rushes/", "ui/README.md")
RECORDS = ("docs/design/", "docs/TODO.md", "docs/ROADMAP.md", "ROADMAP.md")
# Texts that are not ours, or that a tool writes when it is needed.
LEFT_OUT = re.compile(
    r"(^|/)(node_modules|vendor|\.venv|_rushes|changelog\.d|tests/fixtures)/|^skills/(?!rushes/|README)|^CHANGELOG\.md$"
)

SHELLS = {"bash", "sh", "zsh", "shell", "console", "shell-session", "powershell", "ps1", "text", ""}
ROOT_DIRS = (
    ".github/",
    "src/",
    "tests/",
    "scripts/",
    "docs/",
    "ui/",
    "desktop/",
    "skills/",
    "components/",
    "examples/",
    "plugins/",
    "site/",
)
FILE_ENDINGS = set(
    "aac ass avi cfg css csv cube db edl exe flac gz html ico jpg js json jsonl log m4a md mjs mkv mov mp3 mp4 msi ndjson "
    "onnx otio otioz pdf png po py sh so srt svelte svg toml ts tsv ttf txt vtt wav webm webp woff2 xml yaml yml zip".split()
)
DENIED = re.compile(r"\b(not an?|there is no|no) (`|[^`]*\(no `)", re.I)  # the page says that there is no such thing
WORDS_OF_CHANGE = re.compile(r"\b(removed|renamed|replaced|formerly|deprecated|no longer|used to be|planned|not built)\b", re.I)


@dataclass(frozen=True)
class Finding:
    page: str
    line: int
    kind: str
    text: str

    def __str__(self) -> str:
        return f"{self.page}:{self.line}: {self.kind}: {self.text}"


@dataclass
class Block:
    line: int  # of the first line inside the fence
    lang: str
    text: str


@dataclass
class Page:
    name: str
    text: str
    blocks: list[Block] = field(default_factory=list)
    prose: list[tuple[int, str]] = field(default_factory=list)  # (line number, line) outside fences and comments

    @property
    def held(self) -> bool:
        return self.name.startswith(HELD) and not self.name.startswith(RECORDS)


_FENCE = re.compile(r"^(\s*(?:>\s*)*(?:[-*]\s+|\d+\.\s+)?)(`{3,}|~{3,})\s*([\w+-]*)[^`]*$")


def parse(name: str, text: str) -> Page:
    """Split a Markdown page into fenced blocks and prose lines; HTML comments show nothing and are left out."""
    text = re.sub(r"<!--.*?-->", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    page = Page(name, text)
    fence = ""
    block: Block | None = None
    indent = 0
    for no, line in enumerate(text.splitlines(), 1):
        m = _FENCE.match(line)
        if block is None and m:
            fence, block, indent = m[2], Block(no + 1, m[3].lower(), ""), len(m[1])
        elif block is not None and line.strip().startswith(fence) and not line.strip().strip(fence[0]):
            page.blocks.append(block)
            block = None
        elif block is not None:
            block.text += (line[indent:] if not line[:indent].strip() else line.lstrip()) + "\n"
        else:
            page.prose.append((no, line))
    if block is not None:
        page.blocks.append(block)
    return page


_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.S)


def spans(page: Page) -> Iterator[tuple[int, str]]:
    """Inline code, also where a paragraph breaks the line inside it."""
    paragraph: list[tuple[int, str]] = []
    for no, line in [*page.prose, (0, "")]:
        if line.strip() and (not paragraph or paragraph[-1][0] == no - 1) and not line.lstrip().startswith("|"):
            paragraph.append((no, line))
            continue
        for group in (paragraph, [(no, line)] if line.lstrip().startswith("|") else []):
            joined = re.sub(r"</?code>", "`", "\n".join(x for _, x in group))
            for m in _CODE.finditer(joined):
                yield group[0][0] + joined.count("\n", 0, m.start()), re.sub(r"\s*\n\s*(?:>\s*)?", " ", m[2]).strip()
        paragraph = [(no, line)] if line.strip() and not line.lstrip().startswith("|") else []


# ---------------------------------------------------------------- links


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading."""
    h = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading.strip().rstrip("#").strip())
    h = re.sub(
        r"<[^>]+>", "", "".join(p if i % 2 else re.sub(r"\*|(?<!\w)_|_(?!\w)", "", p) for i, p in enumerate(h.split("`")))
    ).lower()
    return re.sub(r"[^\w\- ]", "", h).replace(" ", "-")


def anchors(page: Page) -> set[str]:
    seen: dict[str, int] = {}
    out = set(re.findall(r"""(?:id|name)=["']([^"']+)["']""", page.text))
    for _, line in page.prose:
        if m := re.match(r"^\s{0,3}#{1,6}\s+(.*)$", line):
            s = slug(m[1])
            out.add(f"{s}-{seen[s]}" if s in seen else s)
            seen[s] = seen.get(s, 0) + 1
    return out


def links(page: Page) -> Iterator[tuple[int, str]]:
    prose = "\n".join(line for _, line in page.prose)
    numbers = [no for no, _ in page.prose]
    # Code shows a link's text, not a link: blank it, and keep the length so the line numbers stay right.
    prose = _CODE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), prose)
    for m in re.finditer(
        r"""\]\(\s*<([^<>\n]+)>|^[ ]{0,3}\[[^\]]+\]:\s+<([^<>\n]+)>|\]\(\s*<?([^)\s>]+)>?(?:\s+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\s*\)|^[ ]{0,3}\[[^\]]+\]:\s+(\S+)|\b(?i:src|href|srcset)=["']?([^"'\s>]+)["']?""",
        prose,
        re.M,
    ):
        yield numbers[prose.count("\n", 0, m.start())], next(g for g in m.groups() if g)


OWN_FILE = re.compile(
    r"^https://(?:github\.com/[^/]+/rushes/(?:blob|tree)|raw\.githubusercontent\.com/[^/]+/rushes)/main/([^?#]*)(?:\?[^#]*)?(#.*)?$"
)


@functools.lru_cache(maxsize=None)
def _page(root: Path, name: str) -> Page:
    return parse(name, (root / name).read_text("utf-8"))


def check_links(page: Page, root: Path) -> Iterator[Finding]:
    named = {m[1].lower() for _, x in page.prose if (m := re.match(r"^ {0,3}\[([^\]]+)\]:", x))}
    for no, line in page.prose:
        for m in re.finditer(r"(?<!\w)\[(?:[^\[\]]|\[[^\]]*\])*\]\[([^\]]+)\]", _CODE.sub("", line)):
            if m[1].lower() not in named:
                yield Finding(page.name, no, "link", f"[{m[1]}] is not defined on the page")
    for no, target in links(page):
        if m := OWN_FILE.match(target):
            path, anchor, base = m[1], (m[2] or "#")[1:], root
        elif re.match(r"^[a-z][a-z0-9+.-]*:|^//", target):
            continue
        else:
            path, _, anchor = target.partition("#")
            path, base = path.partition("?")[0], (root / page.name).parent
        path, anchor = urllib.parse.unquote(path), urllib.parse.unquote(anchor)
        where = (base / path).resolve() if path else (root / page.name).resolve()
        if not where.exists() or not where.is_relative_to(root):
            yield Finding(page.name, no, "link", f"{target} does not exist")
        elif anchor and anchor != "top" and where.suffix == ".md" and not re.fullmatch(r"L\d+(?:-L?\d+)?", anchor):
            if anchor not in anchors(_page(root, where.relative_to(root).as_posix())):
                yield Finding(page.name, no, "link", f"{target}: no such heading")
        elif anchor and where.is_file() and (lines := re.fullmatch(r"L(\d+)(?:-L?(\d+))?", anchor)):
            first, last = int(lines[1]), int(lines[2] or lines[1])
            if not 1 <= first <= last <= len(where.read_bytes().splitlines()):
                yield Finding(page.name, no, "link", f"{target} points outside the file or runs backwards")


def check_urls(pages: list[Page]) -> Iterator[Finding]:
    """Outside links, asked once each. Only a clear 'gone' counts: a site that is busy or refuses robots proves nothing."""
    import urllib.error
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor

    where: dict[str, tuple[Page, int]] = {}
    for p in pages:
        for no, t in links(p):
            if t.startswith("http") and "example.com" not in t and "shieldcn" not in t:
                where.setdefault(t.partition("#")[0], (p, no))

    def ask(url: str) -> str | None:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (docs link check)"})
            with urllib.request.urlopen(req, timeout=20):
                return None
        except urllib.error.HTTPError as e:
            return f"HTTP {e.code}" if e.code in (404, 410) else None
        except (OSError, ValueError):
            return None

    with ThreadPoolExecutor(12) as pool:
        for url, bad in zip(where, pool.map(ask, where), strict=True):
            if bad:
                yield Finding(where[url][0].name, where[url][1], "url", f"{url}: {bad}")


# ---------------------------------------------------------------- commands


class Refused(Exception):
    pass


def _placeholder(value: str) -> bool:
    """A word the reader replaces: <take>, TAKE, $TOKEN, my-show, N, "..."."""
    return bool(re.search(r"[<>$…]|\.\.\.", value) or re.fullmatch(r"[A-Z][A-Z0-9_:/.-]*", value))


@contextlib.contextmanager
def _reading(mention: bool) -> Generator[None]:
    """argparse that reports instead of exiting and takes placeholders for any value. ``mention``: the text names a
    command without spelling it out, so arguments may be missing."""
    P = argparse.ArgumentParser
    old = P._get_value, P._check_value

    def error(self: argparse.ArgumentParser, message: str) -> None:
        raise Refused(message)

    def get_value(self: argparse.ArgumentParser, action: argparse.Action, value: str) -> object:
        return value if _placeholder(value) else old[0](self, action, value)

    def check_value(self: argparse.ArgumentParser, action: argparse.Action, value: object) -> None:
        if isinstance(action, argparse._SubParsersAction) or not _placeholder(str(value)):  # noqa: SLF001
            old[1](self, action, value)

    quiet = {"print_help": lambda self, file=None: None, "exit": lambda self, status=0, message=None: None}
    with mock.patch.multiple(P, error=error, _get_value=get_value, _check_value=check_value, **quiet):
        yield


def _relax(parser: argparse.ArgumentParser) -> None:
    for a in parser._actions:  # noqa: SLF001
        if isinstance(a, argparse._SubParsersAction):  # noqa: SLF001
            a.required = False
            for child in set(a.choices.values()):
                _relax(child)
        elif not a.option_strings:
            a.required = False
            a.nargs = {None: "?", "+": "*"}.get(a.nargs, a.nargs)  # type: ignore[arg-type]
        else:
            a.required = False
            if a.nargs is None and a.option_strings and not isinstance(a, (argparse._StoreTrueAction, argparse._HelpAction)):  # noqa: SLF001
                a.nargs = "?"  # "`--profile` picks the style": a flag named without its value
    for g in parser._mutually_exclusive_groups:  # noqa: SLF001
        g.required = False


def as_installed() -> argparse.ArgumentParser:
    """The command line as a new install has it. RUSHES_HUB_URL=none (the test suite sets it) hides some of it."""
    from rushes.cli import build_parser

    kept = os.environ.pop("RUSHES_HUB_URL", None)
    try:
        return build_parser()
    finally:
        if kept is not None:
            os.environ["RUSHES_HUB_URL"] = kept


@functools.lru_cache(maxsize=2)
def _parser(mention: bool) -> argparse.ArgumentParser:
    p = as_installed()

    def exact(q: argparse.ArgumentParser) -> None:  # a shortened flag works today and breaks when a second one starts alike
        q.allow_abbrev = False
        for a in q._actions:  # noqa: SLF001
            if isinstance(a, argparse._SubParsersAction):  # noqa: SLF001
                for child in a.choices.values():
                    exact(child)

    exact(p)
    if mention:
        _relax(p)
    return p


def commands(text: str) -> Iterator[tuple[int, str]]:
    """The command lines of a shell block, with continued lines joined and comments left out."""
    start, held = 0, ""
    for i, line in enumerate(text.splitlines()):
        if not held:
            start = i
        held += line.strip().removeprefix("$ ").removeprefix("PS> ")
        if held.endswith("\\") or re.search(r"\s`$", held):  # PowerShell goes on with a backtick
            held = held[:-1] + " "
            continue
        if held and not held.startswith("#"):
            yield start, held
        held = ""


def _variants(command: str) -> Iterator[str]:
    """``--tier draft|full`` is two commands; ``[--json]`` is one that may be left out: shown with it."""
    command = re.sub(r"\s{2,}\(.*$", "", command.replace("\\|", "|"))  # a remark behind the command
    command = re.sub(r"\s\[(?=[-<a-zA-Z.])([^\]=]*)\](?=\s|$)", r" \1", command)
    while m := re.search(r"\s\[(-[^\[\]]*)\]", command):
        command = command[: m.start()] + " " + m[1] + command[m.end() :]
    m = re.search(r"(?<=\s)(--?[\w-]+(?: \| --?[\w-]+)+)(?=\s|$)", command) or re.search(
        r"(?<=[\s=])([\w.:-]+(?:\\?\|[\w.:-]+)+)(?=\s|$)", command
    )
    if not m:
        yield command
        return
    for one in re.split(r"\s*\\?\|\s*", m[1]):
        yield from _variants(command[: m.start()] + one + command[m.end() :])


def words(command: str) -> list[list[str]]:
    """The simple commands of a line, as words: split at pipes and `&&`, comments and redirections left out."""
    lexer = shlex.shlex(re.sub(r"^\(([a-z].*)\)$", r"\1", command.strip()), posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    lexer.commenters = "#"
    out: list[list[str]] = [[]]
    try:
        for w in lexer:
            if set(w) <= set(";&|"):
                out.append([])
            else:
                out[-1].append(w)
    except ValueError:
        return []  # not a command (an open quote): text
    for c in out:
        for i, w in enumerate(c):
            if re.fullmatch(r"\d?>{1,2}|\d?>{1,2}[^<>]+|<", w):
                del c[i:]
                break
    return [c for c in out if c]


def _bare(argv: list[str]) -> list[str]:
    """Without what stands before the program: VAR=x, sudo, `do`, uv run [flags], python -m, the folder it lies in."""
    while argv and (
        re.fullmatch(r"[A-Z_][A-Z0-9_]*=.*", argv[0])
        or argv[0] in ("(", "xargs", "sudo", "time", "nice", "do", "then", "if", "env", "uvx", "exec")
    ):
        argv = argv[1:]
    if argv[:1] == ["--from"]:  # uvx --from <package> <program>
        argv = argv[2:]
    if argv and re.search(r"(^|(bin|scripts)[/\\])rushes(\.exe)?$", argv[0].replace("Scripts", "scripts")):
        argv = ["rushes", *argv[1:]]
    if argv[:2] == ["uv", "run"]:
        argv = argv[2:]
        while argv and argv[0].startswith("-"):
            argv = argv[2:] if argv[0] in ("--extra", "--group", "--only-group", "--with") else argv[1:]
    if re.fullmatch(r"(py|python3?|\S*/python3?)", argv[0] if argv else "") and argv[1:2] == ["-m"]:
        argv = argv[2:]
        if argv and argv[0] != "rushes":
            argv = ["-m", *argv]
    return argv


@functools.lru_cache(maxsize=1)
def _known() -> tuple[set[str], set[str], dict]:
    """Profile keys, sections, and the base profile's values."""
    from rushes import profiles, schema

    keys = profiles.known_keys()
    props = schema.json_schema()["properties"]
    for sec, spec in props.items():
        for k, v in (spec.get("properties") or {}).items():
            keys.add(f"{sec}.{k}")
            keys |= {f"{sec}.{k}.{c}" for c in (v.get("properties") or {})}
    return keys, set(props), tomllib.loads((ROOT / "src/rushes/data/profiles/base.toml").read_text("utf-8"))


@functools.lru_cache(maxsize=1)
def _base() -> tuple[Any, set[str]]:
    from rushes import profiles

    base = profiles.load("base")
    return base, set(profiles.validate(base))


# What a page may show and base cannot hold: a plugin or a file of the reader's own.
READERS_OWN = re.compile(r"plugins\.allow|not found|does not exist|no such|not installed|not on this computer|no profile named")


@functools.lru_cache(maxsize=1)
def _profile_names() -> set[str]:
    from rushes import profiles

    return {name for name, _, _ in profiles.list_profiles()}


def _scalar(text: str) -> object:
    try:
        return tomllib.loads(f"v = {text}")["v"]
    except tomllib.TOMLDecodeError:
        return text


@functools.lru_cache(maxsize=None)
def _refused_values(pairs: tuple[str, ...]) -> str | None:
    """What the profile loader says about these ``--set`` values, taken together."""
    from rushes import profiles

    def is_form(value: str) -> bool:  # a form, a range or a choice, not a value
        return "#RRGGBB" in value or _placeholder(value.strip("\"'")) or bool(re.search(r"\bor\b", value))

    pairs = tuple(p for p in pairs if not is_form(p.partition("=")[2]))
    for key, _, value in (p.partition("=") for p in pairs):
        if bad := _unknown_name(key, _scalar(value)):
            return bad
    try:
        if any(p.startswith(k + ".") for p in pairs for k in profiles._DICT_KEYS):
            profile = profiles.load("base", overrides=list(pairs), validate_it=False)
        else:  # the same without reading every file again
            profile = copy.copy(_base()[0])
            profile.values = profile.values | {k: _scalar(v) for k, _, v in (p.partition("=") for p in pairs)}
        errors = profiles.validate(profile)
    except profiles.ProfileError as e:
        errors = [str(e)]
    return next((e for e in errors if e not in _base()[1] and not READERS_OWN.search(e)), None)


def _unknown_name(key: str, value: object) -> str | None:
    """Values the schema takes as any text and a run refuses or ignores: the names of checks and of engines."""
    if key == "qa.warn_only" and isinstance(value, list):
        return next((f"no check is called {g}" for g in value if not re.search(rf"\b{g}\b", _qa_text())), None)
    family, _, last = key.partition(".")
    if last == "engine" and family in _engines() and isinstance(value, str):
        name = value.rpartition("/")[2]
        if name not in _engines()[family] | {"auto", "none"} and f"{family}/{name}" not in _code_text():
            return f"no {family} engine is called {value}"
    return None


@functools.lru_cache(maxsize=1)
def _history() -> str:
    return _code_text() + (ROOT / "CHANGELOG.md").read_text("utf-8")


def _told_as_gone(name: str, line: str) -> bool:
    """The line says that this was removed, renamed or is only planned, and it is no slip of the pen: a name that was
    there once is in the changelog or the code, a planned one is told as planned."""
    said = WORDS_OF_CHANGE.search(line)
    return bool(said) and (said[0].lower() in ("planned", "not built") or name in _history())


@functools.lru_cache(maxsize=1)
def _qa_text() -> str:
    return "".join(f.read_text("utf-8") for f in sorted((ROOT / "src/rushes").rglob("*.py")))


def wrong_setting(key: str, value: str | None = None) -> str | None:
    """Why this key, or this value (as TOML text) of it, is no setting of a profile."""
    keys, _, _ = _known()
    if key not in keys and not _inside_table(key):
        near = difflib.get_close_matches(key, sorted(keys), n=1)
        return f"{key} is no profile key" + (f"; did you mean {near[0]}?" if near else "")
    return None if value is None else _refused_values((f"{key}={value}",))


def _inside_table(key: str) -> bool:
    """`graphics.type.entrance`, `generate.providers.<id>.model`: names inside a setting that is a table."""
    from rushes import schema

    parts = key.split(".")
    spec = schema.json_schema()["properties"].get(parts[0], {})
    for i, part in enumerate(parts[1:], 1):
        inside = spec.get("properties")
        if inside and part in inside:
            spec = inside[part]
        elif (
            i > 1
            and "object" in spec.get("type", "")
            and spec.get("additionalProperties") is not False
            and not (inside and part not in inside)
        ):
            return True
        else:
            return False
    return True


def check_rushes(argv: list[str], mention: bool, page: Page) -> str | None:
    """Why ``rushes <argv>`` would be refused, or None."""
    from rushes.contract import RushesError

    if argv[0] == "...":  # "rushes ... --json": any command
        return None
    form = "..." in argv or "…" in argv
    argv = [a for a in argv if a not in ("...", "…")]
    if argv == ["--version"]:
        return None
    if argv[-1] in ("--help", "-h"):  # what stands before it is a command, not a whole one
        argv, mention = argv[:-1], True
        if not argv:
            return None
    try:
        with _reading(mention), contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            ns = _parser(mention).parse_args(argv)
    except (Refused, RushesError) as e:  # RushesError: after a --json command in the same process
        return str(e)
    except (SystemExit, TypeError, ValueError, KeyError, AttributeError) as e:
        return f"{type(e).__name__}: {e}"
    pairs = getattr(ns, "set", None) or []
    if isinstance(pairs, list):
        real = tuple(p for p in map(str, pairs) if "=" in p and not _placeholder(p.partition("=")[0]))
        if bad := next(filter(None, (wrong_setting(p.partition("=")[0]) for p in real)), None) or _refused_values(real):
            return bad
    if not form and (bad := _unknown_value(ns, page)):
        return bad
    name = getattr(ns, "profile", None)
    if isinstance(name, str) and not _placeholder(name) and name not in _profile_names() and not _own_profile(name, page):
        return f"no profile is called {name}, and the page does not make one"
    return None


def _unknown_value(ns: argparse.Namespace, page: Page) -> str | None:
    """Names the parser takes as any text and the command then refuses: stages, models, parts."""
    from rushes import deps, models
    from rushes.pipeline import STAGE_NAMES

    command, action, name = (getattr(ns, k, None) for k in ("cmd", "action", "id"))
    asked: list[tuple[str, object, Iterable[str]]] = []
    if command == "run":
        asked = [("stage", v, STAGE_NAMES) for v in (*(ns.only or []), ns.from_, ns.to)]
    elif command == "models" and action in ("fetch", "path"):
        asked = [("model", name, [m["id"] for m in models.load()])]
    elif command == "deps" and action in ("check", "bump"):
        asked = [("part", name, [c["id"] for c in deps.load()])]
    elif command == "profile" and action == "explain":
        keys, sections, _ = _known()
        asked = [("setting or section", v, [*keys, *sections]) for v in ns.keys or []]
    if command == "profile" and action in ("show", "explain", "diff", "validate", "new"):
        given = [ns.extends] if action == "new" else [ns.name, *([ns.other] if action == "diff" else [])]
        asked += [("profile", v, _profile_names()) for v in given if v and not _own_profile(v, page)]
    for kind, v, known in asked:
        if isinstance(v, str) and not _placeholder(v) and v not in known:
            return f"no {kind} is called {v}"
    return None


def _own_profile(name: str, page: Page) -> bool:
    """A profile the page itself makes or describes as the reader's."""
    if name.startswith(("my-", "hub:")) or name.endswith(".toml"):
        return True
    return bool(re.search(rf"profile new {re.escape(name)}\b|\b{re.escape(name)}\.(rushes-profile\.)?toml", page.text))


@functools.lru_cache(maxsize=1)
def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))


def check_extras(text: str) -> Iterator[str]:
    for m in re.finditer(
        r"(?:install|exec|\b(?:the|needs|with|extra)) [\"'`]?rushes\[([\w,\s-]+)\]|^rushes\[([\w,\s-]+)\]$", text
    ):
        for extra in re.split(r"\s*,\s*", (m[1] or m[2]).strip()):
            if extra not in _pyproject()["project"]["optional-dependencies"]:
                yield f"rushes[{extra}]: no such extra"


def check_program(argv: list[str]) -> str | None:
    """Our own scripts, modules, npm scripts and dependency groups; other people's programs are theirs."""
    if not argv:
        return None
    if argv[0] == "-m" and len(argv) > 1 and argv[1].startswith("rushes"):
        spec = importlib.util.find_spec(argv[1])
        return None if spec else f"python -m {argv[1]}: no such module"
    if argv[:2] == ["uv", "sync"]:
        for flag, value in zip(argv, argv[1:], strict=False):
            table = _pyproject()["project"]["optional-dependencies"] if flag == "--extra" else _pyproject()["dependency-groups"]
            if flag in ("--extra", "--group") and value not in table:
                return f"uv sync {flag} {value}: no such {flag[2:]}"
        return None
    if argv[:2] == ["npm", "run"] and len(argv) > 2:
        scripts = [json.loads((ROOT / d / "package.json").read_text("utf-8")).get("scripts", {}) for d in ("ui", "desktop")]
        return None if any(argv[2] in x for x in scripts) else f"npm run {argv[2]}: no such script"
    script = next((a for a in argv[:2] if re.match(r"^(\./)?scripts/", a)), None)
    if script:
        path = ROOT / script.removeprefix("./")
        if not path.is_file():
            return f"{script} does not exist"
        code = path.read_text("utf-8")
        for a in argv[argv.index(script) + 1 :]:
            flag = a.partition("=")[0]
            if a == "--":
                break
            if flag.startswith("--") and flag not in code:
                return f"{script} has no {flag}"
    return None


@functools.lru_cache(maxsize=1)
def _command_names() -> set[str]:
    return set(next(a for a in _parser(False)._actions if isinstance(a, argparse._SubParsersAction)).choices)


def check_copies(page: Page, root: Path) -> Iterator[Finding]:
    """The site's Copy button copies a whole block."""
    for block in page.blocks:
        if "rushes" not in block.text:
            continue
        previews = actions = 0
        for _, line in commands(block.text):
            for args in map(_bare, words(line)):
                if args[:1] != ["rushes"] or "--help" in args or "-h" in args:
                    continue
                if "--dry-run" in args:
                    previews += 1
                elif (
                    args[1:2] == ["publish"]
                    or args[1:3] in (["profile", "publish"], ["project", "delete"], ["cache", "gc"])
                    or (args[1:3] == ["project", "trash"] and "--empty" in args)
                    or (args[1:2] == ["worker"] and ("--clear" in args or "--remove" in args))
                ):
                    actions += 1
        if actions and actions + previews > 1:
            yield Finding(page.name, block.line, "block", "Put each preview, upload or deletion in its own code block.")


def check_commands(page: Page, root: Path) -> Iterator[Finding]:
    if not page.held:
        return
    lines = dict(page.prose)
    found: list[tuple[int, str, bool, str]] = []
    for b in page.blocks:
        if b.lang in SHELLS:
            found += [(b.line + i, c, False, b.lang) for i, c in commands(b.text)]
    for no, code in spans(page):
        found.append((no, code, True, ""))
    for no, line, mention, lang in found:
        for bad in check_extras(line):
            if not DENIED.search(lines.get(no, "")):
                yield Finding(page.name, no, "command", bad)
        if not re.search(r"\brushes\b|scripts/|uv sync|npm run", line):
            continue
        for command in _variants(line):
            inner = [w for part in re.findall(r"\$\((rushes [^()]+)\)", command) for w in words(part)]
            for argv in map(_bare, words(command) + inner):
                if argv[:1] == ["rushes"] and len(argv) > 1:
                    # Prose like "rushes a file" in a text block is no command: the second word decides.
                    if not re.match(r"^([a-z-]+|--version|--help|\.\.\.)$", argv[1]):
                        continue
                    if lang == "text" and argv[1] not in _command_names():  # "rushes found 3 clips" is output
                        continue
                    bad = check_rushes(argv[1:], mention, page)
                else:
                    bad = check_program(argv)
                if bad:
                    yield Finding(page.name, no, "command", f"`{line}`: {bad}")
                    break


def check_flags(page: Page, root: Path) -> Iterator[Finding]:
    """A flag named alone (`--from`) has to exist in some command of ours, or in a program the page runs."""
    if not page.held:
        return
    lines = dict(page.prose)
    for no, code in spans(page):
        if (
            (m := re.match(r"^(--[a-z][a-z0-9-]+)(?=$|[ =])", code))
            and m[1] not in _all_flags()
            and not DENIED.search(lines.get(no, ""))
        ):
            yield Finding(page.name, no, "flag", f"`{m[1]}` is no option of any command")


# Options of programs that are not ours, named alone in a page that says whose they are.
FOREIGN_FLAGS = {
    "--force-with-lease",
    "--include-deps",
    "--force-reinstall",
    "--gpus",
    "--user",
    "--mcp-host",
    "--sleep-idle-seconds",
}


FOREIGN_REQUESTS = {"/props"}  # the local model server's
FOREIGN_PATHS = {"docs/AUTHENTICATION.md"}  # in the repository of the program the page is about


@functools.lru_cache(maxsize=1)
def _all_flags() -> set[str]:
    out = set(FOREIGN_FLAGS)

    def walk(p: argparse.ArgumentParser) -> None:
        for a in p._actions:  # noqa: SLF001
            out.update(a.option_strings)
            if isinstance(a, argparse._SubParsersAction):  # noqa: SLF001
                for c in a.choices.values():
                    walk(c)

    walk(_parser(False))
    for folder, pattern in (("scripts", "*.*"), ("src/rushes", "*.py"), ("plugins", "*.py")):
        for f in (ROOT / folder).rglob(pattern):
            if f.suffix in (".py", ".sh", ".mjs"):
                out.update(re.findall(r"""["'\s(|](--[a-z][a-z0-9-]+)""", f.read_text("utf-8", "replace")))
    return out


# ---------------------------------------------------------------- settings


def _is_key(code: str) -> re.Match | None:
    code = re.sub(r"^\[([a-z_.]+)\] ([a-z_]+)", r"\1.\2", code)  # `[cut] max_pause = 1`
    return re.match(r"^\[?([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+)\]?(?:\s*=\s*(.+))?$", code)


def check_settings(page: Page, root: Path) -> Iterator[Finding]:
    """`section.key` in prose, and its value when one is given; TOML blocks that show a profile or a brand file."""
    if not page.held:
        return
    keys, sections, _ = _known()
    lines = dict(page.prose)
    for no, code in spans(page):
        m = _is_key(code)
        if not m:
            continue
        key, value = m[1], m[2]
        first = key.partition(".")[0]
        if first not in sections:
            near = difflib.get_close_matches(first, sorted(sections), n=1, cutoff=0.8)
            if near and not _is_code(key) and not _is_data(key, "") and f"{near[0]}.{key.partition('.')[2]}" in keys:
                yield Finding(page.name, no, "setting", f"`{code}`: there is no section {first}; did you mean {near[0]}?")
            continue
        if (
            key.rsplit(".", 1)[1] in FILE_ENDINGS
            or key.partition(".")[0] == "brand"
            or any(k.startswith(key + ".") for k in keys)
        ):
            continue
        bad = wrong_setting(key, value)
        if bad and (key in keys or not (_is_code(key) or _is_data(key, " ".join(lines.get(no + i, "") for i in range(-3, 4))))):
            if not _told_as_gone(key, lines.get(no, "")):
                yield Finding(page.name, no, "setting", f"`{code}`: {bad}")
    for b in page.blocks:
        if b.lang == "toml":
            for bad in _wrong_toml(re.sub(r"(?m)(=\s*)<[^>\n]*>", r'\1"<value>"', b.text)):
                yield Finding(page.name, b.line, "block", bad)


# Tables of files that are no profile: a corpus for `rushes eval`, another program's settings, the source of a template.
OTHER_TABLES = {"project", "tool", "clip", "mcp_servers", "attribution"}


def _wrong_toml(text: str) -> Iterator[str]:
    from rushes import profiles, schema

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        yield f"this TOML does not parse: {e}"
        return
    if isinstance(data.get("brand"), dict):  # a brand file
        yield from (f"brand.{k} is no key of a brand file" for k in data["brand"] if k not in schema.BRAND)
        return
    if isinstance(data.get("share"), dict) or not data or set(data) & OTHER_TABLES:  # a shared style; another file
        return
    if unknown := sorted(set(data) - _known()[1]):
        yield from (f"{k} is no section of a profile" for k in unknown)
        return
    keys = [k for k in profiles.flatten({k: v for k, v in data.items() if k != "extends"}) if k not in _known()[0]]
    yield from (f"{k} is no profile key" for k in keys if not _inside_table(k))
    yield from filter(None, (_unknown_name(k, v) for k, v in profiles.flatten(data).items() if "plugins" not in data))
    if any("<" in str(v) for v in profiles.flatten(data).values()):
        return
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "shown.toml"
        f.write_text(text if "extends" in data else 'extends = "base"\n' + text, "utf-8")
        try:
            errors = profiles.validate(profiles.load(str(f), validate_it=False))
        except profiles.ProfileError as e:
            errors = [str(e)]
    yield from (e for e in errors if e not in _base()[1] and not READERS_OWN.search(e) and "extends" not in e)


@functools.lru_cache(maxsize=None)
def _is_code(dotted: str) -> bool:
    """`rushes.llm.ask_json`, `cut.keep_ranges`, `picture.refine`: a module of ours, or a name in one."""
    if _python_name(dotted if dotted.startswith("rushes.") else f"rushes.{dotted}"):
        return True
    return any(
        _python_name(f"rushes.{sub}.{dotted}") for sub in ("stages", "engines", "audio", "thumbs", "generate", "serve", "render")
    )


def _is_data(dotted: str, around: str) -> bool:
    """A field of a file a run writes, where the page speaks of that file, or a name the code writes with its dots."""
    if f'"{dotted}"' in _code_text():
        return True
    return ".json" in around and all(f'"{part}"' in _code_text() for part in dotted.split(".")[1:])


_QUOTE = re.compile(r"^\s*(?:>\s?)+")
_DEFAULT_COLUMN = re.compile(r"(?:the |built-in |our )?defaults?(?: values?)?(?: in base| \((?P<of>[^)]*)\))?")


def _default_of(heading: str) -> str | None:
    """The built-in style whose values a column states; None for a column of something else."""
    m = _DEFAULT_COLUMN.fullmatch(heading.strip("*_` ").lower())
    of = ((m["of"] or "base") if m else "").strip("` ")
    if re.fullmatch(r"(?:the )?base(?: (?:profile|style))?|s|ms|sec|seconds|milliseconds|db|px|%", of):
        return "base"
    return of if of in _styles() else None


@functools.lru_cache(maxsize=None)
def _as_written(style: str) -> dict:
    """What the files of a style say, its parents first: "platform", where a run then works with -14."""
    from rushes import profiles

    own = profiles.flatten(tomllib.loads((profiles.BUILTIN / f"{style}.toml").read_text("utf-8")))
    return (_as_written(own["extends"]) if "extends" in own else {}) | own


# A cell that says one number, however it is dressed: `5`, 5 s, ~5, up to 5 seconds between words. No second number.
_NUMBER_CELL = re.compile(
    r"(?P<about>(?:about|around|roughly|nearly|approx\.|ca\.|~|≈)\s*)?(?:(?:up to|at most|at least) )?`?(?P<number>-?\d+(?:\.\d+)?)`?"
    r"\+?(?:\s*(?P<unit>[A-Za-z%/][A-Za-z%/]*)(?: [A-Za-z ]+)?)?(?: \([A-Za-z ]+\))?\.?",
    re.I,
)


def _rounds_to(said: str, unit: str, value: object) -> bool:
    """ "about 1 s" and "about 1000 ms" are true for 0.9: the value, rounded as the page rounds it."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    whole, _, part = said.partition(".")
    step = 10.0 ** (-len(part) if part else len(whole) - len(whole.rstrip("0")) if whole.strip("-0") else 0)
    scales = {float(form) / float(said) for form in _forms("", said, unit)} if float(said) else {1.0}
    return any(
        math.isclose(round(value / k / step) * step, float(said), abs_tol=1e-9)
        and abs(value / k - float(said)) <= 0.2 * abs(value / k)  # 60 is not "about 100"
        for k in scales
    )


def check_defaults(page: Page, root: Path) -> Iterator[Finding]:
    """Tables with a Key and a Default column state what the base profile holds."""
    if not page.held:
        return
    from rushes import profiles

    _, sections, base = _known()
    held = profiles.flatten(base)
    cols: list[str] = []
    for no, line in page.prose:
        line = _QUOTE.sub("", line)
        if not line.lstrip().startswith("|"):
            cols = []
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if not cols:
            cols = [c.lower() for c in cells]
            continue
        if set(line) <= set("|-: "):
            continue
        for at in (i for i, c in enumerate(cols) if 0 < i < len(cells) and _default_of(c)):
            names, stated = re.findall(r"`([^`]+)`", cells[0]), re.findall(r"`([^`]+)`", cells[at])
            if names and names[0].startswith("--"):
                real = _option_defaults().get(names[0].split()[0].partition("=")[0])
                said = stated[0] if stated else cells[at]
                if real and re.fullmatch(r"[\w.:-]+", said) and said not in real:
                    yield Finding(page.name, no, "default", f"{names[0]} is {' or '.join(sorted(real))}, the page says {said}")
                continue
            prefix = ""
            for i, key in enumerate(names):
                sec = key.partition(".")[0]
                if "." not in key and prefix:
                    key = f"{prefix}.{key}"
                prefix = key.rpartition(".")[0]
                if sec not in sections and prefix.partition(".")[0] not in sections:
                    continue
                if key.endswith("*"):
                    if not any(k.startswith(key[:-1]) for k in _known()[0]):
                        yield Finding(page.name, no, "setting", f"no profile key starts with {key[:-1]}")
                    continue
                if bad := wrong_setting(key):
                    yield Finding(page.name, no, "setting", bad)
                    continue
                style = _default_of(cols[at]) or "base"
                flat = held if style == "base" else _as_written(style)
                if key not in flat or not cells[at] or "](" in cells[at]:
                    continue
                if number := _NUMBER_CELL.fullmatch(cells[at].replace("**", "")):  # "about 5 s"
                    said = number["number"]
                    value = _styles()[style][key] if flat[key] == "platform" else flat[key]  # a number the platform sets
                    same = any(_same(f, value) for f in _forms(key, said, number["unit"] or "")) or (
                        bool(number["about"]) and _rounds_to(said, number["unit"] or "", value)
                    )
                elif not stated and "," not in cells[at] and not re.fullmatch(r"[\w.-]+", cells[at]):
                    continue  # told in words
                else:
                    said = stated[i] if len(stated) == len(names) else ", ".join(stated) or cells[at]
                    same = _same(said, flat[key])
                if not same:
                    yield Finding(
                        page.name, no, "default", f"{key} is {json.dumps(flat[key], ensure_ascii=False)}, the page says {said}"
                    )


@functools.lru_cache(maxsize=1)
def _option_defaults() -> dict[str, set[str]]:
    """Every option of every command with the defaults it has there."""
    out: dict[str, set[str]] = {}

    def walk(p: argparse.ArgumentParser) -> None:
        for a in p._actions:
            if isinstance(a, argparse._SubParsersAction):
                for c in a.choices.values():
                    walk(c)
            elif a.default is not None and a.default is not False and a.default not in ([], argparse.SUPPRESS):
                for o in a.option_strings:
                    out.setdefault(o, set()).add(str(a.default))

    walk(_parser(False))
    return out


_VALUE = (
    r"(?:`(?P<text>[^`\n]+)`|(?P<said>-?\d+(?:\.\d+)?|true|false|on|off))(?!\w|\.\d| (?:and|to) `?-?\d| LUFS /)"
    r"(?P<unit>\s*(?:ms|milliseconds?|min|minutes?|%)(?!\w))?"
)
_KEY = r"`(?P<key>[a-z_]+\.[a-z0-9_.]+)`(?:\*\*)?"
_NEAR = r"(?:(?!`|\||\.\s).){0,160}?"  # in the same sentence
_STATED = tuple(
    re.compile(p, re.S)
    for p in (
        rf"{_KEY}{_NEAR}\((?:the\s+)?[Dd]efault(?:\s+is|:)?\s+{_VALUE}",  # `key` ... (default 5)
        rf"{_KEY}(?:[^`|]{{0,160}}?\.\s+The|{_NEAR}(?:\bthe|[,;(]))\s*default\s+is\s+{_VALUE}",  # `key` ... The default is 5
        rf"{_KEY}\s+is\s+{_VALUE}(?:\s+[a-z]+)?\s+by\s+default",  # `key` is 5 seconds by default
        rf"{_KEY}\s+defaults\s+to\s+{_VALUE}",
        rf"{_KEY}\s*(?:=|,|is)\s*{_VALUE}(?:\s+[a-z]+)?\s+(?:by\s+default|\(default\))",
        rf"{_KEY}\s+\({_VALUE}(?:\s+[a-z]+)?\s+by\s+default",
        rf"\b[Bb]y\s+default,?\s+{_KEY}\s+is\s+{_VALUE}",
        rf"\bdefault\s+(?:of|for)\s+{_KEY}\s+is\s+{_VALUE}",
    )
)
_UNITS = {"ms": 0.001, "msec": 0.001, "millisecond": 0.001, "min": 60, "minute": 60, "%": 0.01}


def _forms(key: str, said: str, unit: str) -> set[str]:
    """The number as told, or in the unit the profile keeps it in: 900 ms is 0.9 (but 900 for `fade_ms`), 60 % is 0.6 or 60."""
    if m := re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*([a-zA-Z%]+)", said):  # `0.9 s`, in one piece; `384k` stays as it is
        return {said} | _forms(key, m[1], m[2])
    if not unit or not re.fullmatch(r"-?[\d.]+", said):
        return {said}
    unit = unit.removesuffix("s") if unit != "ms" else unit
    if unit not in _UNITS or (_UNITS[unit] == 0.001 and key.endswith("_ms")):
        return {said}
    return {str(round(float(said) * _UNITS[unit], 6))} | ({said} if unit == "%" else set())


@functools.lru_cache(maxsize=1)
def _styles() -> dict[str, dict]:
    from rushes import profiles

    return {f.stem: profiles.load(str(f)).values for f in sorted(profiles.BUILTIN.glob("*.toml"))}


def check_told_defaults(page: Page, root: Path) -> Iterator[Finding]:
    """`cut.max_pause` ... The default is 0.9: a value told in a sentence is the one of base, or of a built-in style that
    the paragraph names."""
    if not page.held:
        return
    # In a table the sentence stands in the cell after the key: | `cut.max_pause` | the longest wait (default 0.9) |
    lines = [_QUOTE.sub("", line) for _, line in page.prose]
    text = "\n".join(re.sub(r"(?<!\\)\|", " ", x) + "|" if x.lstrip().startswith("|") else x for x in lines)
    for pattern in _STATED:
        for m in pattern.finditer(text):
            key, said = m["key"], m["said"] or m["text"]
            if _styles()["base"].get(key) is None or "\n\n" in m[0] or _placeholder(said):
                continue
            around = text[text.rfind("\n\n", 0, m.start()) + 1 : (text.find("\n\n", m.end()) + 1 or len(text) + 1) - 1]
            held = [
                v.get(key) for name, v in _styles().items() if name == "base" or re.search(rf"(?<![\w-]){name}(?![\w-])", around)
            ]
            if key == "moves.close_up" and m["said"] in ("on", "off"):
                held = [v != 1 for v in held]  # a scale: 1 is off
            if m["said"] in ("on", "off"):  # in words: "auto" is on, "off" and none are off
                held = [v if isinstance(v, bool) or v == said else v not in ("off", "none", "", 0, None) for v in held]
            if not any(_same(form, v) for form in _forms(key, said, (m["unit"] or "").strip()) for v in held):
                no = page.prose[text.count("\n", 0, m.start())][0]
                yield Finding(
                    page.name, no, "default", f"{key} is {json.dumps(_styles()['base'].get(key))}, the page says {said}"
                )


def _same(said: str, value: object) -> bool:
    shown = _scalar(said)
    if isinstance(shown, bool) or isinstance(value, bool):
        return shown is value or said == str(value).lower() or (said in ("on", "off") and value is (said == "on"))
    if isinstance(shown, (int, float)) and isinstance(value, (int, float)):
        return float(shown) == float(value)
    if value in ("", [], {}):
        return shown == value or said.lower() in ("empty", "none", "unset", "not set")
    if isinstance(value, list) and not isinstance(shown, list):  # a list told in words: some of what is in it
        named = [x.strip().removeprefix("and ").strip() for x in said.split(",")]
        return all(x in [str(v) for v in value] for x in named if x)
    return shown == value


# ---------------------------------------------------------------- names: files, variables, requests, engines, stages


@functools.lru_cache(maxsize=1)
def _code_text() -> str:
    out = []
    for folder in ("src", "scripts", "ui/src", "desktop", "plugins", "tests", ".github", "ui/tests"):
        for f in (ROOT / folder).rglob("*"):
            if f.name.startswith("test_docs_"):
                continue  # made-up names
            if f.suffix in (".py", ".sh", ".ts", ".svelte", ".rs", ".js", ".mjs", ".yml", ".toml") and not LEFT_OUT.search(
                f.as_posix()
            ):
                out.append(f.read_text("utf-8", "replace"))
    out += [f.read_text("utf-8") for f in (ROOT / "Dockerfile", ROOT / "hatch_build.py", *(ROOT / "ui").glob("*.ts"))]
    return "\n".join(out)


def check_names(page: Page, root: Path) -> Iterator[Finding]:
    if not page.held:
        return
    code = [(no, c) for no, c in spans(page)]
    everything = code + [(b.line + i, x) for b in page.blocks for i, x in enumerate(b.text.splitlines())]
    for no, c in everything:
        for var in re.findall(r"\bRUSHES_[A-Z0-9_]+\b", c):
            if not (re.search(rf"\b{var}\b", _code_text()) or (var.endswith("_") and var in _code_text())):
                yield Finding(page.name, no, "name", f"{var}: nothing reads this variable")
    lines = dict(page.prose)
    for no, c in code:
        if (m := re.fullmatch(r"rushes\.[a-z_-]+/\d+", c)) and not _schema_id(c) and "change to an" not in lines.get(no - 1, ""):
            yield Finding(page.name, no, "name", f"{c}: the code writes no such schema")
        if re.fullmatch(r"/api/[\w/{}.-]+", c) and not any(_request(x, c) for x in ("GET", "POST", "PUT", "PATCH", "DELETE")):
            yield Finding(page.name, no, "name", f"{c}: the API has no such address")
        if re.fullmatch(r"(?!my_)[a-z][a-z0-9]*(_[a-z0-9]+)+", c) and not _in_code(c):
            yield Finding(page.name, no, "name", f"{c}: the code has no such name")
        if (m := re.fullmatch(r"(?:.*/)?(?:work|out)/([\w./{}*<>-]+)", c)) and "my-" not in c and not _run_file(m[1]):
            yield Finding(page.name, no, "path", f"{c}: no step writes a file of this name")
        if m := re.match(r"^(?:\./)?((?:" + "|".join(ROOT_DIRS) + r")[\w./{},*<>@+-]*)(?::(\w+))?$", c):
            if (
                (m[2] or "").isdigit()
                and (root / m[1]).is_file()
                and int(m[2]) > len((root / m[1]).read_text("utf-8").splitlines())
            ):
                yield Finding(page.name, no, "path", f"{c}: the file is shorter")
            if (
                not _on_disk(root, m[1])
                and not _on_disk((root / page.name).parent, m[1])
                and "_rushes/" not in c
                and m[1] not in FOREIGN_PATHS
                and not _told_as_gone(m[1], lines.get(no, ""))
            ):
                yield Finding(page.name, no, "path", f"{m[1]} does not exist")
        if (
            (m := re.match(r"^(rushes(?:\.\w+)+)(\(.*\))?$", c))
            and m[1] != "rushes.cloud"
            and m[1] not in _known()[0]
            and not _python_name(m[1])
        ):
            yield Finding(page.name, no, "name", f"{m[1]}: no such module or name")
        if (
            (m := re.match(r"^(GET|POST|PUT|PATCH|DELETE)\s+(/[^\s`]*)", c))
            and m[2] not in FOREIGN_REQUESTS
            and not _request(m[1], m[2])
        ):
            yield Finding(page.name, no, "name", f"{m[1]} {m[2]}: the API has no such request")
        if (m := re.match(r"^([a-z]+)/([a-z][a-z0-9-]*)$", c)) and m[1] in _engines() and m[2] not in _engines()[m[1]]:
            if "plugin" not in lines.get(no, "").lower() and c not in _code_text():
                yield Finding(page.name, no, "name", f"{c}: no engine of that name")
    for b in page.blocks:
        for i, x in enumerate(b.text.splitlines()):
            for m in re.finditer(r"(?:\b(GET|POST|PUT|PATCH|DELETE) )?(?:https?://[^/\s]+)?(/api/[\w/{}.<>-]+)", x):
                if not any(_request(v, m[2]) for v in ([m[1]] if m[1] else ("GET", "POST", "PUT", "PATCH", "DELETE"))):
                    yield Finding(page.name, b.line + i, "name", f"{m[0]}: the API has no such request")
        for m in re.finditer(r"\"(rushes\.[a-z_-]+/\d+)\"", b.text) if b.lang == "json" else ():
            if not _schema_id(m[1]):
                yield Finding(page.name, b.line, "name", f"{m[1]}: the code writes no such schema")
        if b.lang == "json":
            for bad in _wrong_record(b.text):
                yield Finding(page.name, b.line, "block", bad)
        if b.lang == "json" and b.text.lstrip()[:1] in "[{" and not re.search(r"\.\.\.|…|//|<[a-z ]+>", b.text):
            try:
                for part in [b.text] if not _json_lines(b.text) else b.text.splitlines():
                    if part.strip():
                        json.loads(part)
            except json.JSONDecodeError as e:
                yield Finding(page.name, b.line, "block", f"this JSON does not parse: {e}")


@functools.lru_cache(maxsize=None)
def _in_code(name: str) -> bool:
    """A name the code or a description of the API has; `platform_shorts` is made from `platform_{name}`."""
    texts = [_code_text(), *((ROOT / "docs/reference" / f).read_text("utf-8") for f in ("serve-api.yaml", "hub-api.yaml"))]
    return (
        name.startswith("npm_config_")
        or name.startswith("platform_")
        and _has_platform(name[9:])
        or any(re.search(rf"\b{name}\b", t) for t in texts)
    )


def _has_platform(name: str) -> bool:
    return any((ROOT / "src/rushes/data/profiles/platforms").glob(f"*{name}*.toml"))


def _run_file(name: str) -> bool:
    """`thumbnail_1.jpg`, `brief_N.json`, `<key>.mkv`: the part of the name that does not change is in the code."""
    last = [p for p in name.split("/") if p][-1]
    if last.startswith("local-"):  # a provider's folder: its id with "-" for ":"
        last = last.replace("-", ":", 1)
    fixed = [p for p in re.split(r"<[^>]*>|\{[^}]*\}|\*|\d+|(?<=_)[NM](?=\.)", last) if len(p) > 2]
    return all(p in _code_text() for p in fixed)


@functools.lru_cache(maxsize=None)
def _schema_id(name: str) -> bool:
    if any(f'"{name}"' in f.read_text("utf-8") for d in ("src", "scripts") for f in (ROOT / d).rglob("*.py")):
        return True
    kind, _, version = name.removeprefix("rushes.").partition("/")
    for f in (ROOT / "src/rushes/data/schema").rglob("*.json"):
        if re.search(rf'"{re.escape(name)}"|"rushes\\?\.{re.escape(kind)}/[^"]*{version}', f.read_text("utf-8")):
            return True
    return False


def _wrong_record(text: str) -> Iterator[str]:
    """A shown edits.json or feedback.json is one the code takes."""
    import jsonschema

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return
    files = {"rushes.edits/2": "edits", "rushes.feedback/1": "feedback"}
    kind = files.get(data.get("schema")) if isinstance(data, dict) else None
    if isinstance(data, dict) and data and "schema" not in data and set(data) <= {"keep", "cut", "chapters", "cards", "captions"}:
        kind, data = "edits", {"schema": "rushes.edits/2", **data}  # shown without its first line
    if kind:
        schema = json.loads((ROOT / f"src/rushes/data/schema/artifacts/{kind}.json").read_text("utf-8"))
        for e in jsonschema.Draft202012Validator(schema).iter_errors(data):
            yield f"{kind}.json: {e.message[:200]}"


def _json_lines(text: str) -> bool:
    lines = [x for x in text.splitlines() if x.strip()]
    return len(lines) > 1 and all(x.lstrip().startswith("{") and x.rstrip().endswith("}") for x in lines)


@functools.lru_cache(maxsize=None)
def _on_disk(root: Path, name: str) -> bool:
    m = re.search(r"\{([^{}]*)\}", name)
    if m:
        return all(_on_disk(root, name[: m.start()] + part + name[m.end() :]) for part in m[1].split(","))
    name = re.sub(r"<[^>]*>", "*", name).rstrip(".").removesuffix("...")
    return any(root.glob(name.rstrip("/"))) if "*" in name else (root / name).exists()


@functools.lru_cache(maxsize=None)
def _python_name(dotted: str) -> bool:
    parts = dotted.split(".")
    for n in range(len(parts), 0, -1):
        base = ROOT / "src" / Path(*parts[:n])
        f = base.with_suffix(".py") if base.with_suffix(".py").is_file() else base / "__init__.py"
        if f.is_file():
            return n == len(parts) or bool(
                re.search(
                    rf"(?m)^\s*(?:async )?(?:def|class) {parts[n]}\b|^\s*{parts[n]}\b\s*[:=]|import .*\b{parts[n]}\b",
                    f.read_text("utf-8"),
                )
            )
        if base.is_dir() and n == len(parts):
            return True
    return bool(re.search(rf"""["']{re.escape(dotted)}(?:/\d+)?["']""", _code_text()))


@functools.lru_cache(maxsize=1)
def _paths() -> list[tuple[re.Pattern, set[str]]]:
    import yaml

    out = []
    for name in ("serve-api.yaml", "hub-api.yaml"):
        for path, ops in yaml.safe_load((ROOT / "docs/reference" / name).read_text("utf-8"))["paths"].items():
            out.append((re.compile(re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(path)) + r"/?"), {k.upper() for k in ops}))
    return out


def _request(method: str, path: str) -> bool:
    path = path.partition("?")[0].rstrip(",.")
    if "*" in path or path.endswith(("…", "...")):
        head = path.rstrip("*….")
        return head in _code_text() or any(p.pattern.replace("\\", "").startswith(head) for p, _ in _paths())
    path = re.sub(r"\{[^}]*\}|<[^>]*>", "x", path)
    if any(p.fullmatch(path) and method in ops for p, ops in _paths()):
        return True
    return not path.startswith("/api/") and f'"{path}"' in _code_text()  # the worker's own small API


@functools.lru_cache(maxsize=1)
def _engines() -> dict[str, set[str]]:
    from rushes.engines import builtin_ports

    return {p.family: {e.rpartition("/")[2] for e in p.engines()} for p in builtin_ports()}  # noqa: SLF001


# ---------------------------------------------------------------- the shape of the documentation

SECTIONS = {
    "tutorials": "docs/tutorials/README.md",
    "how-to": "docs/how-to/README.md",
    "reference": "docs/reference/README.md",
    "explanation": "docs/explanation/README.md",
}
GUIDES = "docs/stages/README.md"  # the table that names a how-to guide for every stage


def reached(root: Path, start: str) -> set[str]:
    """The pages one page links to."""
    out = set()
    for _, target in links(_page(root, start)):
        path = target.partition("#")[0]
        if path and not re.match(r"^[a-z][a-z0-9+.-]*:", path):
            p = ((root / start).parent / path).resolve()
            p = p / "README.md" if p.is_dir() else p
            if p.is_relative_to(root):
                out.add(p.relative_to(root).as_posix())
    return out


def check_shape(root: Path) -> Iterator[Finding]:
    """Every kind of page has an index that lists all of its pages, and every stage a reference page and a guide."""
    from rushes.pipeline import LAYERS, STAGE_NAMES

    front = reached(root, "docs/README.md")
    for kind, index in SECTIONS.items():
        if not (root / index).is_file():
            yield Finding(index, 1, "index", f"there is no index of the {kind} pages")
            continue
        if index not in front:
            yield Finding("docs/README.md", 1, "index", f"does not link {index}")
        listed = reached(root, index)
        for p in sorted((root / "docs" / kind).glob("*")):
            name = p.relative_to(root).as_posix()
            if p.suffix in (".md", ".yaml") and name != index and name not in listed:
                yield Finding(index, 1, "index", f"does not list {name}")
    every = {p.relative_to(root).as_posix() for p in (root / "docs").rglob("*.md")} - {"docs/TODO.md"}  # linked from CONTRIBUTING
    seen, todo = set(), ["docs/README.md"]
    while todo:
        name = todo.pop()
        if name in seen or not (root / name).is_file() or not name.endswith(".md"):
            continue
        seen.add(name)
        todo += reached(root, name)
    for name in sorted(every - seen):
        if name.startswith("docs/assets/"):  # where pictures come from: found beside the pictures
            continue
        yield Finding(name, 1, "index", "no page leads here from docs/README.md")

    rows = {}
    for no, line in _page(root, GUIDES).prose:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells and (m := re.match(r"^`?([a-z]+)`?$", cells[0])):
            rows.setdefault(m[1], []).append((no, cells))
    for stage in [*STAGE_NAMES, "publish"]:
        text = " ".join(c for _, cells in rows.get(stage, []) for c in cells)
        targets = re.findall(r"\]\(([^)#]+)", text)
        if not any("/" not in t for t in targets):
            yield Finding(GUIDES, 1, "stage", f"{stage} has no reference page in the index")
        if not any(t.startswith("../how-to/") for t in targets):
            yield Finding(GUIDES, 1, "stage", f"{stage} has no how-to guide in the index")
    first = {stage: found[0] for stage, found in rows.items()}
    for stage, (no, cells) in first.items():
        if stage in LAYERS and cells[1:2] != [LAYERS[stage]]:
            yield Finding(GUIDES, no, "stage", f"{stage} is on the layer {LAYERS[stage]}")
    order = [s for s in sorted(first, key=lambda s: first[s][0]) if s in STAGE_NAMES]
    if order != [s for s in STAGE_NAMES if s in first]:
        yield Finding(GUIDES, 1, "stage", "the stages are not in the order they run in")
    for stage in rows:
        if stage not in [*STAGE_NAMES, "publish"]:
            yield Finding(GUIDES, rows[stage][0][0], "stage", f"{stage} is no stage")


DIAGRAM = "docs/explanation/pipeline-order.md"
ALL_ON = [f"{s}.enabled=true" for s in ("matte", "skin", "bokeh", "camoverlay", "cards")] + ['graphics.type.where="beside"']


def edges(mermaid: str) -> set[tuple[str, str]]:
    """The arrows of a Mermaid flowchart: ``a --> b & c --> d``."""
    out = set()
    for line in mermaid.splitlines():
        steps = [[n.strip() for n in part.split("&")] for part in line.split("-->")]
        for left, right in zip(steps, steps[1:], strict=False):
            out |= {(a, b) for a in left for b in right}
    return out


def check_diagram(root: Path) -> Iterator[Finding]:
    """The drawn stage graph is the one a run follows, with the arrows left out that follow from others."""
    from rushes import pipeline, profiles

    graph = pipeline.stage_graph(profiles.load("base", overrides=ALL_ON, validate_it=False))

    def before(stage: str) -> set[str]:
        return set().union(*({d} | before(d) for d in graph[stage])) if graph[stage] else set()

    waits = {(a, b) for b in graph for a in graph[b] if not any(a in before(c) for c in graph[b])}
    block = next((b for b in _page(root, DIAGRAM).blocks if b.lang == "mermaid"), Block(1, "", ""))
    for a, b in sorted(waits - edges(block.text)):
        yield Finding(DIAGRAM, block.line, "diagram", f"{b} waits for {a}: the arrow is missing")
    for a, b in sorted(edges(block.text) - waits):
        yield Finding(DIAGRAM, block.line, "diagram", f"{a} --> {b}: a run does not wait like this")


def on_in() -> dict[str, list[str]]:
    """For every stage a style can switch off: the built-in styles that have it on."""
    from rushes import pipeline, profiles

    # "<stage>.enabled" where there is one; these have a setting of another kind
    other = {
        "sfx": lambda p: p.get("sound.sfx", "off") != "off",
        "chapterstrip": lambda p: bool(p.get("chapters.strip")),
        "spokentype": lambda p: (p.get("graphics.type") or {}).get("where", "off") != "off",
    }
    styles = {n: profiles.load(str(f)) for n, f in ((f.stem, f) for f in sorted(profiles.BUILTIN.glob("*.toml")))}
    out = {}
    for stage in pipeline.STAGE_NAMES:
        is_on = other.get(stage) or (lambda p, key=f"{stage}.enabled": bool(p.get(key)))
        if stage in other or f"{stage}.enabled" in styles["base"].values:
            on = [n for n, p in styles.items() if is_on(p)]
            if "base" not in on:
                out[stage] = [n for n in on if n != "base"]
    return out


def check_on_in(root: Path) -> Iterator[Finding]:
    """The table of the stages that are off in base, and the styles that switch them on."""
    said = {}
    for no, line in _page(root, GUIDES).prose:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 2 and re.fullmatch(r"[a-z]+", cells[0]):
            said[cells[0]] = (no, re.findall(r"`([^`]+)`", cells[1]))
    want = on_in()
    for stage in sorted(want.keys() | said.keys()):
        no, names = said.get(stage, (1, None))
        if names != want.get(stage):
            is_on = ", ".join(want[stage]) or "none" if stage in want else "every style that does not switch it off"
            yield Finding(GUIDES, no, "stage", f"{stage} is on in: {is_on}")


GATES = "docs/stages/qa.md"
FAILED = "docs/how-to/failed-check.md"  # its table names checks, too


def check_gates(root: Path) -> Iterator[Finding]:
    """The checks of a finished video: each one the code names has a place on the page, and no row is made up."""
    qa = (ROOT / "src/rushes/stages/qa.py").read_text("utf-8")
    text = _page(root, GATES).text
    for gate in sorted(set(re.findall(r'\bgates\["(\w+)"\]\s*=', qa))):
        if f"`{gate}`" not in text:
            yield Finding(GATES, 1, "gate", f"{gate} is not on the page")
    names = [(GATES, no, line) for no, line in _page(root, GATES).prose]
    if (root / FAILED).is_file():
        table = [(FAILED, no, line) for no, line in _page(root, FAILED).prose]
        names += table[next((i for i, (_, _, x) in enumerate(table) if x.startswith("| Name |")), len(table)) :]
    for where, no, line in names:
        if m := re.match(r"^\| ((?:`\w+`(?:, | / )?)+) \|", line):
            for gate in re.findall(r"`(\w+)`", m[1]):
                if not re.search(rf"\b{gate}\b", _qa_text()) and not (gate[:9] == "platform_" and _has_platform(gate[9:])):
                    yield Finding(where, no, "gate", f"{gate}: no check has this name")


def generated(root: Path) -> Iterator[tuple[str, str, Callable[[], str]]]:
    """(page, the command that writes it, what it should hold) for every page the code writes."""
    from rushes import contract, contracts, edit_effects, schema

    yield "docs/reference/cli.md", "rushes contract --markdown", lambda: contract.contract_markdown(as_installed())
    yield "docs/profile-reference.md", "rushes profile schema --markdown", schema.reference_markdown
    yield "docs/reference/edits.md", "rushes edits table --markdown", edit_effects.markdown
    yield "docs/reference/contract-coverage.md", "python -m rushes.contracts", contracts.coverage_markdown


def check_generated(root: Path) -> Iterator[Finding]:
    from rushes import deps

    for name, command, make in generated(root):
        if (root / name).read_text("utf-8").rstrip() != make().rstrip():
            yield Finding(name, 1, "stale", f"run: {command} > {name}")
    pages = deps.docs_markdown(deps.load(root / "components/registry.yaml"))
    folder = root / "docs/components"
    for name in sorted({p.name for p in folder.iterdir()} | set(pages)):
        if not (folder / name).is_file() or (folder / name).read_text("utf-8") != pages.get(name):
            yield Finding(f"docs/components/{name}", 1, "stale", "run: rushes deps docs")


# ---------------------------------------------------------------- all together

# What a finding can be called, for --only. Those of the second row come only from a check of the whole documentation.
PAGE_KINDS = ("link", "command", "flag", "setting", "block", "default", "name", "path")
WHOLE_KINDS = ("index", "stage", "diagram", "gate", "stale")

PAGE_CHECKS: dict[str, Callable[[Page, Path], Iterable[Finding]]] = {
    "links": check_links,
    "commands": check_commands,
    "copies": check_copies,
    "flags": check_flags,
    "settings": check_settings,
    "defaults": check_defaults,
    "told": check_told_defaults,
    "names": check_names,
}


def page_names(root: Path) -> list[str]:
    r = subprocess.run(
        ["git", "ls-files", "-z", "-co", "--exclude-standard", "*.md"], cwd=root, capture_output=True, text=True, check=False
    )
    names = r.stdout.split("\0") if r.returncode == 0 else [p.relative_to(root).as_posix() for p in root.rglob("*.md")]
    return sorted(n for n in names if n and not LEFT_OUT.search(n) and (root / n).is_file())


def _pages(root: Path, names: list[str]) -> list[Finding]:
    return [f for name in names for run in PAGE_CHECKS.values() for f in run(_page(root, name), root)]


def _whole(root: Path) -> list[Finding]:
    return [*check_shape(root), *check_on_in(root), *check_gates(root), *check_diagram(root), *check_generated(root)]


def check(root: Path = ROOT, names: list[str] | None = None) -> list[Finding]:
    """Every finding, sorted. All pages are read in a few processes at once."""
    if names is not None:
        out = _pages(root, names)
    else:
        every = page_names(root)
        n = max(1, min(4, os.cpu_count() or 1) - 1)
        with ProcessPoolExecutor(n + 1, mp_context=get_context("spawn")) as pool:
            jobs = [pool.submit(_whole, root), *(pool.submit(_pages, root, every[i::n]) for i in range(n))]
            out = [f for j in jobs for f in j.result()]
    return sorted(set(out), key=lambda f: (f.page, f.line, f.kind, f.text))


def _page_name(ap: argparse.ArgumentParser, given: str) -> str:
    """The name of a page in the repository, or a word on why it is none."""
    path = Path(given).resolve()
    if not path.is_file():
        ap.error(f"{given}: there is no such page")
    if path.suffix != ".md" or not path.is_relative_to(ROOT):
        ap.error(f"{given} is no Markdown page of this repository")
    return path.relative_to(ROOT).as_posix()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pages", nargs="*", help="pages to check (default: all, with the indexes and the generated pages)")
    kinds = [*PAGE_KINDS, *WHOLE_KINDS, "url"]
    ap.add_argument(
        "--only",
        action="append",
        metavar="KIND",
        choices=kinds,
        type=lambda k: k.removesuffix("s") if k.removesuffix("s") in kinds else k,  # "links" is what a person types
        help=f"show only findings of this kind: {', '.join(kinds)}",
    )
    ap.add_argument("--urls", action="store_true", help="also ask every outside link")
    a = ap.parse_args(argv)
    names = [_page_name(ap, p) for p in a.pages] or None
    if names and (whole := [k for k in a.only or () if k in WHOLE_KINDS]):
        ap.error(f"--only {whole[0]} is about all pages together: name no page with it")
    found = [] if a.only == ["url"] else check(ROOT, names)
    if a.urls or "url" in (a.only or ()):
        found += check_urls([_page(ROOT, n) for n in names or page_names(ROOT)])
    found = [f for f in found if not a.only or f.kind in a.only or (a.urls and f.kind == "url")]
    for f in found:
        print(f)
    print(f"{len(found)} to repair" if found else "docs check passed")
    return 1 if found else 0


if __name__ == "__main__":
    os.environ["RUSHES_PROFILE_SEARCH"] = "builtin"  # not the styles of whoever runs it; not in main(), which tests call
    sys.exit(main())
