"""What ``rushes serve`` offers, for ``rushes contract --json`` (``data.serve``). Standard library only."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

# The version of this API: the routes, the ready line and the supervised start. A program that runs the server for its
# user (the desktop app) states the version it speaks, `rushes serve --supervised N`. The server takes API_MIN to API
# and refuses the rest; the app checks `api` in the ready line the same way (docs/desktop.md, "Always in sync"). Raise
# API when a client must know about a change, and API_MIN when an older client would break. The desktop's own range is in
# desktop/core/src/compat.rs; tests/test_desktop_sync.py keeps the two in step.
API = 1
API_MIN = 1

# (method, path, the CLI command it mirrors or None for serve-only). docs/reference/serve-api.yaml is the full spec;
# a test keeps the two and the app's routes in step.
ENDPOINTS: list[tuple[str, str, str | None]] = [
    ("GET", "/api/contract", "contract"),
    ("GET", "/api/profile/questions", None),
    ("POST", "/api/profile/preview", None),
    ("GET", "/api/profile/preview/{id}", None),
    ("GET", "/api/hardware/live", None),
    ("POST", "/api/profile/draft", None),
    ("POST", "/api/profile/save", None),
    ("GET", "/api/ai", None),
    ("POST", "/api/ai/signin", None),
    ("POST", "/api/ai/test", None),
    ("POST", "/api/ai/choose", None),
    ("GET", "/api/studio/shown", None),
    ("POST", "/api/studio/shown", None),
    ("POST", "/api/studio/choices", None),
    ("GET", "/api/setup", None),
    ("POST", "/api/setup", None),
    ("POST", "/api/setup/storage", None),
    ("POST", "/api/setup/movie", None),
    ("GET", "/api/setup/movie/{key}", None),
    ("GET", "/api/plugins", None),
    ("POST", "/api/plugins", None),
    ("GET", "/api/plugins/samples/{name}", None),
    ("GET", "/api/setup/tools", None),
    ("POST", "/api/setup/tools", None),
    ("POST", "/api/setup/check", None),
    ("GET", "/api/telemetry", "telemetry"),
    ("POST", "/api/telemetry", "telemetry"),
    ("GET", "/api/telemetry/report", "telemetry"),
    ("GET", "/api/doctor", "doctor"),
    ("GET", "/api/hardware", None),
    ("POST", "/api/hardware", None),
    ("POST", "/api/hardware/release", "setup"),
    ("GET", "/api/local-models", None),
    ("POST", "/api/local-models", None),
    ("POST", "/api/local-models/hub", None),
    ("GET", "/api/workers", None),
    ("POST", "/api/workers", None),
    ("POST", "/api/workers/search", None),
    ("GET", "/api/workers/{worker}/readiness", None),
    ("POST", "/api/workers/{worker}/readiness", None),
    ("POST", "/api/sharing/preparation", None),
    ("POST", "/api/workers/{worker}/name", None),
    ("POST", "/api/workers/{worker}/both", None),
    ("POST", "/api/workers/{worker}/test", None),
    ("POST", "/api/workers/{worker}/device", None),
    ("POST", "/api/workers/{worker}/remove", None),
    ("GET", "/api/sharing", None),
    ("POST", "/api/sharing", None),
    ("POST", "/api/sharing/code", None),
    ("POST", "/api/sharing/copies/clear", "worker copies"),
    ("POST", "/api/sharing/pairs/{pair}/remove", None),
    ("POST", "/api/sharing/pairs/{pair}/answer", None),
    ("GET", "/api/takes", None),
    ("POST", "/api/takes", None),
    ("POST", "/api/takes/example", None),
    ("GET", "/api/profiles", "profile list"),
    ("GET", "/api/profiles/{profile}/explain", "profile explain"),
    ("GET", "/api/profiles/{profile}/history", "profile history"),
    ("POST", "/api/profiles/{profile}/restore", "profile restore"),
    ("GET", "/api/profiles/{profile}/learn", "profile learn"),
    ("POST", "/api/profiles/{profile}/learn", "profile learn"),
    ("POST", "/api/profiles/{profile}/notes", "profile notes"),
    ("PUT", "/api/look/video/{name}", "profile suggest"),
    ("POST", "/api/look/picture", None),
    ("POST", "/api/look/save", "profile suggest"),
    ("POST", "/api/profiles/{profile}/update", "profile update"),
    ("POST", "/api/profiles/{profile}/back", "profile restore"),
    ("POST", "/api/profiles/{profile}/remove", "profile remove"),
    ("POST", "/api/profiles/{profile}/publish", "profile publish"),
    ("GET", "/api/hub", "profile hub"),
    ("POST", "/api/hub", "profile hub"),
    ("GET", "/api/hub/styles", "profile search"),
    ("GET", "/api/hub/styles/{handle}/{name}", "profile look"),
    ("GET", "/api/hub/styles/{handle}/{name}/poster.jpg", None),
    ("GET", "/api/hub/styles/{handle}/{name}/clip.mp4", None),
    ("POST", "/api/hub/styles/{handle}/{name}/compare", "profile diff"),
    ("GET", "/api/hub/styles/{handle}/{name}/comments", None),
    ("POST", "/api/hub/styles/{handle}/{name}/comments", None),
    ("POST", "/api/hub/comments/{id}/remove", None),
    ("GET", "/api/hub/people/{handle}", None),
    ("POST", "/api/hub/styles/{handle}/{name}/get", "profile get"),
    ("POST", "/api/hub/styles/{handle}/{name}/fork", "profile fork"),
    ("POST", "/api/hub/styles/{handle}/{name}/try", "profile try"),
    ("POST", "/api/hub/styles/{handle}/{name}/look", None),
    ("GET", "/api/hub/looks/{id}", None),
    ("POST", "/api/hub/looks/{id}/stop", None),
    ("GET", "/api/hub/looks/{id}/video.mp4", None),
    ("GET", "/api/hub/saved", None),
    ("POST", "/api/hub/saved", None),
    ("POST", "/api/hub/styles/{handle}/{name}/rating", "profile rate"),
    ("POST", "/api/hub/styles/{handle}/{name}/rating/remove", None),
    ("POST", "/api/hub/styles/{handle}/{name}/report", "profile report"),
    ("POST", "/api/hub/styles/{handle}/{name}/describe", None),
    ("POST", "/api/hub/styles/{handle}/{name}/withdraw", "profile withdraw"),
    ("GET", "/api/hub/updates", "profile update"),
    ("GET", "/api/hub/account", None),
    ("GET", "/api/hub/library", None),
    ("POST", "/api/hub/library", None),
    ("POST", "/api/hub/signin", "profile sign-in"),
    ("POST", "/api/hub/signin/answer", None),
    ("POST", "/api/hub/signout", "profile sign-out"),
    ("GET", "/api/going", None),
    ("POST", "/api/going", None),
    ("GET", "/api/updates", None),
    ("POST", "/api/updates", None),
    ("POST", "/api/updates/check", None),
    ("GET", "/api/updates/catalogue", "updates"),
    ("POST", "/api/updates/catalogue", "updates"),
    ("POST", "/api/updates/catalogue/check", "updates"),
    ("GET", "/api/takes/{take}/room", None),
    ("GET", "/api/takes/{take}/files", None),
    ("GET", "/api/takes/{take}/start", None),
    ("POST", "/api/takes/{take}/start", None),
    ("POST", "/api/takes/{take}/discard", None),
    ("GET", "/api/speech", None),
    ("POST", "/api/speech", None),
    ("POST", "/api/takes/{take}/name", "project rename"),
    ("POST", "/api/takes/{take}/delete", "project delete"),
    ("POST", "/api/takes/{take}/restore", "project restore"),
    ("POST", "/api/takes/{take}/hide", "project hide"),
    ("GET", "/api/trash", "project trash"),
    ("PUT", "/api/takes/{take}/upload/{name}", None),
    ("GET", "/api/takes/{take}/upload/{name}", None),
    ("GET", "/api/takes/{take}/status", "status"),
    ("POST", "/api/takes/{take}/run", "run"),
    ("POST", "/api/takes/{take}/rerun", "run"),
    ("GET", "/api/runs", None),
    ("GET", "/api/runs/{run_id}", None),
    ("POST", "/api/runs/{run_id}/cancel", None),
    ("POST", "/api/runs/{run_id}/pause", None),
    ("POST", "/api/runs/{run_id}/resume", None),
    ("WS", "/api/events/{take}", None),
    ("GET", "/api/takes/{take}/review-pack", "review-pack"),
    ("GET", "/api/takes/{take}/style-match", "style-match"),
    ("GET", "/api/takes/{take}/feedback", "feedback show"),
    ("POST", "/api/takes/{take}/feedback", "feedback save"),
    ("POST", "/api/takes/{take}/feedback/apply", "feedback apply"),
    ("GET", "/api/takes/{take}/thread", "thread show"),
    ("POST", "/api/takes/{take}/thread", "thread say"),
    ("GET", "/api/takes/{take}/versions", "version list"),
    ("GET", "/api/takes/{take}/versions/compare", "version compare"),
    ("POST", "/api/takes/{take}/versions/{n}/revert", "version revert"),
    ("GET", "/api/takes/{take}/keep", "keep"),
    ("POST", "/api/takes/{take}/keep", "keep"),
    ("GET", "/api/takes/{take}/signoff", "signoff status"),
    ("POST", "/api/takes/{take}/signoff/{group}", "signoff"),
    ("GET", "/api/takes/{take}/qa", None),
    ("GET", "/api/takes/{take}/data/{name}", None),
    ("POST", "/api/takes/{take}/open", None),
    ("GET", "/api/takes/{take}/storyboard", "storyboard show"),
    ("GET", "/api/takes/{take}/storyboard/plugin/{beat}", None),
    ("POST", "/api/takes/{take}/storyboard/edits", None),
    ("POST", "/api/takes/{take}/storyboard/numbers", None),
    ("POST", "/api/takes/{take}/storyboard/make", "storyboard make"),
    ("POST", "/api/takes/{take}/storyboard/approve", "storyboard approve"),
    ("POST", "/api/takes/{take}/storyboard/page", "storyboard page"),
    ("PUT", "/api/takes/{take}/storyboard/page/own", None),
    ("POST", "/api/takes/{take}/storyboard/page/shot", None),
    ("GET", "/api/takes/{take}/footage", None),
    ("POST", "/api/takes/{take}/footage/find", None),
    ("POST", "/api/takes/{take}/footage/get", None),
    ("POST", "/api/takes/{take}/private", "project private"),
    ("GET", "/media/{take}/@found/{id}/{what}", None),
    ("GET", "/api/takes/{take}/live", None),
    ("GET", "/api/takes/{take}/look-frame", None),
    ("GET", "/api/takes/{take}/outputs", None),
    ("POST", "/api/takes/{take}/export", "export"),
    ("GET", "/api/takes/{take}/export/{id}", None),
    ("GET", "/api/takes/{take}/frames", None),
    ("GET", "/api/takes/{take}/compare", None),
    ("GET", "/media/{take}/source/{name}", None),
    ("GET", "/media/{take}/source/{name}/poster.jpg", None),
    ("GET", "/media/{take}/@music/{mood}", None),
    ("GET", "/media/{take}/@type/{pair}/{level}", None),
    ("GET", "/media/{take}/@page/{key}.jpg", None),
    ("GET", "/media/{take}/@light/{key}/still.jpg", None),
    ("GET", "/media/{take}/@light/{key}/{path}", None),
    ("GET", "/media/{take}/@font/{key}", None),
    ("GET", "/media/{take}/{profile}/@sound/{name}.wav", None),
    ("GET", "/media/{take}/{profile}/master", None),
    ("GET", "/media/{take}/{profile}/draft", None),
    ("GET", "/media/{take}/{profile}/preview/{path}", None),
    ("GET", "/media/{take}/{profile}/live/{stage}.jpg", None),
    ("GET", "/media/{take}/{profile}/live/{stage}/{k}.jpg", None),
    ("GET", "/media/{take}/{profile}/file/{name}", None),
    ("GET", "/media/{take}/{profile}/beforeafter/{stage}", None),
    ("GET", "/media/{take}/{profile}/keep/{view}", None),
    ("GET", "/media/{take}/{profile}/look/{name}", None),
]

FEEDBACK_LIVE = True  # R3 (rushes feedback): show, save and apply are wired in


def screen_reader_installed() -> bool:
    """Availability only. The scan and final quality check still require real coverage."""
    return all(importlib.util.find_spec(module) is not None for module in ("rapidocr", "onnxruntime"))


def capabilities(parser) -> dict:  # noqa: ANN001
    """Feature flags the UI reads: feedback (R3) and the draft tier (R1) are live only once they are merged and wired.
    ``parser`` is ``rushes.cli.build_parser()``, passed in: the CLI must stay out of every stage fingerprint."""
    sub = next(a for a in parser._actions if getattr(a, "choices", None) and hasattr(a, "_name_parser_map"))  # noqa: SLF001
    run_flags = {s for a in sub.choices["run"]._actions for s in a.option_strings}  # noqa: SLF001
    profile_actions = next(a for a in sub.choices["profile"]._actions if a.dest == "action").choices  # noqa: SLF001
    from ..setkeys import is_safe_set_key  # noqa: PLC0415

    return {
        "feedback": FEEDBACK_LIVE and "feedback" in sub.choices,
        "thread": "thread" in sub.choices,  # GET/POST /api/takes/{take}/thread: steer the edit in plain words (#40)
        "versions": "version" in sub.choices,  # GET versions, versions/compare, POST versions/{n}/revert (#43)
        "edits": "edits" in sub.choices,  # GET/POST /api/takes/{take}/edits, GET .../edits/compare: undo anything (#850)
        "shorts": "edits" in sub.choices,  # GET/POST /api/takes/{take}/shorts: choose them by sentence (#1074)
        "nle_export": "export" in sub.choices,
        "outputs": True,  # GET /outputs and /media/.../file/{name}
        "frame_history": True,  # GET /frames and /media/.../live/{stage}/{k}.jpg (kept live frames)
        # the camera's corner can be pinned from the studio once camoverlay.corner is a reviewed key (SAFE_SET_KEYS)
        "cam_corner": is_safe_set_key("camoverlay.corner"),
        # "Where steps run" picks a device per stage: run bodies take "set": ["hardware.where.<stage>=cpu"] (#93)
        "stage_devices": is_safe_set_key("hardware.where.matte"),
        "draft": "--tier" in run_flags,
        "pause": hasattr(__import__("signal"), "SIGSTOP"),
        "lan": True,
        "open_folder": True,  # the API sets it per request: true only for a loopback client
        "signoff": True,  # run / rerun bodies take "signoff": true (hands-on: the render waits for sign-off)
        "keep": "keep" in sub.choices,  # GET/POST /api/takes/{take}/keep, its pictures, POST /api/profiles/{p}/restore
        "new_take": True,  # POST /api/takes and GET /api/takes/{take}/files
        "start": True,  # POST /api/takes {file}, GET/POST .../start, POST .../discard, /api/speech: the start page
        "upload": True,  # PUT /api/takes/{take}/upload/{name}
        "upload_resume": True,  # PUT with Content-Range (chunks) and GET of the same URL: how far it got (#44)
        "source_media": True,  # GET /media/{take}/source/{name} (Range) and .../poster.jpg: the take before any run
        "projects": True,  # POST /api/takes/{take}/name, /delete, /restore, /hide and GET /api/trash (#256, #257, #268)
        "copilot": "--copilot" in run_flags and FEEDBACK_LIVE,
        "ai_services": True,  # GET /api/ai and POST /api/ai/test: the AI services screen
        "doctor": True,  # GET /api/doctor: rushes doctor for the first run, each failure with its fix (#44)
        "scan_ocr": screen_reader_installed(),  # local privacy choices, omitted from remote responses
        "scan_gitleaks": bool(shutil.which("gitleaks")),
        "first_setup": True,  # versioned setup answers, storage and private sample movie
        "setup": True,  # GET/POST /api/setup, /api/hardware and POST /api/ai/choose: the first run and the settings page
        "telemetry": True,  # GET/POST /api/telemetry and GET /api/telemetry/report: the anonymous usage reports
        # POST /api/profile/draft and /save take "set": reviewed keys (SAFE_SET_KEYS) written after the answers (#723)
        "profile_keys": True,
        "profile_preview": True,
        "hardware_live": True,
        "look": True,  # PUT /api/look/video/{name}, POST /api/look/picture and /save; style-match?look=1 (#1049)
        "style": True,  # GET /api/takes/{take}/style-match and /api/profiles/{profile}/explain|history|learn, POST .../notes
        # GET/POST /api/workers (pair with a code), .../{worker}/name|test|device|remove, /api/sharing (+ /code, /pairs) (#776)
        "workers": True,
        "readiness": True,
        "local_models": True,  # Only the person at this computer may see and change these choices.
        "going": True,  # GET/POST /api/going: everything that stopping this server would end
        "updates": True,  # GET/POST /api/updates and POST .../check; per request: true only for a loopback client
        "sharing": True,
        "storyboard": "storyboard" in sub.choices,  # GET /storyboard, POST .../edits and .../make, /media/{take}/@light (#849)
        "numbers": True,  # POST .../storyboard/numbers: a chart or a map from a table on a part (#1098)
        "storyboard_approval": True,  # POST .../storyboard/approve; run and rerun bodies take "storyboard": "ask" | "auto"
        "footage": "footage" in sub.choices,  # GET /footage, POST .../find and .../get, /media/{take}/@found (#1100)
        # GET /api/takes/{take}/live: the planned edit, played before it is rendered; POST .../feedback/apply and .../thread
        # take "during": true, and the run picks the change up (#1050)
        "live_edit": True,
        # /api/hub and below: shared styles from the internet, once there is a site to ask; whether it is on is in GET /api/hub
        "hub": "search" in list(profile_actions),  # as the help lists it (hub.offered): no stage may import the hub
        "example": _example_bundled(),  # POST /api/takes/example: false in an install without the sample take
    }


SAMPLE_TAKE = "sample-take"
PREVIEW_TAKE = "@preview"  # outside the namespace of real takes


def example_source() -> Path:
    """The bundled CC0 sample, in an installed wheel or a source checkout."""
    here = Path(__file__).resolve()
    bundled = here.parents[1] / "data" / SAMPLE_TAKE
    return bundled if bundled.is_dir() else here.parents[3] / "examples" / SAMPLE_TAKE


def _example_bundled() -> bool:
    return (example_source() / "take.mp4").is_file()


def describe(parser) -> dict:  # noqa: ANN001
    return {
        "api": API,
        "api_min": API_MIN,
        "openapi": "docs/reference/serve-api.yaml",
        "bind": "127.0.0.1 by default; --host takes loopback or a private LAN address only (0.0.0.0 and :: refused)",
        "auth": {"bearer": "Authorization: Bearer <token>", "query": "t", "cookie": "rushes_t"},
        "ready_line": ["url", "token", "port", "host", "root", "pid", "lan", "api", "api_min", "version"],
        "endpoints": [{"method": m, "path": p, "command": c} for m, p, c in ENDPOINTS],
        "capabilities": capabilities(parser),
    }
