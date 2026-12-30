"""Check the private lettering wheels without downloading them or importing native code."""

import hashlib
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from rushes import cinetic_wheels as wheels


@pytest.fixture
def cpython(monkeypatch):
    runtime = SimpleNamespace(
        implementation=SimpleNamespace(name="cpython"), version_info=SimpleNamespace(major=3, minor=13), maxsize=2**63 - 1
    )
    monkeypatch.setattr(wheels, "sys", runtime)
    monkeypatch.setattr(wheels, "sysconfig", SimpleNamespace(get_config_var=lambda key: 0))
    return runtime


@pytest.mark.parametrize(
    "system,skia,harfbuzz,expanded",
    [
        ("win-x64", "win_amd64", "win_amd64", [31025208, 31120440, 31120440, 31315512, 31316024]),
        ("darwin-arm64", "macosx_11_0_arm64", "macosx_10_9_universal2", [47522075, 48623403, 48623579, 47858795, 47941547]),
    ],
)
def test_wheel_locks(cpython, system, skia, harfbuzz, expanded):
    packages = tomllib.loads((Path(__file__).resolve().parents[1] / "uv.lock").read_text(encoding="utf-8"))["package"]
    locked = {f"{p['name']}=={p['version']}": p for p in packages}
    tags = {
        "pybind11==3.1.0": ["py3-none-any"],
        "skia-python==144.1": [f"cp3{i}-cp3{i}-{skia}" for i in range(11, 16)],
        "uharfbuzz==0.57.0": [f"cp311-abi3-{harfbuzz}"],
    }
    builds = []
    for i, size in enumerate(expanded):
        cpython.version_info.minor = 11 + i
        build = wheels.build(system)
        assert build and build.installed_estimate_bytes == size
        assert build.lock_sha256 == hashlib.sha256(build.lock.read_bytes()).hexdigest()
        builds.append(build)
    # A fresh resolve may upgrade the optional extras. Managed installations keep their reviewed locks.
    if not tags.keys() <= locked.keys():
        pytest.skip("The optional extras in this checkout differ from the studio's reviewed wheel versions.")
    expected = {
        name: [next(w for w in locked[name]["wheels"] if w["url"].endswith(f"-{tag}.whl")) for tag in wanted]
        for name, wanted in tags.items()
    }
    for i, build in enumerate(builds):
        assert build.download_bytes == sum((files[0] if len(files) == 1 else files[i])["size"] for files in expected.values())
        lines = build.lock.read_text(encoding="utf-8").splitlines()
        assert [line.split() for line in lines if not line.startswith("#")] == [
            [name, *(f"--hash={file['hash']}" for file in files)] for name, files in expected.items()
        ]


def test_unpinned(cpython):
    assert (
        hashlib.sha256(wheels.WHEEL_LOCK.read_bytes()).hexdigest()
        == "ab1d7cf5f11bc84ceb25d37c95eacc7a8e3a9a743e10df8cfaf8c4a6488fa02a"
    )
    assert set(wheels.SYSTEMS) == {"win-x64", "darwin-arm64"}
    assert wheels.build("win-arm64") is wheels.build("darwin-x64") is None
    for minor in (10, 16):
        cpython.version_info.minor = minor
        assert wheels.build("win-x64") is None
    cpython.version_info.minor = 13
    for key in ("Py_GIL_DISABLED", "Py_DEBUG"):
        wheels.sysconfig.get_config_var = lambda name, key=key: int(name == key)
        assert wheels.build("darwin-arm64") is None
    wheels.sysconfig.get_config_var = lambda name: "0"
    assert wheels.build("win-x64")
    cpython.maxsize = 2**31 - 1
    assert wheels.build("win-x64") is None
    cpython.maxsize = 2**63 - 1
    cpython.implementation.name = "pypy"
    assert wheels.build("win-x64") is None


def test_missing_and_changed_lock(cpython, monkeypatch, tmp_path):
    lock = wheels.build("win-x64").lock
    monkeypatch.setattr(wheels, "WHEEL_LOCK", tmp_path / wheels.WHEEL_LOCK.name)
    assert wheels.build("win-x64") is None
    (tmp_path / lock.name).write_bytes(lock.read_bytes() + b"extra==1\n")
    assert wheels.build("win-x64") is None


@pytest.mark.parametrize(
    "system,skia,harfbuzz",
    [
        (
            "win-x64",
            "d4ce9ee9fbe1216f18d2c51b09e43858cf9ab85579dbf4979da8d4b0dc1061da",
            "1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6",
        ),
        (
            "darwin-arm64",
            "a979bdc6e1ea4f198c464807e158d00ffe1624eff3290ef24a185371dd7e7106",
            "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
        ),
    ],
)
def test_licences(system, skia, harfbuzz):
    files = {
        "python/pybind11-3.1.0.dist-info/licenses/LICENSE": "83965b843b98f670d3a85bd041ed4b372c8ec50d7b4a5995a83ac697ba675dcb",
        "python/skia_python-144.1.dist-info/licenses/LICENSE": skia,
        "python/uharfbuzz-0.57.0.dist-info/licenses/LICENSE": harfbuzz,
    }
    assert [s for s in wheels.SYSTEMS if wheels.verify_licences(s, files)] == [system]
    assert not wheels.verify_licences("win-arm64", files)
    for name in files:
        assert not wheels.verify_licences(system, files | {name: "0" * 64})
        assert not wheels.verify_licences(system, {k: v for k, v in files.items() if k != name})
