"""Feed-size thumbnail scorer (#280): one failing and one passing candidate per rule, and the reference ranking (#281)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import cv2  # type: ignore[import-not-found]
import numpy as np
import pytest
from PIL import Image

from rushes.thumbs import score as S

W, H = 1280, 720
PLATE = (24, 32, 64)
SKIN = (222, 172, 140)
OFF = {"ocr": "off"}
TARGETS = Path(__file__).resolve().parents[1] / "docs" / "assets" / "thumbs-target"


def _candidate(
    *,
    text_rgb=(255, 255, 255),
    subject_rgb=SKIN,
    face_ry: int = 190,
    headline: str = "TWO WORDS",
    text_px_at_320: float = 18.0,
    clutter: bool = False,
) -> tuple[np.ndarray, S.Layout]:
    """A plain synthetic candidate: a subject (body plus face ellipse) on the right, a two-line headline on the left."""
    image = np.zeros((H, W, 3), np.uint8)
    image[:] = PLATE
    subject = np.zeros((H, W), np.uint8)
    face = np.zeros((H, W), np.uint8)
    cv2.ellipse(subject, (960, 760), (300, 330), 0, 0, 360, 1, -1)
    cv2.ellipse(face, (960, 300), (round(face_ry * 0.75), face_ry), 0, 0, 360, 1, -1)
    subject |= face
    image[subject > 0] = subject_rgb
    text = np.zeros((H, W), np.uint8)
    for row, top in enumerate((90, 300)):
        for letter in range(5 - row):
            x = 60 + letter * 100
            cv2.rectangle(text, (x, top), (x + 60, top + 150), 1, -1)
            cv2.rectangle(text, (x + 18, top + 30), (x + 42, top + 120), 0, -1)
    image[text > 0] = text_rgb
    if clutter:
        rng = np.random.default_rng(7)
        for _ in range(40):
            x, y = int(rng.integers(20, 760)), int(rng.integers(500, 700))
            cv2.circle(image, (x, y), int(rng.integers(6, 16)), (255, 240, 40), -1)
    layout = S.Layout(
        headline=headline,
        text_px_at_320=text_px_at_320,
        text=text.astype(np.float32),
        subject=subject.astype(np.float32),
        face=face.astype(np.float32),
    )
    return image, layout


def test_a_plain_strong_candidate_passes_every_rule():
    image, layout = _candidate()
    result = S.score(image, layout, OFF)
    assert result["scheme"] == S.SCHEME
    assert result["gates"] == {
        "readable_at_168": True,
        "readable_at_320": True,
        "subject_contrast": True,
        "saliency_on_focus": True,
        "headline_words": True,
        "face_share": True,
    }, result["metrics"]
    assert result["metrics"]["ocr_engine"] == "none"
    assert result["total"] > 0.9


@pytest.mark.parametrize(
    ("change", "failing"),
    [
        ({"text_px_at_320": 10.0}, {"readable_at_168", "readable_at_320"}),  # 5.3 px at 168, 10 px at 320
        ({"text_px_at_320": 13.0}, {"readable_at_168"}),  # 6.8 px at 168 only
        # type at the plate's own brightness: unreadable, and it no longer draws the eye either
        ({"text_rgb": (40, 48, 84)}, {"readable_at_168", "readable_at_320", "saliency_on_focus"}),
        ({"subject_rgb": (34, 44, 78)}, {"subject_contrast"}),  # the subject melts into the plate
        ({"face_ry": 70}, {"face_share"}),  # a small face
        ({"clutter": True}, {"saliency_on_focus"}),  # bright clutter pulls the eye off the face
        ({"headline": "HERE IS WHAT THIS SCIENTIST SAYS"}, {"headline_words"}),
        ({"headline": ""}, {"headline_words"}),
    ],
)
def test_each_rule_fails_on_its_own_weakness(change, failing):
    image, layout = _candidate(**change)
    result = S.score(image, layout, OFF)
    assert {name for name, ok in result["gates"].items() if not ok} == failing, result["metrics"]
    assert result["total"] < S.score(*_candidate(), OFF)["total"]


def test_limits_come_from_the_profile_section():
    image, layout = _candidate(face_ry=150)
    assert S.score(image, layout, OFF)["gates"]["face_share"]
    assert not S.score(image, layout, {**OFF, "min_face_share": 0.5})["gates"]["face_share"]
    assert not S.score(image, layout, {**OFF, "max_words": 1})["gates"]["headline_words"]


def test_without_a_face_the_object_is_the_focus_and_face_share_is_not_judged():
    image, layout = _candidate()
    no_face = S.Layout(headline=layout.headline, text_px_at_320=18.0, text=layout.text, subject=layout.subject)
    result = S.score(image, no_face, OFF)
    assert "face_share" not in result["gates"] and result["metrics"]["face_share"] is None
    assert result["metrics"]["saliency_share"] is not None and result["gates"]["saliency_on_focus"]


def test_ocr_round_trip_decides_readability_when_an_engine_reads(monkeypatch):
    image, layout = _candidate(headline="TWO WORDS")
    monkeypatch.setattr(S, "tesseract_read", lambda _image: ["TWO", "WORDS"])
    read = S.score(image, layout, {"ocr": "auto"})
    assert read["metrics"]["ocr_engine"] == "tesseract" and read["metrics"]["ocr_recall_168"] == 1.0
    assert read["gates"]["readable_at_168"]
    monkeypatch.setattr(S, "tesseract_read", lambda _image: ["TW0"])
    missed = S.score(image, layout, {"ocr": "auto"})
    assert not missed["gates"]["readable_at_168"] and not missed["gates"]["readable_at_320"]
    monkeypatch.setattr(S, "tesseract_read", lambda _image: None)  # no engine installed: glyph height and contrast
    assert S.score(image, layout, {"ocr": "auto"})["metrics"]["ocr_engine"] == "none"
    calls: list[int] = []
    monkeypatch.setattr(S, "tesseract_read", lambda _image: calls.append(1) or [])
    S.score(image, layout, OFF)
    assert not calls


def test_rank_orders_by_total_and_keeps_ties_in_order():
    assert S.rank([{"total": 0.5}, {"total": 0.9}, {"total": 0.5}]) == [2, 1, 3]


# ---- #281: the committed reference set outranks deliberately weak candidates


def _targets() -> dict[str, dict]:
    return json.loads((TARGETS / "targets.json").read_text())["targets"]


def _references() -> list[Path]:
    return sorted(path.parent for path in TARGETS.glob("*/brief.json"))


def _weaken(brief: dict) -> dict:
    """The weak candidate the issue names: a flat, washed plate, an ungraded subject without rims, and a long,
    low-contrast, small headline. Same footage, same subject, same canvas."""
    weak = copy.deepcopy(brief)
    weak["plate"].update(saturation=0.35, contrast=0.6, tone=1.25, vignette=0.0, darken_pools=[])
    weak["subject"]["grade"]["s_curve"] = 0.0
    weak["subject"]["rims"]["opacity"] = 0.0
    weak["subject"]["scale"] *= 0.5
    flat = {"top": [0.62, 0.58, 0.54], "bottom": [0.56, 0.52, 0.48]}
    weak["headline"]["lines"] = [
        {**line, "text": "HERE IS WHAT THIS VIDEO IS ABOUT", "start_size": 44, "style": flat, "stroke": 0, "glow": False}
        for line in weak["headline"]["lines"]
    ]
    return weak


def _score_brief(brief: dict, base: Path, max_words: int) -> tuple[dict, Image.Image]:
    from rushes.thumbs.compositor import render_brief

    result = render_brief(brief, base_dir=base)
    face = bool(_targets()[base.name]["face"])
    return S.score(
        result.image, S.layout_from_render(brief, result, face_present=face), {**OFF, "max_words": max_words}
    ), result.image


def test_reference_set_is_committed_with_briefs_and_renders():
    refs = _references()
    targets = _targets()
    assert sorted(targets) == [path.name for path in refs]
    takes = [targets[path.name]["take"] for path in refs]
    assert takes.count("nasa-interview") == 3 and takes.count("sample-take") == 3
    for path in refs:
        assert (path / "target.jpg").is_file(), path
    assert "public domain" in (TARGETS / "MANIFEST.md").read_text().lower()


@pytest.mark.parametrize("max_words", [4, 3])
def test_references_outrank_weak_candidates(max_words):
    """CI ranking check: every reference passes its original four-word scorecard and scores above the
    weak version of every reference."""
    ref_totals, weak_totals = {}, {}
    for path in _references():
        brief = json.loads((path / "brief.json").read_text())
        ref, image = _score_brief(brief, path, max_words)
        committed = np.asarray(Image.open(path / "target.jpg").convert("RGB"), np.float32)
        assert np.abs(np.asarray(image, np.float32) - committed).mean() < 4, f"{path.name}: target.jpg is stale"
        failures = {name for name, ok in ref["gates"].items() if not ok}
        expected = {"headline_words"} if max_words == 3 and ref["metrics"]["headline_words"] == 4 else set()
        assert failures == expected, (path.name, ref["metrics"])
        weak, _ = _score_brief(_weaken(brief), path, max_words)
        assert not all(weak["gates"].values()), (path.name, weak["metrics"])
        ref_totals[path.name], weak_totals[path.name] = ref["total"], weak["total"]
    assert min(ref_totals.values()) > max(weak_totals.values()), (ref_totals, weak_totals)


def test_references_read_back_with_tesseract_when_installed():
    from rushes.screen import tesseract_available

    try:
        import pytesseract  # noqa: F401
    except ImportError:
        pytest.skip("pytesseract is not installed")
    if not tesseract_available():
        pytest.skip("tesseract is not installed")
    for name, result in S.score_targets(TARGETS, {"ocr": "auto"}).items():
        assert result["metrics"]["ocr_engine"] == "tesseract", name
        assert result["gates"]["readable_at_168"] and result["gates"]["readable_at_320"], (name, result["metrics"])


# ---- spectral-residual saliency without opencv-contrib: the scorer must run on any OpenCV build (rapidocr pulls
# opencv-python-headless, mediapipe opencv-contrib-python, and whichever installs last owns `cv2`)

# saliency_share that opencv-contrib's StaticSaliencySpectralResidual gave (4.12.0 and 5.1.0 alike) for the same
# feed-size tile and focus mask of each candidate below
CONTRIB_SHARES = [({}, 0.4148), ({"clutter": True}, 0.2958), ({"text_rgb": (40, 48, 84)}, 0.2341)]


@pytest.mark.parametrize(("change", "contrib_share"), CONTRIB_SHARES)
def test_saliency_share_matches_opencv_contrib(change, contrib_share):
    image, layout = _candidate(**change)
    assert S.score(image, layout, OFF)["metrics"]["saliency_share"] == pytest.approx(contrib_share, abs=0.002)


def test_scorer_runs_without_cv2_saliency(monkeypatch):
    monkeypatch.delattr(cv2, "saliency", raising=False)  # a core or headless build: no contrib modules
    strong = S.score(*_candidate(), OFF)
    assert all(strong["gates"].values()), strong["metrics"]
    cluttered = S.score(*_candidate(clutter=True), OFF)
    assert not cluttered["gates"]["saliency_on_focus"] and cluttered["metrics"]["saliency_share"] < 0.35


def test_spectral_residual_is_a_normalised_map_at_tile_size():
    image, _ = _candidate(clutter=True)
    tile = cv2.resize(image, (320, 180), interpolation=cv2.INTER_AREA)
    saliency = S.spectral_residual(tile)
    assert saliency.shape == (180, 320) and saliency.dtype == np.float32
    assert 0.0 <= float(saliency.min()) and float(saliency.max()) == pytest.approx(1.0, abs=0.02)
    assert np.isfinite(S.spectral_residual(np.zeros((90, 160, 3), np.uint8))).all()  # a flat tile: no NaN


def test_spectral_residual_matches_opencv_contrib_when_installed():
    create = getattr(getattr(cv2, "saliency", None), "StaticSaliencySpectralResidual_create", None)
    if create is None:
        pytest.skip("this cv2 has no contrib saliency module")
    tile = cv2.resize(_candidate(clutter=True)[0], (320, 180), interpolation=cv2.INTER_AREA)
    ok, reference = create().computeSaliency(cv2.cvtColor(tile, cv2.COLOR_RGB2BGR))
    assert ok
    assert np.abs(S.spectral_residual(tile) - np.asarray(reference, np.float32)).max() < 5e-3


def test_only_contextual_comparisons_get_a_fifth_word():
    comparison = _candidate(headline="ICE AGE 10 DEGREES COLDER")
    assert S.score(*comparison, {**OFF, "max_words": 4})["gates"]["headline_words"]
    assert not S.score(*comparison, OFF)["gates"]["headline_words"]
    assert not S.score(*comparison, {**OFF, "max_words": 3})["gates"]["headline_words"]
    assert not S.score(*_candidate(headline="THE CITY TRAINS ARRIVE EARLY"), {**OFF, "max_words": 4})["gates"]["headline_words"]


@pytest.mark.parametrize(("rows", "passes"), [(71, False), (72, True), (108, True), (109, False)])
def test_face_height_bounds_are_inclusive_and_opt_in(rows, passes):
    image, layout = _candidate()
    layout.face[:] = 0
    layout.face[: rows * 4, 800:1040] = 1
    assert S.score(image, layout, OFF)["gates"]["face_share"]
    limits = {**OFF, "min_face_share": 0.4, "max_face_share": 0.6}
    assert S.score(image, layout, limits)["gates"]["face_share"] is passes


def test_default_headline_limit():
    from rushes.profiles import load

    profile = load("base").section("thumbnails.score")
    assert profile["min_face_share"] == S.LIMITS["min_face_share"] == 0.3
    assert profile["max_face_share"] == S.LIMITS["max_face_share"] == 1
    assert profile["max_words"] == S.LIMITS["max_words"] == 3
    assert S.score(*_candidate(headline="THREE WORDS PASS"), OFF)["gates"]["headline_words"]
    assert not S.score(*_candidate(headline="FOUR WORDS FAIL NOW"), OFF)["gates"]["headline_words"]


def test_face_limits_validate_as_an_ordered_range():
    from rushes.profiles import load, validate

    profile = load("base")
    profile.values["thumbnails.score.min_face_share"] = 0.4
    profile.values["thumbnails.score.max_face_share"] = 0.6
    assert not validate(profile)
    for upper in (0.39, 1.01, "invalid"):
        profile.values["thumbnails.score.max_face_share"] = upper
        assert any("max_face_share" in error for error in validate(profile))
