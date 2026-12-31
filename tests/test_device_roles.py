"""What each device does (#778): the Hardware page, `rushes setup`, `rushes doctor` and the run summary all say it from
`devices.describe`: "Exports video", "Runs models and exports video" or "Not used" with the reason and the next step.
Built-in graphics are labelled so, the processor row has the processor's name."""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from rushes import devices, firstrun, hardware

RYZEN = "AMD Ryzen 7 7840HS w/ Radeon 780M Graphics"
CORE = "Intel(R) Core(TM) i5-1240P"
VK_AMD = {"vendor": "amd", "name": "AMD Radeon 780M Graphics", "type": "integrated"}
VK_INTEL = {"vendor": "intel", "name": "Intel(R) Iris(R) Xe Graphics", "type": "integrated"}


def caps(gpus: dict, *, cpu: str | None, working: dict | None = None, vk: list | None = None, os: str = "Linux", vaapi=None):
    return {
        "gpus": gpus,
        "cpu_count": 16,
        "cpu_name": cpu,
        "os": os,
        "vulkan_devices": vk or [],
        "vaapi_vendor": vaapi,
        "ffmpeg": {"working_encoders": working or {}},
    }


@pytest.fixture(autouse=True)
def nothing_hidden(monkeypatch):
    for names in devices.HIDDEN_BY.values():
        for name in names:
            monkeypatch.delenv(name, raising=False)


def gpu(desc: dict, i: int = 0) -> dict:
    return desc["gpus"][i]


# ------------------------------------------------------------------------------------------------ AMD built-in graphics
def test_amd_built_in_graphics_without_a_model_runtime_exports_video():
    c = caps({"amd": {"devices": ["AMD GPU"]}}, cpu=RYZEN, working={"h264_vaapi": True}, vk=[VK_AMD], vaapi="amd")
    d = devices.describe(c, accel="auto", encode="auto", usable=None)
    g = gpu(d)
    assert (g["kind"], g["name"], g["builtin"]) == ("Built-in graphics", "AMD Radeon 780M Graphics", True)
    assert (g["does"], g["does_text"]) == ("export", "Exports video")
    assert "no model runtime for it is installed" in g["why"].lower() and "rushes[webgpu]" in g["why"]
    assert d["cpu"] == {"cores": 16, "name": RYZEN, "does_text": "Always used"}


def test_graphics_hidden_by_the_environment_say_so_instead_of_naming_an_install(monkeypatch):
    c = caps({"amd": {"devices": ["AMD GPU"]}}, cpu=RYZEN, working={"h264_vaapi": True}, vk=[VK_AMD], vaapi="amd")
    monkeypatch.setenv("HIP_VISIBLE_DEVICES", "-1")
    g = gpu(devices.describe(c, accel="auto", encode="auto", usable=None))
    assert "HIP_VISIBLE_DEVICES" in g["why"] and "pip install" not in g["why"]
    assert g["does_text"] == "Exports video"
    monkeypatch.setenv("HIP_VISIBLE_DEVICES", "0")
    assert "rushes[webgpu]" in gpu(devices.describe(c, accel="auto", encode="auto", usable=None))["why"]


def test_amd_built_in_graphics_with_a_model_runtime_runs_models_and_exports():
    c = caps({"amd": {"devices": ["AMD Radeon Graphics"], "rocm": True}}, cpu=RYZEN, working={"h264_vaapi": True}, vaapi="amd")
    g = gpu(devices.describe(c, accel="auto", encode="auto", usable="rocm"))
    assert (g["kind"], g["name"], g["usable"]) == ("Built-in graphics", "AMD Radeon Graphics", True)
    assert (g["does"], g["does_text"], g["why"]) == ("models_and_export", "Runs models and exports video", "")


def test_amd_graphics_without_a_name_from_the_driver_is_still_called_built_in_on_a_radeon_processor():
    c = caps({"amd": {"devices": ["AMD GPU"]}}, cpu=RYZEN, working={}, vaapi="amd")
    g = gpu(devices.describe(c, accel="auto", encode="auto", usable=None))
    assert (g["kind"], g["name"]) == ("Built-in graphics", "Built-in graphics")
    assert devices.gpu_label(g) == "Built-in graphics"  # not said twice
    assert g["does_text"] == "Not used"
    assert "no model runtime" in g["why"].lower() and "processor" in g["why"]  # the reason, and where export runs


def test_a_discrete_radeon_card_is_not_built_in():
    vk = [{"vendor": "amd", "name": "AMD Radeon RX 7800 XT (RADV NAVI32)", "type": "discrete"}]
    c = caps({"amd": {"devices": ["AMD GPU"]}}, cpu="AMD Ryzen 7 7700X 8-Core Processor", vk=vk)
    g = gpu(devices.describe(c, accel="auto", encode="auto", usable=None))
    assert (g["kind"], g["builtin"]) == ("GPU", False) and g["name"].startswith("AMD Radeon RX 7800 XT")


# ------------------------------------------------------------------------------------------------ Intel built-in graphics
def test_intel_built_in_graphics_without_a_model_runtime_exports_video_with_quick_sync():
    c = caps({"intel": {"devices": ["Intel GPU"]}}, cpu=CORE, working={"h264_qsv": True}, vk=[VK_INTEL], vaapi="intel")
    d = devices.describe(c, accel="auto", encode="auto", usable=None)
    g = gpu(d)
    assert (g["kind"], g["name"], g["does_text"]) == ("Built-in graphics", "Intel(R) Iris(R) Xe Graphics", "Exports video")
    assert "intel graphics" in g["why"].lower() and "processor" in g["why"]
    assert d["cpu"]["name"] == CORE


def test_intel_built_in_graphics_with_a_model_runtime_on_windows():
    c = caps({"intel": {"devices": ["Intel GPU"]}}, cpu=CORE, working={"h264_qsv": True}, os="Windows")
    g = gpu(devices.describe(c, accel="auto", encode="auto", usable="directml"))
    assert (g["kind"], g["does_text"]) == ("Built-in graphics", "Runs models and exports video")


def test_intel_built_in_graphics_beside_an_nvidia_card_is_not_used_and_says_what_is():
    c = caps(
        {"nvidia": {"devices": ["Example GPU 16, 1.0, 16384 MiB"]}, "intel": {"devices": ["Intel GPU"]}},
        cpu=CORE,
        working={"h264_nvenc": True, "h264_qsv": True},
    )
    d = devices.describe(c, accel="auto", encode="auto", usable="cuda")
    assert [(g["name"], g["kind"], g["does_text"]) for g in d["gpus"]] == [
        ("Example GPU 16", "GPU", "Runs models and exports video"),
        ("Built-in graphics", "Built-in graphics", "Not used"),
    ]
    assert d["gpus"][1]["why"] == (
        "Rushes runs models on one GPU at a time and uses Example GPU 16. Video export runs on Example GPU 16."
    )


# ------------------------------------------------------------------------------------------------ Apple graphics
def test_apple_graphics_with_core_ml_runs_models_and_exports():
    c = caps(
        {"apple": {"devices": ["Apple arm64"], "metal": True}}, cpu="Apple M2", working={"h264_videotoolbox": True}, os="Darwin"
    )
    g = gpu(devices.describe(c, accel="auto", encode="auto", usable="coreml"))
    assert (g["kind"], g["name"], g["does_text"]) == ("Built-in graphics", "Apple M2", "Runs models and exports video")


def test_apple_graphics_without_a_model_runtime_exports_and_names_the_install():
    c = caps(
        {"apple": {"devices": ["Apple arm64"], "metal": True}}, cpu="Apple M2", working={"h264_videotoolbox": True}, os="Darwin"
    )
    g = gpu(devices.describe(c, accel="auto", encode="auto", usable=None))
    assert g["does_text"] == "Exports video" and "rushes[apple]" in g["why"]


# ------------------------------------------------------------------------------------------------ the choice counts
def test_a_gpu_turned_off_runs_nothing():
    c = caps({"amd": {"devices": ["AMD Radeon Graphics"]}}, cpu=RYZEN, working={"h264_vaapi": True}, vaapi="amd")
    g = gpu(devices.describe(c, accel="cpu", encode="cpu", usable="rocm"))
    assert g["does_text"] == "Not used" and "turned off" in g["why"].lower()


# ------------------------------------------------------------------------------------------------ what the drivers say
SUMMARY = """\
Devices:
========
GPU0:
\tapiVersion         = 1.3.255
\tvendorID           = 0x1002
\tdeviceType         = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
\tdeviceName         = AMD Radeon 780M Graphics (RADV GFX1103_R1)
GPU1:
\tvendorID           = 0x10005
\tdeviceType         = PHYSICAL_DEVICE_TYPE_CPU
\tdeviceName         = llvmpipe (LLVM 15.0.6, 256 bits)
"""


def test_vulkan_names_each_gpu_and_whether_it_is_built_in():
    assert hardware.vulkan_devices(SUMMARY) == [VK_AMD]
    assert hardware.vulkan_devices("") == []


def test_the_processor_name_comes_from_cpuinfo():
    assert hardware.cpu_name(f"processor\t: 0\nmodel name\t: {RYZEN}\nflags\t: x\n") == RYZEN
    assert hardware.cpu_name("processor\t: 0\n") in (None, hardware.platform.processor() or None)


def test_windows_uses_the_processor_name_for_local_and_paired_devices(monkeypatch):
    registry = MagicMock()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(hardware.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hardware.platform, "processor", lambda: "Intel64 Family 6 Model 167")
    registry.QueryValueEx.return_value = ("   Intel(R) Core(TM)   i5-1240P  ", 1)
    c = caps({}, cpu=hardware.cpu_name(), os="Windows")
    assert devices.describe(c, accel="cpu", encode="cpu", usable=None)["cpu"]["name"] == CORE
    assert devices.worker_components([], c)[0]["name"] == CORE
    registry.OpenKey.assert_called_once_with(registry.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
    assert registry.QueryValueEx.call_args.args[1] == "ProcessorNameString"
    registry.QueryValueEx.return_value = ("   ", 1)
    assert hardware.cpu_name() == hardware.platform.processor()
    registry.OpenKey.side_effect = PermissionError()
    assert hardware.cpu_name() == hardware.platform.processor()


# ------------------------------------------------------------------------------------------------ the same words
def test_doctor_setup_and_the_page_say_the_same(monkeypatch, capsys):
    c = caps({"amd": {"devices": ["AMD GPU"]}}, cpu=RYZEN, working={"h264_vaapi": True}, vk=[VK_AMD], vaapi="amd")
    d = devices.describe(c, accel="auto", encode="auto", usable=None)
    lines = devices.lines(d)
    assert lines[0] == f"CPU: {RYZEN}, 16 cores: Always used"
    assert lines[1].startswith("Built-in graphics: AMD Radeon 780M Graphics: Exports video. ")
    report = {**d, "gpu": {"available": False, "chosen": True, "missing": None}, "worker": None}
    report |= {"reserved": {"run": None, "studio": False}, "programs": {"big": []}}
    setup = firstrun.hardware_lines(report)
    assert all(f"  {x}" in setup for x in lines)


# ------------------------------------------------------------------------------------------------ after a run
def _run_folder(tmp_path, stages: dict, *, accel: str = "vaapi"):
    t0 = time.time() - 1000
    (tmp_path / "work").mkdir(parents=True)
    (tmp_path / "out").mkdir()
    sched = {n: {"state": "done", "lane": lane, "start": t0 + a, "end": t0 + b} for n, (lane, a, b) in stages.items()}
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0 + 999))
    st = {n: {"status": "done", "secs": b - a, "at": at} for n, (_, a, b) in stages.items()}
    st["ingest"] = {"status": "done", "secs": 50.0, "at": "2020-01-01T00:00:00Z"}  # cached: not run this time
    sched["ingest"] = {"state": "done", "lane": "cpu", "start": t0, "end": t0 + 0.01}
    (tmp_path / "work" / "schedule.json").write_text(json.dumps({"schema": "rushes.schedule/1", "stages": sched}))
    (tmp_path / "state.json").write_text(json.dumps({"stages": st}))
    (tmp_path / "out" / "master.json").write_text(json.dumps({"encoder": {"accel": accel, "encoder": "h264_vaapi"}}))
    return tmp_path


@pytest.fixture
def two_gpus():
    c = caps(
        {"nvidia": {"devices": ["Example GPU 16, 1.0, 16384 MiB"]}, "amd": {"devices": ["AMD GPU"]}},
        cpu=RYZEN,
        working={"h264_vaapi": True},
        vk=[VK_AMD],
        vaapi="amd",
    )
    return devices.describe(c, accel="auto", encode="auto", usable="cuda")


def test_the_run_summary_says_which_steps_ran_on_each_device_and_for_how_long(tmp_path, two_gpus):
    out = _run_folder(tmp_path, {"matte": ("gpu:cuda", 0, 300), "audio": ("cpu", 0, 20), "render": ("cpu", 300, 400)})
    r = devices.ran(out, two_gpus)
    assert [(x["device"], [(s["step"], s["seconds"]) for s in x["steps"]]) for x in r["devices"]] == [
        ("GPU: Example GPU 16", [("matte", 300.0)]),
        (f"CPU: {RYZEN}", [("audio", 20.0)]),
        ("Built-in graphics: AMD Radeon 780M Graphics", [("render", 100.0)]),
    ]
    assert r["hint"] is None
    assert devices.ran_lines(r)[0] == "GPU: Example GPU 16: matte 5 min 00 s"


def test_a_video_encoded_on_a_worker_is_not_credited_to_this_computers_gpu(tmp_path, two_gpus):
    out = _run_folder(tmp_path, {"render": ("remote:cuda", 0, 100)}, accel="cuda")
    encoder = {"accel": "cuda", "encoder": "h264_nvenc", "where": "remote:Example GPU 24"}
    (out / "out" / "master.json").write_text(json.dumps({"encoder": encoder}))
    assert [x["device"] for x in devices.ran(out, two_gpus)["devices"]] == ["Worker: Example GPU 24"]
    encoder = {"accel": "vaapi", "encoder": "h264_vaapi"}  # the worker failed: the encode ran here after all
    (out / "out" / "master.json").write_text(json.dumps({"encoder": encoder}))
    assert [x["device"] for x in devices.ran(out, two_gpus)["devices"]] == ["Built-in graphics: AMD Radeon 780M Graphics"]


def test_no_model_gpu_hint_for_a_long_export_on_the_processor(tmp_path, two_gpus):
    r = devices.ran(_run_folder(tmp_path, {"render": ("cpu", 0, 900)}, accel="cpu"), two_gpus)
    assert r["devices"][0]["device"].startswith("CPU") and r["hint"] is None


def test_one_hint_when_a_step_ran_long_on_the_processor_while_the_chosen_gpu_was_free(tmp_path, two_gpus):
    stages = {"matte": ("gpu:cuda", 0, 30), "transcribe": ("cpu", 40, 400), "thumbnails": ("cpu", 40, 200)}
    r = devices.ran(_run_folder(tmp_path, stages, accel="cpu"), two_gpus)
    assert r["hint"].startswith("transcribe ran 6 min 00 s on the processor while Example GPU 16 was free")
    assert "hardware.where.transcribe" in r["hint"] and "rushes doctor" in r["hint"]
    assert devices.ran_lines(r)[-1] == f"hint: {r['hint']}"
    busy = {"matte": ("gpu:cuda", 0, 400), "transcribe": ("cpu", 40, 400)}  # the GPU was busy all along: no hint
    assert devices.ran(_run_folder(tmp_path / "b", busy), two_gpus)["hint"] is None


def test_no_hint_without_a_chosen_gpu(tmp_path):
    c = caps({"amd": {"devices": ["AMD GPU"]}}, cpu=RYZEN, working={"h264_vaapi": True}, vaapi="amd")
    d = devices.describe(c, accel="auto", encode="auto", usable=None)
    assert devices.ran(_run_folder(tmp_path, {"transcribe": ("cpu", 0, 900)}), d)["hint"] is None


def test_doctor_prints_and_reports_what_each_device_does(monkeypatch, capsys):
    from rushes.cli import call, main

    amd = caps({"amd": {"devices": ["AMD GPU"]}}, cpu=RYZEN, working={"h264_vaapi": True}, vk=[VK_AMD], vaapi="amd")
    real = hardware.detect(probe_encoders=False, accel="cpu")

    def detect(probe_encoders=True, accel="auto"):
        return {**real, **amd, "ffmpeg": {**real["ffmpeg"], "working_encoders": {"h264_vaapi": True}}}

    monkeypatch.setattr(hardware, "detect", detect)
    monkeypatch.setattr(devices, "usable_gpu", lambda: None)
    want = devices.lines(devices.describe(amd, accel="auto", encode="auto", usable=None))
    env, _ = call(["doctor", "--json"])
    assert devices.lines(env["data"]["devices"]) == want
    assert "ROCm" in env["data"]["pytorch"][0]
    main(["doctor"])
    text = capsys.readouterr().out
    assert all(f"  {x}\n" in text for x in want) and "Exports video" in text
    assert env["data"]["pytorch"][0] in text


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_run_reports_where_its_steps_ran(tmp_path, capsys):
    from rushes.cli import main

    take = tmp_path / "take"
    take.mkdir()
    shutil.copy(Path(__file__).resolve().parents[1] / "examples" / "sample-take" / "take.mp4", take / "take.mp4")
    rc = main(["run", str(take), "--only", "ingest", "--hardware", "cpu", "--out", str(tmp_path / "out"), "--json"])
    env = json.loads(capsys.readouterr().out)
    assert rc == 0, env
    ran = env["data"]["devices"]
    assert [(d["device"].startswith("CPU: "), [s["step"] for s in d["steps"]]) for d in ran["devices"]] == [(True, ["ingest"])]
    assert ran["hint"] is None


def test_summary_explains_worker_fallbacks_only_for_steps_that_ran(tmp_path, two_gpus):
    out = _run_folder(tmp_path, {"skin": ("cpu", 0, 2), "bokeh": ("gpu:cuda", 2, 4)})
    path = out / "state.json"
    state = json.loads(path.read_text())
    for step, kind, reason in (
        ("skin", "remote_unused", "worker lacks torch"),
        ("bokeh", "remote_busy", "worker busy"),
        ("ingest", "remote_unused", "old reason"),
    ):
        state["stages"][step]["notices"] = [{"kind": kind, "reason": reason}]
    path.write_text(json.dumps(state))
    result = devices.ran(out, two_gpus)
    assert result["devices"][0]["steps"][0]["worker_reason"] == "worker lacks torch"
    lines = devices.ran_lines(result)
    assert "skin" in lines[0] and "worker lacks torch" in lines[0]
    assert "bokeh" in lines[1] and "worker busy" in lines[1]
    assert "old reason" not in str(result)


@pytest.mark.parametrize(("vendor", "build"), [("nvidia", "CUDA"), ("amd", "ROCm"), ("apple", "MPS")])
def test_frame_build_detection(monkeypatch, vendor, build):
    import sys
    from types import SimpleNamespace

    gpu = SimpleNamespace(is_available=lambda: True)
    machine = caps({vendor: {"devices": ["GPU"]}}, cpu=None, os="Darwin" if vendor == "apple" else "Linux")
    monkeypatch.setitem(sys.modules, "torch", None)
    assert build in devices.torch_lines(machine)[0]
    version = SimpleNamespace(hip="6" if vendor == "amd" else None)
    torch = SimpleNamespace(version=version, cuda=gpu, backends=SimpleNamespace(mps=gpu))
    monkeypatch.setitem(sys.modules, "torch", torch)
    assert f"{build} available" in devices.torch_lines(machine)[0]
    gpu.is_available = lambda: False
    assert "install" in devices.torch_lines(machine)[0]


def test_worker_reason_is_printable_and_local_fallbacks_are_ignored(tmp_path, two_gpus):
    out = _run_folder(tmp_path, {"matte": ("cpu", 0, 2)})
    path = out / "state.json"
    state = json.loads(path.read_text())
    state["stages"]["matte"]["fallbacks"] = [
        {"from": "cuda", "to": "cpu", "error": "local error"},
        {"from": "remote:cuda", "to": "cpu", "error": "worker\nstopped"},
    ]
    path.write_text(json.dumps(state))
    assert devices.ran(out, two_gpus)["devices"][0]["steps"][0]["worker_reason"] == "worker stopped"


def test_only_offer_matching_builds():
    assert devices.torch_lines(caps({"apple": {"metal": False}}, cpu=None, os="Darwin")) == []
    assert devices.torch_lines(caps({"amd": {}}, cpu=None, os="Windows")) == []


def test_desktop_graphics_help(monkeypatch):
    from rushes.serve import ai

    assert "pip install" in devices._no_runtime("nvidia", "Windows")
    monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
    for kind in ("nvidia", "amd", "intel", "apple"):
        why = devices._no_runtime(kind, "Windows")
        assert "processor" in why and "pip" not in why
    assert ai._provider_row(ai.PROVIDERS[0], {})["install"] is None
    monkeypatch.setattr(devices, "_ct2_gpus", lambda: 1)
    assert not devices.gpu_ready("cuda")


def test_desktop_cuda_needs_both_speech_libraries_and_model_execution(monkeypatch):
    from rushes.engines.asr import faster_whisper

    runs = []
    monkeypatch.setattr(devices, "_run_tiny", runs.append)
    monkeypatch.setattr(faster_whisper, "probe", lambda backend: False)
    with pytest.raises(RuntimeError, match="speech"):
        devices.check_desktop_cuda()
    monkeypatch.setattr(faster_whisper, "probe", lambda backend: backend == "cuda")
    devices.check_desktop_cuda()
    assert runs == ["cuda"]


def test_desktop_retry_size_is_only_for_the_managed_processor_engine(monkeypatch):
    gpus = {}
    monkeypatch.setattr(hardware, "detect", lambda **kw: caps(gpus, cpu=CORE))
    monkeypatch.setattr(devices, "usable_gpu", lambda: None)
    monkeypatch.setattr(devices.settings, "read", dict)
    monkeypatch.setenv("RUSHES_GRAPHICS_MB", "1800")
    monkeypatch.setenv("RUSHES_DESKTOP", "cpu")
    monkeypatch.setenv("RUSHES_MANAGED", "1")
    assert "graphics_mb" not in devices.report()
    gpus["nvidia"] = {"devices": ["Example GPU"]}
    assert devices.report()["graphics_mb"] == 1800
    assert "NVIDIA support is available" in devices._no_runtime("nvidia", "Windows")
    gpus["nvidia"]["driver_missing"] = True
    report = devices.report()
    assert "graphics_mb" not in report and "NVIDIA driver" in report["gpus"][0]["why"]
    del gpus["nvidia"]["driver_missing"]
    monkeypatch.delenv("RUSHES_MANAGED")
    assert "graphics_mb" not in devices.report()
    monkeypatch.setenv("RUSHES_MANAGED", "1")
    monkeypatch.setenv("RUSHES_DESKTOP", "cuda")
    assert "graphics_mb" not in devices.report()
