"""The pages say what the code does (scripts/docs_check.py), and the check notices when they do not."""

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
