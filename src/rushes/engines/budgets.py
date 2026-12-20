"""DESIGN 13 performance budgets: real-time factors for 1080p30 on CPU / iGPU / dGPU per engine.

`rushes bench` checks measured rows against them (the nightly check allows +-30 %); a busy remote worker's fallback
notice uses them to estimate the local time (`rushes.engines.remote.cpu_estimate_s`). A leaf module, so a stage key
that reaches the remote client never fingerprints the benchmark code.

Invariants:
- Estimate BiRefNet at 15 times clip duration on CPU and 1.5 times on CUDA. Test: tests/test_remote_busy.py::test_estimate_without_budget_or_frames
"""

from __future__ import annotations

BUDGETS: dict[str, dict[str, float]] = {
    "matte/mediapipe": {"cpu": 0.8, "igpu": 0.5, "dgpu": 0.3},
    "matte/birefnet": {"cpu": 15.0, "igpu": 4.0, "dgpu": 1.5},
}
