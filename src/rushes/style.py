"""``rushes style import <folder>``: a brand kit folder becomes ``brand.toml``, a profile and ``tokens.json``.

Fonts (``.ttf``/``.otf``) give the family name and licence from their own name table (IDs 1, 16, 13, 14), or from a
licence text beside them; colours come from a palette file (explicit roles first, otherwise accent = most saturated,
text = lightest, outline = darkest); the logo is ``logo.*``; a ``.cube`` becomes ``picture.lut``. Every written value
carries its provenance (the file it came from, and a font's licence), which ``rushes profile explain`` shows.
"""

from __future__ import annotations

import colorsys
import json
import re
import shutil
import struct
import time
from collections import Counter
from pathlib import Path

from .contract import RushesError
from .profile_history import snapshot

FONT_EXT = {".ttf", ".otf"}
IMAGE_EXT = {".png", ".svg", ".jpg", ".jpeg", ".webp"}
PALETTE_NAMES = {"colors", "colours", "palette", "brand-colors", "brand-colours"}
PALETTE_EXT = {".txt", ".json", ".css", ".toml"}
ROLES = ("accent", "text", "outline")
HEX = re.compile(r"#([0-9a-fA-F]{6})\b")
ROLE_LINE = re.compile(r"(accent|text|outline)[\w-]*[\"']?\s*[:=]\s*[\"']?#([0-9a-fA-F]{6})", re.I)  # key may be quoted (JSON)
LICENCE_FILE = re.compile(r"(ofl|license|licence|copying)", re.I)
LICENCES = (  # (SPDX id, phrases that identify it in a name table or licence text)
    ("OFL-1.1", ("open font license", "scripts.sil.org/ofl", "openfontlicense.org")),
    ("Apache-2.0", ("apache license",)),
    ("UFL-1.0", ("ubuntu font licence", "ubuntu font license")),
    ("CC0-1.0", ("cc0", "public domain dedication")),
    ("MIT", ("mit license", "permission is hereby granted, free of charge")),
)


def font_names(data: bytes) -> dict[int, str]:
    """The English-or-first strings of an sfnt ``name`` table by name ID; {} for anything that is not one."""
    if len(data) < 12 or data[:4] not in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
        return {}
    (num,) = struct.unpack(">H", data[4:6])
    for i in range(num):
        off = 12 + 16 * i
        if off + 16 > len(data):
            return {}
        tag, _sum, start, length = struct.unpack(">4sIII", data[off : off + 16])
        if tag == b"name":
            return _name_table(data[start : start + length])
    return {}


def _name_table(t: bytes) -> dict[int, str]:
    if len(t) < 6:
        return {}
    _fmt, count, strings = struct.unpack(">HHH", t[:6])
    out: dict[int, tuple[int, str]] = {}
    for i in range(count):
        rec = t[6 + 12 * i : 18 + 12 * i]
        if len(rec) < 12:
            break
        plat, enc, lang, nid, length, off = struct.unpack(">6H", rec)
        raw = t[strings + off : strings + off + length]
        if plat == 3 or plat == 0:  # Windows / Unicode: UTF-16BE
            text, rank = raw.decode("utf-16-be", "replace"), 0 if (plat == 3 and lang == 0x409) else 1
        elif plat == 1 and enc == 0:  # Mac Roman
            text, rank = raw.decode("mac_roman", "replace"), 2
        else:
            continue
        if nid not in out or rank < out[nid][0]:
            out[nid] = (rank, text)
    return {k: v for k, (_r, v) in out.items()}


def licence_of(text: str) -> str | None:
    low = text.lower()
    return next((spdx for spdx, cues in LICENCES if any(c in low for c in cues)), None)


def read_font(path: Path) -> dict:
    """``{file, family, licence, licence_source}``; family falls back to the file stem, licence to a licence text in
    the same folder, then ``unknown``."""
    names = font_names(path.read_bytes())
    family = names.get(16) or names.get(1) or path.stem.split("-")[0]
    lic = licence_of(" ".join(names.get(i, "") for i in (13, 14)))
    src = "name table" if lic else ""
    if lic is None:
        lic, src = _licence_file(path, family)
    return {"file": path.name, "family": family, "licence": lic or "unknown", "licence_source": src or "none found"}


def _licence_file(font: Path, family: str) -> tuple[str | None, str]:
    """The licence of ``font`` from a licence text beside it: a file named after the font (its file stem or family)
    wins; otherwise the folder's licence files must all name the same licence. Licence files that disagree name no
    font (``None``, and the files are listed), since nothing says which file goes with which font."""
    found = {}
    for f in sorted(font.parent.iterdir()):
        if f.is_file() and LICENCE_FILE.search(f.name) and f.suffix.lower() not in FONT_EXT:
            lic = licence_of(f.read_text(errors="replace", encoding="utf-8"))
            if lic:
                found[f.name] = lic
    keys = {k for k in (font.stem.split("-")[0], family) if k}
    keys = {k.lower().replace(" ", "") for k in keys}  # whole name tokens: font "A" is not in "LICENSE-Apache.txt"
    own = {n: lic for n, lic in found.items() if keys & set(re.split(r"[^a-z0-9]+", n.lower()))}
    pool = own or found
    lics = set(pool.values())
    if len(lics) == 1:
        return lics.pop(), ", ".join(pool)
    if lics:
        return None, "conflicting licence files: " + ", ".join(f"{n} ({lic})" for n, lic in pool.items())
    return None, ""


def _hsv(h: str) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(*(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)))


def _luma(h: str) -> float:
    r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def colour_roles(text: str) -> dict[str, str]:
    """``{accent, text, outline}`` as ``#RRGGBB``: roles named in the palette win; the rest are the most saturated, the
    lightest and the darkest of the remaining colours (ties: first in the file). Fewer colours leave roles unset."""
    roles = {m.group(1).lower(): "#" + m.group(2).upper() for m in ROLE_LINE.finditer(text)}
    seen = list(dict.fromkeys("#" + h.upper() for h in HEX.findall(text)))
    free = [c for c in seen if c not in roles.values()]
    pick = {
        "accent": lambda cs: max(cs, key=lambda c: (_hsv(c[1:])[1] * _hsv(c[1:])[2], -cs.index(c))),
        "text": lambda cs: max(cs, key=lambda c: (_luma(c[1:]), -cs.index(c))),
        "outline": lambda cs: min(cs, key=lambda c: (_luma(c[1:]), cs.index(c))),
    }
    for role in ROLES:
        if role not in roles and free:
            roles[role] = pick[role](free)
            free.remove(roles[role])
    return roles


def scan(folder: Path) -> dict:
    """What the kit holds: fonts, palette (with roles and the file), logo, LUT. Pure reading, no writes."""
    files = sorted(p for p in folder.rglob("*") if p.is_file())
    fonts = [read_font(p) | {"path": str(p)} for p in files if p.suffix.lower() in FONT_EXT]
    pal = next((p for p in files if p.stem.lower() in PALETTE_NAMES and p.suffix.lower() in PALETTE_EXT), None)
    logo = next((p for p in files if p.stem.lower() == "logo" and p.suffix.lower() in IMAGE_EXT), None)
    luts = [p for p in files if p.suffix.lower() == ".cube"]
    for lut in luts:
        head = lut.read_text(errors="replace", encoding="utf-8")[:4096]
        if not re.search(r"^\s*LUT_3D_SIZE\s+\d+", head, re.M):
            raise RushesError("usage", f"{lut}: not a 3D .cube LUT (no LUT_3D_SIZE line)", fix="export the LUT as a 3D .cube")
    return {
        "fonts": fonts,
        "palette": {"file": str(pal), "roles": colour_roles(pal.read_text(errors="replace", encoding="utf-8"))} if pal else None,
        "logo": str(logo) if logo else None,
        "lut": str(luts[0]) if luts else None,
        "skipped_luts": [str(p) for p in luts[1:]],
    }


def _toml(v: object) -> str:
    return json.dumps(v)  # TOML basic strings are JSON strings for these values (paths, names, hex colours)


def import_kit(folder: Path, out: Path, *, name: str, extends: str, force: bool = False) -> dict:
    """Write ``brand-<name>.toml``, ``<name>.toml`` and ``<name>.tokens.json`` into ``out``. Returns the tokens and the
    warnings. A name whose files exist is refused before anything is written; with ``force`` each existing file is
    first copied to ``<file>.bak-<UTC time>`` (listed under ``backups``)."""
    folder, out = folder.resolve(), out.resolve()
    targets = [out / f"brand-{name}.toml", out / f"{name}.toml", out / f"{name}.tokens.json"]
    there = [t for t in targets if t.exists()]
    if there and not force:
        raise RushesError(
            "usage",
            f"profile {name!r} exists: {', '.join(t.name for t in there)} in {out}",
            fix="pick another --name, or add --force to replace them (each is kept as <file>.bak-<time> first)",
        )
    if not folder.is_dir():
        raise RushesError("usage", f"brand kit folder not found: {folder}", fix="pass the folder that holds the kit")
    if (mine := out / f"{name}.toml").exists():
        from . import profile_proposal, profiles  # noqa: PLC0415

        keep_as = "import it yourself, or under another --name"
        profile_proposal.keep_what_is_asked(
            lambda: profiles.load(str(mine), [str(out)], validate_it=False), lambda: profiles.load(extends, [str(out)]), keep_as
        )
    kit = scan(folder)
    warnings: list[str] = []
    brand: dict[str, str] = {}
    prov: dict[str, str] = {}
    rel = lambda p: Path(p).relative_to(folder).as_posix()  # noqa: E731
    if kit["fonts"]:
        by_family = Counter(f["family"] for f in kit["fonts"])
        family = min(by_family, key=lambda k: (-by_family[k], k))  # the family with the most files (styles)
        main = next(f for f in kit["fonts"] if f["family"] == family)
        brand["font"], brand["font_dir"] = family, str(Path(main["path"]).parent)
        prov["font"] = f"{rel(main['path'])} (licence {main['licence']}, from the {main['licence_source']})"
        prov["font_dir"] = f"the folder of {rel(main['path'])}"
        for f in kit["fonts"]:
            if f["licence"] == "unknown":
                warnings.append(f"{rel(f['path'])}: no licence found; check you may use it before publishing")
    if kit["palette"]:
        for role, hexs in kit["palette"]["roles"].items():
            brand[f"{role}_color"] = hexs
            prov[f"{role}_color"] = f"{rel(kit['palette']['file'])} ({role})"
    if kit["logo"]:
        brand["logo"], prov["logo"] = kit["logo"], rel(kit["logo"])
    warnings += [f"{rel(p)}: only one LUT is used ({rel(kit['lut'])})" for p in kit["skipped_luts"]]
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backups = []
    for t in there:  # force: every file replaced is kept first, never lost
        bak = t.with_name(f"{t.name}.bak-{stamp}")
        shutil.copy2(t, bak)
        backups.append(str(bak))
    snapshot(out / f"{name}.toml", "before rushes style import --force")  # nothing to keep when the profile is new
    lines = [f"# written by rushes style import from {folder}", "[brand]"]
    lines += [f"{k} = {_toml(v)}" for k, v in brand.items()]
    lines += ["", "[provenance]"] + [f"{k} = {_toml(v)}" for k, v in prov.items()]
    brand_file = out / f"brand-{name}.toml"  # list_profiles skips brand* files
    brand_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    prof = [
        f"# written by rushes style import from {folder}",
        f"description = {_toml(f'{extends} with the {folder.name} brand kit')}",
        f"extends = {_toml(extends)}",
        f"brand = {_toml(brand_file.name)}",
    ]
    if kit["lut"]:
        prof += ["", "[picture]", f"lut = {_toml(kit['lut'])}", "", "[provenance]", f'"picture.lut" = {_toml(rel(kit["lut"]))}']
    (out / f"{name}.toml").write_text("\n".join(prof) + "\n", encoding="utf-8")
    tokens = {
        "source": str(folder),
        "palette": kit["palette"]["roles"] if kit["palette"] else {},
        "fonts": [
            {k: f[k] for k in ("file", "family", "licence", "licence_source")} | {"path": rel(f["path"])} for f in kit["fonts"]
        ],
        "logo": rel(kit["logo"]) if kit["logo"] else None,
        "lut": rel(kit["lut"]) if kit["lut"] else None,
        "provenance": {
            **{f"brand_values.{k}": v for k, v in prov.items()},
            **({"picture.lut": rel(kit["lut"])} if kit["lut"] else {}),
        },
    }
    (out / f"{name}.tokens.json").write_text(json.dumps(tokens, indent=1) + "\n", encoding="utf-8")
    return {
        "tokens": tokens,
        "warnings": warnings,
        "profile": str(out / f"{name}.toml"),
        "brand": str(brand_file),
        "backups": backups,
    }
