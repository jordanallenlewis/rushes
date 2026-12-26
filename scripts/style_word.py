#!/usr/bin/env python3
"""One word: an editing style is called "style" in every text people read, never "profile" (issue 1121).

    python3 scripts/style_word.py                    the check (CI runs it): each text that still says profile, exit 1
    python3 scripts/style_word.py --fix              changes the ones it is sure of, lists the others with the reason
    python3 scripts/style_word.py --fix --all a.md:12 b.md    changes everything in the lines or files you name

After a merge or a rebase:
1. Settle a conflict with the other branch's text, and run --fix. Running it again is safe: it changes nothing more.
2. Read what it lists. Reword it by hand, or name its line with --all. Tests that quote a changed text follow with
   `--fix tests ui/tests`: files or folders after the options are read instead of the usual ones.
3. Write the generated files again, each into its own place:
       uv run rushes style schema > src/rushes/data/schema/profile.schema.json
       uv run rushes style schema --markdown > docs/profile-reference.md
       RUSHES_HUB_URL=none uv run rushes contract --markdown > docs/reference/cli.md
       uv run rushes deps docs                       writes docs/components/ itself
4. Empty WAITING, and run the check. tests/test_style_word.py says when a command, an option or a file lost its new
   name or its old one.

WAITING below names texts that are left to the work on another branch. While it is not empty the check FAILS. Only while
such merges are still going on, set STYLE_WORD_MERGING=1: the check then lists them and passes. Never set it in CI.

--fix is sure of little on purpose. An option changes only in a rushes command, the word only where it reads as a plain noun
("the profile", "your own profiles"), and in a program only in what it plainly tells a person (a page, a help, an error).
Everything else is listed for a person, with file and line: code blocks, SQL, commands of other programs, what may be the
name of a field, a text of a program that is compared, or that goes on to where nobody can see who reads it (files made before may hold
the old one, and then both have to be accepted), and a sentence that says "style" already (with the word twice it may no longer say which is
which). Where the old word is right, say so: `style_word: the old name` in a comment on that line for something old that
keeps working, OTHER_MEANINGS where "profile" means something else.

Names in code are not text and are not listed: modules, functions, setting keys, JSON fields, API addresses, stored
files, a name alone as code (in a document: between backticks) or in the quotes of a program (but a title or a label is listed), and the words of a command that a program passes on. Comments and docstrings are for
people who change Rushes; they are not read here.
"""

from __future__ import annotations

import argparse
import functools
import os
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

ROOT = HERE = Path(__file__).resolve().parent.parent

# Reviewed: what else "profile" means in our texts: (files, the text around the word, what it is).
OTHER_MEANINGS: list[tuple[str, str, str]] = [
    (r".", r"(?i)(hardware|colou?r|ICC|H\.26[45]|High|Baseline|browser|Chromium|AWS|seccomp|certificate|onnxruntime|network) profiles?\b", "not a style"),
    (r"docs/desktop\.md", r"Identifiers & Profiles|Certificate Profile Signer", "names on the pages of Apple and Microsoft"),
    (r"docs/how-to/wangp\.md", r"memory profile in WanGP", "a setting of WanGP"),
    (r"src/rushes/firewall\.py", r"^Profile$|Protocol Profile LPort", "a field of a Windows firewall rule"),
    (r"src/rushes/scenes/sea\.py", r"car-profile", "a drawing of a car from the side"),
    (r"src/rushes/matte_bench\.py|docs/models\.md", r"Profile one matte piece|profile benchmark", "to measure speed"),
    (r"src/rushes/(feedback|skill_guides)\.py", r"untrusted data|profile keys from the list|Profile keys a take|user profile override", "asked of the language model, which answers in JSON fields"),
    (r"docs/reference/serve\.md", r"with the same arguments", "the arguments a runner program is given"),
    (r"docs/design/GLOSSARY\.md", r"_Avoid_|was used for|were both used|still say", "the glossary names the old word"),
    (r"AGENTS\.md|docs/(profiles|design/GLOSSARY|reference/shared-styles|styles/README)\.md", r"never \"?.rofile|used to be called|old names? of (`rushes style|them)|old (one, )?`\.rushes|the old ending", "says that the old names still work"),
    (r"changelog\.d/\+style-word", r".", "the note about this very change"),
]
# Reviewed: files that keep the word. History stays as it was written; the others are not ours to word.
LEFT_ALONE: list[tuple[str, str]] = [
    (r"CHANGELOG\.md|docs/design/(adr|plans)/", "records of the past"),
    (r"docs/TODO\.md", "made from the titles of issues"),
    (r"(ui/|desktop/.*)?tests?/|.*\.(test|spec)\.\w+$", "tests: nobody reads them in the program"),
    (r"src/rushes/vendor/|skills/(agent-video-editor|auto-editor|hyperframes|packaging|video-use)/", "other people's work"),
    (ALWAYS := r"scripts/style_word\.py|tests/test_style_word\.py|tests/fixtures/", "this file, its tests, and files of old"),
]
# Left to the work on another branch. The check fails while there is anything here, unless MERGING is set.
MERGING = "STYLE_WORD_MERGING"
WAITING: list[tuple[str, str]] = []
# Written by a command (step 3 above): --fix changes where their texts come from, never the files themselves.
GENERATED = re.compile(r"src/rushes/data/schema/profile\.schema\.json|docs/(profile-reference|reference/cli)\.md|docs/components/.*")
READ = re.compile(
    r"(src|ui/(src|mock|index|README|public)|desktop|site|docs|examples|skills|plugins|components|scripts|changelog\.d|\.github/ISSUE)"
    r".*\.(py|svelte|ts|js|mjs|html|svg|rs|md|txt|toml|json|ya?ml|sh|ps1|wxs|plist|webmanifest)|[^/]+\.(md|txt|cff|sh)|\.github/([^/]+\.md|.*\.sh)"
)

# A span of a file that is read by people, with everything else in it blanked (same length, so places stay true).
Span = tuple[int, str]
BLANK = "\0"
END = "|"  # blanks a key: what follows it is a text of its own


def blank(text: str, pattern: str, flags: int = 0, by: str = BLANK) -> str:
    return re.sub(pattern, lambda m: by * len(m[0]), text, flags=flags)


def behind(src: str, what: str, i: int) -> int:
    """The place after the next ``what``, or the end where it is missing: a reader always moves on."""
    return n + len(what) if (n := src.find(what, i)) != -1 else len(src)


# ------------------------------------------------------------------------------------------- programs
ACTIONS = """list show explain diff validate new suggest notes learn history restore export import schema search look get try update
fork remove publish withdraw rate report sign-in sign-out hub draft preview save questions""".split()
PY = re.compile(r"#[^\n]*|(?P<pre>[rRbBuUfF]{0,2})(?P<q>\"\"\"|'''|\"|')(?P<s>(?:\\.|(?!(?P=q))[^\\])*)(?P=q)", re.S)


def python(src: str) -> Iterator[Span]:
    docs_shown = "__doc__" in src
    code = 0  # where the last thing that is no comment ended
    for m in PY.finditer(src):
        if m["q"] is None:
            continue
        before = blank(src[max(code, m.start() - 400) : m.start()], r"#[^\n]*", by=" ").rstrip()
        first, code = code == 0 and not before, m.end()
        if len(m["q"]) == 3 and re.search(r"(^|\n)[ \t]*$", src[: m.start()][-200:]) and (before.endswith(":") or (first and not docs_shown)):
            continue  # a docstring, unless the program prints it
        if "b" in m["pre"].lower():
            continue
        text = m["s"]
        if "f" in m["pre"].lower():
            inside = text.replace("{{", BLANK * 2).replace("}}", BLANK * 2)
            for n in re.finditer(r"""(["'])((?:(?!\1)[^{}\n])*)\1""", re.sub(r"(^|\})[^{}]*", lambda x: BLANK * len(x[0]), inside)):
                if said(n[2]):
                    yield m.start("s") + n.start(2), n[2]  # a text inside {...}
            text = braces(text)
        if said(text) or a_piece(".py", src, m.start("s"), text) or re.search(r"(\bprint\(|\b(help|metavar|description)=)$", before):
            yield m.start("s"), text


def braces(text: str) -> str:
    """An f-string with its expressions blanked."""
    out, depth, i = [], 0, 0
    while i < len(text):
        c = text[i]
        if depth == 0 and text[i : i + 2] in ("{{", "}}"):
            out.append(text[i : i + 2])
            i += 2
            continue
        depth += c == "{"
        out.append(BLANK if depth and c != "\n" else c)
        depth -= c == "}" and depth > 0
        i += 1
    return "".join(out)


def said(text: str) -> bool:
    """Words for a person, not a name for a program: more than one word, or one with a capital."""
    t = text.strip()
    if re.fullmatch(r"profile [a-z-]+", t) and t.split()[1] in ACTIONS:
        return False  # the name of a command, in the JSON of an answer
    return bool(re.search(r"\s", t)) or t in ("profile", "profiles") and text != t or t.endswith("my-profile") or t[:1].isupper() or "<profile>" in t or ".rushes-profile" in t


def script(src: str, at: int = 0, end: int | None = None, stop: str = "") -> Iterator[Span | int]:
    """JavaScript, TypeScript and Rust: the strings, also inside `${...}`. Yields the place of ``stop`` last."""
    i, end, depth = at, len(src) if end is None else end, 0
    while i < end:
        c = src[i]
        if src.startswith("//", i):
            i = max(src.find("\n", i, end), i + 2) if "\n" in src[i:end] else end
        elif src.startswith("/*", i):
            i = min(behind(src, "*/", i + 2), end)
        elif c == "/" and re.search(r"(^|[=(,:;!&|?{}\[\n]|=>|return)\s*$", src[max(0, i - 40) : i]):
            m = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\n])*\]|[^/\\\n])+/\w*").match(src, i)
            if m and re.search(r"\s", m[0]):
                yield i + 1, m[0][1:].rpartition("/")[0]  # it looks for a text: that text may have changed
            i = m.end() if m else i + 1
        elif c == "r" and (m := re.compile(r'(?<![\w"])r(#*)"(.*?)"\1', re.S).match(src, i)):  # Rust: r"C:\"
            if said(m[2]):
                yield m.start(2), m[2]
            i = m.end()
        elif c in "\"'" and (m := re.compile(rf"{c}((?:\\.|[^{c}\\])*){c}", re.S).match(src, i)):
            if c == "'" and "\n" in m[1]:  # a Rust lifetime
                i += 1
                continue
            if said(m[1]):
                yield i + 1, m[1]
            i = m.end()
        elif c == "`":
            i, start, text = i + 1, i + 1, ""
            while i < end and src[i] != "`":
                if src[i] == "\\":
                    text, i = text + src[i : i + 2], i + 2
                elif src.startswith("${", i):
                    inner = i + 2
                    for part in script(src, inner, end, "}"):
                        if isinstance(part, int):
                            inner = part + 1
                        else:
                            yield part
                    text, i = text + BLANK * (inner - i), inner
                else:
                    text, i = text + src[i], i + 1
            if said(text):
                yield start, text
            i += 1
        else:
            if stop and c == stop and depth == 0:
                yield i
                return
            depth += (c in "{") - (c in "}")
            i += 1
    if stop:
        yield end


SHOWN = re.compile(r"""(?:^|\?[^?]*:|[?]|\|\||&&)\s*(["'`])(?P<s>[Pp]rofiles?)\1(?=\s*($|:|\|\||\)|\+))""")


def shown(src: str, at: int, end: int) -> Iterator[Span]:
    """The word alone, where it is what an expression of a page gives: ``{'profile'}``, ``{own ? 'profile' : 'preset'}``."""
    code = src[at:end]
    if code[:1] in tuple("#:@/"):
        return
    for m in SHOWN.finditer(code):
        yield at + m.start("s"), m["s"]


CODE_ATTRIBUTES = re.compile(r"(class|id|for|href|src|type|rel|key|d|data-.*|on:?[a-z]+|(bind|style|use|class):.*|style|aria-(controls|labelledby|describedby))$")
SEEN_ATTRIBUTES = re.compile(r"(aria-label|title|placeholder|alt|label|text|heading|hint|caption|description|tooltip)$")


def page(src: str) -> Iterator[Span]:
    """HTML, SVG and Svelte: the text, the attributes people see or hear, and the strings in the code."""
    i, text_at = 0, 0

    def text(to: int) -> Iterator[Span]:
        if src[text_at:to].strip():
            yield text_at, re.sub(r"&\w+;", lambda m: " " * len(m[0]), src[text_at:to])

    def code(at: int) -> Iterator[Span | int]:
        yield from script(src, at, stop="}")

    while i < len(src):
        if src.startswith("<!--", i):
            yield from text(i)
            i = text_at = behind(src, "-->", i)
        elif m := re.compile(r"<(script|style)\b[^>]*>(.*?)</\1>", re.S).match(src, i):
            yield from text(i)
            if m[1] == "script" and "ld+json" not in m[0][:60]:
                yield from (p for p in script(src, m.start(2), m.end(2)) if not isinstance(p, int))
            i = text_at = m.end()
        elif re.compile(r"\{/(if|each|await|key|snippet)\b").match(src, i):  # the end of a block, not a regular expression
            yield from text(i)
            i = text_at = behind(src, "}", i)
        elif src[i] == "{":
            yield from text(i)
            for part in code(i + 1):
                if isinstance(part, int):
                    yield from shown(src, i + 1, part)
                    i = text_at = part + 1
                else:
                    yield part
        elif re.compile(r"</?[A-Za-z!?]").match(src, i):
            yield from text(i)
            i += 1
            name = ""
            while i < len(src) and src[i] != ">":
                if src[i] == "{":
                    for part in code(i + 1):
                        if isinstance(part, int):
                            if SEEN_ATTRIBUTES.match(name):
                                yield from shown(src, i + 1, part)
                            i = part + 1
                        elif not CODE_ATTRIBUTES.match(name) or name.startswith("on"):  # a click can say something
                            yield part
                elif src[i] in "\"'":
                    close = behind(src, src[i], i + 1) - 1
                    if close <= i or "<" in src[i:close] and "\n" in src[i:close] and name == "":
                        i += 1
                        continue
                    value = src[i + 1 : close]
                    if "{" in value:
                        j = i + 1
                        while (k := src.find("{", j)) != -1:
                            stop = None
                            for part in code(k + 1):
                                if isinstance(part, int):
                                    stop = part + 1
                                    if SEEN_ATTRIBUTES.match(name):
                                        yield from shown(src, k + 1, part)
                                elif not CODE_ATTRIBUTES.match(name):
                                    yield part
                            stop = min(stop or len(src), len(src))
                            close = max(behind(src, src[i], stop) - 1, i)
                            if (k2 := src.find("{", stop)) == -1 or k2 > close:
                                break
                            j = k2
                        value = braces(src[i + 1 : close])
                    if SEEN_ATTRIBUTES.match(name) or not CODE_ATTRIBUTES.match(name) and said(value):
                        yield i + 1, value
                    i = max(close, i) + 1
                elif m := re.compile(r"([\w:|@.-]+)\s*=\s*").match(src, i):
                    name, i = m[1], m.end()
                else:
                    i += 1
            i += 1
            text_at = i
        else:
            i += 1
    yield from text(len(src))


# ------------------------------------------------------------------------------------------- documents and data
def markdown(src: str) -> Iterator[Span]:
    text = blank(src, r"<!-- roadmap:start -->.*?<!-- roadmap:end -->", re.S)  # the titles of issues
    text = blank(text, r"<!--.*?-->", re.S)
    text = blank(text, r"(?<=\]\()[^)\s]+|(?<=\]: )\S+|https?://[^\s)>]+")
    # _profile_ and __your profile__ are read without the marks: to a pattern "_" is a part of the word
    text = re.sub(r"(?<![\w`/])(_{1,2})(?![\s_])([^_`\n]{0,200}?[Pp]rofile[^_`\n]{0,200})\1(?![\w`/])", lambda m: f"{' ' * len(m[1])}{m[2]}{' ' * len(m[1])}", text)
    yield 0, fields(blank(text, r"""\b(src|href|srcset|id|name)="[^"]*\""""))


def fields(text: str) -> str:
    """Without the shapes of JSON objects: ``{take, profile, name?}``, also one inside another."""
    for _ in range(3):
        text = blank(text, r"\{\s*\"?[\w\0]+\"?\??\s*[,:}\0|][^{}]*\}|\{\}")
    return text


def data(src: str) -> Iterator[Span]:
    for m in re.finditer(r'"((?:\\.|[^"\\])*)"(\s*:)?', src):
        if not m[2] and said(m[1]):
            yield m.start(1), m[1]


def toml(src: str) -> Iterator[Span]:
    yield 0, blank(src, r"^\s*(#\s?)?[\w.\"-]+\s*=(?=\s)|^\s*\[+[^\]\n]+\]+", re.M, END)


def yaml(src: str) -> Iterator[Span]:
    text = blank(src, r"^\s*(- )?[\w./{}\"-]+:(?=\s)|[{,]\s*[\w-]+:(?=\s)|\[[\w:, -]*\]|^\s*- [\w./-]+$", re.M, END)
    for m in re.finditer(r"^([ \t]*)options:[ \t]*(\[[^\]]*\]|(?:#[^\n]*)?\n(?:\1[ \t]*- [^\n]*(?:\n|$))+)", src, re.M):  # what a form lets people choose
        options = re.sub(r"""(["'])(profiles?)\1""", r" \2 ", m[2])
        text = text[: m.start(2)] + options + text[m.end(2) :]
    yield 0, fields(blank(text, r"(?<=[:|] )[a-z][\w|-]*(?=\s*([,}|]|$))|\$ref|\"#/[^\"]*\"", re.M, END))


def shell(src: str) -> Iterator[Span]:
    """Shell and PowerShell: what a script says (its strings and the text it holds), not what it runs."""
    text = blank(src, r"(?m)(?:^|(?<=\s))#[^\n]*")
    for m in re.finditer(r"""<<-?\s*(["']?)(\w+)\1[^\n]*\n(.*?)\n\s*\2$|"((?:\\.|[^"\\])*)"|'([^']*)'|\b(?:echo|printf|Write-Host)[ \t]+([^"'\n|;&]+)""", text, re.S | re.M):
        part = next(n for n in (3, 4, 5, 6) if m[n] is not None)
        if part in (3, 6) or said(m[part]):
            yield m.start(part), m[part]


READERS = {
    ".py": python, ".svelte": page, ".html": page, ".svg": page, ".ts": script, ".js": script, ".mjs": script,
    ".rs": script, ".md": markdown, ".txt": markdown, ".toml": toml, ".json": data, ".yaml": yaml, ".yml": yaml,
    ".sh": shell, ".ps1": shell, ".wxs": page, ".plist": page, ".webmanifest": data, ".cff": yaml,
}  # fmt: skip

# ------------------------------------------------------------------------------------------- the word
WORD = re.compile(
    r"(?P<typed>(?<=rushes )profile\b(?!-|\.\w)|(?<![\w-])--profile(-path)?(?![\w-])|(?<=\.rushes-)profile(?=\.toml)|(?<=<)profile(?=>))"
    r"|(?<![\w/.$@{\\-])(?<!\w[(|])(?P<word>[Pp]rofiles?|PROFILES?)(?![\w/=(]|\\[^u'\x22]|\.\w|-\w+\.\w|\s=\s|:\s*[{\[]|:\S)|(?<![\w/])(?P<some>profile)(?=\(s\))"
    r"|(?<=[a-z]-)(?P<part>profiles?)(?![\w./=-])"
    r"|(?P<either>(?<!\w)[Pp]rofiles?(?=/[A-Za-z])|(?<=[A-Za-z]/)[Pp]rofiles?(?!\w))"
)
KEEP = "style_word: the old name"  # a comment at the end of a line that must say it, so that something old keeps working
NAME = re.compile(r"[\"'`]profiles?\\?[\"'`]")  # the name of a field, in quotes or as code
STYLE = re.compile(r"(?<![\w.-])styles?(?!\w|=|\.\w)", re.I)
SENTENCE = re.compile(r"[.!?;](?=\s)|\n\s*\n|\n\s*[-*|#]|\|")


def line_at(text: str, at: int) -> str:
    end = text.find("\n", at)
    return text[text.rfind("\n", 0, at) + 1 : end if end != -1 else len(text)]


def new_word(old: str) -> str:
    return re.sub("profile", lambda m: "STYLE" if m[0].isupper() else "Style" if m[0][0] == "P" else "style", old, flags=re.I)


def old_link(src: str, at: int) -> tuple[int, str] | None:
    """What keeps a link to a heading working when its words change: its old anchor, and the place for it."""
    start = src.rfind("\n", 0, at) + 1
    heading = re.match(r"#{2,6} (.+)", src[start:])
    if not heading or "o not edit by hand" in src[:2000] or any(a <= start < z for a, z in blocks(".md", src)):
        return None
    words = re.sub(r"\]\([^)]*\)", "", heading[1]).strip().lower()
    slug = re.sub(r"[^\w -]", "", words).replace(" ", "-")
    anchor = f'<a id="{slug}"></a>\n\n'
    if "\r\n" in src:
        anchor = anchor.replace("\n", "\r\n")
    return None if anchor in src else (start, anchor)


class Hit:
    def __init__(self, path: str, src: str, at: int, old: str, around: str, twice: str):
        self.path, self.at, self.old, self.twice, self.whole = path, at, old, twice, ""
        self.line, self.around = src.count("\n", 0, at) + 1, " ".join(around.replace(BLANK, "…").split())

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.twice}{self.around}"


PROGRAMS = (".py", ".svelte", ".ts", ".js", ".mjs", ".html", ".rs", ".sh", ".ps1")
COMPARED = re.compile(
    r"""((\bin|[=!]=|\bcase|(startswith|endswith|startsWith|endsWith|includes|indexOf|replace|find|search|split|partition|index|match|count|compile|remove(pre|suf)fix|\bre\.\w+)\()"""
    r"""\s*([(\[{][^)\]}\n]*)?|=\s*r)[rfRF]?(["']|\"\"\"|''')$"""
)
IN = re.compile(r"""["']\s*(not in\b|in\b|[=!]==?)|["'][^;\n]{0,300}[\])}]\.(includes|has|contains|indexOf|index|some|find|get)\(""")
# n === 1 ? 'profile' : 'profiles'. Without a number it can be the name of a page or a field.
ONE_OR_MORE = re.compile(r"""([=<>]\s*\d+\s*)?\?\s*["'](?:profile["']\s*:\s*["']profiles|profiles["']\s*:\s*["']profile)["']|["']profile["']\s+if\b[^"'\n]*\belse\s+["']profiles["']""")


ONE_WORD = re.compile(r"""\b(title|label|description|summary|placeholder|alt)["']?\s*[:=]\s*["']?(?P<word>profiles?)\b(?=["']?\s*([,}>#/]|$))""", re.M)


# ------------------------------------------------------------------------------------------- what --fix is sure of
def rushes_commands() -> dict[str, int]:
    """The commands that take a style, and how many words each takes besides its options: from their reference page."""
    page = HERE / "docs/reference/cli.md"
    rows = re.findall(r"^\| `([a-z-]+)` \|[^|]*\|([^|]*)\|([^|]*)\|", page.read_text(encoding="utf-8") if page.is_file() else "", re.M)
    found = {name: words.count("`") // 2 for name, words, options in rows if re.search("--(style|profile)", options)}
    return found | dict.fromkeys(("style", "profile"), 9)


COMMANDS = rushes_commands()
CALL = re.compile(rf"(?<![\w./@=<-])rushes(\.exe)? ({'|'.join(sorted(COMMANDS, key=len, reverse=True))})(?![\w-])")
QUOTED = re.compile(r"""\\?"[^"\n]*"|'[^'\n]*'|\[[^\]\n]*\]""")
# what no command holds between its name and its options: the end of a sentence, or a word that begins something else
PROSE = re.compile(
    r"""[,.:](?=\s|$)|[()#]|(?<=\s)--(?=\s)|(?<![\w-])(a|the|then|and|or|with|without|after|before|like|as|when|if|use|uses|takes|while|instead|not|but|unlike"""
    r"""|cargo|rustup|aws|docker|podman|npm|npx|pnpm|uv|pip|git|gh|kubectl|terraform|chrom\w+|firefox|ffmpeg|python3?|node|make|cmake|gcloud|az|ssh)(?![\w=-])"""
)


def in_rushes_command(text: str, at: int) -> bool:  # noqa: C901
    """Whether the option at this place belongs to ``rushes <command> ...``: the same line (or one that goes on after a
    backslash) and the same piece of code, with nothing between them that starts another command or a sentence."""
    before = re.sub(r"\\\r?\n[ \t]*", " ", text[max(0, at - 600) : at])
    before = re.split(r"[\n`;]|&&|\|\||\s[|&]\s|\$\(", before)[-1]
    calls = [*CALL.finditer(before)]
    if calls and re.search(r"(?:^|\s)-(?!m\s)[\w-]+[ =]+$", before[: calls[-1].start()]):
        return False  # "cargo build -p rushes ...": there it is what another program is told
    if not calls:
        return False
    between = before[calls[-1].end() :]
    if between.count('"') % 2 or len(re.findall(r"(?<!\w)'|'(?!\w)", between)) % 2 or PROSE.search(rest := QUOTED.sub(" x ", between)):
        return False
    # more words than the command takes are another command: "rushes run take mytool --profile x"
    words = [w for p, w in zip(["", *rest.split()], rest.split()) if not w.startswith(("-", "[")) and not p.startswith("-")]
    return len(words) <= COMMANDS[calls[-1][2]]


def blocks(path: str, text: str) -> list[tuple[int, int]]:
    """Where a text holds a block of code: between fences, in <pre>, and in a document also what is set in by four."""
    found = [m.span() for m in re.finditer(r"(?ms)^[ \t>]*(?:(?:[-*+]|\w{1,3}[.)])[ \t]+)*(`{3,}|~{3,})[^\n]*\n.*?(^[ \t>]*\1[`~]*[ \t]*\r?$|\Z)", text)]
    found += [m.span() for m in re.finditer(r"(?is)<(pre|script|samp)\b.*?(</\1>|\Z)", text)]
    if not path.endswith((".md", ".txt")):
        return found
    at, base, blank_before, inside = 0, 0, True, False  # base: how far the text of the list item we are in is set in
    for line in text.splitlines(keepends=True):
        flat = line.expandtabs(4)
        deep = len(flat) - len(flat.lstrip())
        if line.strip():
            if inside or blank_before:
                inside = deep >= base + 4
            if inside:
                found.append((at, at + len(line)))
            elif item := re.match(r"\s*([-*+]|\d+[.)])\s+", flat):
                base = item.end()
            elif blank_before and deep < base:
                base = deep if deep >= 2 else 0
        blank_before = not line.strip()
        at += len(line)
    return found


SQL = re.compile(
    r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|WHERE|FROM|JOIN|ORDER BY|GROUP BY|PRAGMA)\b|\bselect\s[^.;]*?\sfrom\s+[\w\0]+(\s+(where|order|group|limit|join)\b|\s*;?\s*$)"
    r"|\b(insert into|delete from|(create|alter|drop) (table|index|view)|order by|group by)\b|\bupdate\s+\w+\s+set\b|\b(set|where|and)\s+\w+\s*(=|<>|\bin\s*\(|\blike\s+')"
)
OWNER = set(
    """a an the your my his her their our its this that these those each every any no some one both whose such
    another two three four five six seven eight nine ten many several all most few""".split()
)  # fmt: skip
KIND = set(
    """built-in own new old shared named normal installed other same first second last next current chosen saved custom different
    single whole edited existing wrong unknown missing right base default earlier good right personal private public
    person's take's project's video's user's show's author's hub's channel's""".split()
)  # fmt: skip
BEFORE_MANY = set("of in for with from between to by across without into on over than where are has have and or list lists".split())
OTHER_NOUN = re.compile(  # "the profile field", "a profile picture", "your profile on <a site>", "a profile of the noise"
    r"\W{0,2}\s+(to|is|as)\s+[`\"]?(High|Main|Baseline)\b|\W{0,2}\s+(fields?|parameters?|params?|arguments?|args?|pages?|property|properties|columns?|attributes?|members?|variables?|headers?|table|flags?|options?"
    r"|pictures?|photos?|images?|view|shot|drawing|guided|run|trace|data)\b|\s+on\s+([\[<`]|(?!(the|an?|this|that|your|every|each|its|top)\b)[*_\"“]*\w)|\s+of\s+((the|a|an|its)\s+)?(noise|sound|light|lens|face|head|car|body|speed|memory|time|cpu|gpu)\b",
    re.I,
)


def style_names() -> set[str]:
    return {p.stem for p in (HERE / "src/rushes/data/profiles").glob("*.toml")}


# where one of these is near, "the profile" can be theirs
OTHER_SUBJECT = re.compile(
    r"""\b(noise|microphones?|ffprobe|ffmpeg|gop|x26[45]|obs|slack|discord|apple|denois\w+|room tone|speaker|encoders?|encodes?|header|bitrate|docker|spectr\w+|github|gitlab|linkedin|avatar|icc|lens|browser|chrome|firefox|codec|seccomp|certificate|cargo|rustup|aws|bash|zsh|powershell|login|encoder|h\.?26\d|cprofile|pstats|flame ?graph"""
    r"""|(flat|log|picture|camera('s)?|social)[ -]+(own[ ]+)?profiles?)\b""", re.I
)


# "your profile on <a site>", "in your <site> profile": then "the profile" after it is that one too
ELSEWHERE = re.compile(r"\b[Pp]rofiles?\s+on\s+([\[<`]|[*_\"“]*[A-Z]\w)|(?<=[a-z]\s)[A-Z]\w+\s+profiles?\b")


def plain_noun(text: str, m: re.Match, names: set[str] = style_names()) -> bool:  # noqa: B006 - read once
    """Whether the word here can only be the noun for an editing style: ``your own profiles``, ``the vlog profile``, ``Profile
    not found``. Not: ``neither decision nor profile`` (a field?), ``the noise profile``, ``a profile picture``."""
    before = "\n" * (m.start() <= 120) + re.sub(r"[*_`\"“”‘]|</?\w+[^>]*>", " ", text[max(0, m.start() - 120) : m.start()])
    paragraph = text[: m.start()].rpartition("\n\n")[2][-160:] + text[m.end() :].partition("\n\n")[0][:160]
    if OTHER_SUBJECT.search(near := re.sub(r"`[^`]*`", " ", paragraph)) or ELSEWHERE.search(near):
        return False
    if OTHER_NOUN.match(text, m.end()) or re.search(r"\b(call(s|ed)?|names?d?) (it|them|this|these|one)\s+(an?\s+)?$", before):
        return False  # the second: "Rushes calls it a profile" is about the word
    words = re.split(r"\n\s*\n|\n\s*(?:[-+|#>]+|\d+\.)\s|[.!?:;,()|=→…·\[\]{}\0]|\s[-–—]\s", before)[-1].lower().replace("’", "'").split()
    words = [w.lstrip("'") for w in words]
    owned = False  # "this take's profile". Of what else ("the microphone's profile") nobody can tell
    while words and (words[-1] in KIND or words[-1] in names or words[-1].isdigit()):
        owned = words.pop().endswith("'s")
        if words[-1:] == ["and"] and words[-2:-1] and words[-2] in KIND | names:  # "the first and second profile"
            words.pop()
    if words[-1:] == ["that"]:  # "in that profile", not "tools that profile"
        return words[-2:-1] and words[-2] in {"in", "of", "for", "with", "from", "to", "by", "under", "on"}
    if owned or words and words[-1] in OWNER:
        return True
    if m[0][0].isupper():
        verb = not m[0].lower().endswith("s") and re.match(r"\s+(your|the|a|an|this|it|every|each|our|its)\b", text[m.end() :])
        cell = re.search(r"\|[ \t*]*$", text[: m.start()][-20:]) and re.match(r"[ \t*]*\|", text[m.end() :][:20])  # a table of fields?
        return not words and not verb and not cell  # it begins a sentence or is a title of its own
    many = m[0].endswith("s") or text.startswith("(s)", m.end())
    clean = not re.search(r"(,|\b(and|or|nor))\s*$", text[max(0, m.start() - 12) : m.start()])  # a list of names, maybe fields
    return many and clean and (not words or words[-1] in BEFORE_MANY)


@functools.lru_cache(maxsize=8)
def compared_names(src: str) -> set[str]:
    """The names a program compares or looks for: a text kept under one of them may be in files of old."""
    here = r"([A-Za-z_]\w*)"
    found = set()
    for pattern in (
        rf"(?:===?|!==?|\bin|\bcase|\bis)\s+\(?(?:\w+\.)*{here}", rf"\b{here}(?:\[[^\]\n]*\])?\)?\s*(?:===?|!==?|\bin\b|\bnot in\b)",
        rf"\b(?:starts_?with|ends_?with|startsWith|endsWith|includes|indexOf|has|contains|replace|replaceAll|find|search|split|partition|index|match|count|compile|remove(?:pre|suf)fix|re\.\w+|eq|assert\w*)\(\s*(?:\w+\.)*{here}",
        rf"\b{here}\.(?:includes|has|contains|index|get|test|indexOf|match)\(",
    ):  # fmt: skip
        found.update(re.findall(pattern, src))
    return found


def kept_as(src: str, at: int) -> str:
    """The name a text is kept under: ``OLD = "..."``, also inside a list or a table that starts on a line above."""
    depth = 0
    for line in reversed(src[max(0, at - 3000) : at].split("\n")):
        depth += len(re.findall(r"[(\[{]", line)) - len(re.findall(r"[)\]}]", line))
        if m := re.match(r"\s*(?:export |pub |static |const |let |var |readonly |final )*([A-Za-z_]\w*)\s*(?::[^=\n]*)?\s*=(?![=>])", line):
            opens = re.match(r"[^=]*=\s*&?((?:new )?[\w.]*!?[(\[{])?", line)
            return m[1] if depth >= 0 and (depth == 0 or opens and opens[1]) else ""
        if depth <= 0 and line.strip() and not re.search(r"(^\s*[rbufRBUF]*[\"'`]|,)\s*$", line):
            return ""
    return ""


_everywhere: dict[Path, set[str]] = {}


def compared_everywhere() -> set[str]:
    """Constants (IN CAPITALS) that any program of the repository compares: one file may keep what another looks for."""
    if ROOT not in _everywhere:
        found: set[str] = set()
        for name in files([], all_of_them=True):
            if name.endswith((".py", ".ts", ".js", ".mjs", ".svelte", ".rs")):
                found |= compared_names((ROOT / name).read_text(encoding="utf-8", errors="replace"))
        _everywhere[ROOT] = {n for n in found if n.isupper()}
    return _everywhere[ROOT]


def in_code_span(text: str, at: int) -> bool:
    """Between backticks or in <code>. All of the paragraph is read: with a part of it the pairs would be others."""
    start, end = text.rfind("\n\n", 0, at) + 1, text.find("\n\n", at)
    if (end if end != -1 else len(text)) - start > 20000:
        return True  # nobody can tell in time
    paragraph = text[start : end if end != -1 else len(text)]
    spans = re.finditer(r"(?<!`)(`+)(?!`).+?(?<!`)\1(?!`)", paragraph, re.S)
    return in_tag(text, at, "code") or any(x.start() < at - start < x.end() for x in spans)


def in_tag(src: str, at: int, tag: str) -> bool:
    return src.rfind(f"<{tag}", 0, at) > src.rfind(f"</{tag}", 0, at)


SAYS = re.compile(r"(?:^|[;&|{]|\b(?:then|do|else))\s*(echo|printf|die|fail|say|step|log|warn|error|usage|throw|Write-\w+)\b[^;|&]*$")


# Where a program tells a person something: the name of a function, or of what is set.
TELLS = re.compile(
    r"""(\w*Error|\w*Warning|\w*Exception|print|say|log|warn|warning|info|fail|die|notify|toast|input|_out|confirm|alert|usage|println!|eprintln!"""
    r"""|print!|panic!|bail!|anyhow!|error)$"""
)
TOLD = re.compile(
    r"""(help|metavar|epilog|desc|description|title|subtitle|label|message|msg|fix|hint|text|summary|notes?|tooltip|placeholder|about|caption|heading"""
    r"""|aria-label|lines|detail|details|what|said|empty|shortDescription|markdownDescription)$"""
)
STRINGS = {
    ".py": re.compile(r"""#[^\n]*|[rRbBuUfF]{0,2}(\"{3}|'{3}|"|')(?:\\.|(?!\1)[^\\])*(?:\1|\Z)""", re.S),
    "": re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|\$\{(?:[^{}`]|`[^`]*`|\{[^{}]*\})*\}|[^`\\])*`""", re.S),
}  # fmt: skip


@functools.lru_cache(maxsize=4)
def bare(src: str, ending: str) -> tuple[str, list[tuple[int, int]]]:
    """A program with its strings as ``\\1`` and its comments as spaces, and where the strings are."""
    where: list[tuple[int, int]] = []

    def hide(m: re.Match) -> str:
        if m[0].startswith(("#", "//", "/*")):
            return re.sub(r"[^\n]", " ", m[0])
        where.append(m.span())
        return "\1" * len(m[0])

    return STRINGS.get(ending, STRINGS[""]).sub(hide, src), where


CLOSES = {")": "(", "]": "[", "}": "{"}


def is_told(path: str, src: str, at: int) -> bool:
    """Whether the string at this place of a program is surely for a person: what a page shows, what an error or a
    help says. Not what is returned, kept in a table, matched or sent: another part may look for it."""
    is_page = path.endswith((".svelte", ".html", ".svg", ".wxs", ".plist"))
    if is_page and re.search(r"[>}]\s*$", src[max(0, at - 1) : at]) or path.endswith(".py") and not src[:at].strip("rRfF\"' \n"):
        return True  # the text of a page; what a program says of itself
    if is_page and (m := re.search(r"([\w:|@.-]+)\s*=\s*[\"']$", src[max(0, at - 60) : at])) and SEEN_ATTRIBUTES.match(m[1]):
        return True
    code, where = bare(src, ".py" if path.endswith(".py") else "")
    if not (span := next(((a, z) for a, z in where if a <= at < z), None)):
        return is_page and src[at - 1 : at] not in tuple("\"'`")
    a, z = span
    for _ in range(6):  # from the string outwards
        while m := re.match(r"\s*\+?\s*\x01+", code[z : z + 3000]):  # strings beside each other are one
            z += m.end()
        if re.match(r"\s*(==|!=|=>|\.|\[|\||not in\b|in\b|and\b|&&|<|>|:)", code[z : z + 40]) and not (re.match(r"\s*:", code[z : z + 40]) and "?" in code[max(0, a - 200) : a]):
            return False
        i, depth, start = a - 1, 0, max(0, a - 4000)
        comma = None
        while i >= start:
            c = code[i]
            if c in ")]}":
                depth += 1
            elif c in "([{":
                if not depth:
                    break
                depth -= 1
            elif not depth and c == "," and comma is None:
                comma = i
            elif not depth and (c == ";" or c == "\n" and comma is None and not re.search(r"[\x01+?:=,|&(\[{\\]\s*$", code[max(start, i - 80) : i]) and code[i + 1 : a].strip("\x01+ \t\n")):
                break
            i -= 1
        opener = code[i] if i >= 0 and code[i] in "([{" else ""
        part = src[(comma if comma is not None else i) + 1 : a] if opener or comma is not None else src[i + 1 : a]
        hidden = code[a - len(part) : a]
        name = re.match(r"""\s*(?:return\s+)?(?:(?:export|const|let|var|static|pub)\s+)*["']?([\w.-]+?)["']?\s*(?::\s*(?:str|string)\s*)?(\+?=(?!=)|:(?!:))\s*""", part)
        value = hidden[name.end() :] if name else hidden
        if not re.fullmatch(r"(?s)[\x01+\s]*|.*\belse\s+[\x01+\s]*|.*\?\s*|.*\?.*:\s*|.*(\|\||\?\?|\bor)\s*", value):
            return False
        if name:
            last = name[1].rpartition(".")[2]
            set_here = "=" in name[2] and (comma is None or opener != "(")  # not an argument of a call
            return bool(TOLD.match(last)) and not (set_here and last in compared_names(src))
        if opener == "(":
            if callee := re.search(r"([\w.]+!?)\s*$", code[max(0, i - 80) : i]):
                before = code[max(0, i - 80) : i][: callee.start()]
                parts = callee[1].split(".")
                return bool(TELLS.match(parts[-1]) or re.search(r"\braise\s+$", before) or parts[-1] in ("append", "push", "extend") and parts[:-1] and TOLD.match(parts[-2]))
        elif opener == "[":
            if re.search(r"[\w)\]\x01]$", code[max(0, i - 1) : i]):
                return False
        elif opener == "{":  # a page shows what stands in braces
            return is_page and comma is None and code.rfind("<script", 0, i) <= code.rfind("</script", 0, i) and src[i + 1 : i + 2] not in tuple("#@:/") and (
                code[max(0, i - 1) : i] not in ("=", "$") or bool((m := re.search(r"([\w:|@.-]+)=$", src[max(0, i - 60) : i])) and SEEN_ATTRIBUTES.match(m[1]))
            )
        else:
            return False
        close, depth = i, 0
        while close < len(code):  # on from the bracket, as if it were the string
            depth += (code[close] in "([{") - (code[close] in ")]}")
            close += 1
            if not depth:
                break
        a, z = i, close
    return False


def told_data(path: str, src: str, at: int) -> bool:
    """The same for JSON, TOML and YAML: the value of a key that is there to be read."""
    line = src[src.rfind("\n", 0, at) + 1 :].partition("\n")[0]
    if path.endswith(".toml") and "#" in src[src.rfind("\n", 0, at) + 1 : at]:
        return True
    if path.endswith((".json", ".webmanifest")):
        return bool((m := re.search(r'"([\w-]+)"\s*:\s*"$', src[max(0, at - 80) : at])) and TOLD.match(m[1]))
    keys = [*re.finditer(r"([\w-]+)[\"']?\s*[:=](?=\s)", src[at - len(src[src.rfind("\n", 0, at) + 1 : at]) : at])]
    if keys and TOLD.match(keys[0][1]) or any(TOLD.match(k[1]) and k.end() > 0 for k in keys[-1:]):
        return True
    deep = len(line) - len(line.lstrip())
    for above in reversed(src[max(0, at - 6000) : at].split("\n")[:-1]):  # a text over several lines
        if not above.strip():
            continue
        if m := re.match(r"(\s*)(?:- )?[\"']?([\w-]+)[\"']?\s*[:=]\s", above + " "):
            return len(m[1]) < deep and not re.match(r"\s*- ", line) and bool(TOLD.match(m[2])) or path.endswith(".toml") and bool(TOLD.match(m[2]))
    return False


def doubt(path: str, src: str, at: int, text: str, m: re.Match, code: list[tuple[int, int]]) -> str:
    """Why this one is for a person, or "". Whatever is not known for sure has a reason here."""
    if GENERATED.fullmatch(path):
        return "a generated file"
    program, place = path.endswith(PROGRAMS), at + m.start()
    if path.endswith((".svelte", ".html")):
        if in_tag(src, place, "pre"):
            return "in a block of code"
        if in_tag(src, place, "code") and not m["typed"]:
            return "a name in code?"
    if program and "```" in text[: m.start()]:
        return "in a block of code"
    if any(a <= m.start() < z for a, z in code):
        return "in a block of code"
    line = line_at(text[max(0, m.start() - 600) : m.end() + 600], min(m.start(), 600))
    if SQL.search(text if program and len(text) < 2000 else line):
        return "SQL?"
    if program:
        after = src[at + len(text) :][:20]
        if COMPARED.search(src[max(0, at - 90) : at]) or src[at - 1 : at] == "/" or IN.match(src[at + len(text) :][:330]):
            return "a comparison: does the old text exist in files?"
        if re.match(r"""["']\s*\]""", after) and re.search(r"[\w)\]]\[[rbuf]?.$", src[max(0, at - 6) : at]) or (
            not re.search(r"\s", text) and re.match(r"""["']\s*:""", after) and re.search(r"[{,]\s*.$", src[max(0, at - 90) : at])
        ):
            return "the name of a field?"
        if text.strip() in ("profile", "profiles") and (t := next((t for t in ONE_TITLE.finditer(src, max(0, at - 60), at + 60) if t.start("word") == at), None)):
            if not path.endswith((".svelte", ".html")) or t["is"] == ":" or in_tag(src, at, "script"):
                return "a title, or a name another line compares?"
        said_by = src[src.rfind("\n", 0, at) + 1 : at]
        if path.endswith((".sh", ".ps1")) and ("$(" in said_by or not (SAYS.search(said_by) or not said_by and re.search(r"^\s*cat\b.*\n$", src[max(0, at - 300) : at], re.M))):
            return "what does the command do with it?"
        name = kept_as(src, at)
        if name and (name in compared_names(src) or name.isupper() and name in compared_everywhere()):
            return f"kept as {name}, which is compared: does the old text exist in files?"
        if not path.endswith((".sh", ".ps1")) and not ONE_OR_MORE.match(src, at) and not is_told(path, src, at):
            return "for a person, or for a program?"
    elif path.endswith((".json", ".webmanifest", ".toml", ".yaml", ".yml", ".cff")) and not told_data(path, src, at if path.endswith((".json", ".webmanifest")) else place):
        return "for a person, or for a program?"
    word = m["typed"]
    if word and word.startswith("--"):
        return "" if in_rushes_command(text, m.start()) else "an option of which command?"
    if word and text[: m.start()].endswith(".rushes-"):
        return "the name of a file in a program?" if program and not re.search(r"\s", text.strip()) else ""
    if word and text[: m.start()].endswith("<"):
        known = re.search(r"/_rushes/<$|\s(-p|--profile|--style)[ =]<$", text[: m.start()]) and "_rushes/<" in text[: m.start()][-10:]
        return "" if known or in_rushes_command(text, m.start()) else "of which command?"
    if word:
        return "" if CALL.search(text[max(0, m.start() - 9) : m.end()]) else "of which command?"
    if m["either"]:
        return "a path, or two words?"
    if pair := ONE_OR_MORE.match(src, at):
        return "" if re.search(r"[=<>]\s*\d", pair[0]) else "one and more of them, or two names?"
    if path.endswith((".md", ".txt")) and in_code_span(text, m.start()):
        return "a name in code?"
    if m["part"]:
        return "" if re.search(r"\b(per|my)-$", text[: m.start()]) else "another kind of profile?"
    if a_piece(path, src, at, text):
        return "a piece of a longer text"
    if text.strip() == m[0]:  # the whole of a title or a label
        return "the name of a field?" if path.endswith((".yaml", ".yml", ".json", ".webmanifest", ".cff")) else ""
    if path.endswith((".yaml", ".yml", ".json")) and re.match(r"\s*(,|\b(and|or|nor)\b)\s*(?!(a|an|the|its|your|this|that|their|every|no|then|it|is|so)\b)[a-z]", text[m.end() :]):
        return "a field among others?"
    return "" if plain_noun(text, m) else "a field, or another kind of profile?"


# the same in a program: title: "profile". Not a type (title: 'profile' | 'preset'). Another line may compare it: a person decides
ONE_TITLE = re.compile(
    r"""\b(title|label|description|summary|placeholder|alt)["']?\s*(?P<is>[:=])\s*(["'`])(?P<word>profiles?)\3(?!\s*(\||[=!]=))"""
)


def spans(path: str, src: str) -> Iterator[Span | int]:
    yield from READERS[Path(path).suffix](src)
    if path.endswith(PROGRAMS):
        code = "" if path.endswith((".svelte", ".html")) else bare(src, ".py" if path.endswith(".py") else "")[0]
        for m in ONE_TITLE.finditer(src):
            before = src[max(0, m.start() - 200) : m.start()].rpartition("\n")[2]
            if re.search(r"\b(type|interface)\s+\w+\b[^=;]*[={]", before) or not code and src.rfind("<!--", 0, m.start()) > src.rfind("-->", 0, m.start()):
                continue
            if not code and in_tag(src, m.start(), "script"):
                start = src.rfind("<script", 0, m.start())
                body = src[start : behind(src, "</script>", start)]
                if bare(body, "")[0][m.start("is") - start] != m["is"]:
                    continue
            if not code or code[m.start("is")] == m["is"]:  # not in a comment, or in a text about it
                yield m.start("word"), m["word"]
        for m in ONE_OR_MORE.finditer(src):
            yield m.start(), m[0].replace('"', " ").replace("'", " ")
    else:
        code_too = blocks(path, src) if path.endswith((".md", ".txt")) else None  # there it is JSON: the name of a field
        for m in ONE_WORD.finditer(src):
            if code_too is None or not in_code_span(src, m.start()) and not any(a <= m.start() < z for a, z in code_too):
                yield m.start("word"), m["word"]


passed_over: set[tuple[str, int]] = set()  # places of a reviewed other meaning: counted, so that nothing is skipped unsaid


def a_piece(path: str, src: str, at: int, text: str) -> bool:
    """The word alone in a string of a program that is put together with another: ``"your " "profile"``."""
    if not path.endswith(PROGRAMS) or text.strip().lower() not in ("profile", "profiles"):
        return False
    before, after = src[max(0, at - 60) : at], src[at + len(text) :][:60]
    return bool(re.search(r"""["'`]\s*(\+\s*)?[rfRF]?["'`]$""", before) or re.match(r"""["'`]\s*(\+|[rfRF]?["'])""", after))


def in_a_sentence(text: str, m: re.Match, code: list[tuple[int, int]]) -> bool:
    """``Choose a "profile"`` in a document: the word in quotes, but not in code, which quotes the names of fields."""
    if text[m.start() - 1] == "`" or re.match(r"[\"']\s*[:=]", text[m.end() :][:4]):
        return False
    return not in_code_span(text, m.start()) and not any(a <= m.start() < z for a, z in code)


def two_words(text: str, m: re.Match) -> bool:
    """``profile/preset`` between spaces, not a part of a longer path or address."""
    chars = r"[\w/.<>*{}@:$#?=~\0\\-]*"
    whole = re.search(chars + "$", text[: m.start()][-120:])[0] + re.match(chars, text[m.start() :][:120])[0]
    return bool(re.fullmatch(r"[A-Za-z]+/[A-Za-z]+[.:?]?", whole)) and not (ROOT / whole.rstrip(".:?")).exists()


def hits(path: str, src: str) -> list[Hit]:
    found = []
    for part in spans(path, src):
        if isinstance(part, int):
            continue
        at, text = part
        if path.endswith((*PROGRAMS, ".json")):
            text = re.sub(r"(?<!\\)\\[nrt]", "  ", text)
        code = blocks(path, text)
        for m in WORD.finditer(text):
            if KEEP in line_at(src, at + m.start()):
                continue
            line = text[text.rfind("\n", 0, m.start()) + 1 : m.start()]
            if m["either"] and (not two_words(text, m) or path.endswith((".md", ".txt")) and line.count("`") % 2):
                continue
            if text[m.start() - 1 : m.start()] == "[" and re.match(r"\](?!\()", text[m.end() : m.end() + 2]):
                continue
            quoted = not a_piece(path, src, at, text) and NAME.match(text[max(0, m.start() - 1) : m.end() + 2])
            if quoted and not (path.endswith((".md", ".txt")) and in_a_sentence(text, m, code)):
                continue
            if other_meaning(path, text, m):
                passed_over.add((path, at + m.start()))
                continue
            if m["typed"] == "profile" and (file := re.search(r"[\w-]+(?=\.rushes-$)", text[: m.start()][-90:])):
                if (ROOT / f"examples/styles/{file[0]}.rushes-profile.toml").exists():
                    continue  # the name of a file that is there
            a = max((s.end() for s in SENTENCE.finditer(text, max(0, m.start() - 1000), m.start())), default=max(0, m.start() - 1000))
            z = s.start() if (s := SENTENCE.search(text, m.end(), m.end() + 1000)) else min(len(text), m.end() + 1000)
            around = text[max(a, m.start() - 160) : min(z, m.end() + 160)]
            why = "a field? Then write it as code, in backticks" if quoted else doubt(path, src, at, text, m, code)
            if not why and not m["typed"] and STYLE.search(around):
                why = "says style already"
            twice = f"[{why}] " if why else ""
            found.append(Hit(path, src, at + m.start(), m[0], around, twice))
            if path.endswith(PROGRAMS) and len(text) < 500:
                found[-1].whole = text.strip()
    return list({h.at: h for h in found}.values())


def other_meaning(path: str, text: str, m: re.Match) -> bool:
    """Whether a reviewed pattern is on this line. The one for every file has to be about this very word."""
    start = text.rfind("\n", 0, m.start()) + 1
    line = line_at(text, m.start())
    if len(line) > 4000:
        cut = max(0, m.start() - start - 2000)
        start, line = start + cut, line[cut : cut + 4000]
    for name, pattern, _why in OTHER_MEANINGS:
        found = re.finditer(pattern, line) if re.match(name, path) else ()
        if any(name != "." or f.start() < m.end() - start and f.end() > m.start() - start for f in found):
            return True
    return False


def files(asked: list[str], all_of_them: bool = False) -> list[str]:
    here = [str(Path(a).resolve()) for a in asked]
    if missing := [a for a, p in zip(asked, here) if not Path(p).exists()]:
        sys.exit(f"not found: {', '.join(missing)}")
    if outside := [a for a, p in zip(asked, here) if not Path(p).is_relative_to(ROOT)]:
        sys.exit(f"not in this repository: {', '.join(outside)}")
    known = subprocess.run(["git", "ls-files", "-zco", "--exclude-standard", "--", *here], cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
    names = sorted(n for n in known.stdout.split(BLANK) if Path(n).suffix in READERS and (ROOT / n).is_file())
    if asked or all_of_them:
        return [n for n in names if not re.match(ALWAYS, n)]
    return [n for n in names if READ.fullmatch(n) and not any(re.match(p, n) for p, _why in LEFT_ALONE)]


def named(paths: list[str]) -> tuple[list[str], dict[str, set[int]]]:
    """The paths, and the lines asked for in some of them: ``docs/a.md:12``, as this script prints them."""
    plain, lines = [], {}
    for p in paths:
        m = re.fullmatch(r"(.+?):(\d+):?", p)
        if m and not Path(p).exists():
            lines.setdefault(str(Path(m[1]).resolve()), set()).add(int(m[2]))
            p = m[1]
        else:
            lines[str(Path(p).resolve())] = set()  # the whole file, whatever else is said of it
        plain.append(p)
    return plain, {p: n for p, n in lines.items() if n}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fix", action="store_true", help="write style where it is sure")
    ap.add_argument("--all", action="store_true", help="with --fix and a file or file:line: also where it is not sure")
    ap.add_argument("paths", nargs="*", help="files, folders or file:line to read instead of every text people read")
    args = ap.parse_args()
    if args.all and not (args.fix and args.paths):
        ap.error("--all goes with --fix and the files or lines you have read (docs/a.md:12)")
    paths, lines = named(args.paths)
    left: list[Hit] = []
    waiting: list[Hit] = []
    changed = 0
    passed_over.clear()
    read = {}
    for name in files(paths):
        src = (ROOT / name).read_bytes().decode("utf-8", "surrogateescape")
        if not re.search("profile", src, re.I):
            continue
        try:
            read[name] = src, hits(name, src)
        except (RecursionError, ValueError, IndexError) as e:
            read[name] = src, [Hit(name, src, src.lower().find("profile"), "", "", f"[this file could not be read: {type(e).__name__}] ")]
    looked_for = {
        run.strip()
        for _src, found in read.values()
        for h in found
        if "a comparison" in h.twice
        for run in re.findall(r"[\w' -]*profiles?[\w' -]*", h.whole, re.I)  # what stays the same in "no profile called (\w+)"
        if len(run.split()) > 1
    }
    for name, (src, found) in read.items():
        for h in found:
            if not h.twice and h.whole and any(x in h.whole for x in looked_for):
                h.twice = "[another place looks for this text] "
        if only := lines.get(str((ROOT / name).resolve())):
            found = [h for h in found if h.line in only]
        waits = [h for h in found if any(name == f and text in h.around for f, text in WAITING)]
        waiting += waits
        found = [h for h in found if h not in waits]
        now = [h for h in found if args.fix and (args.all or not h.twice)]
        left += [h for h in found if h not in now]
        put = {(h.at, h.old, new_word(h.old)) for h in now}
        if name.endswith(".md"):
            links = {link[1]: link for h in reversed(now) if (link := old_link(src, h.at))}  # the first of two equal headings
            put |= {(start, "", anchor) for start, anchor in links.values()}
        for h in now if name.endswith((".md", ".txt")) else []:  # a comment behind a command keeps its column
            if m := re.search(r"  (?=# )", src[h.at :].partition("\n")[0]):
                put.add((h.at + m.start(), "", " " * sum(len(x.old) - len(new_word(x.old)) for x in now if x.line == h.line)))
        for at, old, new in sorted(put, reverse=True):
            src = src[:at] + new + src[at + len(old) :]
        if now:
            (ROOT / name).write_bytes(src.encode("utf-8", "surrogateescape"))
            changed += len(now)
    places = Counter(h.path for h in left if GENERATED.fullmatch(h.path))
    print("".join(f"{h}\n" for h in dict.fromkeys(str(h) for h in left if h.path not in places)), end="")
    print("".join(f"{p}: a generated file, {n} place(s): write it again after --fix (step 3 of the first lines)\n" for p, n in places.items()), end="")
    merging = os.environ.get(MERGING) == "1"
    print("".join(f"{h.path}:{h.line}: [WAITING] {h.around}\n" for h in waiting), end="")
    if WAITING and not paths:
        if len(waiting) < len(WAITING):
            print(f"{len(WAITING) - len(waiting)} of the texts in WAITING are gone: take them out of it")
    print(
        f"{changed} changed, {len(left)} left"
        + (f", {len(waiting)} waiting" if waiting else "")
        + (f" ({len(passed_over)} passed over: another meaning, reviewed in OTHER_MEANINGS)" if passed_over else "")
    )
    if left:
        print('Say "style" by hand, or run: python3 scripts/style_word.py --fix (its first lines say more)')
    if WAITING and not paths and not merging:
        print(f"WAITING in scripts/style_word.py is not empty: reword its texts and empty it. Only while merges go on: {MERGING}=1")
        return 1
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
