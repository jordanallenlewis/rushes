"""Private Cinetic wheels for Windows x64 and Apple silicon.

Invariants:
- Only an interpreter with a full set of pinned wheels gets an offer. Test: tests/test_cinetic_wheels.py::test_wheel_locks
- The three wheels keep their licences in the installed copy. Test: tests/test_cinetic_wheels.py::test_licences
"""

from __future__ import annotations

import hashlib
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path

# The original Linux file is part of existing receipts.
WHEEL_LOCK = Path(__file__).resolve().parent / "data" / "cinetic-requirements.txt"
_LOCK_SHA256 = {
    "win-x64": "db4cb633ded2fc965c1a36bd386546a0af46274b7d278220aba0b306578b697d",
    "darwin-arm64": "3c4c283bfafd2ede9d18ef942ed6d18e74e68b4ebc6125802765652ed9995522",
}

# Per CPython minor, sum the three PyPI archive lengths and the uncompressed ZIP entries.
# NumPy and OpenCV come with Rushes. The installer measures actual files, including its own metadata, after installation.
_SIZES = {
    "win-x64": {
        11: (13_058_735, 31_025_208),
        12: (13_057_392, 31_120_440),
        13: (13_057_338, 31_120_440),
        14: (13_445_283, 31_315_512),
        15: (13_445_089, 31_316_024),
    },
    "darwin-arm64": {
        11: (16_512_321, 47_522_075),
        12: (16_664_017, 48_623_403),
        13: (16_664_556, 48_623_579),
        14: (16_564_793, 47_858_795),
        15: (16_573_429, 47_941_547),
    },
}
SYSTEMS = tuple(_SIZES)


@dataclass(frozen=True)
class Wheels:
    lock: Path
    lock_sha256: str
    download_bytes: int
    installed_estimate_bytes: int


def build(system: str) -> Wheels | None:
    """Skia needs the matching CPython ABI. The HarfBuzz abi3 wheel requires a build with the GIL."""
    if sys.implementation.name != "cpython" or sys.version_info.major != 3 or sys.maxsize < 2**32:
        return None
    sizes = _SIZES.get(system, {}).get(sys.version_info.minor)
    if not sizes or any(sysconfig.get_config_var(flag) in (1, "1") for flag in ("Py_GIL_DISABLED", "Py_DEBUG")):
        return None
    lock = WHEEL_LOCK.with_name(f"cinetic-{system}-requirements.txt")
    try:
        with lock.open("rb") as source:
            sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    except OSError:
        return None
    if sha256 != _LOCK_SHA256.get(system):
        return None
    return Wheels(lock, sha256, *sizes)


# The Windows Skia and HarfBuzz licences use CRLF. The universal pybind11 wheel is identical on both systems.
_LICENCES = {
    "win-x64": {
        "skia_python-144.1": "d4ce9ee9fbe1216f18d2c51b09e43858cf9ab85579dbf4979da8d4b0dc1061da",
        "uharfbuzz-0.57.0": "1eb85fc97224598dad1852b5d6483bbcf0aa8608790dcc657a5a2a761ae9c8c6",
    },
    "darwin-arm64": {
        "skia_python-144.1": "a979bdc6e1ea4f198c464807e158d00ffe1624eff3290ef24a185371dd7e7106",
        "uharfbuzz-0.57.0": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
    },
}


def verify_licences(system: str, files: dict[str, str]) -> bool:
    if system not in _LICENCES:
        return False
    pins = _LICENCES[system] | {"pybind11-3.1.0": "83965b843b98f670d3a85bd041ed4b372c8ec50d7b4a5995a83ac697ba675dcb"}
    return all(files.get(f"python/{name}.dist-info/licenses/LICENSE") == digest for name, digest in pins.items())
