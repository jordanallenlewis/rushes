"""Run the installer's real card through the same graphics port as an edit.

Invariants:
- A successful process alone cannot mark a plugin ready. Test: tests/test_plugins_studio.py::test_sample_requires_an_actual_card
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path

from . import media, plugin_catalogue, versions
from .engines.graphics import GraphicsReq, GraphicsRes, check_clip, expected_frames
from .engines.ports import EngineCtx, EngineError
from .engines.subprocess_adapter import PROTOCOL, SubprocessEngine
from .plugin_inventory import managed_dir, receipt_path, status


def program(eid: str, root: Path, *, personal: bool = False) -> SubprocessEngine:
    """The install location is supplied by the owner process, never by the project."""
    contract = plugin_catalogue.manifest(eid)
    if not personal:
        contract = replace(contract, **versions.plugin_fields(root, eid))
    return SubprocessEngine(
        [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "rushes.plugin_render",
            "personal" if personal else "managed",
            str(root.resolve()),
            eid,
        ],
        expected=contract,
        request_type=GraphicsReq,
    )


def request_hash(req: GraphicsReq, params: dict) -> str:
    """Hash what was drawn. Paths and scheduling decisions are private and machine-specific."""
    value = asdict(req)
    value["template"] = plugin_catalogue.template_digest(req.template)
    if folder := value["params"].pop("font_dir", None):
        value["fonts"] = {p.name: plugin_catalogue.digest(p) for p in sorted(Path(folder).iterdir()) if p.is_file()}
    value["settings"] = params
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


class ManagedGraphics:
    """A per-selection binding. Never mutate a global port when a single video opts in."""

    def __init__(self, eid: str):
        self.slot = versions.current(eid)
        with versions.using({eid: self.slot}):
            self.manifest = replace(plugin_catalogue.manifest(eid), **versions.plugin_fields(managed_dir(eid), eid))
            self.offer = status(eid)
        self.receipt: dict = {}

    def probe(self, backend: str) -> bool:
        from .plugin_install import use

        if not self.offer["ready"] or backend not in self.manifest.backends:
            return False
        if backend == "cpu":
            return True
        eid = self.manifest.id
        with versions.using({eid: self.slot}), use(eid):
            self._recheck()
            return program(eid, managed_dir(eid)).probe(backend)

    def cache_material(self, backend: str) -> dict:
        return {
            "files_sha256": self.offer["files_sha256"],
            "adapter": self.manifest.adapter,
            "templates": self.manifest.templates,
            "revision": self.manifest.revision,
        }

    def _recheck(self) -> None:
        current = status(self.manifest.id)
        if not current["ready"] or current["files_sha256"] != self.offer["files_sha256"]:
            raise EngineError("unavailable", "The verified plugin changed. Check Settings, Plugins.")

    def run(self, req: GraphicsReq, ctx: EngineCtx) -> GraphicsRes:
        from .engines.graphics import FONT_SUFFIXES
        from .plugin_install import use

        self.receipt = {}
        m = self.manifest
        plugin_catalogue.check_request(m, req)
        with versions.using({m.id: self.slot}), use(m.id):
            self._recheck()
            if m.id == "graphics/bloodshot":
                # This film needs no personal fonts or other brand assets.
                req = replace(
                    req, params={k: v for k, v in req.params.items() if k in ("order", "spacing", "colors")}, typography=None
                )
            elif folder := req.params.get("font_dir"):
                fonts = ctx.scratch / "fonts"
                fonts.mkdir()
                for font in Path(folder).iterdir():
                    if font.suffix.lower() in FONT_SUFFIXES and font.is_file() and not font.is_symlink():
                        shutil.copyfile(font, fonts / font.name)
                req = replace(req, params={**req.params, "font_dir": str(fonts)})
            result = program(m.id, managed_dir(m.id)).run(req, ctx)
            check_output(req, result)
            self._recheck()
            self.receipt = {
                "id": m.id,
                "version": m.version,
                "licence": m.licence,
                "adapter": m.adapter,
                "files_sha256": self.offer["files_sha256"],
                "template_sha256": plugin_catalogue.template_digest(req.template),
                "request_sha256": request_hash(req, ctx.params),
                "output_sha256": plugin_catalogue.digest(result.clip),
                "backend": ctx.backend,
                "computer": "local",
                "frames": result.frames,
                "result": "drawn",
            }
            if ctx.diagnostics:
                ctx.diagnostics({"ran": self.receipt})
            return result


def permitted(allow: set[str]) -> dict[str, ManagedGraphics]:
    """Personal installs keep their previous selection rules. Managed copies require an exact grant."""
    ids = {"graphics/" + key for key in plugin_catalogue.JOBS} & allow
    return {eid: ManagedGraphics(eid) for eid in sorted(ids) if receipt_path(eid).exists()}


def check_output(req: GraphicsReq, result: GraphicsRes) -> None:
    n = expected_frames(req.duration, req.fps)
    if not isinstance(result, GraphicsRes) or result.frames != n:
        raise EngineError("protocol", "The plugin reported the wrong number of frames.")
    info = media.probe_media(result.clip)
    stream = media.video_stream(info) or {}
    if (
        len(info.get("streams", [])) != 1
        or stream.get("codec_name") != "prores"
        or (stream.get("width"), stream.get("height")) != (req.width, req.height)
        or abs(media.fps_of(stream) - req.fps) > 0.001
    ):
        raise EngineError("protocol", "The plugin returned an unexpected clip size, format or frame rate.")
    check_clip(result.clip, n)


def sample(eid: str, req: GraphicsReq, scratch: Path) -> Path:
    from .stages.qa import _overlay_frame, content_present

    plugin_catalogue.check_request(plugin_catalogue.manifest(eid), req)
    engine = program(eid, managed_dir(eid))
    if not engine.probe("cpu"):
        raise EngineError("unavailable", "The installed plugin did not pass its startup test.")
    result = engine.run(req, EngineCtx("cpu", scratch, {}, lambda _line: None))
    check_output(req, result)
    frame = _overlay_frame(result.clip, result.frames * 2 // 3, req.fps)
    if not content_present(frame, 20.0, 0.004):
        raise EngineError("failed", "The test card came out blank.")
    return result.clip


def _dispatch(msg: dict, root: Path, eid: str, *, personal: bool = False) -> dict:
    from . import tools
    from .engines import graphics, graphics_cinetic

    m = plugin_catalogue.manifest(eid)
    if not personal:
        m = replace(m, **versions.plugin_fields(root, eid))
    if msg.get("rushes_engine") != PROTOCOL:
        raise EngineError("protocol", "Unsupported protocol")
    if msg["op"] == "manifest":
        return {"manifest": asdict(m)}
    if msg["backend"] not in m.backends:
        raise EngineError("bad_input", "Unsupported graphics renderer.")
    if eid == "graphics/cinetic":
        scripts = root if personal else root / "scripts"
        if not personal:
            sys.path.insert(0, str(root / "python"))
        render = partial(graphics_cinetic._render, scripts=scripts)
        available = all((scripts / f).is_file() for f in graphics_cinetic.NEEDED)
        if msg["op"] == "probe" and available and msg.get("font"):
            if problem := graphics_cinetic.check_face(scripts, Path(msg["font"])):
                raise EngineError("bad_input", problem)
    elif eid == "graphics/bloodshot":
        from . import plugin_inventory
        from .engines import bloodshot

        render = partial(bloodshot.render, root=root)
        try:
            pinned = plugin_inventory._pinned(asdict(m), plugin_inventory._files(root)[0], root)
        except (OSError, ValueError):
            pinned = False
        available = not personal and pinned and bloodshot.available(root, msg["backend"])
    else:
        render = partial(graphics._render_hyperframes, managed_dir=root)
        available = tools.hyperframes_status(root, recorded_node=True)["ok"]
    if msg["op"] == "probe":
        return {"available": available}
    if msg["op"] != "run" or not available:
        raise EngineError("unavailable", "The plugin cannot start.")
    data = dict(msg["req"])
    scratch = Path(data.pop("out_dir"))
    data["template"] = Path(data["template"])
    req = GraphicsReq(**data)
    if not personal:
        plugin_catalogue.check_request(m, req)
    result = render(req, EngineCtx(msg["backend"], scratch, msg["params"], lambda s: print(s, file=sys.stderr)))
    return {"res": asdict(result)}


def main() -> None:
    try:
        reply = _dispatch(json.load(sys.stdin), Path(sys.argv[2]), sys.argv[3], personal=sys.argv[1] == "personal")
    except EngineError as exc:
        print(json.dumps({"ok": False, "error": {"kind": exc.kind, "message": exc.message}}))
    else:
        print(json.dumps({"ok": True, **reply}, default=str))


if __name__ == "__main__":
    main()
