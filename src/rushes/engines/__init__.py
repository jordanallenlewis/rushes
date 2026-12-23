"""Engine ports and the plugin API (DESIGN 8.6, ADR 0003, 0004, 0011).

Invariants:
- Keep test-only ports out of the default profile schema. Test: tests/test_engines.py::test_engine_params_merged_into_profile_schema
"""

from __future__ import annotations

import importlib

from .ports import (
    ENGINE_ERROR_KINDS,
    PERMISSIVE,
    PORTS,
    BoundEngine,
    Engine,
    EngineCtx,
    EngineError,
    FnEngine,
    Manifest,
    Port,
    ProviderCreationError,
    is_permissive,
    port,
)
from .select import Engines, select

# Modules that define the ports and engines Rushes ships; their params go into the committed profile schema.
CORE_MODULES: tuple[str, ...] = (
    "rushes.engines.face",
    "rushes.engines.matte",
    "rushes.engines.matte_birefnet",
    "rushes.engines.matte_mediapipe",
    "rushes.engines.matte_finish",
    "rushes.engines.qa_alpha",
    "rushes.engines.graphics",
    "rushes.engines.graphics_cinetic",
    "rushes.engines.depth",
    "rushes.engines.asr",
    "rushes.engines.audiotag",
    "rushes.engines.frames",
    "rushes.engines.encode",
)


def builtin_ports() -> list[Port]:
    for mod in CORE_MODULES:
        importlib.import_module(mod)
    return [p for p in PORTS.values() if p.core]


__all__ = [
    "ENGINE_ERROR_KINDS",
    "PERMISSIVE",
    "PORTS",
    "BoundEngine",
    "Engine",
    "EngineCtx",
    "EngineError",
    "Engines",
    "FnEngine",
    "Manifest",
    "Port",
    "ProviderCreationError",
    "builtin_ports",
    "is_permissive",
    "port",
    "select",
]
