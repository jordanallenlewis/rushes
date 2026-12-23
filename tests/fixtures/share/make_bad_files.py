"""Writes 200 shared style files that must be refused, each for exactly one reason (#824).

    python tests/fixtures/share/make_bad_files.py <empty folder>

The folder gets ``001-<what>.rushes-profile.toml`` ... and ``reasons.json``: file name -> {"code", "key"}, the reason
``rushes.share.read`` gives. The same input always gives the same bytes. The files are generated and not committed,
because some hold text that looks like a key, an address or a home folder, which the repository's own checks refuse; it
is put together here from pieces. Standard library only, so the hub can run it too. The export and the import are
tested with it in tests/test_share_bad_files.py.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SHARE = {
    "format": "1",
    "id": '"example/quick-cuts"',
    "version": "4",
    "schema": "1",
    "made_with": '"0.4.0"',
    "licence": '"CC0-1.0"',
    "values_sha256": '"' + "0" * 64 + '"',
}


def style(settings: str = "", *, description: str = '"Fast cuts"', extends: str | None = '"builtin:talking-head"',
          top: str = "", **share: str | None) -> str:  # fmt: skip
    """A file that is right except for what is passed. ``share`` replaces, adds or (None) drops a line of [share]."""
    lines = [f"description = {description}"]
    lines += [f"extends = {extends}"] if extends is not None else []
    lines += [top] if top else []
    lines += ["", "[share]"] + [f"{k} = {v}" for k, v in {**SHARE, **share}.items() if v is not None]
    return "\n".join([*lines, "", settings, ""])


def setting(key: str, value: str) -> str:
    """``key = value`` as a style's only setting."""
    table, _, name = key.rpartition(".")
    return style(f"[{table}]\n{name} = {value}") if table else style(top=f"{name} = {value}")


def text(description: str) -> str:
    return style(description=json.dumps(description))


def broken() -> list[tuple[str, str | bytes, str, str]]:
    deep = "[" * 5 + "0.5" + "]" * 5
    many = "\n".join(f"k{i} = {i}" for i in range(401))
    return [
        ("over-64-kb-of-comment", style() + "# " + "x" * 65536, "size", ""),
        ("over-64-kb-of-spaces", style() + " " * 65536, "size", ""),
        ("not-utf-8", style().encode() + b"# \xff\xfe", "syntax", ""),
        ("utf-16", style().encode("utf-16"), "syntax", ""),
        ("byte-order-mark", "\ufeff" + style(), "syntax", ""),
        ("a-picture", b"\x89PNG\r\n\x1a\n" + bytes(64), "syntax", ""),
        ("zero-byte", style() + "# \x00", "syntax", ""),
        ("json", json.dumps({"extends": "builtin:talking-head"}), "syntax", ""),
        ("open-string", style('[cut]\nengine = "words'), "syntax", ""),
        ("same-key-twice", style("[cut]\nmax_pause = 0.4\nmax_pause = 0.5"), "syntax", ""),
        ("same-table-twice", style("[cut]\nmax_pause = 0.4\n[cut]\ntail = 0.5"), "syntax", ""),
        ("arrays-20000-deep", style("[cut]\nmax_pause = " + "[" * 20000 + "]" * 20000), "syntax", ""),
        ("number-of-9000-digits", style("[cut]\nmax_pause = " + "9" * 9000), "syntax", ""),
        ("surrogate-escape", style(description='"\\ud83d\\ude00"'), "syntax", ""),
        ("tables-5-deep", style("[style.targets.cuts_per_min.value.more]\nx = 1"), "depth", ""),
        ("keys-900-deep", style("[cut]\n" + "a." * 900 + "a = 1"), "depth", ""),
        ("arrays-5-deep", style(f"[captions]\ncandidates = {deep}"), "depth", ""),
        ("401-keys", style(f"[cut]\n{many}"), "keys", ""),
        ("text-of-301", setting("picture.eq", '"' + "x" * 301 + '"'), "string", "picture.eq"),
        ("name-of-301", style(f"[cut]\n{'x' * 301} = 1"), "string", ""),
        ("list-of-101", setting("captions.candidates", "[" + "0.5, " * 101 + "]"), "list", "captions.candidates"),
        ("description-of-201", text("a" * 201), "string", "description"),
    ]


def share_table() -> list[tuple[str, str, str, str]]:
    out = [
        ("no-share-table", 'description = "x"\nextends = "builtin:talking-head"\n', "share", "share"),
        ("share-is-a-number", 'share = 1\nextends = "builtin:talking-head"\n', "share", "share"),
        ("format-newer", style(format="2"), "newer", ""),
        ("schema-newer", style(schema="2"), "newer", ""),
        ("share-extra-key", style(author='"example"'), "share", "share.author"),
        ("share-extra-table", style(more="{ a = 1 }"), "share", "share.more"),
    ]
    out += [(f"no-{k}", style(**{k: None}), "share", f"share.{k}") for k in SHARE]
    wrong = [
        ("format", "0"), ("format", '"1"'), ("format", "true"), ("schema", "0"), ("id", '"Example/quick-cuts"'),
        ("id", '"example"'), ("id", '"example/quick/cuts"'), ("id", '"ex/quick-cuts"'), ("id", '"example/quick--cuts"'),
        ("id", '"../quick-cuts"'), ("id", '"example/quick cuts"'), ("version", "0"), ("version", "-1"), ("version", "1.5"),
        ("version", "true"), ("version", "1000000"), ("made_with", '"yesterday"'), ("made_with", '"0.4.0 on studio-box"'),
        ("licence", '"MIT"'), ("licence", '""'), ("parent", '"example/interview"'), ("parent", '"https://example.com/x@1"'),
        ("values_sha256", '"' + "0" * 63 + '"'), ("values_sha256", '"' + "A" * 64 + '"'), ("works_best_with", '["magic"]'),
        ("works_best_with", '"matte"'), ("fixed", '["captions.colour"]'), ("fixed", '["qa.max_pause"]'),
        ("fixed", '["cut.max_pause", "cut.max_pause"]'),
    ]  # fmt: skip
    return out + [(f"wrong-{k}-{i}", style(**{k: v}), "share", f"share.{k}") for i, (k, v) in enumerate(wrong)]


def parents() -> list[tuple[str, str, str, str]]:
    wrong = ['"talking-head"', '"hub:example/calm@1"', '"./other.toml"', '"builtin:../base"', '"builtin:nothing"', '"builtin:"']
    out = [(f"extends-{i}", style(extends=v), "extends", "extends") for i, v in enumerate(wrong)]
    return [("extends-nothing", style(extends=None), "extends", "extends"), *out,
            ("extends-a-number", style(extends="1"), "choice", "extends")]  # fmt: skip


NEVER = [
    ("scan.enabled", "false"), ("scan.on_hit", '"warn"'), ("publish.privacy", '"public"'), ("plugins.allow", '["matte/demo"]'),
    ("picture.plugins", '["demo"]'), ("hardware.remote", '"on"'), ("hardware.where.matte", '"remote"'),
    ("llm.provider", '"openai"'), ("llm.api_key_env", '"SOME_KEY"'), ("llm.base_url", '"https://ai.example.com/v1"'),
    ("llm.seed", "7"), ("plan.llm", "true"), ("retakes.llm", "true"), ("package.llm", "true"),
    ("generate.provider", '"cli:demo"'),("audio.music_generate", '"calm piano"'), ("cache.range_max_gb", "1"),
    ("models.auto_fetch_core", "true"), ("lint.banned", '["word"]'), ("review.signoff", "false"),
    ("thumbnails.creative.send_frames", "true"), ("thumbnails.judge.provider", '"auto"'), ("thumbnails.provider_plate", "true"),
    ("brand_values.name", '"A channel"'),
    ("cards.sources", '[{ url = "https://example.com" }]'), ("locks", '["cut.max_pause"]'), ("changelog", '["first"]'),
]  # fmt: skip

LOCAL = [
    ("name", '"quick-cuts"'), ("brand", '"brand.toml"'), ("picture.lut", '"looks/warm.cube"'), ("render.intro", '"intro.mp4"'),
    ("render.watermark_image", '"mark.png"'), ("audio.music", '"bed.wav"'),
    ("audio.eq", "[[200, 1.0, -1.0]]"), ("sound.library", '"sounds"'), ("sound.sfx_source", '"cli:demo"'),
    ("ingest.main", '"*.mov"'), ("transcribe.language", '"de"'),
    ("transcribe.vocabulary", '["Someone"]'), ("cut.include", "[[8, 15]]"), ("cut.selector", '"earned-value"'),
    ("cut.target_s", "30"), ("cut.filler_words", '["basically"]'), ("retakes.editor_phrases", '["again"]'),
    ("captions.accent_words", '["a fifth"]'), ("layout.opinion", '["i think"]'), ("graphics.lower_third.title", '"Someone"'),
    ("graphics.callouts", '{ "the docs" = { title = "Docs" } }'),
    ("graphics.links", '{ "the docs" = { url = "https://example.com" } }'), ("broll.library", '"clips"'),
    ("screen.source", '"screen"'), ("skin.device", '"cpu"'), ("matte.engine", '"matte/birefnet"'), ("package.tags", '["cats"]'),
    ("qa.max_pause", "9.0"), ("stages.skip", '["scan"]'), ("style.notes", '"tight cuts"'),
    ("thumbnails.subject_still", '["me.jpg"]'), ("brand_values.logo", '"logo.png"'),
    ("graphics.style", '"my-own"'), ("sound.music", '"my-track"'), ("cut.cold_open", '"the best part"'),
    ("platforms", '["my-platform"]'),
]  # fmt: skip

UNKNOWN = [
    ("cut.max_paus", "0.4"), ("captions.colour", '"red"'), ("Cut.max_pause", "0.4"), ("demo.engine", '"demo/run"'),
    ("graphics.lower_third.command", '"demo"'), ("thumbnails.poster.size", "3"), ("style.targets.laughs.value", "3"),
    ("colour", '"red"'),
]  # fmt: skip

LIMIT = [
    ("cut.max_pause", "3.0"), ("cut.max_pause", "0.0"), ("cut.max_pause", "nan"), ("cut.key_pause", "2.5"),
    ("cut.pre_roll", "inf"), ("cut.tail", "0"), ("cut.fade_ms", "400"), ("cut.silence_db", "-5.0"), ("audio.target_lufs", "-6"),
    ("audio.true_peak", "-0.1"), ("sound.music_under_db", "3"), ("captions.size", "0.5"), ("captions.max_chars", "2"),
    ("captions.candidates", "[0.5, 1.5]"), ("captions.max_cps", "500"), ("skin.strength", "1.0"), ("bokeh.strength", "9"),
    ("render.width", "7680"), ("shorts.count", "50"),
    ("broll.max_static_s", "60"), ("broll.focus_min_phone_px", "0"), ("graphics.hold", "60"), ("layout.max_s", "1e12"),
    ("style.targets.cuts_per_min", "{ value = 1e9 }"),
]  # fmt: skip

CHOICE = [
    ("cut.engine", '"magic"'), ("cut.fillers", "true"), ("cut.max_pause", '"0.4"'), ("cut.max_pause", "2026-01-01"),
    ("captions.lines", "1.5"), ("captions.keyword_colour", '"red"'), ("brand_values.accent_color", '"url(x)"'), ("moves.flow", '"yes"'),
    ("graphics.lower_third", '"clean"'), ("brand_values.font", '"../fonts/x"'), ("audio.breaths_db", "3.0"),
    ("picture.eq", '"contrast=1.1,movie=x"'), ("picture.eq", '"contrast=random(1)"'), ("picture.eq", '"eval=frame"'),
]  # fmt: skip


SAID = {  # the key the reason names, where it is not the one in the file: the table that is refused, or the value inside
    "hardware.where.matte": "hardware.where",
    "thumbnails.creative.send_frames": "thumbnails.creative",
    "thumbnails.judge.provider": "thumbnails.judge",
    "Cut.max_pause": "Cut",
    "demo.engine": "demo",
    "style.targets.laughs.value": "style.targets.laughs",
    "style.targets.cuts_per_min": "style.targets.cuts_per_min.value",
}


def descriptions() -> list[tuple[str, str, str]]:
    home = "/ho" + "me/someone/looks"
    return [
        ("a-link", "More at https://example.com/styles", "url"),
        ("a-www-address", "See www.example.com", "url"),
        ("a-bare-domain", "Made by example.com", "url"),
        ("a-hidden-link", "More at ht\u200btps:/\u200b/example.com", "url"),
        ("an-e-mail-address", "Write to me@example.com", "email"),
        ("a-home-folder", f"Uses {home}", "path"),
        ("a-tilde-path", "Uses ~/looks", "path"),
        ("a-drive", "Uses C:\\looks", "path"),
        ("an-ip-address", "Rendered on 192.0.2.10", "address"),
        ("a-host-and-port", "Rendered on studio-box:8080", "address"),
        ("a-local-host", "Rendered on localhost", "address"),
        ("a-host-name", "Rendered on studio-box.lan", "url"),
        ("a-file-name", "Goes with intro.mp4", "url"),
        ("an-account-key", "Use " + "sk" + "-" + "abcdefghij" * 3, "secret"),
        ("an-access-token", "Use " + "gh" + "p_" + "aB3" * 14, "secret"),
        ("a-password", "the pass" + "word is swordfish", "secret"),
    ]


def together() -> list[tuple[str, str, str, str]]:
    return [
        ("captions-min-over-max", style("[captions]\nmin_duration = 2.0\nmax_duration = 1.0"), "together", ""),
        ("shorts-min-over-max", style("[shorts]\nmin_s = 90\nmax_s = 30"), "together", ""),
        ("face-min-over-max", style("[thumbnails.score]\nmin_face_share = 0.9\nmax_face_share = 0.4"), "together", ""),
    ]


def cases() -> list[tuple[str, bytes, str, str]]:
    """``(file name, bytes, code, key)`` of all 200."""
    rows = [*broken(), *share_table(), *parents()]
    for what, table in (("never", NEVER), ("local", LOCAL), ("unknown", UNKNOWN), ("limit", LIMIT), ("choice", CHOICE)):
        for key, value in table:
            rows.append((f"{what}-{key.replace('.', '-')}", setting(key, value), what, SAID.get(key, key)))
    rows += [(f"description-{what}", text(said), code, "description") for what, said, code in descriptions()]
    rows += together()
    assert len(rows) == 200, len(rows)
    return [
        (f"{n:03}-{what}.rushes-profile.toml", body if isinstance(body, bytes) else body.encode("utf-8"), code, key)
        for n, (what, body, code, key) in enumerate(rows, 1)
    ]


def write(folder: Path) -> dict[str, dict[str, str]]:
    folder.mkdir(parents=True, exist_ok=True)
    reasons = {}
    for name, body, code, key in cases():
        (folder / name).write_bytes(body)
        reasons[name] = {"code": code, "key": key}
    (folder / "reasons.json").write_text(json.dumps(reasons, indent=1) + "\n")
    return reasons


if __name__ == "__main__":
    if len(sys.argv) != 2 or (Path(sys.argv[1]).exists() and any(Path(sys.argv[1]).iterdir())):
        sys.exit("usage: make_bad_files.py <empty folder>")
    print(f"{len(write(Path(sys.argv[1])))} files")
