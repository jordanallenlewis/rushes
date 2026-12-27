"""The pages say what the code does (scripts/docs_check.py), and the check notices when they do not."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import docs_check as dc  # noqa: E402


def test_the_pages_are_true():
    r = subprocess.run([sys.executable, ROOT / "scripts/docs_check.py"], capture_output=True, text=True, cwd=ROOT, check=False)
    assert r.returncode == 0, r.stdout + r.stderr


def found(text: str, name: str = "docs/how-to/made-up.md") -> list[str]:
    page = dc.parse(name, text)
    return [f"{f.line} {f.kind}" for run in dc.PAGE_CHECKS.values() for f in run(page, ROOT)]


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("```bash\nrushes explode take\n```", "2 command"),
        ("```bash\nrushes run take --profil talking-head\n```", "2 command"),  # a shortened flag is no flag
        ("```bash\nrushes run\n```", "2 command"),  # a printed command is complete
        ("```bash\nrushes run take \\\n  --tier quick\n```", "2 command"),
        ("```bash\nrushes run take | tee log && rushes statuss take\n```", "2 command"),
        ("```bash\nrushes run take --profile no-such-style\n```", "2 command"),
        ("```bash\nrushes run take --set cut.max_pauze=1\n```", "2 command"),
        ("```bash\nrushes run take --set cut.max_pause=long\n```", "2 command"),
        ("```bash\nrushes run take --set shorts.min_s=40 --set shorts.max_s=15\n```", "2 command"),
        ("```bash\nrushes run take --only shortz\n```", "2 command"),
        ("```bash\nrushes run take --from cutt\n```", "2 command"),
        ("```bash\nrushes models fetch no-such-model\n```", "2 command"),
        ("```bash\nnpm run no-such-script\n```", "2 command"),
        ('```toml\n[qa]\nwarn_only = ["pauzes"]\n```', "2 block"),
        ("```toml\n[cuut]\nmax_pause = 1\n```", "2 block"),
        ('```json\n{"schema": "rushes.edits/2", "kut": [1]}\n```', "2 block"),
        ("| Setting | Default | Meaning |\n|---|---|---|\n| `render.audio_bitrate` | `1k` | x |", "3 default"),
        ("| Key | Type | Default |\n|---|---|---|\n| `render.audio_bitrate` | text | `1k` |", "3 default"),
        ("`cut.max_pause` is the longest wait. The default is 5.9 seconds.", "1 default"),
        ("Text.\n\n`cut.max_pause` (default 5.9 s).", "3 default"),
        ("It is in `work/no_such_file.json`.", "1 path"),
        ("The check `captions_clear_of_feet` fails.", "1 name"),
        ("```zsh\nsudo .venv/bin/rushes explode take\n```", "2 command"),
        ("```bash\nfor t in a b; do rushes explode $t; done\n```", "2 command"),
        ('```bash\nX="$(rushes explode take)"\n```', "2 command"),
        ("Run <code>rushes explode</code>.", "1 command"),
        ("```powershell\nrushes run take `\n  --tier quick\n```", "2 command"),
        ("```bash\nrushes profile explain vlog --keys cut.max_pauze\n```", "2 command"),
        ("Set `cuts.max_pause`.", "1 setting"),
        ("| Option | Default | What |\n|---|---|---|\n| `--host` | `0.0.0.0` | x |", "3 default"),
        ("See `.github/workflows/no-such.yml`.", "1 path"),
        ("See `src/rushes/cli.py:999999`.", "1 path"),
        ("Its schema is `rushes.edits/99`.", "1 name"),
        ("Ask `/api/no-such-thing`.", "1 name"),
        ('```json\n{"keep": ["five"]}\n```', "2 block"),
        ("[a page][nowhere]", "1 link"),
        ("<a HREF=no-such-page.md>x</a>", "1 link"),
        ("```bash\nuvx --from rushes rushes explode\n```", "2 command"),
        ("```powershell\n.venv\\\\Scripts\\\\rushes.exe explode\n```", "2 command"),
        ("```bash\nif rushes explode; then echo; fi\n```", "2 command"),
        ("```bash\nrushes profile validate talking-heads\n```", "2 command"),
        ("```bash\nrushes profile new x --extends talking-heads\n```", "2 command"),
        ("```bash\ncurl http://127.0.0.1:8000/api/no-such-thing\n```", "2 name"),
        ('```json\n{"schema": "rushes.edit/3"}\n```', "2 name"),
        ("Set `[cut] max_pauze`.", "1 setting"),
        ('Set `matte.engine = "no-such"`.', "1 setting"),
        ('Set `qa.warn_only = ["pauzes"]`.', "1 setting"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | 0.1 s | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | 5 (longest) | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | 5+ | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | up to 5 | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | at most 5 s | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | 5 s. | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | 5/video | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | about 5000 ms | x |", "3 default"),
        ("| Key | The default | What |\n|---|---|---|\n| `cut.max_pause` | `5` | x |", "3 default"),
        ("| Key | Built-in default | What |\n|---|---|---|\n| `cut.max_pause` | `5` | x |", "3 default"),
        ("| Key | Default in base | What |\n|---|---|---|\n| `cut.max_pause` | `5` | x |", "3 default"),
        ("| Key | Default (vlog) | What |\n|---|---|---|\n| `cut.max_pause` | `5` | x |", "3 default"),
        ("| Key | Type | What |\n|---|---|---|\n| `cut.max_pause` | number | the longest wait (default 5) |", "3 default"),
        ("|Key|What|\n|---|---|\n|**`cut.max_pause`**|the longest wait (default 5)|", "3 default"),
        ("| Key | Default |\n|---|---|\n| `shorts.max_s` | about 100 s |", "3 default"),
        ("| Key | Default (seconds) |\n|---|---|\n| `cut.max_pause` | 5 |", "3 default"),
        ("| Key | Default | Default (vlog) |\n|---|---|---|\n| `cut.max_pause` | 0.9 | 7 |", "3 default"),
        ("> | Key | What |\n> |---|---|\n> | `cut.max_pause` | the wait (default 5) |", "3 default"),
        ("| What | Key |\n|---|---|\n| the wait | `cut.max_pause` (default 5) |", "3 default"),
        ("| Key | What |\n|---|---|\n| `cut.max_pause` | the longest wait (default 5) |", "3 default"),
        ("| Key | Defaults | What |\n|---|---|---|\n| `cut.max_pause` | `5` | x |", "3 default"),
        ("| Key | **Default** | What |\n|---|---|---|\n| `cut.max_pause` | `5` | x |", "3 default"),
        ("| Key | Default value | What |\n|---|---|---|\n| `cut.max_pause` | `5` | x |", "3 default"),
        ("| Option | Defaults | What |\n|---|---|---|\n| `--host` | `0.0.0.0` | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | about 5 s | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | about `5` s | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | ~5 | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | **5** seconds | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `cut.max_pause` | 5 seconds between words | x |", "3 default"),
        ("| Key | Default | What |\n|---|---|---|\n| `audio.target_lufs` | -20 LUFS | x |", "3 default"),
        ("[a page](no-such-page.md 'Title')", "1 link"),
        ('```bash\npipx install "rushes[asr,sound]"\n```', "2 command"),
        ("```bash\nuv sync --group development\n```", "2 command"),
        ("```bash\nscripts/no-such-script.sh\n```", "2 command"),
        ("```bash\nscripts/docs_check.py --all-of-it\n```", "2 command"),
        ("```bash\npython -m rushes.no_such_module\n```", "2 command"),
        ("Text.\n\nUse `rushes explain`.", "3 command"),
        ("Use `rushes run --tier draft|quick`.", "1 command"),
        ("The code can `rushes run\n--no-such-flag` over two lines.", "1 command"),
        ("Pass `--no-such-flag`.", "1 flag"),
        ("Set `cut.max_pauze`.", "1 setting"),
        ("Set `cut.max_pause = -4`.", "1 setting"),
        ('Set `captions.style = "sparkling"`.', "1 setting"),
        ("```toml\n[cut]\nmax_pauze = 1\n```", "2 block"),
        ('```toml\n[cut]\nmax_pause = "long"\n```', "2 block"),
        ("```toml\n[cut\n```", "2 block"),
        ('```json\n{"cut": [1,}\n```', "2 block"),
        ("| Key | Default | Meaning |\n|---|---|---|\n| `render.audio_bitrate` | `1k` | x |", "3 default"),
        ("| Key | Default | Meaning |\n|---|---|---|\n| `cut.max_pauze` | `1` | x |", "3 setting"),
        ("Set `RUSHES_NO_SUCH_VARIABLE`.", "1 name"),
        ("See `src/rushes/no_such.py`.", "1 path"),
        ("See `rushes.pipeline.no_such_name`.", "1 name"),
        ("Ask `GET /api/no-such-thing`.", "1 name"),
        ("Ask `DELETE /api/takes`.", "1 name"),
        ("[a page](no-such-page.md)", "1 link"),
        ("[a heading](../README.md#no-such-heading)", "1 link"),
        ('<img src="no-such-picture.png">', "1 link"),
        ("[a page][one]\n\n[one]: no-such-page.md", "3 link"),
        ("[ours](https://github.com/jordanallenlewis/rushes/blob/main/no-such-file.md)", "1 link"),
        ("[a](<no such page.md>)", "1 link"),
        ("[a]: <no such page.md>", "1 link"),
        ("`hardware.quality` is 35 by default.", "1 default"),
        ("`hardware.quality` is `35` by default.", "1 default"),
        ("By default `hardware.quality` is 35.", "1 default"),
        ("`cut.max_pause` (default 1.5)", "1 default"),  # another style has 1.5
        ("`cut.max_pause` (default: 5.9)", "1 default"),
        ("`cut.max_pause` is the longest wait. The default is\n5.9 seconds.", "1 default"),
        ("`cut.max_pause` is the longest wait. The\ndefault is 5.9 seconds.", "1 default"),
        ("`audio.warmth` is off by default.", "1 default"),
        ("`cut.max_pause` is the wait. The default is 5.9 and it stays.", "1 default"),
        ("**`hardware.quality`** is 35 by default.", "1 default"),
        ("> `hardware.quality` is 35\n> by default.", "1 default"),
        ("`hardware.quality` defaults to 35.", "1 default"),
        ("`cut.max_pause`, 1.5 by default, is the wait.", "1 default"),
        ("`cut.max_pause` = 1.5 (default)", "1 default"),
        ("`hardware.quality` (35 by default)", "1 default"),
        ("The default of `hardware.quality` is 35.", "1 default"),
        ("`cut.max_pause` (Default 5.9)", "1 default"),
        ("`hardware.codec` is `av1` by default.", "1 default"),
        ("`render.audio_bitrate` is `1k` by default.", "1 default"),
        ("`cut.max_pause` (default 0.9 ms)", "1 default"),
        ("`cut.max_pause` (default `5.9 s`)", "1 default"),
        ("`cut.fade_ms` is 40 ms by default.", "1 default"),
        ("`moves.close_up` is on by default.", "1 default"),
        ("`cut.max_pause` is off by default.", "1 default"),
        ("`cut.max_pause` (default 0.9 minutes)", "1 default"),
        ("```bash\n(rushes explode)\n```", "2 command"),
        ("```bash\nls | xargs rushes explode\n```", "2 command"),
        ("The key `cut.max_pauze` is not removed.", "1 setting"),
        ("Pauses are removed with `cut.max_pauze`.", "1 setting"),
        ("Pauses are removed, see `src/rushes/no_such.py`.", "1 path"),
        ("```bash\nrushes review-pack take --set cut.max_pauze=1\n```", "2 command"),
        ("```bash\nrushes review-pack take --set cut.max_pause=long\n```", "2 command"),
    ],
)
def test_a_wrong_page_is_found(text, kind):
    assert kind in found(text)


@pytest.mark.parametrize(
    "text",
    [
        "```bash\nrushes run <take> --profile talking-head --set cut.max_pause=0.5 --only cut captions   # a remark\n```",
        "```bash\nrushes run take --set shorts.min_s=8 --set shorts.max_s=15\n```",  # right only together
        "```bash\nDO_NOT_TRACK=1 uv run rushes run take > out.txt 2>&1\n```",
        "```bash\nrushes profile new sunday --extends vlog\nrushes run take --profile sunday\n```",
        "Use `rushes run [--tier draft|full] <take>`, `rushes ... --json`, `rushes storyboard` or `--from`.",
        "`cut.max_pause` (default 0.9 s), `work/thumbs/brief_N.json`, `out/short_1.mp4`, `captions_clear_of_faces`",
        '```json\n{"schema": "rushes.edits/2", "keep": [5], "cut": [8]}\n```',
        "```bash\nrushes run --help\nrushes --help\n```",
        "```text\nrushes found 3 clips\n```",
        "| Key | Default | Meaning |\n|---|---|---|\n| `bokeh.enabled` | `off` | x |",
        "Its schema is `rushes.edits/2`; push with `--force-with-lease`.",
        "The screen stays (`layout.share`, default 50) in `my_first_video` or `out/my-clip.mp4`; [up](../README.md#top).",
        '```toml\n[plugins]\nallow = ["matte/mine"]\n[matte]\nengine = "matte/mine"\n```',
        '```toml\n[project]\nname = "x"\n```',
        "`cut.max_pause`, `cut.*`, `[cut] max_pause`, `graphics.type.entrance`, `brand.toml`, `rushes.llm.ask_json`",
        "```toml\n[cut]\nmax_pause = 0.6\n```",
        '```json\n{"a": 1}\n{"b": 2}\n```',
        "| Key | Default | Meaning |\n|---|---|---|\n| `render.audio_bitrate` | `384k` | x |",
        "<!-- [gone](gone.md) `rushes explode` -->",
        "`[not a link](gone.md)`",
        "`hardware.quality` is 20 by default. `audio.warmth` is on by default; `matte.enabled` is off by default.",
        "`cut.max_pause` is the longest wait. The default is\n0.9 seconds.",
        "In `short-vertical`, `cut.max_pause` is 0.45 by default.",
        "`x`: `rushes review-pack take --set cut.max_pause=1`",
        "[a](<../README.md>)",
        "`cut.max_pause` is the wait (default 900 ms). `picture.exposure` is on by default. `hardware.codec` is `h264` by default.",
        "`hardware.quality` sets the quality. The number of tries (default 3) is fixed. The font size default is 12.",
        "`moves.close_up` is off by default.",
        "`audio.crossfade_ms` (default 10 ms). `cut.fade_ms` is 30 ms by default. `cut.max_pause` (default `0.9 s`).",
        "`audio.target_lufs` (default `-14 LUFS`). `cut.max_pause` sets the wait. For the number of tries the default is 3.",
        "The list `a` holds a[0][1] and x[1][2].",
        "| Key | Defaults |\n|---|---|\n| `cut.max_pause` | about 0.9 s |\n| `audio.true_peak` | -1.5 dBTP |",
        "| Key | What |\n|---|---|\n| `cut.max_pause` | the longest wait (default 0.9 s) |",
        "| Key | Default |\n|---|---|\n| `plan.min_chapters` | 3 minimum |\n| `cut.max_pause` | about 1000 ms |",
        "| Key | Default (vlog) |\n|---|---|\n| `audio.target_lufs` | `platform` |\n| `cut.max_pause` | 1100 msec |",
        "| Key | Default (vlog) | Default (my own) |\n|---|---|---|\n| `cut.max_pause` | `1.1` | `7` |",
        "| Key | Default (short-vertical) |\n|---|---|\n| `skin.strength` | 0.21 |\n| `audio.target_lufs` | -14 LUFS |",  # from talking-head
        "| Key | What |\n|---|---|\n| `cut.max_pause` | the longest wait |\n| other | tries (default 5) |",
        "| Key | Default |\n|---|---|\n| `cut.max_pause` | about 1 s |\n| `audio.crossfade_ms` | 10 ms |",
        "| Key | Default |\n|---|---|\n| `cut.max_pause` | 900 ms |\n| `cut.pre_roll` | 1 or 2 |",
        "[the start](../README.md), [a part](../README.md#often-needed), [outside](https://example.com/gone)",
    ],
)
def test_a_true_page_passes(text):
    assert found(text) == []


def test_an_earlier_json_command_changes_nothing(monkeypatch):
    from rushes import cli

    monkeypatch.setattr(cli._Parser, "json_mode", True)
    assert found("```bash\nrushes explode take\n```") == ["2 command"]


def test_records_are_held_to_their_links_only():
    text = "`rushes explode` and [gone](gone.md)"
    assert found(text, "docs/design/plans/made-up.md") == ["1 link"]


@pytest.fixture
def tree(tmp_path):
    """The documentation in a folder of its own, to break."""
    root = tmp_path / "repo"
    for name in ("docs", "components"):
        shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns("assets"))
    dc._page.cache_clear()
    yield root
    dc._page.cache_clear()


def kinds(findings) -> set[tuple[str, str]]:
    return {(f.page, f.kind) for f in findings}


def test_a_page_outside_every_index_is_found(tree):
    (tree / "docs/how-to/lost.md").write_text("# Lost\n")
    got = kinds(dc.check_shape(tree))
    assert got == {("docs/how-to/README.md", "index"), ("docs/how-to/lost.md", "index")}


def test_a_stage_without_a_guide_is_found(tree):
    p = tree / dc.GUIDES
    p.write_text(re.sub(r"(?m)^(\| cut \|.*\|) \[[^\]]*\]\(\.\./how-to/[^)]*\) \|$", r"\1 |", p.read_text()))
    assert [(f.kind, f.text) for f in dc.check_shape(tree)] == [("stage", "cut has no how-to guide in the index")]


def test_stages_out_of_order_or_on_a_wrong_layer_are_found(tree):
    p = tree / dc.GUIDES
    p.write_text(p.read_text().replace("| qa | gate |", "| qa | words |"))
    assert [f.text for f in dc.check_shape(tree)] == ["qa is on the layer gate"]
    lines = p.read_text().replace("| qa | words |", "| qa | gate |").splitlines()
    at = next(i for i, x in enumerate(lines) if x.startswith("| ingest |"))
    lines[at], lines[at + 1] = lines[at + 1], lines[at]
    p.write_text("\n".join(lines))
    dc._page.cache_clear()
    assert [f.text for f in dc.check_shape(tree)] == ["the stages are not in the order they run in"]


def test_a_style_that_switches_a_stage_on_is_named(tree):
    assert list(dc.check_on_in(tree)) == []
    p = tree / dc.GUIDES
    p.write_text(re.sub(r"(?m)^\| skin \| `[^|]*\|$", "| skin | no style |", p.read_text()))
    dc._page.cache_clear()
    assert [f.text for f in dc.check_on_in(tree)] == ["skin is on in: screen-tutorial, short-vertical, talking-head, vlog"]


def test_a_check_that_is_missing_or_made_up_is_found(tree):
    assert list(dc.check_gates(tree)) == []
    p = tree / dc.GATES
    p.write_text(p.read_text().replace("`no_clipping`", "`no_klipping`"))
    dc._page.cache_clear()
    assert {f.text for f in dc.check_gates(tree)} == {
        "no_clipping is not on the page",
        "no_klipping: no check has this name",
    }


def test_a_stale_page_and_a_stale_diagram_are_found(tree):
    assert list(dc.check_diagram(tree)) == []
    cli, diagram, part = tree / "docs/reference/cli.md", tree / dc.DIAGRAM, tree / "docs/components/audio.md"
    cli.write_text(cli.read_text().replace("`--profile`", "`--style-name`", 1))
    part.write_text("old\n")
    (tree / "docs/components/gone.md").write_text("old\n")
    diagram.write_text(diagram.read_text().replace("render --> qa", "render --> ingest"))
    dc._page.cache_clear()
    assert len(list(dc.check_diagram(tree))) == 2
    assert {f.page for f in dc.check_generated(tree)} == {
        "docs/reference/cli.md",
        "docs/components/audio.md",
        "docs/components/gone.md",
    }


def test_anchors_are_those_of_github():
    page = dc.parse(
        "x.md", "# A `b.c` (d)!\n## The `_rushes` _big_ one\n## Same\n## Same\n### [Link](x.md) & more\n<a id='own'></a>\n"
    )
    assert dc.anchors(page) == {"a-bc-d", "the-_rushes-big-one", "same", "same-1", "link--more", "own"}


def test_every_place_says_beta():
    """The state of the project is told in five places; they agree."""
    says = {
        "README.md": "Rushes is in beta",
        "pyproject.toml": '"Development Status :: 4 - Beta"',
        "llms.txt": "Status: beta (0.x)",
        "site/llms.txt": "Status: beta (0.x)",
        "site/index.html": "Apache-2.0 · beta<",
        "docs/ROADMAP.md": "it is in beta (0.x)",
    }
    for name, words in says.items():
        text = (ROOT / name).read_text("utf-8")
        assert words in text, name
    held = [n for n in dc.page_names(ROOT) if dc._page(ROOT, n).held]
    for name in {*says, *held}:
        assert not re.search(r"pre-?alpha", (ROOT / name).read_text("utf-8"), re.I), name


# What a guide says that a change of a setting makes again, in the words it uses for the steps.
SAID = {
    "docs/how-to/captions.md": {
        "captions": "run again: - the captions,", "broll": "extra footage", "cards": "source cards", "camoverlay": "the camera in the corner",
        "graphics": "in the corner, cards,", "layout": "the layout", "moves": "the camera moves", "matte": "the cut-out", "skin": "the skin",
        "bokeh": "the background blur", "spokentype": "large words", "sfx": "the sound effects", "chapterstrip": "the chapter strip", "scenes": "drawn scenes", "render": "the last render",
        "qa": "the check", "shorts": "Shorts", "package": "title text", "thumbnails": "thumbnails",
    },
    "docs/how-to/sound.md": {
        "audio": "the sound,", "sfx": "the sound effects", "cut": "the cut is worked out again", "qa": "the check", "render": "the last render",
        "shorts": "the Shorts",
    },
}  # fmt: skip


@pytest.mark.parametrize("name", SAID)
def test_a_guide_names_every_step_its_settings_make_again(name):
    from rushes import edit_effects, profiles
    from rushes.pipeline import load_stages

    text = (ROOT / name).read_text("utf-8")
    keys = set(re.findall(r"--set '?((?:captions|audio|sound|brand_values)\.\w+)=", text))
    for section, body in re.findall(r"```toml\n\[(\w+)\]\n(.*?)```", text, re.S):
        keys |= {f"{section}.{k}" for k in re.findall(r"(?m)^(\w+) =", body)} if section != "lint.proper" else set()
    assert len(keys) > 8
    stages, top = load_stages(), " ".join(text[: text.index("\n## ")].split())
    again = edit_effects.readers(stages, set(), set(), keys) | {"render", "qa", "shorts"}
    if "cut" in again:
        assert "every step after it" in top
    else:
        again = edit_effects.after(profiles.load("talking-head", overrides=dc.ALL_ON, validate_it=False), stages, again)
    for step in again:
        assert SAID[name][step] in top, step


def test_no_page_promises_what_the_network_table_denies():
    """SECURITY.md lists what can use the network. A sentence that says nothing ever does is wrong."""
    absolute = re.compile(
        r"(everything|all of it) stays on (your|this|the) (machine|computer)|nothing (ever )?leaves (your|this|the) (machine|computer)"
        r"|(is|are) never uploaded|never leaves? (your|(this|the) (machine|computer))|`rushes run`[^.]{0,20} never (\w+ or )?downloads?"
        r"|`rushes run` downloads (no model|nothing)|no cloud upload",
        re.I,
    )
    names = [n for n in dc.page_names(ROOT) if dc._page(ROOT, n).held] + [
        "docs/ROADMAP.md",
        "llms.txt",
        "site/llms.txt",
        "site/index.html",
    ]
    for name in names:
        text = " ".join((ROOT / name).read_text("utf-8").split())
        assert not (m := absolute.search(text)), f"{name}: {m[0]}"


def cut_out(text: str, heading: str) -> str:
    """One section of a page, as one line."""
    return " ".join(text.partition(f"\n## {heading}\n")[2].partition("\n## ")[0].split())


def test_one_kind_of_check_is_a_kind_that_exists(monkeypatch, capsys):
    """`--only links` passed whatever the pages held: findings are called `link`."""
    lost = dc.Finding("docs/x.md", 1, "link", "gone.md does not exist")
    monkeypatch.setattr(dc, "check", lambda *_: [lost])
    assert dc.main(["--only", "link"]) == dc.main(["--only", "links"]) == 1
    assert dc.main(["--only", "command"]) == 0
    asked = []
    monkeypatch.setattr(dc, "check_urls", lambda pages: asked.append(pages) or [])
    assert dc.main(["--only", "url"]) == 0 and asked  # asks them: without that it would pass whatever they hold
    monkeypatch.setattr(dc, "check", lambda *_: [])
    monkeypatch.setattr(dc, "check_urls", lambda _: [dc.Finding("docs/x.md", 1, "url", "HTTP 404")])
    assert dc.main(["--only", "link", "--urls"]) == 1  # it was asked, so its answer counts
    capsys.readouterr()
    for args in (["--only", "status"], ["--only", "lnik"], ["--only", "told"], ["--only", "stale", "docs/README.md"]):
        with pytest.raises(SystemExit) as stop:
            dc.main(args)
        assert stop.value.code == 2
    said = capsys.readouterr().err
    assert "'lnik'" in said and "'status'" in said and "link" in said and "stale" in said


def test_a_check_in_this_process_leaves_the_environment_as_it_was(monkeypatch):
    """It left RUSHES_PROFILE_SEARCH=builtin behind, and later tests found none of their own styles."""
    monkeypatch.setenv("RUSHES_PROFILE_SEARCH", "builtin,user")  # also puts it back when this test fails
    monkeypatch.setattr(dc, "check", lambda *_: [])
    before = dict(os.environ)
    assert dc.main([]) == 0 and dict(os.environ) == before


def test_every_finding_has_a_kind_that_can_be_asked_for():
    code = (ROOT / "scripts/docs_check.py").read_text("utf-8")
    made = set(re.findall(r"""Finding\((?:[^()"']|\([^()]*\)|f?"[^"]*")*?, "([a-z]+)",""", code))
    assert made == {*dc.PAGE_KINDS, *dc.WHOLE_KINDS, "url"}


@pytest.mark.parametrize("name", ["docs/no-such-page.md", "docs/how-to", "scripts/docs_check.py", "/"])
def test_a_page_that_is_none_is_said_in_words(name, monkeypatch, capsys):
    monkeypatch.chdir(ROOT)
    with pytest.raises(SystemExit) as stop:
        dc.main([name])
    assert stop.value.code == 2 and name in capsys.readouterr().err


def test_the_publish_guide_names_what_a_shorter_run_leaves_old():
    """`rushes run --to qa` makes a video that `rushes publish` takes, and leaves what the steps after the check write."""
    from rushes.pipeline import STAGE_NAMES

    made = {
        "package": ("title", "description", "chapters"),
        "thumbnails": ("thumbnails",),
        "shorts": ("Shorts",),
    }
    assert set(STAGE_NAMES[STAGE_NAMES.index("qa") + 1 :]) == set(made)
    guide = cut_out((ROOT / "docs/how-to/publish.md").read_text("utf-8"), "Upload it as private")
    page = " ".join((ROOT / "docs/stages/publish.md").read_text("utf-8").split())
    for said in (guide, page):
        told = next((s for s in re.split(r"(?<=\.) ", said) if "`--to qa`" in s), "")
        assert all(w in told for words in made.values() for w in words), told or "not told"
        assert re.search(r"\bleaves the title\b", told)
    assert (
        "When one of them does not belong to it, nothing is sent" in guide and "**Only what belongs together goes up.**" in page
    )


def test_the_pages_name_what_a_hosted_ai_gets():
    """The words of the recording are not all of it: see the table of the jobs in docs/models.md."""
    security = next(x for x in (ROOT / "SECURITY.md").read_text("utf-8").splitlines() if x.startswith("| A hosted AI service"))
    gui = (ROOT / "docs/how-to/gui.md").read_text("utf-8").partition("- a hosted AI service")[2].partition("\n- ")[0]
    for text in (security, " ".join(gui.split())):
        for part in (
            "transcript",
            "text read from the screen",
            "sound",
            "decisions",
            "names of your clips",
            "messages",
            "settings",
            "stills",
            "ictures",
        ):
            assert part in text, part
        assert "models.md#choosing-services-by-job)" in text and "Settings" in text
    # tests/test_copilot.py sends the screen text with `scan.ocr` on and `llm.frames` off
    assert "goes without **Allow frames**" in cut_out((ROOT / "docs/models.md").read_text("utf-8"), "Choosing services by job")


def test_the_pages_name_what_a_question_about_the_edit_takes_along():
    """`conversation._answer` sends what Rushes chose, with the reasons, and the title and the parts of the storyboard."""
    row = next(x for x in (ROOT / "docs/models.md").read_text("utf-8").splitlines() if x.startswith("| `notes` |"))
    for part in ("what Rushes chose and why", "about the storyboard, its title, point, part names and reasons"):
        assert part in row, part
    for name in ("SECURITY.md", "docs/how-to/gui.md", "docs/agents.md"):
        text = " ".join((ROOT / name).read_text("utf-8").split())
        assert "what Rushes chose and why" in text, name


def test_the_pages_say_that_a_source_card_loads_what_its_page_loads():
    """`cards._guarded_goto` fetches every request of the page, from any public address."""
    row = next(x for x in (ROOT / "SECURITY.md").read_text("utf-8").splitlines() if x.startswith("| Source cards"))
    guide = " ".join((ROOT / "docs/how-to/source-cards.md").read_text("utf-8").split())
    for text in (row, guide):
        assert "what that page loads" in text and "other public addresses" in text


def test_the_table_of_the_jobs_has_every_job():
    from rushes import roles

    table = cut_out((ROOT / "docs/models.md").read_text("utf-8"), "Choosing services by job")
    assert re.findall(r"\| `(\w+)` \|", table.partition("| Job key |")[2]) == list(roles.JOBS)


def test_every_page_tells_the_same_about_usage_reports():
    """The code for them exists and has no address: "no telemetry" is not what SECURITY.md says."""
    for name in ("llms.txt", "site/llms.txt", "site/index.html", "README.md", "docs/explanation/comparison.md"):
        assert not re.search(r"\bno (telemetry|tracking)\b", (ROOT / name).read_text("utf-8"), re.I), name
    for name in ("SECURITY.md", "llms.txt", "site/llms.txt"):
        assert "Rushes sends no usage data" in (ROOT / name).read_text("utf-8"), name


def test_the_cuts_guide_says_what_comes_back_without_retakes():
    """`cut.fillers = "remove"` takes an "um" out also when `retakes` marks nothing."""
    from rushes import phrases, profiles

    p = profiles.load("talking-head", overrides=["retakes.enabled=false"])
    assert p.get("cut.fillers") == "remove" and "um" in phrases.FILLERS and "okay" not in phrases.FILLERS
    text = " ".join((ROOT / "docs/how-to/cuts-and-pauses.md").read_text("utf-8").split())
    told = text.partition("Do not use `retakes.enabled=false`")[2].partition("You can also say it")[0]
    assert (
        "let me say that again" in told
        and 'only "um"' not in told
        and 'An "um" still goes while `cut.fillers` is `remove`' in told
    )


@pytest.mark.parametrize("prefix", ["", "uv run ", "python -m ", "$ ", "env X=1 "])
@pytest.mark.parametrize("join", ["\n", " && ", "; ", "\n# or\n"])
def test_one_copy_cannot_upload_twice_or_upload_after_a_preview(prefix, join):
    for first in ("--dry-run", "--privacy unlisted"):
        line = f"{prefix}rushes publish take {first}{join}rushes publish take --privacy public --confirm-public"
        assert "2 block" in found(f"```bash\n{line}\n```")


def test_copy_keeps_uploads_and_deletions_separate():
    for first, second in [
        ("publish take", "publish take --short 1 --dry-run"),
        ("project delete take --all --dry-run", "project delete take --all"),
        ("project delete take --all", "project trash . --empty"),
        ("worker copies --clear", "worker copies --clear --json"),
    ]:
        assert "2 block" in found(f"```\nrushes {first}\nrushes {second}\n```")
    for lang in ("fish", "cmd", "powershell"):
        assert "2 block" in found(f"~~~{lang}\nrushes publish take --dry-run\nrushes publish take\n~~~")
    assert not found("```sh\nrushes publish take --dry-run\n# rushes publish take\n```\n\n```\nrushes publish take\n```")


@pytest.mark.parametrize("section", ["how-to", "stages"])
def test_shorts_pages_warn_about_losing_earlier_clips(section):
    page = " ".join((ROOT / f"docs/{section}/shorts.md").read_text("utf-8").split())
    assert re.search(r"deletes? [^.]*higher numbers", page)
    assert "out/shorts.json" in page


def test_links_to_lines_must_fit_the_file(tmp_path):
    (tmp_path / "code.py").write_text("a\nb\nc")
    for path in ("code.py", "https://github.com/example/rushes/blob/main/code.py"):
        for anchor in ("L1", "L3", "L2-L3", "L1-3", "L3-3", "L1%2D2"):
            assert not list(dc.check_links(dc.parse("page.md", f"[code]({path}#{anchor})"), tmp_path))
        for anchor in ("L4", "L1-4", "L1-L4", "L0", "L0-L1", "L4-2", "L3-L2", "L1%2D4", "L2-0", "L99-100"):
            [bad] = dc.check_links(dc.parse("page.md", f"[code]({path}#{anchor})"), tmp_path)
            assert bad.kind == "link" and anchor in bad.text


@pytest.mark.parametrize(
    "base", ["github.com/example/rushes/blob", "github.com/example/rushes/tree", "raw.githubusercontent.com/example/rushes"]
)
@pytest.mark.parametrize("query", ["?plain=1", "?raw=true&plain=1", "?view=source"])
def test_repository_links_with_queries_still_check_files_headings_and_lines(tmp_path, base, query):
    (tmp_path / "code.py").write_text("a\nb\nc")
    (tmp_path / "guide.md").write_text("# A guide")
    for path, anchor, valid in [
        ("code.py", "#L1-L3", True),
        ("code.py", "#L900000-L900010", False),
        ("guide.md", "#a-guide", True),
        ("guide.md", "#gone", False),
        ("gone.md", "", False),
    ]:
        link = f"https://{base}/main/{path}{query}{anchor}"
        bad = list(dc.check_links(dc.parse("page.md", f"[read]({link})"), tmp_path))
        assert bool(bad) != valid, link


def test_the_index_says_which_links_ci_checks():
    page = " ".join((ROOT / "docs/README.md").read_text("utf-8").split())
    assert "outside" in page and "--urls" in page


def test_only_the_nightly_check_contacts_other_sites(monkeypatch):
    import urllib.error
    import urllib.request

    import yaml

    workflow = yaml.load((ROOT / ".github/workflows/docs-links.yml").read_text("utf-8"), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"schedule", "workflow_dispatch"}
    assert workflow["on"]["schedule"][0]["cron"].endswith(" * * *")
    command = workflow["jobs"]["links"]["steps"][-1]["run"]
    assert command == "python3 scripts/docs_check.py --only url"
    asked, local = [], []

    def gone(request, **_):
        asked.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 410, "Gone", {}, None)

    monkeypatch.setattr(dc, "check", lambda *_: local.append(True) or [])
    monkeypatch.setattr(dc, "page_names", lambda _: ["README.md"])
    monkeypatch.setattr(dc, "_page", lambda _, name: dc.parse(name, "[gone](https://docs.python.org/gone)"))
    monkeypatch.setattr(urllib.request, "urlopen", gone)
    assert dc.main([]) == 0 and not asked and local == [True]
    assert dc.main(command.split()[2:]) == 1 and asked == ["https://docs.python.org/gone"] and local == [True]
