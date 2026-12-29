"""Reviewed requests for the installer test and the offline examples in Settings.

Invariants:
- A sample uses the exact published job, template and renderer version. Test: tests/test_plugin_samples.py::test_sample_recipe
"""

from __future__ import annotations

from pathlib import Path

from . import templates
from .engines.graphics import GraphicsReq
from .plugin_catalogue import check_request, manifest

SAMPLES = Path(__file__).parent / "data" / "plugin-samples"
START = 32.9  # examples/sample-take/take.mp4
DURATION = 2.5
FPS = 30


def request(eid: str) -> GraphicsReq:
    """Draw a real title, timed phrase or 3D scene without a project or recording."""
    spec = manifest(eid)
    template = next(iter(spec.jobs.values()))["template"]
    if eid == "graphics/cinetic":
        params = {"title": "Find your rhythm", "colors": {"surface": "#0e183500", "accent": "#ffcf78"}}
        width, height = 400, 144
    elif eid == "graphics/hyperframes":
        params = {
            "title": "So the pacing stays natural",
            # Word anchors from examples/sample-take/transcript.json, relative to START.
            "onsets": "0.14,0.28,0.40,0.82,1.24",
            "accent": "4",
            "scale": 0.56,
            "colors": {"surface": "#0e1835d9", "accent": "#ffcf78"},
        }
        width, height = 448, 80
    elif eid == "graphics/bloodshot":
        params = {"order": "123", "spacing": 0.53}
        width, height = 260, 260
    else:
        raise ValueError(f"No reviewed sample for {eid!r}")
    req = GraphicsReq(templates.resolve(template), params, DURATION, FPS, width, height)
    check_request(spec, req)
    return req
