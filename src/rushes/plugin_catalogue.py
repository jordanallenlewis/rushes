"""Offline contracts for the reviewed plugins. The packaged registry supplies data, never commands.

Invariants:
- Never list or launch an unreviewed adapter. Test: tests/test_plugin_catalogue.py::test_only_reviewed_jobs
- The launcher and installer agree on all template and helper pins. Test: tests/test_plugin_catalogue.py::test_manifest
- The text renderers offer only the current system's helpers and sizes. Test: tests/test_plugin_catalogue.py::test_text_builds
- Each Bloodshot film has its own size and hashes. Test: tests/test_plugin_catalogue.py::test_bloodshot_packages
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from . import __version__, cinetic_wheels, deps, templates, tools
from .engines.ports import Manifest, is_permissive
from .engines.subprocess_adapter import PROTOCOL

# Dispatch is closed even if another component has the same job, licence or executable name.
WHEEL_LOCK = cinetic_wheels.WHEEL_LOCK
JOBS = {
    "cinetic": {"kinetic-text": "title-card/clean", "title-waves": "title-card/waves"},
    "hyperframes": {"timed-phrase": "phrase-card/clean", "night-landscape": "phrase-card/night"},
    "bloodshot": {"3d-scene": "three-layers/clean", "3d-orbit": "orbit/clean"},
}


@dataclass(frozen=True, kw_only=True)
class PluginManifest(Manifest):
    protocol: int
    rushes: str
    adapter: int
    name: str
    description: str
    jobs: dict
    templates: dict
    systems: list[str]
    dependencies: list[str]
    download_bytes: int
    installed_estimate_bytes: int
    temp_bytes: int
    source: str
    revision: str
    files: dict
    tier: str
    output: dict
    licence_sha256: str = ""
    wheel_lock_sha256: str = ""
    cost: int = 0
    vram_gb: int = 0


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def template_digest(folder: Path) -> str:
    files = (folder / "params.json", folder / "index.html", templates.RUNTIME_DIR / "rushes-motion.js")
    return hashlib.sha256("".join(map(digest, files)).encode()).hexdigest()


def _reviewed() -> list[dict]:
    # deps.registry_path has a working-directory fallback for the maintainer CLI. A project is never a source here.
    root = Path(__file__).resolve().parent
    registry = root / "data" / "registry.yaml"
    if not registry.exists():
        registry = root.parents[1] / "components" / "registry.yaml"
    return [
        c
        for c in deps.load(registry)
        if c["id"] in JOBS and c.get("studio_plugin") and c["licence_fit_for_core"] == "core" and is_permissive(c["licence"])
    ]


def bloodshot_packages() -> dict[str, dict]:
    """The release builder and publisher need the pins for every system, including other processors."""
    return next(c["studio_plugin"]["packages"] for c in _reviewed() if c["id"] == "bloodshot")


def _manifest(c: dict) -> PluginManifest:
    from .engines.graphics_cinetic import KINDS, PARAMS

    key, spec = c["id"], dict(c["studio_plugin"])
    jobs = JOBS[key]
    if spec.pop("jobs") != jobs or spec["adapter"] != 1:
        raise ValueError(f"Unsupported plugin contract for {key}")
    version = c["pinned_version"].removeprefix("v")
    scene = key == "bloodshot"
    system = tools._platform()
    if key == "cinetic":
        revision = spec.pop("revision")
        files = spec.pop("scripts")
        if system == "linux-x64":
            spec["wheel_lock_sha256"] = digest(WHEEL_LOCK)
        elif wheels := cinetic_wheels.build(system):
            spec["wheel_lock_sha256"] = wheels.lock_sha256
            spec["download_bytes"] = wheels.download_bytes
            spec["installed_estimate_bytes"] = wheels.installed_estimate_bytes
            if system == "win-x64":
                spec["dependencies"].append("Microsoft Visual C++ runtime (x64)")
        else:
            spec.update(download_bytes=0, installed_estimate_bytes=0)
        kinds = KINDS
    elif scene:
        revision = spec.pop("revision")
        packages = spec.pop("packages")
        spec["systems"] = list(packages)
        package = packages.get(system, {})
        spec["download_bytes"] = package.get("download_bytes", 0)
        spec["installed_estimate_bytes"] = package.get("installed_estimate_bytes", 0)
        spec["dependencies"] = [*package.get("dependencies", []), *spec["dependencies"]]
        files = {}
        if package:
            program = "film.exe" if system == "win-x64" else "film"
            files = {
                "system": system,
                "name": package["name"],
                "reviewed": package["reviewed"],
                "archive_sha256": package["archive_sha256"],
                "contents": {
                    program: package["program_sha256"],
                    "LICENSE": spec["licence_sha256"],
                    "THIRD-PARTY-NOTICES.md": package["notices_sha256"],
                },
            }
        kinds = ("three-layers", "orbit")
    else:
        if version != tools.HYPERFRAMES_PIN:
            raise ValueError("HyperFrames does not match the locked installation")
        revision = digest(tools.LOCK_DIR / "package-lock.json")
        files = {
            "package-lock.json": revision,
            "chrome": tools.CHROME_PIN,
            "browser_sha256": sorted(tools.CHROME_DIGESTS),
            "node": tools.node_pin()["version"],
        }
        if system != "linux-x64":
            build = tools.hyperframes_build(system)
            if build:
                files.update(
                    archive_sha256=build["archive_sha256"],
                    browser_sha256=[build["browser_sha256"]],
                    node_sha256=build["node_sha256"],
                )
                spec["download_bytes"] = build["download_bytes"]
                spec["installed_estimate_bytes"] = build["installed_estimate_bytes"]
                spec["dependencies"][0] = f"Private Node {files['node']}"
            else:
                files["browser_sha256"] = []
                spec.update(download_bytes=0, installed_estimate_bytes=0)
        kinds = (*templates.KINDS, "end-screen")
    supported = {
        str(d.relative_to(templates.BUILTIN_DIR).as_posix()): template_digest(d)
        for kind in sorted(kinds)
        for d in sorted((templates.BUILTIN_DIR / kind).iterdir())
        if (d / "params.json").is_file()
    }
    m = PluginManifest(
        id="graphics/" + key,
        family="graphics",
        version=version,
        licence=c["licence"],
        isolation="subprocess",
        backends=("cpu",),
        explicit_only=scene,
        preferred=key == "cinetic",
        params_schema={"type": "object", "properties": PARAMS if key == "cinetic" else {}, "additionalProperties": False},
        protocol=PROTOCOL,
        rushes=__version__,
        tier=c["licence_fit_for_core"],
        source=c["repo"],
        revision=revision,
        files=files,
        templates=supported,
        jobs={
            job: {
                "template": template,
                "params": templates.load_spec(templates.resolve(template))["params"],
                "scripts": [] if scene else ["Latin"],
                "assets": [],
                "check": "graphics.check_clip",
                "sample": key,
                "alternative": "Keep the recording or add your own picture of the layers."
                if job == "3d-scene"
                else "Keep the recording.",
            }
            for job, template in jobs.items()
        },
        output={
            "format": "ProRes 4444",
            "alpha": "straight",
            "colour": "sRGB",
            "audio": False,
            "width_px": [16, 4096] if scene else [2, 8192],
            "height_px": [16, 4096] if scene else [2, 8192],
            "fps": [1, 120],
            "duration_s": [1, 8] if scene else [0.01, 60],
        },
        **spec,
    )
    m.check()
    return m


def manifest(eid: str) -> PluginManifest:
    for row in _reviewed():
        if "graphics/" + row["id"] == eid:
            return _manifest(row)
    raise ValueError(f"Unknown plugin {eid!r}")


def plugin(eid: str) -> dict:
    return json.loads(json.dumps(asdict(manifest(eid))))


def catalogue() -> list[dict]:
    return [json.loads(json.dumps(asdict(_manifest(row)))) for row in _reviewed()]


def check_request(m: PluginManifest, req: object) -> None:
    """Only a reviewed built-in template and bounded data may cross the managed graphics port."""
    import math
    import re

    from .contract import RushesError
    from .engines.graphics import RESERVED, GraphicsReq
    from .engines.ports import EngineError

    def bad(message: str) -> EngineError:
        return EngineError("bad_input", f"{m.name}: {message}")

    if not isinstance(req, GraphicsReq) or not isinstance(req.template, Path):
        raise bad("expected a graphics request")
    for key, value in (("width_px", req.width), ("height_px", req.height), ("fps", req.fps), ("duration_s", req.duration)):
        low, high = m.output[key]
        if type(value) not in (float, int) or not low <= value <= high or (key.endswith("_px") and type(value) is not int):
            raise bad(f"{key} must be between {low} and {high}")
    if req.assets or not isinstance(req.params, dict) or any(type(v) is not bool for v in (req.start_settled, req.end_settled)):
        raise bad("unexpected assets or parameters")
    if req.typography is not None and not isinstance(req.typography, dict):
        raise bad("expected typography settings")
    try:
        name = req.template.resolve().relative_to(templates.BUILTIN_DIR).as_posix()
    except (ValueError, OSError) as exc:
        raise bad("expected a built-in template") from exc
    if name not in m.templates or template_digest(req.template) != m.templates[name]:
        raise bad("unsupported or changed template")
    spec = templates.load_spec(req.template)
    if unknown := set(req.params) - set(spec["params"]) - set(RESERVED) - {"scrim"}:
        raise bad(f"unknown template parameters {sorted(unknown)}")
    try:
        templates.fill_params(spec, req.params)
    except RushesError as exc:
        raise bad(exc.message) from exc
    colors = req.params.get("colors", {})
    if not isinstance(colors, dict) or not all(
        isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", v) for v in colors.values()
    ):
        raise bad("invalid colours")
    if m.id == "graphics/bloodshot":
        if name == "three-layers/clean":
            gap = req.params.get("spacing")
            if not isinstance(gap, (int, float)) or not math.isfinite(gap) or req.params.get("order") is None:
                raise bad("expected layer order and spacing")
        if colors.keys() - spec["colors"].keys():
            raise bad("unknown layer colour")
    scale = req.params.get("scale", 1)
    if type(scale) not in (float, int) or not 0 < scale <= 16:
        raise bad("invalid scale")
    if spec["kind"] == "phrase-card" and req.params.get("onsets"):
        try:
            times = [float(t) for t in req.params["onsets"].split(",")]
        except ValueError as exc:
            raise bad("invalid word times") from exc
        if (
            len(times) != len(req.params.get("title", "").split())
            or times != sorted(times)
            or any(not math.isfinite(t) or abs(t) > req.duration for t in times)
        ):
            raise bad("invalid word times")
