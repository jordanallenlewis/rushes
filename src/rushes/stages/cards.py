"""Source cards: capture named pages from local material or the network over a blurred A-roll plate.

The card box (``cards.CARD_BOX``) keeps out of the reserved caption band (``rushes.caption_band``): it moves up, or
shrinks into the room above the band, and the captions keep their one position.

Invariants:
- Strip URL queries and fragments from both links and phrases in saved card edits. Test: tests/test_cards.py::test_cards_edits_copy_never_persists_a_url_query_token
- Missing Playwright skips browser-dependent cards and reports the install command. Test: tests/test_cards.py::test_missing_playwright_skips_with_exact_notice
"""

from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

from .. import cards as C
from .. import closed, made_facts, overlays
from ..artifacts import read_artifact, schema_id, write_artifact
from ..cache import read_text_shared
from ..caption_band import KEYS as BAND_KEYS
from ..caption_band import Band, clear_of, moved, reserved
from ..engines.graphics import SUPPORTED_KINDS, GraphicsReq
from ..engines.ports import EngineError
from ..media import count_frames
from ..pipeline import Ctx, StageFailed, stage
from ..templates import FONTS_DIR, RUNTIME_DIR, fill_params, load_spec, resolve
from ..templates.lint import lint_template
from ..timeline import from_dicts, output_fps
from ..util import log

INSTALL_FIX = "pip install 'rushes[cards]' && playwright install chromium"


def browser_info(*, timeout_ms: int = 15_000) -> dict:
    return C.browser_info(timeout_ms=timeout_ms)


def cards_edits(ctx: Ctx) -> list[Path]:
    """A keyed copy of edits.json's source-card entries and vetoes, isolated from unrelated edit changes."""
    path = ctx.w("edits_cards.json")
    items = []
    for source in ctx.edits().get("cards") or []:
        item = C.safe_card_data(dict(source))
        if "url" in item:
            item["url"] = C.safe_url(item["url"])
        items.append(item)
    if not items:
        path.unlink(missing_ok=True)
        return []
    wanted = {"schema": schema_id("edits_cards"), "cards": items}
    try:
        same = json.loads(read_text_shared(path)) == wanted
    except (OSError, ValueError):
        same = False
    if not same:
        write_artifact(path, "edits_cards", {"cards": items})
    return [path]


def _source(source: dict, base: Path) -> dict:
    """Resolve user-supplied material relative to the file that declared it."""
    item = dict(source)
    for key in ("html", "screenshot"):
        if item.get(key):
            path = Path(str(item[key])).expanduser()
            item[key] = str((base / path).absolute() if not path.is_absolute() else path.absolute())
    return item


def _made(card: dict) -> dict:
    """Whether the person's own picture or local page on a card was generated (`rushes.made_facts`)."""
    if card.get("_screenshot"):
        return {"made": made_facts.page([Path(card["_screenshot"])])}
    return {"made": made_facts.page(C.local_page_files(Path(card["_html"])))} if card.get("_html") else {}


def _sources(ctx: Ctx, edit_cards: list[dict] | None = None) -> list[dict]:
    profile_sources = [_source(item, ctx.profile.path.parent) for item in ctx.p("cards.sources") or []]
    edits = edit_cards if edit_cards is not None else ctx.edits().get("cards") or []
    edit_sources = [_source(item, ctx.take) for item in edits if item.get("phrase") or item.get("trigger")]
    return [*profile_sources, *edit_sources]


def _inputs(ctx: Ctx) -> list[Path]:
    if not ctx.p("cards.enabled", False):
        return []
    daily = ctx.w("cards_date.txt")
    today = date.today().isoformat() + "\n"
    if not daily.exists() or read_text_shared(daily) != today:
        daily.parent.mkdir(parents=True, exist_ok=True)
        daily.write_text(today, encoding="utf-8")
    dependency = ctx.w("cards_playwright.txt")
    stamp = json.dumps(browser_info(), sort_keys=True) + "\n"
    if not dependency.exists() or read_text_shared(dependency) != stamp:
        dependency.write_text(stamp, encoding="utf-8")
    local_files: list[Path] = []
    for source in _sources(ctx):
        for key in ("html", "screenshot"):
            if not source.get(key):
                continue
            path = Path(source[key])
            if key == "html":
                local_files.extend(C.local_page_files(path, lambda message: log(f"WARNING: cards: {message}")))
            elif not path.name.startswith(".") and path.suffix.casefold() in C.LOCAL_PAGE_EXTENSIONS:
                local_files.append(path)
            else:
                log("WARNING: cards: ignored supplied screenshot with a dotfile name or disallowed extension")
    template = resolve("source-card/clean")
    assets = sorted(p for p in template.rglob("*") if p.is_file())
    assets += sorted(p for p in RUNTIME_DIR.iterdir() if p.is_file())
    assets += sorted(p for p in FONTS_DIR.rglob("*") if p.is_file())
    font_dir = ctx.p("brand_values.font_dir")
    if font_dir and Path(font_dir).is_dir():
        assets += sorted(p for p in Path(font_dir).iterdir() if p.is_file())
    return (
        [
            ctx.w("edl.json"),
            ctx.w("words.json"),
            ctx.w("sentences.json"),
            daily,
            dependency,
        ]
        + cards_edits(ctx)
        + local_files
        + assets
    )


def _record(ctx: Ctx, reason: str | None, cards: list[dict] | None = None, dropped: list[dict] | None = None, **extra) -> None:  # noqa: ANN003
    write_artifact(
        ctx.w("cards.json"),
        "cards",
        C.safe_card_data({"reason": reason, "cards": cards or [], "dropped": dropped or [], **extra}),
    )


def load_cards(ctx: Ctx) -> list[dict]:
    path = ctx.w("cards.json")
    return list(read_artifact(path, "cards").get("cards") or []) if path.exists() else []


def cards_input(ctx: Ctx) -> list[Path]:
    """Cards manifest for later picture stages, only when at least one card was placed."""
    try:
        return [ctx.w("cards.json")] if load_cards(ctx) else []
    except Exception:  # noqa: BLE001
        return [ctx.w("cards.json")]


def opaque_frames(ctx: Ctx) -> list[list]:
    """Output frame ranges where the card scene owns the picture and camera moves must stop."""
    path = ctx.w("cards.json")
    doc = read_artifact(path, "cards") if path.exists() else {}
    fps = float(doc.get("fps") or 30.0)
    return [[int(c["f0"]), int(c["f1"]), str(c["id"]), round(float(c.get("fade") or 0.35) * fps)] for c in doc.get("cards") or []]


def _notice(ctx: Ctx, message: str, fix: str, cards: list[dict]) -> None:
    """Say that ``cards`` are left out, and where in the video the first of them would be."""
    log(f"WARNING: {message}; fix: {fix}")
    ctx.events.notice("warning", message, fix=fix, video_t=min(c["out0"] for c in cards))


def _events(ctx: Ctx, considered: list[dict]) -> None:
    for k, raw in enumerate(considered):
        c = C.safe_card_data(raw)
        ctx.events.considering(c["subject"], c["candidates"], c["criteria"], c["scores"])
        ctx.events.decided(
            c["subject"],
            c["reason"],
            chosen=c["chosen"],
            decision_id=c["decision_id"],
            rejected=c["rejected"],
            confidence=c["confidence"],
        )
        ctx.events.progress(piece=k, pieces=len(considered))


def card_box(band: Band | None) -> tuple[tuple[float, float, float, float], str | None]:
    """The source card's box clear of the caption ``band`` and how it moved (`caption_band.clear_of`: up first, else
    shrunk into the room above the band). With no room at all (a band near the top of the frame) it stays where it was
    designed and qa gate ``caption_band`` reports it."""
    box, how = clear_of(C.CARD_BOX, band, top=0.05, left=0.05, right=0.95, shrink=True)
    return box or C.CARD_BOX, how


@stage(
    "cards",
    edits=("cards",),
    reads=["cards", "render.width", "render.height", "brand_values", *BAND_KEYS],
    inputs=_inputs,
    outputs=["work/cards.json"],
    engine="graphics",
    tool="ffmpeg",
    needs=["work/edl.json", "work/words.json", "work/sentences.json"],
    writes=[
        "work/cards/**",
        "work/overlays/cards.json",
        "work/cards_date.txt",
        "work/cards_playwright.txt",
        "work/edits_cards.json",
    ],
)
def cards(ctx: Ctx) -> None:
    """Capture and render named source pages from local material or the network."""
    shutil.rmtree(ctx.w("cards"), ignore_errors=True)
    if not ctx.p("cards.enabled", False):
        _record(ctx, "cards.enabled = false")
        return
    edl = read_artifact(ctx.w("edl.json"), "edl")
    words = read_artifact(ctx.w("words.json"), "words") if ctx.w("words.json").exists() else []
    sentences = read_artifact(ctx.w("sentences.json"), "sentences") if ctx.w("sentences.json").exists() else []
    edit_cards = (read_artifact(ctx.w("edits_cards.json"), "edits_cards") if ctx.w("edits_cards.json").exists() else {}).get(
        "cards"
    ) or []
    sources = _sources(ctx, edit_cards)
    fps = output_fps(edl)
    p = C.plan(
        words,
        sentences,
        from_dicts(edl["pieces"], fps),
        float(edl["runtime"]),
        fps,
        sources,
        min_s=float(ctx.p("cards.min_s", 3.0)),
        max_s=float(ctx.p("cards.max_s", 6.0)),
        vetoes=[c for c in edit_cards if "t" in c],
    )
    if not p.cards:
        _events(ctx, p.considered)
        _record(ctx, "no source trigger placed a card", dropped=p.dropped)
        return

    renderable, dropped = [], list(p.dropped)
    for card in p.cards:
        kinds = [key for key in ("_html", "_screenshot") if card.get(key)]
        if len(kinds) > 1:
            detail = "supply at most one local HTML file or screenshot image"
            dropped.append(card | {"reason": detail})
            _notice(ctx, f"cards: {C.safe_url(card['url'])} skipped ({detail})", "remove one local material path", [card])
            continue
        if kinds and not Path(card[kinds[0]]).is_file():
            detail = f"supplied local {kinds[0][1:]} file was not found"
            dropped.append(card | {"reason": detail})
            _notice(ctx, f"cards: {C.safe_url(card['url'])} skipped ({detail})", "check the supplied local source file", [card])
            continue
        renderable.append(card)
    if not renderable:
        _record(ctx, "no named source supplied usable material", dropped=dropped)
        return

    needs_browser = any(not card.get("_screenshot") for card in renderable)
    browser = browser_info() if needs_browser else None
    if browser is not None and (browser["playwright"] == "missing" or not browser["chromium_exists"]):
        missing = "Playwright is not installed" if browser["playwright"] == "missing" else "Chromium is not installed"
        skipped = [card for card in renderable if not card.get("_screenshot")]
        msg = f"cards: {missing}; {len(skipped)} browser source card(s) skipped"
        _notice(ctx, msg, INSTALL_FIX, skipped)
        dropped.extend({**card, "reason": missing} for card in renderable if not card.get("_screenshot"))
        renderable = [card for card in renderable if card.get("_screenshot")]
    if not renderable:
        _record(
            ctx,
            msg,
            dropped=dropped,
            notice={"message": msg, "fix": INSTALL_FIX},
        )
        raise StageFailed(msg, fix=INSTALL_FIX, detail="The browser needed to create source cards is unavailable.")
    try:
        engine = ctx.engines.select("graphics")
        if engine.manifest.id in SUPPORTED_KINDS and "source-card" not in SUPPORTED_KINDS[engine.manifest.id]:
            # Cinetic, the first choice for cards of words, does not draw web pages. HyperFrames does.
            engine = ctx.engines.select("graphics", choice="graphics/hyperframes")
    except EngineError as e:
        msg = f"cards: graphics engine unavailable; {len(renderable)} source card(s) skipped"
        _notice(ctx, msg, e.fix or "rushes tools install hyperframes", renderable)
        _record(
            ctx,
            msg,
            dropped=dropped + [{**c, "reason": "graphics engine unavailable"} for c in renderable],
            notice={"message": msg, "fix": e.fix},
        )
        return

    template = resolve("source-card/clean")
    errors = lint_template(template)
    if errors:
        raise StageFailed(
            f"template {template} fails the lint: {'; '.join(errors[:5])}",
            kind="gate_failed",
            fix="fix the template",
            detail="Check the design selected for the source cards.",
        )
    spec = load_spec(template)
    W, H = int(ctx.p("render.width")), int(ctx.p("render.height"))
    band = reserved(ctx, "cards")  # the captions' fixed strip: the card moves up (or shrinks) out of it, never the captions
    box, how = card_box(band)
    if how:
        moved(ctx, "source cards", how, C.CARD_BOX, box, band)
    bw, bh = max(2, round(box[2] * W / 2) * 2), max(2, round(box[3] * H / 2) * 2)
    brand = ctx.profile.section("brand_values")
    accent = str(ctx.p("cards.accent", "#e7c85b"))
    extra: dict = {"scale": H / 1080, "colors": {"accent": accent}}
    if brand.get("font") and brand.get("font_dir"):
        extra |= {"font_family": brand["font"], "font_dir": str(brand["font_dir"])}
    folder = ctx.w("cards")
    folder.mkdir(parents=True, exist_ok=True)
    done = []
    browser_failure = None
    today = date.today().isoformat()
    told: set[str] = set()
    for n, card in enumerate(renderable):
        try:
            capture_image = folder / f"capture-{n:04d}.png"
            if card.get("_html"):
                capture = C.capture_html(Path(card["_html"]), card["phrase"], capture_image)
            elif card.get("_screenshot"):
                capture = C.capture_screenshot(Path(card["_screenshot"]), capture_image, len(card.get("marker") or []))
            else:
                capture = C.capture_page(card["url"], card["phrase"], day=today)
            network_warning = str(capture.get("network_warning") or "")
            if network_warning:
                card = card | {"reason": f"{card['reason']}; warning: {network_warning}"}
            boxes = list(capture.get("boxes") or [])
            timing = list(card.get("marker") or [])
            if not boxes:
                raise RuntimeError("the trigger phrase was not found in the captured page text")
            markers = [{**b, **timing[min(i, len(timing) - 1)]} for i, b in enumerate(boxes)] if timing else []
            params = fill_params(
                spec,
                {
                    "source_caption": C.source_caption(card["url"], capture.get("metadata"), today),
                    "marker_json": json.dumps(markers, separators=(",", ":")),
                    "image_width": str(int(capture["width"])),
                    "image_height": str(int(capture["height"])),
                    "tilt_deg": str(float(ctx.p("cards.tilt_deg", 4.5))),
                },
            )
            req = GraphicsReq(
                template,
                {**params, **extra},
                (card["f1"] - card["f0"]) / fps,
                fps,
                bw,
                bh,
                assets={"page.png": Path(capture["image"])},
            )
            result, _backend, scratch = engine.attempt(req, ctx)
            if (msg := closed.warning("cards", getattr(result, "network_why", ""))) and msg not in told:
                told.add(msg)
                log(f"WARNING: {msg}")
                ctx.events.notice("warning", msg, fix=closed.WARNING_FIX)
            clip = folder / f"card-{n:04d}.mov"
            shutil.copyfile(result.clip, clip)
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
            expected = card["f1"] - card["f0"]
            if count_frames(clip) != expected:
                raise StageFailed(
                    f"{clip.name}: source card clip is not {expected} frames",
                    kind="gate_failed",
                    detail="A processed clip no longer matches the length of the original.",
                    reportable=True,
                )
            overlay_id = f"source-card-{n:04d}"
            overlays.register(
                ctx,
                overlay_id,
                "source-card",
                card["out0"],
                card["out1"],
                box,
                clip,
                18,
                fade=(float(card["fade"]), float(card["fade"])),
                plate={"blur": 18.0, "dim": 0.48},
            )
            done.append(
                card
                | {
                    "box": {"x": box[0], "y": box[1], "w": box[2], "h": box[3]},
                    "overlay": overlay_id,
                    "clip": str(clip),
                    "capture": str(capture["image"]),
                    "capture_kind": str(capture.get("kind") or "network"),
                    **_made(card),
                    "capture_cached": bool(capture.get("cached")),
                    "metadata": capture.get("metadata") or {},
                    "source_caption": params["source_caption"],
                    "tilt_deg": float(params["tilt_deg"]),
                    "accent": accent,
                    **closed.record(getattr(result, "network", ""), getattr(result, "network_why", "")),
                }
            )
        except StageFailed:
            raise
        except Exception as e:  # noqa: BLE001 - one bad source does not lose the rest of the cards
            if isinstance(e, EngineError) and not e.crashed:
                raise
            broke = getattr(e, "crashed", "")  # an engine of ours, never a word from the page
            detail = f"{broke} stopped with an error" if broke else C.safe_error(e)
            reason = f"capture/render failed: {detail}"
            dropped.append(card | {"reason": reason})
            browser_missing = isinstance(e, (C.BrowserUnavailableError, ImportError, ModuleNotFoundError))
            if browser_missing:
                browser_failure = reason
            _notice(
                ctx,
                f"cards: {C.safe_url(card['url'])} skipped ({detail})",
                INSTALL_FIX
                if browser_missing
                else (
                    "check the supplied local source file"
                    if card.get("_html") or card.get("_screenshot")
                    else "check the URL and try again"
                ),
                [card],
            )
    _events(ctx, [c for c in p.considered if c.get("decision_id") in {d["id"] for d in done}])
    reason = None if done else "no source material could be captured and rendered"
    _record(ctx, reason, done, dropped, engine=engine.manifest.id, fps=fps)
    if browser_failure:
        raise StageFailed(
            f"cards: browser unavailable: {browser_failure}",
            fix=INSTALL_FIX,
            detail="The browser needed to create source cards is unavailable.",
        )
    log(f"cards: {len(done)} placed, {len(dropped)} skipped")
