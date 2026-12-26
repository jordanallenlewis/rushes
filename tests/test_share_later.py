"""A shared style goes on working for years (#824): what a style of format 1 may say today, every later Rushes takes.

``tests/fixtures/share/settings-1.json`` holds that: every shared setting with its limits and choices, and the names a style
can use (built-in profiles, platforms, templates, music). It only ever grows. A setting that has to go needs a new
``share.SCHEMA`` and a step that turns old files into new ones; without that, every style that names it stops loading on
the day Rushes is updated.

    uv run python -m tests.test_share_later     adds what is new to the file; it never takes anything out
"""

import json
from pathlib import Path

import pytest

from rushes import profiles as P
from rushes import share

FILE = Path(__file__).parent / "fixtures" / "share" / f"settings-{share.SCHEMA}.json"


def _choices(rule: share.Rule, node: dict) -> list:
    """The fixed values a setting, or an entry of its list, can have in a shared style."""

    def named(n: dict) -> list:
        return n.get("enum", []) + ([n["const"]] if "const" in n else []) + [c for sub in n.get("anyOf", []) for c in named(sub)]

    ok = lambda v: share._value_problem(rule, node, v) is None  # noqa: E731
    return [c for c in named(node) if ok(c)] + [c for c in named(node.get("items", {})) if ok([c])]


def _kinds(node: dict) -> list[str]:
    kinds = node.get("type", [])
    return sorted({*(kinds if isinstance(kinds, list) else [kinds]), *(k for sub in node.get("anyOf", []) for k in _kinds(sub))})


def now() -> dict:
    from rushes.audio.soundpack import BEDS

    settings = {}
    for key, node in share.schema_leaves():
        rule = share.rule_of(key)
        if rule and rule.cls == "shared":
            row = {"kinds": _kinds(node), "choices": _choices(rule, node)}
            settings[key] = row | ({"limits": [rule.lo, rule.hi]} if rule.lo is not None else {})
    return {
        "settings": settings,
        "names": {
            "extends": sorted(share._builtin_names()),
            "platforms": sorted(f.stem for f in (P.BUILTIN / "platforms").glob("*.toml")),
            "templates": sorted(share._templates()),
            "music": sorted(BEDS),
            "eq": sorted(share._EQ),
            "works_best_with": sorted(share._families()),
        },
    }


def lost(old: dict, new: dict) -> list[str]:
    """What a style could say then and cannot say now."""
    out = [f"{what}: {n}" for what, names in old["names"].items() for n in names if n not in new["names"][what]]
    for key, was in old["settings"].items():
        row = new["settings"].get(key)
        if row is None:
            out.append(f"{key} is gone, or no longer shared")
            continue
        out += [f"{key} no longer takes {x!r}" for x in was["choices"] if x not in row["choices"]]
        out += [f"{key} is no longer a {k}" for k in was["kinds"] if k not in row["kinds"]]
        if (
            "limits" in was
            and "limits" in row
            and not (row["limits"][0] <= was["limits"][0] and was["limits"][1] <= row["limits"][1])
        ):
            out.append(f"{key} took {was['limits']}, now only {row['limits']}")
    return out


def _grown(old: dict, new: dict) -> dict:
    """``old`` with what is new, and nothing taken out."""
    out = {"settings": {**new["settings"], **old["settings"]}, "names": {}}
    for key, was in old["settings"].items():
        row = new["settings"].get(key, was)
        wide = (
            {"limits": [min(was["limits"][0], row["limits"][0]), max(was["limits"][1], row["limits"][1])]}
            if "limits" in was
            else {}
        )
        more = {x: was[x] + [c for c in row[x] if c not in was[x]] for x in ("kinds", "choices")}
        out["settings"][key] = more | wide
    out["names"] = {k: sorted({*v, *old["names"].get(k, [])}) for k, v in new["names"].items()}
    return out


def _text(doc: dict) -> str:
    rows = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in sorted(doc["settings"].items()))
    names = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in doc["names"].items())
    return f'{{\n "settings": {{\n{rows}\n }},\n "names": {{\n{names}\n }}\n}}\n'


def test_every_style_of_yesterday_still_loads():
    gone = lost(json.loads(FILE.read_text(encoding="utf-8")), now())
    assert not gone, f"styles people have would stop loading (see the top of this file): {gone}"


def test_what_is_new_is_written_down():
    """Otherwise nobody would notice when it goes again."""
    old = json.loads(FILE.read_text(encoding="utf-8"))
    assert _text(_grown(old, now())) == FILE.read_text(encoding="utf-8"), "run: uv run python -m tests.test_share_later"


@pytest.mark.parametrize("change", ["gone", "narrow", "choice", "name"])
def test_a_loss_is_found(change):
    old, new = now(), now()
    if change == "gone":
        del new["settings"]["captions.size"]
    elif change == "narrow":
        new["settings"]["cut.max_pause"]["limits"][1] -= 0.1
    elif change == "choice":
        new["settings"]["cut.fillers"]["choices"].remove("keep")
    else:
        new["names"]["music"].pop()
    assert len(lost(old, new)) == 1 and lost(new, old) == []
    assert lost(old, _grown(old, new)) == []


if __name__ == "__main__":
    before = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else now()
    FILE.write_text(_text(_grown(before, now())), encoding="utf-8")
