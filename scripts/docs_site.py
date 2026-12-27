#!/usr/bin/env python3
"""Build the documentation as a website: every page under docs/ as HTML, with a menu, a search and working links.

    uv run python scripts/docs_site.py --out build/docs-site                     then open build/docs-site/index.html
    uv run python scripts/docs_site.py --out build/docs-site --url https://...   also a sitemap and canonical links

The pages stay plain Markdown that reads well on GitHub; nothing in them is written for this site. The menu comes from
the tables in docs/README.md and the index of each section, so a page is in the menu because an index lists it.
The build fails when a link inside the site leads nowhere. .github/workflows/docs-site.yml publishes the result.
"""

from __future__ import annotations

import argparse
import html
import json
import posixpath
import re
import shutil
import sys
import tempfile
import urllib.parse
from pathlib import Path

import docs_check
from markdown_it import MarkdownIt
from markdown_it.token import Token
from pygments import highlight
from pygments.formatters.html import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

ROOT = Path(__file__).resolve().parent.parent
PARTS = Path(__file__).resolve().parent / "docs_site"  # page.html, site.css, site.js
REPO = "https://github.com/jordanallenlewis/rushes"
MARK = ".rushes-docs-site"  # in a folder this script made, and may replace
LEFT_OUT = {"docs/TODO.md"}  # a list for contributors, made from the issues
# The menu: a heading, the index that fills it, and pages that belong there but lie elsewhere.
MENU = (
    ("Learn", "docs/tutorials/README.md"),
    ("Do", "docs/how-to/README.md"),
    ("Look up", "docs/reference/README.md"),
    ("Understand", "docs/explanation/README.md"),
)


class BrokenLink(Exception):
    pass


def pages(root: Path) -> list[str]:
    return [n for n in docs_check.page_names(root) if n.startswith("docs/") and n not in LEFT_OUT]


def address(name: str) -> str:
    """Where a file of docs/ lies on the site: docs/how-to/README.md -> how-to/index.html."""
    name = name.removeprefix("docs/")
    return re.sub(r"(^|/)README\.html$", r"\1index.html", name.removesuffix(".md") + ".html") if name.endswith(".md") else name


class Site:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.names = pages(root)
        self.files: set[str] = set()  # pictures and data files that a page shows or links
        self.md = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"])
        self.titles = {n: self.title(n) for n in self.names}

    def title(self, name: str) -> str:
        page = docs_check._page(self.root, name)
        for _, line in page.prose:
            if m := re.match(r"^#\s+(.+)$", line):
                return re.sub(r"[`*]|\[([^\]]*)\]\([^)]*\)", lambda m: m[1] or "", m[1]).strip()
        return posixpath.basename(name).removesuffix(".md")

    # ------------------------------------------------ links

    def link(self, name: str, target: str) -> str:
        """The link ``target`` of page ``name`` as it has to read on the site."""
        if re.match(r"^[a-z][a-z0-9+.-]*:|^//|^#", target):
            return target
        path, hash_, anchor = target.partition("#")
        lies = posixpath.normpath(posixpath.join(posixpath.dirname(name), urllib.parse.unquote(path)))
        where = self.root / lies
        if not where.exists():
            raise BrokenLink(f"{name}: {target}")
        if where.is_dir() and f"{lies}/README.md" in self.names:
            lies += "/README.md"
        if lies in self.names or (
            lies.startswith("docs/") and where.is_file() and lies not in LEFT_OUT and where.suffix != ".md"
        ):
            if lies not in self.names:
                self.files.add(lies)
            return posixpath.relpath(address(lies), posixpath.dirname(address(name)) or ".") + hash_ + anchor
        return f"{REPO}/{'tree' if where.is_dir() else 'blob'}/main/{urllib.parse.quote(lies)}{hash_}{anchor}"

    def raw(self, name: str, text: str) -> str:
        """HTML written in a page: its links, too."""

        def one(m: re.Match) -> str:
            return f'{m[1].lower()}="{html.escape(self.link(name, html.unescape(m[3])))}"'

        return re.sub(r"""(?i)\b(href|src|srcset)=(["'])(.+?)\2""", one, text)

    # ------------------------------------------------ one page

    def body(self, name: str) -> tuple[str, list[tuple[int, str, str]], list[tuple[str, str, str]]]:
        """The page as HTML, its headings (level, id, text), and what the search knows of it (id, heading, words)."""
        tokens = self.md.parse((self.root / name).read_text("utf-8"))
        heads: list[tuple[int, str, str]] = []
        seen: dict[str, int] = {}
        found: list[list[str]] = [["", self.titles[name], ""]]
        for i, t in enumerate(tokens):
            for c in t.children or []:
                for attr in ("href", "src"):
                    if (v := c.attrGet(attr)) is not None:
                        c.attrSet(attr, self.link(name, str(v)))
                if c.type == "html_inline":
                    c.content = self.raw(name, c.content)
            if t.type == "html_block":
                t.content = self.raw(name, t.content)
            if t.type == "heading_open":
                inline = tokens[i + 1]
                slug = docs_check.slug(inline.content)
                n = seen.get(slug, 0)
                seen[slug] = n + 1
                slug = f"{slug}-{n}" if n else slug
                t.attrSet("id", slug)
                words = "".join(c.content for c in inline.children or [] if c.type in ("text", "code_inline"))
                heads.append((int(t.tag[1]), slug, words))
                if t.tag != "h1":
                    found.append([slug, words, ""])
            elif t.type == "inline" and tokens[i - 1].type != "heading_open":
                found[-1][2] += " " + "".join(c.content if c.type in ("text", "code_inline") else " " for c in t.children or [])
        out = self.md.renderer.render(self._dressed(tokens), self.md.options, {})
        return out, heads, [(a, b, re.sub(r"\s+", " ", c).strip()) for a, b, c in found]

    def _dressed(self, tokens: list[Token]) -> list[Token]:
        """Coloured code, tables that scroll on their own on a small screen, an anchor behind each heading."""
        out: list[Token] = []
        slug = ""
        for t in tokens:
            if t.type in ("fence", "code_block"):
                t = _html(code(t.content, t.info.split()[0] if t.info.split() else ""))
            elif t.type == "table_open":
                out.append(_html('<div class="wide" tabindex="0" role="region" aria-label="Table">'))
            elif t.type == "heading_open":
                slug = str(t.attrGet("id"))
            elif t.type == "heading_close" and t.tag != "h1":
                out.append(_html(f'<a class="anchor" href="#{slug}" aria-label="Link to this heading">#</a>'))
            out.append(t)
            if t.type == "table_close":
                out.append(_html("</div>"))
        return out

    # ------------------------------------------------ the menu

    def listed(self, index: str) -> list[str]:
        """The pages an index lists, in its order."""
        out = []
        for _, target in docs_check.links(docs_check._page(self.root, index)):
            path = target.partition("#")[0]
            if not path or re.match(r"^[a-z][a-z0-9+.-]*:", path):
                continue
            n = posixpath.normpath(posixpath.join(posixpath.dirname(index), path))
            n = f"{n}/README.md" if (self.root / n).is_dir() else n
            if n in self.names and n != index and n not in out and n not in [i for _, i in MENU] and n != "docs/README.md":
                out.append(n)
        return out

    def menu(self, name: str) -> str:
        here = posixpath.dirname(address(name)) or "."

        def item(n: str, text: str = "") -> str:
            now = ' aria-current="page"' if n == name else ""
            return f'<li><a href="{posixpath.relpath(address(n), here)}"{now}>{html.escape(text or self.titles[n])}</a></li>'

        out = [f"<ul>{item('docs/README.md', 'Start')}</ul>"]
        used: set[str] = set()
        for text, index in MENU:
            mine = [n for n in self._lists[index] if n not in used]
            used |= set(mine)
            is_open = " open" if name == index or name in mine else ""
            items = item(index, "Overview") + "".join(map(item, mine))
            out.append(f"<details{is_open}><summary>{text}</summary><ul>{items}</ul></details>")
        return "\n".join(out)

    # ------------------------------------------------ all of it

    def build(self, out: Path, url: str = "") -> int:
        self._lists = {index: self.listed(index) for _, index in MENU}
        page = (PARTS / "page.html").read_text("utf-8")
        search = []
        written: dict[str, str] = {}
        for name in self.names:
            body, heads, words = self.body(name)
            where = address(name)
            up = posixpath.relpath(".", posixpath.dirname(where) or ".")
            toc = "".join(f'<li class="l{lv}"><a href="#{i}">{html.escape(t)}</a></li>' for lv, i, t in heads if lv in (2, 3))
            first = next((c for _, _, c in words if c), "")
            fill = {
                "title": html.escape(self.titles[name]),
                "about": html.escape(first[:200]),
                "up": up,
                "menu": self.menu(name),
                "body": body,
                "toc": f"<h2>On this page</h2><ul>{toc}</ul>" if toc.count("<li") > 1 else "",
                "source": f"{REPO}/blob/main/{name}",
                "canonical": f'<link rel="canonical" href="{html.escape(url.rstrip("/") + "/" + where)}">' if url else "",
            }
            written[where] = re.sub(r"\{\{(\w+)\}\}", lambda m, fill=fill: fill[m[1]], page)
            if not name.startswith("docs/design/"):
                search += [[where + (f"#{i}" if i else ""), self.titles[name], h, w] for i, h, w in words]
        bad = broken(written, {address(f) for f in self.files})
        if bad:
            raise BrokenLink("\n".join(bad))
        for where, text in written.items():
            (out / where).parent.mkdir(parents=True, exist_ok=True)
            (out / where).write_text(text, "utf-8")
        for f in sorted(self.files):
            (out / address(f)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / f, out / address(f))
        (out / "search.json").write_text(json.dumps(search, ensure_ascii=False, separators=(",", ":")), "utf-8")
        style = (PARTS / "site.css").read_text("utf-8")
        dark, light = (HtmlFormatter(style=s).get_style_defs(".code") for s in ("github-dark", "xcode"))
        dark = re.sub(r"(?m)^\.code \{.*?\}$", "", dark)
        light = re.sub(r"(?m)^\.code \{.*?\}$", "", light)
        # Each in its own query: a colour that one style leaves out must not come from the other.
        colours = "".join(f"\n@media (prefers-color-scheme: {n}) {{\n{s}\n}}\n" for n, s in (("dark", dark), ("light", light)))
        (out / "site.css").write_text(style + colours, "utf-8")
        shutil.copyfile(PARTS / "site.js", out / "site.js")
        for f in ("fonts/Inter-400.woff2", "fonts/Inter-700.woff2", "fonts/OFL-inter.txt"):
            (out / "fonts").mkdir(exist_ok=True)
            shutil.copyfile(ROOT / "site/assets" / f, out / f)
        for f in ("rushes-lockup-horizontal.svg", "rushes-lockup-horizontal-white.svg", "favicon.svg"):
            (out / "brand").mkdir(exist_ok=True)
            shutil.copyfile(ROOT / "docs/assets/brand" / f, out / "brand" / f)
        (out / ".nojekyll").touch()
        if url:
            locs = "".join(f"<url><loc>{html.escape(url.rstrip('/') + '/' + w)}</loc></url>" for w in sorted(written))
            (out / "sitemap.xml").write_text(
                f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{locs}</urlset>\n',
                "utf-8",
            )
        return len(written)


def _html(text: str) -> Token:
    return Token("html_block", "", 0, content=text)


def drawn(mermaid: str) -> str:
    """A flowchart as SVG, top to bottom: each box one row below the last box it waits for, long arrows led around the
    boxes between. Without a script from elsewhere, and small enough for the one kind of diagram the pages hold."""
    arrows = sorted(docs_check.edges(mermaid))
    names = list(dict.fromkeys(n for e in arrows for n in e))
    row: dict[str, int] = {}

    def depth(n: str) -> int:
        if n not in row:
            row[n] = max((depth(a) + 1 for a, b in arrows if b == n), default=0)
        return row[n]

    rows: list[list[str]] = [[] for _ in range(max(map(depth, names)) + 1)]
    for n in names:
        rows[row[n]].append(n)
    paths = []
    for a, b in arrows:  # a point in every row an arrow passes, so that it keeps clear of the boxes there
        steps = [a, *(f"{a}>{b}>{r}" for r in range(row[a] + 1, row[b])), b]
        for r, step in enumerate(steps[1:-1], row[a] + 1):
            rows[r].append(step)
        paths.append(steps)
    near: dict[str, list[str]] = {}
    for steps in paths:
        for x, y in zip(steps, steps[1:], strict=False):
            near.setdefault(x, []).append(y)
            near.setdefault(y, []).append(x)
    place = {n: float(i) for r in rows for i, n in enumerate(r)}
    for turn in range(24):  # order each row by where its neighbours are
        for r in rows if turn % 2 else rows[::-1]:
            r.sort(key=lambda n: sum(place[m] for m in near.get(n, [n])) / len(near.get(n, [n])))
            for i, n in enumerate(r):
                place[n] = i - (len(r) - 1) / 2
    wide, high, w, h = 132, 62, 112, 34
    left = min(place.values())
    x = {n: (place[n] - left) * wide + w / 2 + 4 for n in place}
    size = (max(x.values()) + w / 2 + 4, (len(rows) - 1) * high + h + 8)
    out = []
    for steps in paths:
        points = [(x[n], (row[steps[0]] + i) * high + h / 2 + 4) for i, n in enumerate(steps)]
        d = f"M{points[0][0]:.0f} {points[0][1] + h / 2:.0f}"
        for i, ((x0, y0), (x1, y1)) in enumerate(zip(points, points[1:], strict=False)):
            top = y0 + h / 2 if i == 0 else y0
            end = y1 - h / 2 - 5 if i == len(points) - 2 else y1
            d += f"C{x0:.0f} {(top + end) / 2:.0f} {x1:.0f} {(top + end) / 2:.0f} {x1:.0f} {end:.0f}"
        out.append(f'<path d="{d}" marker-end="url(#tip)"/>')
    for n in names:
        y = row[n] * high + 4
        out.append(f'<rect x="{x[n] - w / 2:.0f}" y="{y}" width="{w}" height="{h}" rx="6"/>')
        out.append(f'<text x="{x[n]:.0f}" y="{y + h / 2 + 5:.0f}">{n}</text>')
    told = "; ".join(
        f"{b} waits for {' and '.join(a for a, c in arrows if c == b)}" for b in names if any(c == b for _, c in arrows)
    )
    return (
        f'<svg class="flow" viewBox="0 0 {size[0]:.0f} {size[1]:.0f}" style="max-width:{size[0] / 16:.1f}rem" role="img" '
        f'aria-label="{told}"><defs><marker id="tip" viewBox="0 0 8 8" refX="4" refY="4" markerWidth="7" markerHeight="7" '
        f'orient="auto"><path d="M0 0L8 4L0 8z"/></marker></defs>{"".join(out)}</svg>\n'
    )


def code(text: str, lang: str) -> str:
    if lang == "mermaid":
        return drawn(text)
    lang = {"sh": "bash", "console": "bash", "": "text"}.get(lang, lang)
    try:
        lexer = get_lexer_by_name(lang)
    except ClassNotFound:
        lexer = get_lexer_by_name("text")
    inner = highlight(text, lexer, HtmlFormatter(nowrap=True))
    button = '<button type="button" class="copy">Copy</button>' if lang in ("bash", "powershell", "toml", "json") else ""
    return f'<div class="code">{button}<pre tabindex="0"><code>{inner}</code></pre></div>\n'


def broken(written: dict[str, str], files: set[str]) -> list[str]:
    """Every link of the finished pages that leads nowhere inside the site."""
    ids = {w: set(re.findall(r'\b(?:id|name)="([^"]+)"', t)) for w, t in written.items()}
    own = files | set(written) | {"site.css", "site.js", "search.json", "fonts", "brand"}
    bad = []
    for where, text in written.items():
        for target in re.findall(r'\b(?:href|src|srcset)="([^"]+)"', re.sub(r"<pre.*?</pre>", "", text, flags=re.S)):
            target = html.unescape(target)
            if re.match(r"^[a-z][a-z0-9+.-]*:|^//", target):
                continue
            path, _, anchor = target.partition("#")
            to = posixpath.normpath(posixpath.join(posixpath.dirname(where), urllib.parse.unquote(path))) if path else where
            if to not in own and to.partition("/")[0] not in ("fonts", "brand"):
                bad.append(f"{where}: {target} is not on the site")
            elif anchor and anchor != "top" and to in ids and urllib.parse.unquote(anchor) not in ids[to]:
                bad.append(f"{where}: {target}: no such heading")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="an empty or new folder")
    ap.add_argument("--url", default="", help="the address the site will have")
    a = ap.parse_args(argv)
    a.out = a.out.resolve()  # a link to a folder: the folder
    if a.out == Path.cwd() or a.out in Path.cwd().parents:
        ap.error("this is the folder you are in: name another one")
    if a.out.exists() and any(a.out.iterdir()) and not (a.out / MARK).is_file():
        ap.error(f"{a.out} holds other files")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.out.parent, prefix=".docs-site-") as tmp:
        new = Path(tmp) / "site"  # beside the old one, which stays until the new one is whole
        new.mkdir()
        try:
            n = Site(ROOT).build(new, a.url)
        except BrokenLink as e:
            print(e)
            return 1
        (new / MARK).write_text("built by scripts/docs_site.py; the next build replaces this folder\n")
        if a.out.exists():
            a.out.rename(Path(tmp) / "old")
        new.rename(a.out)
    print(f"{n} pages in {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
