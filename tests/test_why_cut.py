"""Every cut says why in one plain sentence, everywhere the same (#1107)."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from rushes import edit_history, edit_log, review, why_cut
from rushes import review_pack as rp
from rushes.artifacts import SCHEMA_DIR, write_artifact
from rushes.feedback import _back_again
from rushes.stages.cut import CUT_FLAGS, TRIM_KEYS, place
from rushes.stages.retakes import LLM_LABELS

SRC = Path(__file__).parents[1] / "src/rushes"
PROGRAM_WORD = re.compile(r"[a-z0-9]_[a-z0-9]|\.json|\bNone\b|\bcut\.[a-z]|\b(?:sid|edl|qa)\b", re.I)


# ------------------------------------------------------------------------------------------------ the table
def test_the_table_has_the_agreed_wording():
    assert why_cut.cut(["false_start"]) == "Cut: starts the sentence again"
    assert why_cut.cut(["filler"]) == "Cut: filler word" and why_cut.cut(["filler"], 2) == "Cut: filler words"
    assert why_cut.cut(["repeat"]) == "Cut: says it twice"
    for kind in ("pause", "editor", "damaged", "loud_around", "loud_rest", "loud_black"):
        assert why_cut.CUT[kind]


def test_no_sentence_shows_a_program_word():
    for table in (why_cut.CUT, why_cut.KEPT, why_cut.MANY):
        for code, says in table.items():
            assert says == says.strip(" .") and not PROGRAM_WORD.search(says) and "—" not in says, (code, says)
    for raw in (
        "a_new_kind",
        "newkind",
        "edits.toml",
        "not wholly inside a kept piece (words engine)",
        "min_trim under cut.min",
        "",
    ):
        assert why_cut.cut([raw]) == "Cut: no reason was written down", raw
    assert why_cut.kept("a_new_kind") == "Kept: no reason was written down" == why_cut.kept(None)


def test_words_that_a_person_or_a_plugin_wrote_stand_as_they_are():
    assert why_cut.cut(["the lights went out here."]) == "Cut: the lights went out here"


def test_the_strongest_reason_comes_first_and_each_is_said_once():
    assert why_cut.cut(["filler", "retake", "edits.json"]) == "Cut: you took it out; says it again later; filler word"
    assert why_cut.cut(["editor", "aside_to_editor", "unknown"]) == "Cut: talks about the recording, not to the viewer"
    assert why_cut.cut([]) == "Cut: no reason was written down"


# ------------------------------------------------------------------------------------------------ every kind has a sentence
def _said(node: ast.AST | None) -> list[str]:
    """The possible texts, including choices in a list or a table lookup."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.IfExp):
        return _said(node.body) + _said(node.orelse)
    if isinstance(node, ast.BoolOp):
        return [x for v in node.values for x in _said(v)]
    if isinstance(node, (ast.List, ast.Tuple)):
        return [x for v in node.elts for x in _said(v)]
    if isinstance(node, ast.ListComp):
        return _said(node.elt)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
        table = node.func.value
        values = table.values if isinstance(table, ast.Dict) else []
        return [x for v in [*values, *node.args[1:]] for x in _said(v)]
    return []


def _key(node: ast.AST) -> str | None:
    return node.slice.value if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant) else None


def kinds_in(
    source: str, *, names: tuple[str, ...] = (), returns: tuple[str, ...] = (), keys: tuple[str, ...] = ("why", "reason", "flag")
) -> set[str]:
    """The kinds a module writes down: what it gives a trim's or a unit's ``why`` / ``reason`` / ``flag``, adds to a
    sentence's flags, gives to one of ``names``, hands to ``_cand``, or answers from a function in ``returns``."""
    out: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                pairs = [(target, node.value)]
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    pairs = list(zip(target.elts, node.value.elts))
                for t, v in pairs:
                    if _key(t) in keys or isinstance(t, ast.Name) and t.id in names:
                        out += _said(v)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id in names:
            out += _said(node.value)
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value in keys and k.value != "reason":
                    out += _said(v)
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id == "_cand":
                out += _said(node.args[1])
            if (
                isinstance(f, ast.Attribute)
                and f.attr in ("append", "extend")
                and isinstance(f.value, ast.Name)
                and f.value.id in names
            ):
                out += _said(node.args[0])
            if isinstance(f, ast.Attribute) and f.attr == "append" and isinstance(f.value, ast.Subscript) and node.args:
                if isinstance(f.value.value, ast.Name) and f.value.value.id == "flags":
                    out += _said(node.args[0])
        elif isinstance(node, ast.FunctionDef) and node.name in returns:
            out += [x for n in ast.walk(node) if isinstance(n, ast.Return) for x in _said(n.value)]
    return set(out)


def _written() -> dict[str, set[str]]:
    read = lambda rel: (SRC / rel).read_text(encoding="utf-8")  # noqa: E731
    pack = read("review_pack.py")
    noted = set(re.findall(r'^\s+\("[^"]+", "([a-z_]+)"\),$', pack, re.M)) | set(re.findall(r': "([a-z_]+)" for x in m\[', pack))
    known = set(re.findall(r'\("[^"]+", "([a-z_]+)"\)', pack[pack.index("def board_reasons") :][:1500]))
    return {
        "trims.py": kinds_in(read("trims.py"), names=("why", "kind")) - {""},
        "stages/cut.py": kinds_in(read("stages/cut.py"), keys=("why",)),
        "stages/retakes.py": kinds_in(read("stages/retakes.py")),
        "script_takes.py": kinds_in(read("script_takes.py"), keys=()),
        "single_words.py": kinds_in(read("single_words.py"), returns=("_why",)),
        "storyboard/board.py": kinds_in(read("storyboard/board.py"), names=("flag",), keys=("flag",)) - {""},
        "review_pack.py": kinds_in(pack, names=("code", "codes"), returns=("why_removed",))
        | kinds_in(_function(pack, "pack"), names=("why",))
        | noted
        | known,
    }


def _function(source: str, name: str) -> str:
    tree = ast.parse(source)
    return ast.unparse(next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name))


def test_every_kind_the_code_can_produce_has_a_sentence():
    written = _written()
    known = why_cut.CUT.keys() | why_cut.KEPT.keys() | {"around", "more", "black"}  # the last three: board.FLAG_WHY names them
    for where, kinds in written.items():
        assert kinds, where  # the look still finds what the module writes
        assert kinds <= known, (where, sorted(kinds - known))
    # what each is known to write, so that a look that goes blind is noticed
    assert {"filler", "repeat", "false_start", "tight", "min_trim", "min_piece", "veto", "profile"} <= written["trims.py"]
    assert {"approved", "unaligned"} <= written["stages/cut.py"]
    assert {"retake", "editor", "filler", "fragment"} <= written["stages/retakes.py"]
    assert written["single_words.py"] == {"leftover_end", "leftover_echo", "leftover_try", "leftover_lean"}
    assert {"length", "partly", "scan", "not_chosen", "quiet", "unknown", "no_voice", "cut_off", "damaged"} <= written[
        "review_pack.py"
    ]
    assert {"pause", "storyboard", "hand", "agent"} <= written["review_pack.py"] <= why_cut.CUT.keys()
    # and the lists the code decides by
    assert CUT_FLAGS | set(LLM_LABELS) | {k for k, _ in TRIM_KEYS} <= why_cut.CUT.keys()
    item = json.loads((SCHEMA_DIR / "trims.json").read_text(encoding="utf-8"))["properties"]["items"]["items"]["properties"]
    assert set(item["reason"]["enum"]) <= why_cut.CUT.keys()  # write_trims refuses any other kind
    assert {w for w in item["why"]["enum"] if w} <= why_cut.CUT.keys() | why_cut.KEPT.keys()


@pytest.mark.parametrize(
    "planted",
    ['t["action"], t["why"] = "cut", "newkind"', 'flags[s["id"]].append("newkind")', 'x = _cand(words, "newkind", 1, 2)',
     'row = {"why": "newkind"}', 'why = "newkind" if a else None', 'u["flag"] = "newkind"'],
)  # fmt: skip
def test_a_new_kind_without_a_sentence_is_found(planted):
    assert "newkind" in kinds_in(planted, names=("why",)) and "newkind" not in why_cut.CUT


def test_a_new_gap_kind_without_a_sentence_is_found():
    planted = 'codes = [{"silence": "quiet", "auto-editor": "low_volume"}.get(engine, "pause")]'
    assert kinds_in(planted, names=("codes",)) == {"quiet", "low_volume", "pause"}


def test_every_flag_of_the_storyboard_has_its_words_from_the_table():
    from rushes.storyboard import board

    flags = kinds_in((SRC / "storyboard/board.py").read_text(encoding="utf-8"), names=("flag",), keys=("flag",)) - {""}
    assert flags <= board.FLAG_WHY.keys() and set(board.FLAG_WHY.values()) <= {*why_cut.CUT.values(), *why_cut.MANY.values()}


def test_no_other_place_has_words_of_its_own():
    """The old tables of the studio and the review pack are gone, and the page has none of these sentences."""
    ui = Path(__file__).parents[1] / "ui/src"
    page = "\n".join(p.read_text(encoding="utf-8") for p in sorted(ui.rglob("*")) if p.suffix in (".ts", ".svelte"))
    for says in why_cut.CUT.values():
        if len(says) > 20:
            assert says not in page, says
    assert not re.search(r"\b(?:TRIM_WHY|REMOVED_WHY|whyOut|plainTrim|plainReasons)\b", page)
    for p in SRC.rglob("*.py"):
        text = p.read_text(encoding="utf-8")
        assert p.name == "why_cut.py" or "starts the sentence again" not in text and "says it twice" not in text, p


# ------------------------------------------------------------------------------------------------ one edit, every place
def _w(text: str, t: float, step: float = 0.4) -> list[dict]:
    return [{"w": w, "t0": round(t + k * step, 3), "t1": round(t + k * step + 0.3, 3)} for k, w in enumerate(text.split())]


def _edit(tmp_path: Path, *, old: bool = False) -> tuple[Path, Path, dict]:
    """A take: a retake, a false start and a doubled word inside a kept sentence, an aside, waits. ``old``: as a version
    without stored reasons wrote it."""
    take, run = tmp_path / "take", tmp_path / "take/_rushes/p"
    (run / "work").mkdir(parents=True)
    texts = [
        ("We are seeing the", 1.0),  # 0: retake of 1
        ("We are seeing the ice melt.", 4.0),  # 1
        ("And we are seeing the and we're seeing the the impacts.", 8.0),  # 2: false start 10-14, doubled 18
        ("Can you turn the light off?", 14.0),  # 3: aside
        ("Thank you um all.", 18.0),  # 4: filler 29
    ]
    words, sents = [], []
    for sid, (text, t) in enumerate(texts):
        ws = _w(text, t)
        sents.append(
            {"id": sid, "w0": len(words), "w1": len(words) + len(ws) - 1, "t0": ws[0]["t0"], "t1": ws[-1]["t1"], "text": text}
        )
        words += [w | {"i": len(words) + k} for k, w in enumerate(ws)]
    at = lambda i: words[i]["t0"]  # noqa: E731

    def item(reason: str, a: int, b: int, **more: object) -> dict:
        t = {
            "rush": "main",
            "reason": reason,
            "w0": a,
            "w1": b,
            "t0": at(a),
            "t1": words[b]["t1"],
            "words": [w["w"] for w in words[a : b + 1]],
        }
        t |= {"anchor": f"trim:main:{round(at(a) * 1000)}-{round(words[b]['t1'] * 1000)}", "action": "cut", "why": None}
        t |= {"id": "trim:" + f"{a:010x}", "cut0": at(a), "cut1": words[b + 1]["t0"]} | more
        return t if old or t["why"] else t | {"why": reason, "says": why_cut.trim(t | {"why": reason})}

    trims = [item("false_start", 10, 14), item("repeat", 18, 18), item("filler", 29, 29)]
    keep = [(3.9, at(9) + 0.4), (at(15), at(18)), (at(19), at(20) + 0.4), (17.9, at(29)), (at(30), 19.8)]
    pieces = place([{"src0": a, "src1": b, "sids": [s]} for (a, b), s in zip(keep, (1, 2, 2, 4, 4))], 30.0)
    flags = {"0": ["retake"], "3": ["editor"]}
    edl = {
        "engine": "words", "fps": 30.0, "out_fps": 30.0, "source": "a.mp4", "pieces": pieces, "runtime": pieces[-1]["out1"], "source_duration": 25.0,
        "cut_sentences": [0, 3], "kept_sentences": [1, 2, 4], "chapters": [], "topic": "", "reject": [], "warnings": [], "trimmed_words": [10, 11, 12, 13, 14, 18, 29],
    }  # fmt: skip
    for name, doc in (("words", words), ("sentences", sents), ("edl", edl), ("flags", {"flags": flags})):
        write_artifact(run / "work" / f"{name}.json", name, doc)
    write_artifact(
        run / "work/trims.json", "trims", {"timing": "aligned", "kinds": ["filler", "repeat", "false_start"], "items": trims}
    )
    return take, run, rp.build(run, take=take)


FALSE_START = "Cut: starts the sentence again"


@pytest.mark.parametrize("old", [False, True], ids=["now", "old_project"])
def test_trims_have_a_reason_and_an_old_project_gets_it_from_the_kind(tmp_path, old):
    _, _, p = _edit(tmp_path, old=old)
    says = {t["text"]: t["says"] for t in p["trims"]}
    assert says == {"And we are seeing the": FALSE_START, "the": "Cut: says it twice", "um": "Cut: filler word"}
    assert [r["says"] for r in p["removed"]] == ["Cut: says it again later", "Cut: talks about the recording, not to the viewer"]


def test_the_review_id_and_rev_of_a_trim_do_not_change_with_the_stored_reason(tmp_path):
    a, b = _edit(tmp_path / "a", old=True)[2], _edit(tmp_path / "b")[2]
    assert [(t["id"], t["rev"]) for t in a["trims"]] == [(t["id"], t["rev"]) for t in b["trims"]]


def test_a_false_start_and_a_repeat_name_the_words_that_stayed(tmp_path):
    _, _, p = _edit(tmp_path)
    by = {t["reason"]: t for t in p["trims"]}
    words = {c["id"]: c for c in p["cuts"]}
    assert by["false_start"]["stays"]["text"] == "and we're seeing the"  # "we are" is "we're"
    assert by["repeat"]["stays"]["text"] == "the" and "stays" not in by["filler"]
    assert p["removed"][0]["stays"]["text"] == "We are seeing the" and p["removed"][0]["stays"]["src0"] == 4.0
    for e in (by["false_start"], by["repeat"], p["removed"][0]):  # the time is where they are heard in the edit
        s = e["stays"]
        c = next(c for c in words.values() if c["src0"] - 0.05 <= s["src0"] < c["src1"])
        assert s["out0"] == pytest.approx(c["out0"] + max(0.0, s["src0"] - c["src0"]), abs=1e-3)


def _sidecar(tmp_path, spec, edits=None, **profile):
    from rushes.stages.cut import build_edl

    from .test_edges import _cut_ctx

    ctx = _cut_ctx(tmp_path, spec, [(a, b) for _, a, b in spec], spec[-1][2] + 2, edits=edits)
    ctx.profile.values.update(profile)
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "timing": "sidecar", "language": "en"})
    build_edl(ctx)
    return ctx


@pytest.mark.parametrize("opening", ["and I was", "but we were", "so they were"])
def test_a_restart_after_a_break_can_repeat_only_function_words(tmp_path, opening):
    words = _w(f"{opening[0].upper()}{opening[1:]} going to, {opening} hoping to see you.", 1.0, 0.6)
    ctx = _sidecar(tmp_path, [(w["w"], w["t0"], w["t1"]) for w in words], **{"cut.false_starts": "remove"})
    join = next(g for g in rp.build(ctx.outdir, take=ctx.take)["gaps"] if g["of"])
    assert join["stays"]["text"] == opening and join["stays"]["out0"] == pytest.approx(0.1)


@pytest.mark.parametrize("filler", ["um,", "uh...", "like,"])
def test_a_kept_filler_before_a_restart_is_not_the_start_of_the_link(tmp_path, filler):
    words = _w(f"And I was going to, {filler} and I was hoping to see you.", 1.0, 0.6)
    spec = [(w["w"], w["t0"], w["t1"]) for w in words]
    profile = {"cut.false_starts": "remove", "cut.fillers": "keep", "cut.filler_words": ["like"]}
    ctx = _sidecar(tmp_path, spec, **profile)
    join = next(g for g in rp.build(ctx.outdir, take=ctx.take)["gaps"] if g["of"])
    assert join["stays"]["text"] == "and I was"
    assert join["stays"]["src0"] == words[6]["t0"] and join["stays"]["out0"] == pytest.approx(0.7)


@pytest.mark.parametrize("retry", ["seeing those", "now seeing", "also seeing", "still seeing"])
def test_a_restart_after_an_opener_links_to_the_words_that_play(tmp_path, retry):
    from .test_trims import RAN_ON

    spec = list(RAN_ON)
    for k, word in enumerate(retry.split(), 9):
        spec[k] = (word, *spec[k][1:])
    ctx = _sidecar(tmp_path, spec, **{"cut.false_starts": "remove"})
    pack = rp.build(ctx.outdir, take=ctx.take)
    trim = next(t for t in pack["trims"] if t["reason"] == "false_start")
    assert trim["text"].startswith("and we are") and trim["action"] == "cut"
    stays = trim["stays"]
    assert stays["text"].startswith(f"We're {retry}") and stays["src0"] == 3.34
    piece = next(p for p in pack["cuts"] if p["src0"] <= 3.41 < p["src1"])
    assert stays["out0"] == pytest.approx(piece["out0"] + max(0, 3.34 - piece["src0"]), abs=1e-3)
    assert next(g for g in pack["gaps"] if trim["id"] in g["of"])["stays"] == stays


@pytest.mark.parametrize(
    "retry",
    [
        "We're seeing a lot more of these serious impacts in heat waves.",
        "We're seeing, um, a lot more of these really serious health impacts in heat waves.",
    ],
)
def test_a_restart_can_be_longer_than_the_words_shown(tmp_path, retry):
    from .test_trims import RAN_ON

    spec = RAN_ON[:8] + [(w, 3.34 + i * 0.38, 3.60 + i * 0.38) for i, w in enumerate(retry.split())]
    ctx = _sidecar(tmp_path, spec, **{"cut.false_starts": "remove", "cut.fillers": "keep"})
    pack = rp.build(ctx.outdir, take=ctx.take)
    trim = next(t for t in pack["trims"] if t["reason"] == "false_start")
    assert trim["action"] == "cut"
    assert trim["stays"]["src0"] == 3.34 and trim["stays"]["text"] == " ".join(retry.split()[:8])
    assert trim["stays"]["src1"] == pytest.approx(spec[15][2])
    assert next(g for g in pack["gaps"] if trim["id"] in g["of"])["stays"] == trim["stays"]


@pytest.mark.parametrize(
    ("next_line", "expected"),
    [
        ("And we're now seeing impacts.", "And we're now seeing impacts"),
        ("And we're now planting trees.", None),
        ("Um, and we're now planting trees.", None),
        ("We're seeing, um, trees. Those impacts come later.", None),
        ("We're seeing um. Those impacts come later.", None),
        ("We're packing and leaving.", None),
        ("We're done. Seeing impacts here.", None),
    ],
)
def test_a_shared_opener_alone_does_not_prove_a_restart(next_line, expected):
    words = _w(f"And we are seeing the impacts. {next_line}", 1.0)
    pieces = rp.from_dicts(place([{"src0": words[6]["t0"], "src1": 6.0, "sids": [1]}], 30.0))
    stayed = rp.Stayed(words, {}, pieces, set(range(6)))
    link = stayed.trim({"action": "cut", "reason": "false_start", "w0": 0, "w1": 5})
    assert (link and link["text"]) == expected


@pytest.mark.parametrize("fillers", ["keep", "remove"])
@pytest.mark.parametrize(
    ("line", "stays"),
    [
        ("I was at the harbour, I was um. The harbour opens at seven.", "I was"),
        ("We are seeing the impacts of those, we're seeing um. Those impacts come later.", "we're seeing"),
        ("I was at the harbour, I was, um, at the harbour today.", None),  # inside one sentence the link goes on
    ],
)
def test_a_link_ends_with_its_sentence_also_when_the_filler_that_ends_it_is_cut(tmp_path, fillers, line, stays):
    words = _w(line, 1.0)
    profile = {"cut.false_starts": "remove", "cut.fillers": fillers, "cut.min_trim": 0.0, "cut.min_piece": 0.0}
    ctx = _sidecar(tmp_path, [(w["w"], w["t0"], w["t1"]) for w in words], **profile)
    trims = rp.build(ctx.outdir, take=ctx.take)["trims"]
    assert {t["text"]: t["action"] for t in trims if t["reason"] == "filler"} == {
        "um," if "um," in line else "um.": "cut" if fillers == "remove" else "keep"
    }
    link = next(t for t in trims if t["reason"] == "false_start" and t["action"] == "cut")["stays"]
    assert link["src0"] == words[7 if "those" in line else 5]["t0"]
    assert link["text"] == (stays or ("I was, at the harbour" if fillers == "remove" else "I was, um, at the harbour"))


@pytest.mark.parametrize("gone", [set(), {6}], ids=["kept", "cut"])
def test_a_filler_before_the_sentence_of_the_restart_does_not_end_the_search(gone):
    """The hesitation ends a sentence in which nothing else is heard: the restart after it is still the link."""
    words = _w("And we are seeing the impacts. Um. We're seeing impacts now.", 1.0)
    pieces = rp.from_dicts(place([{"src0": words[7 if gone else 6]["t0"], "src1": 9.0, "sids": []}], 30.0))
    stayed = rp.Stayed(words, {}, pieces, set(range(6)) | gone)
    link = stayed.trim({"action": "cut", "reason": "false_start", "w0": 0, "w1": 5})
    assert link and link["text"] == "We're seeing impacts"


def test_words_that_are_cut_are_not_said_to_be_kept_as_well(tmp_path):
    """The look for a list and the look for a restart can both find them: what happened counts."""
    words = _w("I was at the harbour, I was um. The harbour opens at seven.", 1.0)
    ctx = _sidecar(tmp_path, [(w["w"], w["t0"], w["t1"]) for w in words], **{"cut.false_starts": "remove"})
    said = [t["says"] for t in rp.build(ctx.outdir, take=ctx.take)["trims"] if t["reason"] == "false_start"]
    assert said == [FALSE_START]


def test_only_an_edit_that_can_lose_a_kept_sentence_is_cut_again_for_the_new_rule(tmp_path):
    """A trim leaves a sentence in that a person kept. An edit under review made before that has to be cut again."""
    from rushes.stages.cut import _cut_key_values

    words = _w("We went out. Um. The boat is red.", 1.0)
    spec = [(w["w"], w["t0"], w["t1"]) for w in words]

    def marked(name, edits, fillers):
        ctx = _sidecar(tmp_path / name, spec, edits=edits)
        return "keeps_sentences" in _cut_key_values(ctx, {"cut.fillers": fillers})

    assert marked("kept", {"keep": [1]}, "remove")
    assert not marked("no-trims", {"keep": [1]}, "keep")
    assert not marked("cut", {"cut": [0]}, "remove") and not marked("nothing", None, "remove")


def test_every_place_says_the_same_sentence(tmp_path):
    take, run, p = _edit(tmp_path)
    said = {e["id"]: e["says"] for e in [*p["removed"], *p["trims"]]}
    # every stretch that is not in the video says why, a wait as well
    assert len(p["gaps"]) == len(p["cuts"]) + 1 and all(g["says"].startswith("Cut: ") for g in p["gaps"])
    assert p["gaps"][-1]["says"] == "Cut: nobody speaks here" and p["gaps"][-1]["of"] == []
    for g in p["gaps"]:
        assert all(said[i].removeprefix("Cut: ") in g["says"] for i in g["of"])
    # review.md, the report, the pack an agent gets
    md = (run / "work/draft/review.md").read_text(encoding="utf-8")
    report = review._transcript_md(run, json.loads((run / "work/edl.json").read_text()), rp.build(run, take=take, cuts_only=True))
    for text in (md, report):
        assert all(s in text for s in set(said.values())) and "(what stays: “and we're seeing the” at 0:0" in text
        assert not re.search(r"false_start|aside_to|\bretake\b|flag:", text)
    edl = json.loads((run / "work/edl.json").read_text())
    assert rp.between(p, edl["pieces"][0], edl["pieces"][1]).startswith(FALSE_START)


def test_the_command_line_and_the_report_say_it(tmp_path, capsys):
    from rushes.cli import main

    take, _, p = _edit(tmp_path)
    out = tmp_path / "take/_rushes/p"
    assert main(["review-pack", str(take), "--profile", "talking-head", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert text.count("Cut: ") == len(p["gaps"]) and f"{FALSE_START} (what stays: “and we're seeing the” at" in text
    assert "false_start" not in text
    assert main(["review-pack", str(take), "--profile", "talking-head", "--out", str(out), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]  # what the MCP tool rushes_review_pack returns
    assert data["trims"][0]["says"] == FALSE_START and data["gaps"] == p["gaps"]


def test_history_says_why_it_was_cut(tmp_path):
    _, _, p = _edit(tmp_path)
    gone = p["removed"][0]
    assert _back_again({"id": gone["id"], "action": "reject"}, p) == "Put back “We are seeing the” (Cut: says it again later)"
    piece = next(c for c in p["cuts"] if any(w.get("out") == "trim" for w in c.get("words") or []))
    refs = [w["ref"] for w in piece["words"] if w.get("trim") == p["trims"][0]["ref"]]
    assert refs and _back_again({"id": piece["id"], "action": "change", "words": {"back": refs}}, p).endswith(f"({FALSE_START})")
    assert _back_again({"id": piece["id"], "action": "reject"}, p) is None
    rows = [
        edit_history.row("person", say="Remove piece 1", set=[{"entry": "cut/3", "to": 3}]),
        edit_history.row("agent", say="Remove piece 2", set=[{"entry": "cut/4", "to": 4}]),
        edit_history.row("person", say="Set music", set=[{"entry": "profile/sound.music", "to": "none"}]),
    ]
    changes = edit_history.view({"start": {}, "operations": rows})["changes"]
    assert [c.get("cut") for c in changes] == ["Cut: you took it out", "Cut: the agent took it out", None]


def test_what_an_agent_cut_is_not_said_to_be_yours(tmp_path):
    take, run, _ = _edit(tmp_path)
    edl = json.loads((run / "work/edl.json").read_text())
    write_artifact(run / "work/edl.json", "edl", edl | {"cut_sentences": [0, 1, 3], "kept_sentences": [2, 4]})
    write_artifact(take / "edits.json", "edits", {"cut": [1]})
    assert next(r for r in rp.build(run, take=take)["removed"] if r["sid"] == 1)["says"] == "Cut: you took it out"
    (take / "edits.json").unlink()
    edit_log.record(take, [edit_history.row("agent", say="Remove", set=[{"entry": "cut/1", "to": 1}])])
    edit_log.settle(take)
    assert next(r for r in rp.build(run, take=take)["removed"] if r["sid"] == 1)["says"] == "Cut: the agent took it out"


def test_a_damaged_history_does_not_stop_the_review(tmp_path):
    take, run, _ = _edit(tmp_path)
    (take / edit_log.LOG).write_text('{"schema": "rushes.edit_log/1", "start": 5}\nnothing\n', encoding="utf-8")
    assert len(rp.build(run, take=take)["removed"]) == 2


# ------------------------------------------------------------------------------------------------ what a run writes and says
class _Heard:
    """Keeps the decisions a step tells the agent panel."""

    def __init__(self):
        self.said: list[tuple] = []

    def decided(self, message, reason, *, chosen=None, decision_id=None, **_):
        self.said.append((message, reason, chosen, decision_id))

    def __getattr__(self, name):
        return lambda *a, **k: None


def test_the_cut_stores_a_reason_on_every_trim_and_tells_the_agent_panel(tmp_path, monkeypatch):
    """The real step: a false start, a doubled word and a filler in a sentence, a sentence cut by hand."""
    from rushes.stages import cut as cut_stage

    from .test_edges import _cut_ctx

    words = (
        _w("We went out.", 1.0, 0.6)
        + _w("And we are seeing the, and we are seeing the impacts um today.", 4.0, 0.6)
        + _w("Not this.", 14.0, 0.6)
    )
    spec = [(w["w"], w["t0"], w["t1"]) for w in words]
    ctx = _cut_ctx(tmp_path, spec, [(a, b) for _, a, b in spec], 18.0, edits={"cut": [2]})
    ctx.profile.values.update({"cut.fillers": "remove", "cut.repeats": "remove", "cut.false_starts": "remove"})
    write_artifact(
        ctx.w("transcribe.json"),
        "transcribe",
        {"engine": "sidecar", "words": len(words), "sentences": 3, "timing": "sidecar", "language": "en"},
    )
    heard = _Heard()
    monkeypatch.setattr(ctx, "events", heard)
    cut_stage.cut(ctx)
    items = json.loads(ctx.w("trims.json").read_text())["items"]
    cut = {i["reason"]: i for i in items if i["action"] == "cut"}
    assert cut["false_start"]["why"] == "false_start" and cut["false_start"]["says"] == FALSE_START
    assert cut["filler"]["why"] == "filler" and cut["filler"]["says"] == "Cut: filler word"
    assert all(i["why"] and i["says"].startswith(("Cut: ", "Kept: ")) for i in items)
    told = {key: (message, reason) for message, reason, _, key in heard.said if message.startswith("cut")}
    start = told[cut["false_start"]["id"]]
    assert start[1] == FALSE_START and re.match(r"cut at \d+\.\d\d s$", start[0])
    assert told[cut["filler"]["id"]][1] == "Cut: filler word"
    assert next(reason for key, (_, reason) in told.items() if key.startswith("removed:")) == "Cut: you took it out"
    assert all(text not in str(heard.said) for text in ("seeing", "um", "Not this."))


def test_a_word_a_person_took_out_and_a_broken_word_are_stored_as_such(tmp_path):
    base = {"action": "cut", "why": None, "reason": "false_start", "words": ["fi-"]}
    assert why_cut.trim_kind(base) == "false_start" and why_cut.trim_kind(base | {"broken": True}) == "broken_word"
    assert why_cut.trim_kind(base | {"explanation": "x"}) == "opener"


def test_a_filler_a_person_took_out_says_so_and_not_filler_word(tmp_path):
    words = _w("We went um home today.", 1.0, 0.6)
    spec = [(w["w"], w["t0"], w["t1"]) for w in words]
    um = words[2]
    edits = {"schema": "rushes.edits/2", "cut_words": [f"word:main:{round(um['t0'] * 1000)}-{round(um['t1'] * 1000)}"]}
    ctx = _sidecar(tmp_path, spec, edits=edits, **{"cut.fillers": "keep"})
    (item,) = json.loads(ctx.w("trims.json").read_text())["items"]
    assert (item["action"], item["why"], item["says"]) == ("cut", "hand", "Cut: you took it out")


def test_the_report_has_the_reason_beside_every_strip(tmp_path):
    take, run, p = _edit(tmp_path)
    edl = json.loads((run / "work/edl.json").read_text())
    cuts = [c | {"n": n, "window": [0, 1], "file": "x.png"} for n, c in enumerate(review.with_reasons(run, take, edl, 0.0)[0], 1)]
    ix = {"master": "m.mp4", "duration": 1.0, "cuts": cuts, "engines": [], "plugins": []}
    ix["edl"] = {k: 0 for k in ("pieces", "runtime", "source_duration", "fps", "kept_sentences", "cut_sentences")} | {
        "warnings": ["dropped sentence 7 (no_voice): no sound under it"]
    }
    md = review._review_md(ix, {"pass": None, "gates": [], "notes": []})
    rows = [r for r in md.splitlines() if "`x.png`" in r]
    assert len(rows) == len(p["cuts"]) - 1 and all("| Cut: " in r for r in rows) and f"| {FALSE_START} (what stays: " in md
    assert not re.search(r"false_start|retake|no_voice", md) and "dropped sentence 7: no sound under it" in md
    removed = next(r for r in p["removed"] if r["sid"] == 0)
    assert why_cut.line(removed) in review._transcript_md(run, edl, rp.build(run, take=take, cuts_only=True))


def test_the_list_of_edits_on_the_command_line_says_why(tmp_path, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    take.mkdir()
    edit_log.record(take, [edit_history.row("person", say="Remove piece 1", set=[{"entry": "cut/1", "to": 1}])])
    assert main(["edits", "list", str(take)]) == 0
    assert "Remove piece 1 (Cut: you took it out)" in capsys.readouterr().out


def test_damage_in_the_recording_reaches_the_reasons(tmp_path, monkeypatch):
    take, run, _ = _edit(tmp_path)
    monkeypatch.setattr(rp, "damaged_spans", lambda work: [(20.0, 24.9)] if work == run / "work" else [])
    assert rp.build(run, take=take)["gaps"][-1]["says"] == "Cut: the picture is damaged here"


def drop_words(source: str) -> list[str]:
    """The fixed texts a module gives as the reason for leaving a part out (``plan.drop``, ``NO_START``, ``NO_END``, ``WHY``)."""
    dropped = lambda n: isinstance(n, ast.Attribute) and n.attr == "drop" or isinstance(n, ast.Name) and n.id == "drop"  # noqa: E731
    texts = lambda n: [x.value for x in ast.walk(n) if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value]  # noqa: E731
    out: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Assign, ast.AugAssign)):
            for t in node.targets if isinstance(node, ast.Assign) else [node.target]:
                into = t.value if isinstance(t, ast.Subscript) else t
                if dropped(into) or isinstance(t, ast.Name) and re.fullmatch(r"NO_(START|END)|WHY", t.id):
                    # keys such as u["flag"] and the table's own name of a row are no text for a person
                    keys = {id(k) for x in ast.walk(node.value) if isinstance(x, ast.Subscript) for k in ast.walk(x.slice)}
                    out += [
                        x.value
                        for x in ast.walk(node.value)
                        if isinstance(x, ast.Constant) and isinstance(x.value, str) and x.value and id(x) not in keys
                    ]
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("update", "setdefault")
            and dropped(node.func.value)
        ):
            out += [x for arg in node.args for x in texts(arg) if " " in x or "_" in x and x not in why_cut.CUT]
    return out


def test_the_storyboard_has_no_fixed_reason_outside_the_table():
    """What a model writes about a part stands as it is; every reason of the rules is a row of the table."""
    for p in sorted((SRC / "storyboard").glob("*.py")):
        assert drop_words(p.read_text(encoding="utf-8")) == [], p.name
    planted = (
        'plan.drop[n] = "too dull to keep"',
        'NO_END = "ends badly"',
        'WHY = "too long for you"',
        'plan.drop.update(dict.fromkeys(x, "ends badly"))',
        'new.drop |= dict.fromkeys(x, "a b")',
    )
    for line in planted:
        assert drop_words(line), line


def test_the_scan_tells_the_agent_panel_what_it_took_out(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from rushes import cut_events
    from rushes.stages import cut as cut_stage
    from rushes.stages import scan

    take, run, p = _edit(tmp_path)
    heard, built = _Heard(), []
    ctx = SimpleNamespace(outdir=run, take=take, events=heard)
    monkeypatch.setattr(cut_stage, "build_edl", lambda ctx, prohibit: built.append(prohibit))
    assert scan._rebuild(ctx, {"scan_dropped": [0]}, {0, 3}) and built == [{0, 3}]
    assert [(e[1], e[3]) for e in heard.said] == [
        ("Cut: talks about the recording, not to the viewer", p["removed"][1]["id"])
    ]  # only the new one
    heard.said.clear()
    cut_events.say(ctx)
    assert {e[3] for e in heard.said} == {e["id"] for e in [*p["removed"], *p["trims"]]}  # the page finds the cut by its id


@pytest.mark.parametrize(
    ("line", "edits", "reason"),
    [
        ("The project is Bluebird.", {"cut": [1]}, "you took it out"),
        ("The project is Bluebird Bluebird today.", {}, "says it twice"),
        ("The project is Bluebird.", {}, "chosen"),
    ],
)
def test_cut_decisions_never_quote_speech_before_the_scan(tmp_path, monkeypatch, line, edits, reason):
    from rushes.stages import cut, scan

    from .test_edges import _cut_ctx

    words = _w(f"Here we go. {line} Thanks for watching.", 1.0, 0.6)
    spec = [(w["w"], w["t0"], w["t1"]) for w in words]
    ctx = _cut_ctx(tmp_path, spec, [(a, b) for _, a, b in spec], 12.0, edits=edits)
    write_artifact(ctx.w("transcribe.json"), "transcribe", {"engine": "sidecar", "timing": "sidecar", "language": "en"})
    ctx.profile.values.update({"scan.words": ["Bluebird"], "scan.on_hit": "cut", "cut.repeats": "remove"})
    if reason == "chosen":
        ctx.profile.values["cut.cold_open"] = "Bluebird"
    heard = _Heard()
    monkeypatch.setattr(ctx, "events", heard)
    cut.cut(ctx)
    assert any(reason in e[1] for e in heard.said)
    scan.scan(ctx)
    assert any(why_cut.CUT["scan"] in e[1] for e in heard.said)
    assert "Bluebird" not in str(heard.said) and "project" not in str(heard.said)
    if ctx.w("decisions.json").exists():
        assert "Bluebird" not in ctx.w("decisions.json").read_text()


def test_decisions_about_a_word_over_a_scene_cut_leave_out_the_word(tmp_path, monkeypatch):
    from rushes.stages import cut

    from .test_edges import _cut_ctx
    from .test_word_over_scene import SAID, SCENE, VOICE

    spec = [("Bluebird." if w == "there." else w, a, b) for w, a, b in SAID]
    ctx = _cut_ctx(tmp_path, spec, VOICE, 10.0, scenes=[SCENE])
    # the voice here is a tone: a speech detector, where one is installed, would call it background (test_word_over_scene)
    monkeypatch.setattr("rushes.voice_activity.speech_spans", lambda path: None)
    monkeypatch.setattr(cut, "speech_spans", lambda path: None)
    logged = []
    monkeypatch.setattr(cut, "log", logged.append)
    heard = _Heard()
    monkeypatch.setattr(ctx, "events", heard)
    cut.build_edl(ctx)
    assert any(e[0] == "word end" for e in heard.said)
    assert "Bluebird" not in str(logged)
    assert "Bluebird" not in str(heard.said) and "Bluebird" not in ctx.w("decisions.json").read_text()


@pytest.mark.parametrize("already_cut", [False, True])
def test_scan_decisions_never_quote_the_private_sentence(tmp_path, monkeypatch, already_cut):
    from rushes import cut_events

    from .test_privacy_drops import _scan_cut

    words = _w("Here we go. The project is Bluebird. Thanks for watching.", 1.0, 0.6)
    ctx = _sidecar(tmp_path, [(w["w"], w["t0"], w["t1"]) for w in words], {"cut": [1]} if already_cut else None)
    heard = _Heard()
    monkeypatch.setattr(ctx, "events", heard)
    _scan_cut(ctx, "Bluebird")
    cut_events.say(ctx)
    rows = [e for e in heard.said if (e[3] or "").startswith("removed:")]
    assert len(rows) == 2
    assert "Bluebird" not in str(rows) and "project" not in str(rows)
    assert all(why_cut.CUT["scan"] in e[1] for e in rows)


def test_a_sentence_kept_against_the_rules_says_what_they_were(tmp_path):
    take, run, _ = _edit(tmp_path)
    edl = json.loads((run / "work/edl.json").read_text())
    write_artifact(run / "work/flags.json", "flags", {"flags": {"1": ["false_start"]}})
    text = review._transcript_md(run, edl, rp.build(run, take=take, cuts_only=True))
    assert "(kept by you; otherwise Cut: starts the sentence again)" in text and "false_start" not in text


def test_the_log_counts_the_reasons_in_words(tmp_path, monkeypatch):
    from rushes.stages import retakes

    from .test_edges import _cut_ctx

    ws = [(w["w"], w["t0"], w["t1"]) for w in _w("Oops, let me say that again.", 1.0)]
    ctx = _cut_ctx(tmp_path, ws, [(a, b) for _, a, b in ws], 6.0)
    lines: list[str] = []
    monkeypatch.setattr(retakes, "log", lines.append)
    retakes.retakes(ctx)
    said = "".join(lines)
    assert "talks about the recording" in said and "editor" not in said


def test_times_count_what_plays_before_the_edit(tmp_path, monkeypatch, capsys):
    from rushes.cli import main

    e = {"says": FALSE_START, "stays": {"text": "and we", "src0": 1.0, "src1": 2.0, "out0": 5.0}}
    assert why_cut.line(e, 10.0) == f"{FALSE_START} (what stays: “and we” at 0:15)"
    take, run, p = _edit(tmp_path)
    write_artifact(run / "work/edl.json", "edl", json.loads((run / "work/edl.json").read_text()) | {"master_offset_s": 10.0})
    main(["review-pack", str(take), "--profile", "talking-head", "--out", str(run)])
    at = why_cut.clock(p["removed"][0]["stays"]["out0"] + 10.0)
    assert f"“We are seeing the” at {at})" in capsys.readouterr().out
    seen = {}
    monkeypatch.setattr(
        review, "build", lambda outdir, *a, take=None, **k: seen.update(take=take) or {"pass": True, "dir": "x", "cuts": []}
    )
    main(["review", str(take), "--profile", "talking-head", "--out", str(run)])
    assert seen["take"] == take.resolve()  # without the recordings folder nobody knows what a person cut


# ------------------------------------------------------------------------------------------------ odd stretches
def _gaps(engine: str = "words", **more: object) -> list[str]:
    words = [w | {"i": i} for i, w in enumerate([*_w("Hello there.", 1.0), *_w("Good bye.", 9.0)])]
    sents = [
        {"id": 0, "w0": 0, "w1": 1, "t0": 1.0, "t1": 1.7, "text": "Hello there."},
        {"id": 1, "w0": 2, "w1": 3, "t0": 9.0, "t1": 9.7, "text": "Good bye."},
    ]
    pieces = place([{"src0": 0.0, "src1": 2.0, "sids": [0]}, {"src0": 8.5, "src1": 10.0, "sids": [1]}], 30.0)
    edl = {"engine": engine, "fps": 30.0, "pieces": pieces, "kept_sentences": [0, 1], "source_duration": 10.0} | more.pop(
        "edl", {}
    )
    return [g["says"] for g in rp.pack(edl, words=words, sentences=sents, **more)["gaps"]]


def test_a_stretch_without_words_says_what_it_is():
    assert _gaps() == ["Cut: nobody speaks here"]
    assert _gaps(damaged=[(2.0, 7.0)]) == ["Cut: the picture is damaged here"]
    assert _gaps(damaged=[(4.0, 5.0)]) == ["Cut: the picture is damaged here; nobody speaks here"]  # not all of the wait
    assert _gaps(damaged=[(8.49, 9.5)]) == ["Cut: nobody speaks here"]
    assert _gaps(damaged=[(4.0, 6.0), (4.0, 6.0)]) == ["Cut: the picture is damaged here; nobody speaks here"]  # two cameras
    assert _gaps("highlights", damaged=[(4.0, 5.0)]) == [
        "Cut: the picture is damaged here; other moments had more to see or hear"
    ]
    assert _gaps("silence") == ["Cut: quieter than this style keeps"]
    assert _gaps("auto-editor") == ["Cut: quieter than this style keeps"]
    assert _gaps("highlights") == ["Cut: other moments had more to see or hear"]
    assert _gaps(cut_out=["main:3000-6000"]) == ["Cut: you took it out"]
    loud = [{"src0": 3.0, "src1": 6.0, "why": why_cut.CUT["loud_rest"]}]
    assert _gaps(edl={"left_out": loud}) == ["Cut: the rest of the loud moment"]


def test_old_words_are_said_in_the_words_of_now():
    old = "left over from a removed sentence: it is the end of that sentence, and alone between two cuts it sounds like a stutter"
    assert why_cut.cut([old]) == f"Cut: {why_cut.CUT['leftover_end']}"


def test_parts_that_play_in_another_order_have_their_reasons():
    """A storyboard plays the end of the recording first: what is missing is looked up in the recording, not in the video."""
    pieces = place([{"src0": 6.0, "src1": 8.0, "sids": []}, {"src0": 1.0, "src1": 3.0, "sids": []}], 30.0)
    got = rp.pack({"engine": "words", "fps": 30.0, "pieces": pieces, "source_duration": 9.0})["gaps"]
    assert sorted((g["src0"], g["src1"]) for g in got) == [(0.0, 1.0), (3.0, 6.0), (8.0, 9.0)]


# ------------------------------------------------------------------------------------------------ the words that stayed
def _stays(*texts: str, why: str = "retake", lang: str = "en") -> str | None:
    """What a removed first sentence names of the others, which all play."""
    words, sents, t = [], [], 1.0
    for sid, text in enumerate(texts):
        ws = _w(text, t)
        sents.append(
            {"id": sid, "w0": len(words), "w1": len(words) + len(ws) - 1, "t0": ws[0]["t0"], "t1": ws[-1]["t1"], "text": text}
        )
        words += [w | {"i": len(words) + k} for k, w in enumerate(ws)]
        t = ws[-1]["t1"] + 1.0
    pieces = place([{"src0": s["t0"] - 0.1, "src1": s["t1"] + 0.1, "sids": [s["id"]]} for s in sents[1:]], 30.0)
    edl = {"engine": "words", "fps": 30.0, "pieces": pieces, "kept_sentences": [s["id"] for s in sents[1:]], "source_duration": t}
    got = rp.pack(edl, words=words, sentences=sents, flags={0: [why]}, lang=lang)["removed"][0].get("stays")
    return got and got["text"]


def test_a_retake_links_to_the_sentence_that_says_the_same_or_to_none():
    engine = "We are going to look at the engine."
    assert _stays(engine, "We are going to drive home first.", "We are going to look at the engine now.") == engine.rstrip(".")
    assert _stays("This is the engine.", "This is the wheel.") is None
    assert _stays("I want to talk about brakes.", "I want to thank our sponsor.", why="false_start") is None
    assert _stays("I want to talk about", "I want to talk about brakes.") == "I want to talk about"
    assert _stays("We're seeing floods.", "We are seeing floods.") == "We are seeing floods"


def test_only_words_that_are_said_in_both_places_are_named():
    late = "Okay so first of all before anything else today let me show you the brakes."
    assert _stays("Let me show you the brakes.", late) == "let me show you the brakes"
    assert _stays("Add two spoons of sugar.", "Add two spoons of salt.") == "Add two spoons of"  # why it was taken for a retake
    assert _stays("The first number is ten.", "The second number is ten.") == "number is ten"
    assert _stays("Turn it on.", "Turn it off.") is None
    assert _stays("Let me show the brakes.", "Let me quickly now show you the brakes.") is None


def test_a_take_from_far_away_is_found():
    others = [f"Line number {k} speaks of thing{k} and place{k}." for k in range(60)]
    assert (
        _stays("The harbour opens at seven sharp.", *others, "The harbour opens at seven.", why="other_take")
        == "The harbour opens at seven"
    )


def test_the_words_of_another_language_are_no_english_fillers():
    assert _stays("Er ist gestern gekommen.", "Er ist gestern gekommen.", lang="de") == "Er ist gestern gekommen"
    trim = {
        "rush": "main",
        "reason": "false_start",
        "why": "false_start",
        "action": "cut",
        "w0": 0,
        "w1": 1,
        "t0": 1.0,
        "t1": 1.7,
        "words": ["er", "ist,"],
    }
    trim |= {"anchor": "trim:main:1000-1700", "cut0": 1.0, "cut1": 1.8}
    words = [w | {"i": i} for i, w in enumerate(_w("er ist, er ist hier.", 1.0))]
    sents = [{"id": 0, "w0": 0, "w1": 4, "t0": 1.0, "t1": words[-1]["t1"], "text": "er ist, er ist hier."}]
    edl = {
        "engine": "words",
        "fps": 30.0,
        "pieces": place([{"src0": 1.8, "src1": 3.0, "sids": [0]}], 30.0),
        "kept_sentences": [0],
        "trimmed_words": [0, 1],
    }
    assert rp.pack(edl, words=words, sentences=sents, trims=[trim], lang="de")["trims"][0]["stays"]["text"] == "er ist"


def test_a_gap_says_every_reason_in_it_and_whose_it_was(tmp_path):
    take, run, p = _edit(tmp_path)
    write_artifact(take / "edits.json", "edits", {"cut": [0, 3]})
    by = {"cut/0": "agent", "cut/3": "agent"}
    read = lambda n: json.loads((run / f"work/{n}.json").read_text())  # noqa: E731
    more = {"words": read("words")["words"], "sentences": read("sentences")["sentences"]}
    got = rp.pack(read("edl"), **more, trims=read("trims")["items"], edits_cut={0, 3}, made_by=by)
    says = {i: g["says"] for g in got["gaps"] for i in g["of"]}
    assert [says[r["id"]] for r in got["removed"]] == ["Cut: the agent took it out"] * 2 == [r["says"] for r in got["removed"]]
    # a word taken out by hand right beside a false start: both are said
    last = more["words"][9]
    ref = f"word:main:{round(last['t0'] * 1000)}-{round(last['t1'] * 1000)}"
    edl = read("edl")
    edl["pieces"][0]["src1"] = last["t0"] - 0.05
    hand = [{"ref": ref, "words": [last["w"]], "t0": last["t0"], "t1": last["t1"], "w0": 9, "w1": 9}]
    for who, words in (("person", "you took it out"), ("agent", "the agent took it out")):
        got = rp.pack(edl, **more, trims=read("trims")["items"], hand=hand, made_by={f"cut_words/{ref}": who})
        assert f"Cut: {words}; starts the sentence again" in [g["says"] for g in got["gaps"]]


def test_a_long_script_recording_is_read_quickly():
    """Every take of every line of three hours: what stayed is looked up by the words, not in every pair of sentences."""
    import time

    words, sents = [], []
    for sid in range(2400):
        line = sid // 2
        ws = _w(f"Now line {line} tells you about topic{line} in the town{line % 97} of place{line % 89} today.", sid * 4.5)
        sents.append(
            {"id": sid, "w0": len(words), "w1": len(words) + len(ws) - 1, "t0": ws[0]["t0"], "t1": ws[-1]["t1"], "text": ""}
        )
        words += ws
    pieces = place([{"src0": s["t0"], "src1": s["t1"], "sids": [s["id"]]} for s in sents if s["id"] % 2], 30.0)
    found = rp.Stayed(words, {s["id"]: s for s in sents}, rp.from_dicts(pieces, 30.0), set())
    start = time.process_time()
    got = [found.sentence(s, ["other_take"]) for s in sents if not s["id"] % 2]
    assert all(got) and time.process_time() - start < 6  # 1200 takes; every pair of sentences took over twice as long
