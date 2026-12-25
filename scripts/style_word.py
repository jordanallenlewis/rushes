#!/usr/bin/env python3
"""One word: an editing style is called "style" in every text people read, never "profile" (issue 1121).

    python3 scripts/style_word.py              the check (CI runs it): lists each text that still says profile, exit 1
    python3 scripts/style_word.py --fix        changes them, and leaves the ones a person must read (see below)
    python3 scripts/style_word.py --fix --all  changes those too: read them first

After a merge or a rebase: settle a conflict with the other branch's text, then run --fix, rewrite by hand what it
leaves, and run the check. Tests that quote a changed text follow with `--fix tests ui/tests`: files or folders after
the options are read instead of the usual ones. Write generated files again: `rushes style schema`, `rushes deps docs`, and
with RUSHES_HUB_URL=none `rushes contract --markdown`. tests/test_style_word.py says when a command, an option or a file lost its new name or
its old one.

A sentence that already says "style" is left for a person: with the word twice it may no longer say which is which. So is
a text that is compared with another: files made before may hold the old one, and then both have to be accepted.
Names in code are not text and stay: modules, functions, setting keys, JSON fields, API addresses, stored files,
and the words of a command that a program passes on ("--profile" alone in quotes). A line of code that must
know the old name says so in a comment: `style_word: the old name`. Comments and docstrings are for people who change
Rushes; they are not read here. Where "profile" means something else, add it to OTHER_MEANINGS.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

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
    (r"AGENTS\.md|docs/(profiles|design/GLOSSARY|reference/shared-styles|styles/README)\.md", r"never .rofile|used to be called|old names? of (`rushes style|them)|old (one, )?`\.rushes|the old ending", "says that the old names still work"),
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
# Known and left to the work on that folder: shown, no failure, and gone from here when the text is.
WAITING: list[tuple[str, str]] = [
    ("ui/src/components/styles/FirstStyle.svelte", "Make a profile of your own, or open one you have"),
    ("ui/src/components/styles/FirstStyle.svelte", "Open your profiles"),
    ("ui/src/components/styles/GetStyle.svelte", "You have a profile called"),
    ("ui/src/components/styles/GetStyle.svelte", "It becomes a profile of yours, to choose for any project"),
    ("ui/src/components/styles/GetStyle.svelte", "Name in your profiles"),
]
READ = re.compile(
    r"(src|ui/(src|mock|index|README)|desktop|site|docs|examples|skills|plugins|components|scripts|changelog\.d|\.github/ISSUE)"
    r".*\.(py|svelte|ts|js|mjs|html|svg|rs|md|txt|toml|json|ya?ml)|[^/]+\.(md|txt)|\.github/[^/]+\.md"
)

# A span of a file that is read by people, with everything else in it blanked (same length, so places stay true).
Span = tuple[int, str]
BLANK = "\0"
END = "|"  # blanks a key: what follows it is a text of its own


def blank(text: str, pattern: str, flags: int = 0, by: str = BLANK) -> str:
    return re.sub(pattern, lambda m: by * len(m[0]), text, flags=flags)


# ------------------------------------------------------------------------------------------- programs
ACTIONS = """list show explain diff validate new suggest notes learn history restore export import schema search look get try update
fork remove publish withdraw rate report sign-in sign-out hub draft preview save questions""".split()
PY = re.compile(r"#[^\n]*|(?P<pre>[rRbBuUfF]{0,2})(?P<q>\"\"\"|'''|\"|')(?P<s>(?:\\.|(?!(?P=q)).)*)(?P=q)", re.S)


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
        if said(text) or re.search(r"(\bprint\(|\b(help|metavar|description)=)$", before):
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
    return bool(re.search(r"\s", t)) or t.endswith("my-profile") or t[:1].isupper() or "<profile>" in t or ".rushes-profile" in t


def script(src: str, at: int = 0, end: int | None = None, stop: str = "") -> Iterator[Span | int]:
    """JavaScript, TypeScript and Rust: the strings, also inside `${...}`. Yields the place of ``stop`` last."""
    i, end, depth = at, len(src) if end is None else end, 0
    while i < end:
        c = src[i]
        if src.startswith("//", i):
            i = max(src.find("\n", i, end), i + 2) if "\n" in src[i:end] else end
        elif src.startswith("/*", i):
            i = src.find("*/", i, end) + 2 or end
        elif c == "/" and re.search(r"(^|[=(,:;!&|?{}\[\n]|=>|return)\s*$", src[max(0, i - 40) : i]):
            m = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\n])*\]|[^/\\\n])+/\w*").match(src, i)
            if m and re.search(r"\s", m[0]):
                yield i + 1, m[0][1:].rpartition("/")[0]  # it looks for a text: that text may have changed
            i = m.end() if m else i + 1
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


CODE_ATTRIBUTES = re.compile(r"(class|id|for|href|src|type|rel|key|d|data-.*|on:?[a-z]+|(bind|style|use|class):.*|style|aria-(controls|labelledby|describedby))$")
SEEN_ATTRIBUTES = re.compile(r"(aria-label|title|placeholder|alt|label)$")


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
            i = text_at = src.find("-->", i) + 3 or len(src)
        elif m := re.compile(r"<(script|style)\b[^>]*>(.*?)</\1>", re.S).match(src, i):
            yield from text(i)
            if m[1] == "script" and "ld+json" not in m[0][:60]:
                yield from (p for p in script(src, m.start(2), m.end(2)) if not isinstance(p, int))
            i = text_at = m.end()
        elif re.compile(r"\{/(if|each|await|key|snippet)\b").match(src, i):  # the end of a block, not a regular expression
            yield from text(i)
            i = text_at = src.find("}", i) + 1 or len(src)
        elif src[i] == "{":
            yield from text(i)
            for part in code(i + 1):
                if isinstance(part, int):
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
                            i = part + 1
                        elif not CODE_ATTRIBUTES.match(name) or name.startswith("on"):  # a click can say something
                            yield part
                elif src[i] in "\"'":
                    close = src.find(src[i], i + 1)
                    value = src[i + 1 : close]
                    if "{" in value:
                        j = i + 1
                        while (k := src.find("{", j)) != -1:
                            stop = None
                            for part in code(k + 1):
                                if isinstance(part, int):
                                    stop = part + 1
                                elif not CODE_ATTRIBUTES.match(name):
                                    yield part
                            close = src.find(src[i], stop)
                            if (k2 := src.find("{", stop)) == -1 or k2 > close:
                                break
                            j = k2
                        value = braces(src[i + 1 : close])
                    if SEEN_ATTRIBUTES.match(name) or not CODE_ATTRIBUTES.match(name) and said(value):
                        yield i + 1, value
                    i = close + 1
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
    yield 0, fields(blank(text, r"(?<=[:|] )[a-z][\w|-]*(?=\s*([,}|]|$))|\$ref|\"#/[^\"]*\"", re.M, END))


READERS = {
    ".py": python, ".svelte": page, ".html": page, ".svg": page, ".ts": script, ".js": script, ".mjs": script,
    ".rs": script, ".md": markdown, ".txt": markdown, ".toml": toml, ".json": data, ".yaml": yaml, ".yml": yaml,
}  # fmt: skip

# ------------------------------------------------------------------------------------------- the word
WORD = re.compile(
    r"(?P<typed>(?<=rushes )profile\b(?!-|\.\w)|(?<![\w-])--profile(-path)?(?![\w-])|(?<=\.rushes-)profile(?=\.toml)|(?<=<)profile(?=>))"
    r"|(?<![\w/.$@{\\-])(?<!\w[(|])(?P<word>[Pp]rofiles?|PROFILES?)(?![\w/=(]|\\[^u'\x22]|\.\w|-\w+\.\w|\s=\s|:\s*[{\[]|:\S|\](?!\())|(?<![\w/])(?P<some>profile)(?=\(s\))"
    r"|(?<=[a-z]-)(?P<part>profiles?)(?![\w./=-])"
)
KEEP = "style_word: the old name"  # a comment at the end of a line that must say it, so that something old keeps working
NAME = re.compile(r"[\"'`]profiles?\\?[\"'`]")  # the name of a field, in quotes or as code
STYLE = re.compile(r"(?<![\w.-])styles?(?![\w.=])", re.I)
SENTENCE = re.compile(r"[.!?;](?=\s)|\n\s*\n|\n\s*[-*|#]|\|")


def new_word(old: str) -> str:
    return re.sub("profile", lambda m: "STYLE" if m[0].isupper() else "Style" if m[0][0] == "P" else "style", old, flags=re.I)


def old_link(src: str, at: int) -> tuple[int, str] | None:
    """What keeps a link to a heading working when its words change: its old anchor, and the place for it."""
    start = src.rfind("\n", 0, at) + 1
    heading = re.match(r"#{2,6} (.+)", src[start:])
    if not heading or "o not edit by hand" in src[:2000] or src[:start].count("\n```") % 2:
        return None
    words = re.sub(r"\]\([^)]*\)", "", heading[1]).strip().lower()
    slug = re.sub(r"[^\w -]", "", words).replace(" ", "-")
    anchor = f'<a id="{slug}"></a>\n\n'
    if "\r\n" in src:
        anchor = anchor.replace("\n", "\r\n")
    return None if anchor in src else (start, anchor)


class Hit:
    def __init__(self, path: str, src: str, at: int, old: str, around: str, twice: str):
        self.path, self.at, self.old, self.twice = path, at, old, twice
        self.line, self.around = src.count("\n", 0, at) + 1, " ".join(around.replace(BLANK, "…").split())

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.twice}{self.around}"


PROGRAMS = (".py", ".svelte", ".ts", ".js", ".mjs", ".html", ".rs")
COMPARED = re.compile(
    r"""((\bin|[=!]=|\bcase|(startswith|endswith|startsWith|endsWith|includes|indexOf|replace|find|search|split|partition|index|match|count|compile|remove(pre|suf)fix|\bre\.\w+)\()"""
    r"""\s*([(\[][^)\]\n]*)?|=\s*r)[rfRF]?(["']|\"\"\"|''')$"""
)
IN = re.compile(r"""["']\s*(not in|in|==|!=|===)\s""")
# n === 1 ? 'profile' : 'profiles'. Without a number it can be the name of a page or a field.
ONE_OR_MORE = re.compile(r"""([=<>]\s*\d+\s*)?\?\s*["'](?:profile["']\s*:\s*["']profiles|profiles["']\s*:\s*["']profile)["']|["']profile["']\s+if\b[^"'\n]*\belse\s+["']profiles["']""")


ONE_WORD = re.compile(r"""\b(title|label|description|summary|placeholder|alt)["']?\s*[:=]\s*["']?(?P<word>profiles?)\b(?=["']?\s*([,}>#/]|$))""", re.M)


def spans(path: str, src: str) -> Iterator[Span | int]:
    yield from READERS[Path(path).suffix](src)
    if path.endswith(PROGRAMS):
        for m in ONE_OR_MORE.finditer(src):
            yield m.start(), m[0].replace('"', " ").replace("'", " ")
    else:
        for m in ONE_WORD.finditer(src):
            yield m.start("word"), m["word"]


def hits(path: str, src: str) -> list[Hit]:
    found = []
    for part in spans(path, src):
        if isinstance(part, int):
            continue
        at, text = part
        if path.endswith((*PROGRAMS, ".json")):
            text = re.sub(r"(?<!\\)\\[nrt]", "  ", text)
        compared = path.endswith(PROGRAMS) and (COMPARED.search(src[max(0, at - 90) : at]) or src[at - 1 : at] == "/" or IN.match(src[at + len(text) :][:20]))
        for m in WORD.finditer(text):
            if KEEP in src[at + m.start() :].partition("\n")[0]:
                continue
            if NAME.match(text[max(0, m.start() - 1) : m.end() + 2]):
                continue
            if other_meaning(path, text, m):
                continue
            if m["typed"] == "profile" and (file := re.search(r"[\w-]+(?=\.rushes-$)", text[: m.start()][-90:])):
                if (ROOT / f"examples/styles/{file[0]}.rushes-profile.toml").exists():
                    continue  # the name of a file that is there
            a = max((s.end() for s in SENTENCE.finditer(text, 0, m.start())), default=0)
            z = s.start() if (s := SENTENCE.search(text, m.end())) else len(text)
            around = text[max(a, m.start() - 160) : min(z, m.end() + 160)]
            twice = "[a comparison: does the old text exist in files?] " if compared else ""
            if (pair := ONE_OR_MORE.match(src, at)) and not re.search(r"[=<>]\s*\d", pair[0]):
                twice = "[one and more of them, or two names?] "
            if not twice and not m["typed"] and STYLE.search(around):
                twice = "[says style already] "
            found.append(Hit(path, src, at + m.start(), m[0], around, twice))
    return list({h.at: h for h in found}.values())


def other_meaning(path: str, text: str, m: re.Match) -> bool:
    """Whether a reviewed pattern is on this line. The one for every file has to be about this very word."""
    start = text.rfind("\n", 0, m.start()) + 1
    line = text[start:].partition("\n")[0]
    for name, pattern, _why in OTHER_MEANINGS:
        found = re.finditer(pattern, line) if re.match(name, path) else ()
        if any(name != "." or f.start() < m.end() - start and f.end() > m.start() - start for f in found):
            return True
    return False


def files(asked: list[str]) -> list[str]:
    here = [str(Path(a).resolve()) for a in asked]
    if missing := [a for a, p in zip(asked, here) if not Path(p).exists()]:
        sys.exit(f"not found: {', '.join(missing)}")
    if outside := [a for a, p in zip(asked, here) if not Path(p).is_relative_to(ROOT)]:
        sys.exit(f"not in this repository: {', '.join(outside)}")
    known = subprocess.run(["git", "ls-files", "-zco", "--exclude-standard", "--", *here], cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
    names = sorted(n for n in known.stdout.split(BLANK) if Path(n).suffix in READERS and (ROOT / n).is_file())
    if asked:
        return [n for n in names if not re.match(ALWAYS, n)]
    return [n for n in names if READ.fullmatch(n) and not any(re.match(p, n) for p, _why in LEFT_ALONE)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fix", action="store_true", help="write style where it is clear")
    ap.add_argument("--all", action="store_true", help="with --fix: also where the sentence says style already")
    ap.add_argument("paths", nargs="*", help="files or folders to read instead of every text people read")
    args = ap.parse_args()
    left: list[Hit] = []
    waiting: list[Hit] = []
    changed = 0
    for name in files(args.paths):
        src = (ROOT / name).read_bytes().decode("utf-8", "surrogateescape")
        found = hits(name, src)
        waits = [h for h in found if any(name == f and text in h.around for f, text in WAITING)]
        waiting += waits
        found = [h for h in found if h not in waits]
        now = [h for h in found if args.fix and (args.all or not h.twice)]
        left += [h for h in found if h not in now]
        put = [(h.at, h.old, new_word(h.old)) for h in now]
        if name.endswith(".md"):
            put += {(link[0], "", link[1]) for h in now if (link := old_link(src, h.at))}
        for h in now if name.endswith((".md", ".txt")) else []:  # a comment behind a command keeps its column
            if m := re.search(r"  (?=# )", src[h.at :].partition("\n")[0]):
                put.append((h.at + m.start(), "", " " * (len(h.old) - len(new_word(h.old)))))
        for at, old, new in sorted(put, reverse=True):
            src = src[:at] + new + src[at + len(old) :]
        if now:
            (ROOT / name).write_bytes(src.encode("utf-8", "surrogateescape"))
            changed += len(now)
    print("".join(f"{h}\n" for h in left), end="")
    print(f"{changed} changed, {len(left)} left" + (f", {len(waiting)} known and waiting (WAITING)" if waiting else ""))
    if left:
        print('Say "style", or run: python3 scripts/style_word.py --fix (its first lines say more)')
    return 1 if left else 0


if __name__ == "__main__":
    sys.exit(main())
