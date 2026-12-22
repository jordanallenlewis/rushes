"""Run preflight: how long each kind of worker may take to answer."""

from types import SimpleNamespace

from rushes import pipeline
from rushes.engines import remote


def test_a_paired_computer_that_is_off_does_not_hold_up_a_run(ctx_factory, monkeypatch):
    windows = {}

    def client(cfg):
        return SimpleNamespace(cfg=cfg, blocked_engines=set(), wait_for_cold_start=lambda w, _: windows.update({cfg.url: w}))

    cfgs = [remote.RemoteConfig(url="https://demand", token="t"), remote.RemoteConfig(url="https://paired", token="t", pin="ab")]
    monkeypatch.setattr(remote, "configs_from_env", lambda: cfgs)
    monkeypatch.setattr(remote, "shared_client", client)
    monkeypatch.setattr(pipeline, "engine_in_use", lambda *a: True)
    stages = {"matte": SimpleNamespace(engine="matte")}
    run = lambda **p: pipeline._cold_start_remote(ctx_factory(**p), stages, ["matte"])  # noqa: E731, SLF001
    run(**{"hardware.accel": "auto"})
    assert windows == {"https://demand": 90, "https://paired": 5}
    run(**{"hardware.accel": "auto", "hardware.remote_cold_start_s": 0})
    assert windows == {"https://demand": 0, "https://paired": 0}
