"""LUMEN shader backdrops (#272): the optional ``local:lumen`` provider, pulled from upstream at a pinned commit, and the
graphics stage's ``graphics.backdrop = "lumen"`` end card, which falls back to the plain surface without it."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from rushes import generate
from rushes.artifacts import read_artifact
from rushes.contract import RushesError
from rushes.engines.graphics import GRAPHICS, fake_engine
from rushes.generate import lumen
from rushes.pipeline import load_stages, run_stage

from .conftest import has_ffmpeg
from .test_graphics import END, _ctx

ffmpeg_only = pytest.mark.skipif(not has_ffmpeg(), reason="needs ffmpeg")


@pytest.fixture
def fake_graphics():
    eng = fake_engine()
    GRAPHICS.register(eng)
    yield eng
    GRAPHICS._engines.pop(eng.manifest.id, None)  # noqa: SLF001


@pytest.fixture
def no_lumen(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_LUMEN_DIR", str(tmp_path / "no-lumen"))


def _tree(root: Path) -> Path:
    for name in lumen.NEEDS:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(f"// {name}\n")
    return root


# ------------------------------------------------------------------------------------------------- design
def test_palette_takes_the_brand_colours_and_stays_dark_underneath():
    p = lumen.palette(["#e7c85b", "#3a6df0"])
    assert p["c1"] == "#e7c85b" and p["c2"] == "#3a6df0"
    lum = {k: sum(int(v[i : i + 2], 16) for i in (1, 3, 5)) for k, v in p.items()}
    assert lum["bg"] < lum["c4"] < lum["c1"]  # the background is the darkest, the brand colours stay bright
    assert lumen.palette([]) == lumen.palette(lumen.DEFAULT_COLOURS)
    assert lumen.palette(["not a colour", "#e7c85b"])["c1"] == "#e7c85b"
    assert lumen.palette(["#e7c85b"])["c2"] != "#e7c85b"  # one colour still gives a second, lighter one


def test_seed_is_stable_per_brand_and_the_table_overrides_it():
    assert lumen.seed_of({}, "My channel") == lumen.seed_of({}, "My channel") != lumen.seed_of({}, "Other")
    assert lumen.seed_of({"seed": 7}, "My channel") == 7


def test_unknown_style_is_refused():
    with pytest.raises(lumen.LumenError, match="unknown LUMEN style"):
        lumen.style_of({"style": "plasma"})
    assert lumen.style_of({}) == "bloom"


# ------------------------------------------------------------------------------------------------- install and status
def test_status_without_lumen_names_the_install_command(no_lumen):
    st = lumen.status()
    assert not st["ok"] and "not installed" in st["reason"] and st["fix"] == lumen.INSTALL_CMD
    assert not generate.get(lumen.PROVIDER_ID).available({})


def test_status_rejects_a_folder_that_is_not_a_lumen_tree(tmp_path):
    (tmp_path / "index.html").write_text("<html></html>")
    st = lumen.status({"path": str(tmp_path)})
    assert not st["ok"] and "is not a LUMEN tree" in st["reason"] and "js/engine.js" in st["reason"]


def _serve_tarball(monkeypatch, tree: Path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        tf.add(tree, arcname=f"lumenshaders-{lumen.PIN}")
    data = buf.getvalue()

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):  # noqa: ANN002
            self.close()

    def urlopen(req, timeout):  # noqa: ANN001
        assert req.full_url == lumen.ARCHIVE_URL and req.full_url.startswith("https://")
        return Reply(data)

    monkeypatch.setattr(lumen.urllib.request, "urlopen", urlopen)


def test_install_keeps_the_pinned_tree_only_when_its_digest_matches(tmp_path, monkeypatch):
    from rushes.tools import shell_digest

    tree = _tree(tmp_path / "upstream")
    dest = tmp_path / "cache" / "lumen"
    monkeypatch.setenv("RUSHES_LUMEN_DIR", str(dest))
    _serve_tarball(monkeypatch, tree)

    with pytest.raises(RushesError, match="is not the pinned"):
        lumen.install()
    assert not dest.exists() and [p.name for p in dest.parent.iterdir()] == []  # nothing kept

    monkeypatch.setattr(lumen, "TREE_DIGEST", shell_digest(tree))
    assert lumen.install()["dir"] == str(dest)
    assert dest.is_dir() and (dest / "js" / "engine.js").is_file() and shell_digest(dest) == shell_digest(tree)
    assert [p.name for p in dest.parent.iterdir()] == ["lumen"]  # no temp folders left


def test_tools_cli_reports_lumen_status(no_lumen, capsys):
    from rushes.cli import main

    assert main(["tools", "status", "lumen", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["ok"] is False and data["pin"] == lumen.PIN and data["upstream"] == lumen.UPSTREAM


# ------------------------------------------------------------------------------------------------- image provider
def test_image_falls_back_to_the_gradient_plate_without_lumen(tmp_path, no_lumen):
    settings = {"generate": {"enabled": True, "provider": lumen.PROVIDER_ID}}
    got = generate.image("an abstract plate", (64, 36), ctx=settings, seed=3, cache_dir=tmp_path)
    assert got.provider == "none" and got.path is not None and got.path.is_file()


def test_image_uses_lumen_when_installed_and_records_its_version(tmp_path, monkeypatch):
    calls = []

    def still(settings, size, seed, colours, out):  # noqa: ANN001
        calls.append((size, seed, colours))
        out.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, (40, 60, 90)).save(out)
        return {"frames": 1, "version": lumen.PIN}

    monkeypatch.setenv("RUSHES_LUMEN_DIR", str(_tree(tmp_path / "lumen")))
    monkeypatch.setattr(lumen, "_playwright", lambda: True)  # the cards extra is not needed: still() is replaced
    monkeypatch.setattr(lumen, "still", still)
    settings = {"generate": {"enabled": True, "provider": "auto"}, "brand_values.accent_color": "#e7c85b"}
    got = generate.image("an abstract plate", (64, 36), ctx=settings, seed=3, cache_dir=tmp_path / "gen")
    assert got.provider == lumen.PROVIDER_ID and got.model == f"lumenshaders@{lumen.PIN[:12]} bloom"
    assert calls == [((64, 36), 3, ["#e7c85b"])]
    with Image.open(got.path) as im:
        assert im.size == (64, 36)


# ------------------------------------------------------------------------------------------------- graphics backdrop
def test_see_through_surface_keeps_the_colour_and_scales_its_opacity():
    from rushes.stages.graphics import _see_through

    assert _see_through("#0f1216") == "#0f12169e"
    assert _see_through("#15181de6") == "#15181d8f"


def _end_card_ctx(ctx_factory):  # noqa: ANN001
    sents = [{"id": 0, "t0": 1.0, "t1": 4.0, "text": "Hello there."}]
    return _ctx(
        ctx_factory,
        sentences=sents,
        runtime=12.0,
        face=[0.35, 0.1, 0.3, 0.5],
        **{"graphics.end_card": END, "graphics.backdrop": "lumen", "generate.providers": {}},
    )


def _alpha(clip: Path, w: int, h: int) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clip), "-f", "rawvideo", "-pix_fmt", "rgba", "-"], capture_output=True, check=True
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 4)


@ffmpeg_only
def test_end_card_without_lumen_stays_plain_with_a_notice(ctx_factory, fake_graphics, no_lumen, monkeypatch):
    from rushes.stages import graphics as gstage

    notices = []
    ctx = _end_card_ctx(ctx_factory)
    monkeypatch.setattr(ctx.events, "notice", lambda kind, message, fix=None, **k: notices.append((kind, message, fix)))
    assert run_stage(ctx, load_stages()["graphics"])
    (cue,) = [c for c in read_artifact(ctx.w("graphics.json"), "graphics")["cues"] if c["kind"] == "end-card"]
    assert "backdrop" not in cue
    assert [(k, f) for k, _, f in notices] == [("warning", lumen.INSTALL_CMD)] and "not installed" in notices[0][1]
    assert gstage.BACKDROP_SURFACE_ALPHA < 1


@ffmpeg_only
def test_end_card_over_a_lumen_loop_is_opaque_exact_and_recorded(ctx_factory, fake_graphics, tmp_path, monkeypatch):
    loop_clip = tmp_path / "loop.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=64x36:r=30:d=0.4"]
        + ["-c:v", "ffv1", "-pix_fmt", "yuv444p", str(loop_clip)],
        check=True,
    )
    asked = []

    def loop(settings, size, fps, seed, colours, cache_dir):  # noqa: ANN001
        asked.append((size, fps, colours, cache_dir.name))
        meta = {"provider": lumen.PROVIDER_ID, "model": "lumenshaders@test bloom", "upstream": lumen.UPSTREAM}
        meta |= {"licence": "MIT", "style": "bloom", "seed": seed, "loop_s": 0.4, "frames": 12, "cache_key": "k"}
        return loop_clip, meta

    monkeypatch.setattr(lumen, "loop", loop)
    ctx = _end_card_ctx(ctx_factory)
    assert run_stage(ctx, load_stages()["graphics"])
    (cue,) = [c for c in read_artifact(ctx.w("graphics.json"), "graphics")["cues"] if c["kind"] == "end-card"]
    assert cue["backdrop"]["provider"] == lumen.PROVIDER_ID and cue["backdrop"]["licence"] == "MIT"
    assert asked == [((1280, 720), 30.0, [], "lumen")]  # one loop for the run, at the output size and rate
    frames = _alpha(Path(cue["clip"]), 1280, 720)
    assert len(frames) == cue["frames"] == cue["f1"] - cue["f0"]  # exactly the cue, though the loop is shorter
    assert frames[..., 3].min() == 255  # the backdrop fills the frame under the card
    assert cue["params"]["title"] == END["title"]


# ------------------------------------------------------------------------------------------------- the real thing
# Read at import: each test gets an empty user cache, where neither LUMEN nor Playwright's browsers are.
INSTALLED, XDG_CACHE = str(lumen.install_dir()), os.environ.get("XDG_CACHE_HOME")


def _real_lumen() -> bool:
    if not lumen.status()["ok"] or not has_ffmpeg():
        return False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            pw.chromium.launch(headless=True).close()
    except Exception:  # noqa: BLE001 - no browser: the optional test skips
        return False
    return True


@pytest.mark.skipif(not _real_lumen(), reason="LUMEN (rushes tools install lumen) or Chromium not installed")
def test_real_lumen_draws_a_seamless_small_loop_headless(tmp_path, monkeypatch):
    if XDG_CACHE:
        monkeypatch.setenv("XDG_CACHE_HOME", XDG_CACHE)
    else:
        monkeypatch.delenv("XDG_CACHE_HOME")
    settings = {"style": "bloom", "render_height": 36, "path": INSTALLED}
    clip, meta = lumen.loop(settings, (1280, 720), 10.0, 7, ["#e7c85b", "#3a6df0"], tmp_path)
    assert meta["size"] == [64, 36] and meta["frames"] == round(meta["loop_s"] * 10)
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(clip), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True
    ).stdout
    f = np.frombuffer(raw, np.uint8).reshape(-1, 36, 64, 3).astype(float)
    assert len(f) == meta["frames"] and f.std() > 1  # a picture, not a blank canvas
    step = np.abs(np.diff(f, axis=0)).mean(axis=(1, 2, 3))
    assert np.abs(f[-1] - f[0]).mean() <= step.max() + 1e-6  # the wrap is no bigger a jump than any frame step
    again, _ = lumen.loop(settings, (1280, 720), 10.0, 7, ["#e7c85b", "#3a6df0"], tmp_path)
    assert again == clip  # cached
    png = tmp_path / "still.png"
    lumen.still(settings, (64, 36), 7, ["#e7c85b"], png)
    with Image.open(png) as im:
        assert im.size == (64, 36)


# ------------------------------------------------------------------------------------------------- jobs, cache, deadline
@pytest.fixture
def fake_tree(tmp_path, monkeypatch):
    monkeypatch.setenv("RUSHES_LUMEN_DIR", str(_tree(tmp_path / "lumen")))
    monkeypatch.setattr(lumen, "_playwright", lambda: True)
    return tmp_path / "lumen"


def test_loop_job_is_drawn_once_at_render_height_and_cached_with_provenance(tmp_path, fake_tree, monkeypatch):
    jobs = []

    def run(job, timeout_s):  # noqa: ANN001
        jobs.append((job, timeout_s))
        Path(job["out"]).write_bytes(b"loop")
        return {"frames": 195, "loop_s": 6.5, "renderer": "SwiftShader"}

    monkeypatch.setattr(lumen, "_run", run)
    settings = {"style": "aura", "render_height": 540, "timeout_s": 30}
    clip, meta = lumen.loop(settings, (1920, 1080), 30.0, 7, ["#e7c85b"], tmp_path / "cache")
    ((job, timeout_s),) = jobs
    assert (job["width"], job["height"], job["fps"], job["style"], job["seed"]) == (960, 540, 30.0, "aura", 7)
    assert job["colours"] == lumen.palette(["#e7c85b"]) and timeout_s == 30
    assert job["version"].startswith("path:")  # not the pinned tree: its own digest goes into the key
    assert clip.read_bytes() == b"loop" and clip.suffix == ".mkv"
    assert meta["provider"] == lumen.PROVIDER_ID and meta["licence"] == "MIT" and meta["frames"] == 195
    assert json.loads(clip.with_suffix(".mkv.json").read_text()) == meta
    assert [p.name for p in clip.parent.iterdir() if p.name.startswith(".")] == []  # no partial file left
    again, _ = lumen.loop(settings, (1920, 1080), 30.0, 7, ["#e7c85b"], tmp_path / "cache")
    assert again == clip and len(jobs) == 1  # cached
    lumen.loop(settings | {"style": "silk"}, (1920, 1080), 30.0, 7, ["#e7c85b"], tmp_path / "cache")
    assert len(jobs) == 2  # another style is another loop


def test_a_failed_render_keeps_nothing_and_raises(tmp_path, fake_tree, monkeypatch):
    def run(job, timeout_s):  # noqa: ANN001
        Path(job["out"]).write_bytes(b"half")
        raise lumen.LumenError("LUMEN render failed: boom")

    monkeypatch.setattr(lumen, "_run", run)
    with pytest.raises(lumen.LumenError, match="boom"):
        lumen.loop({}, (640, 360), 30.0, 1, [], tmp_path / "cache")
    assert list((tmp_path / "cache").iterdir()) == []


def test_still_job_asks_for_exactly_the_size(tmp_path, fake_tree, monkeypatch):
    seen = []
    monkeypatch.setattr(lumen, "_run", lambda job, timeout_s: seen.append(job) or {"frames": 1})
    got = lumen.still({}, (1280, 720), 5, [], tmp_path / "plates" / "p.png")
    assert (seen[0]["kind"], seen[0]["width"], seen[0]["height"]) == ("still", 1280, 720)
    assert got["version"] == seen[0]["version"] and (tmp_path / "plates").is_dir()


def test_jobs_refuse_to_start_without_lumen(tmp_path, no_lumen):
    with pytest.raises(lumen.LumenError, match="not installed"):
        lumen.still({}, (64, 36), 1, [], tmp_path / "p.png")


def test_run_turns_a_hang_or_a_crash_into_a_lumen_error(monkeypatch):
    def hang(cmd, **kw):  # noqa: ANN001, ANN003
        assert cmd[-3:-1] == ["-m", "rushes.generate.lumen"] and kw["timeout"] == 5
        raise subprocess.TimeoutExpired(cmd, 5)

    monkeypatch.setattr(lumen.subprocess, "run", hang)
    with pytest.raises(lumen.LumenError, match="longer than 5 s"):
        lumen._run({}, 5)  # noqa: SLF001
    monkeypatch.setattr(lumen.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "no WebGL2"))
    with pytest.raises(lumen.LumenError, match="no WebGL2"):
        lumen._run({}, 5)  # noqa: SLF001
    ok = subprocess.CompletedProcess([], 0, 'log line\n{"frames": 3}\n', "")
    monkeypatch.setattr(lumen.subprocess, "run", lambda cmd, **kw: ok)
    got = lumen._run({}, 5)  # noqa: SLF001
    assert got["frames"] == 3 and got["network"] in ("namespace", "settings")
    monkeypatch.setattr(lumen.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    with pytest.raises(lumen.LumenError, match="no result"):
        lumen._run({}, 5)  # noqa: SLF001


@pytest.mark.parametrize("url,own", [
    ("js/engine.js", True), ("index.html?x=1", True), ("../secret.txt", False), ("%2e%2e/secret.txt", False), ("..%5Csecret.txt", False),
    ("file:///etc/passwd", False), ("file:///C:/Windows/win.ini", False), ("file://server/share/x.png", False),
    ("file:////server/share/x.png", False), ("https://example.com/x.js", False),
])  # fmt: skip
def test_the_page_loads_files_of_its_own_folder_only(tmp_path, url, own):
    """On Windows ``file://server/share`` is a connection to another computer."""
    folder = tmp_path / "lumen tree@1"
    address = url if "://" in url else f"{folder.as_uri()}/{url}"
    assert lumen._own_file(address, folder) is own  # noqa: SLF001
    assert not lumen._own_file(f"{folder.as_uri()}-other/x.js", folder)  # noqa: SLF001


def test_png_frames_must_be_png_data_urls():
    assert lumen._png("data:image/png;base64,aGk=") == b"hi"  # noqa: SLF001
    with pytest.raises(lumen.LumenError):
        lumen._png("data:,")  # noqa: SLF001
