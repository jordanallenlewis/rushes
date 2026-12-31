# Blood kernels and engines

Array maths of Rushes written in [Blood](https://github.com/anomalyco/blood), built as a C library that Python loads.
Python keeps its own version of everything here, and is what runs unless you ask for the library. The decision is in
[ADR 0029](../docs/design/adr/0029-blood-behind-a-switch.md), the order of work in
[the plan](../docs/design/plans/blood.md).

Whole engines are separate programs in `engines/`. One exists: `qa_alpha/screen-blood`, described below.

## Build

You need exactly the Blood version in `BLOOD_VERSION` (`BLOOD_SHA256` has the hash of its Linux download), Clang 16 or newer, and one of these systems: Linux x86-64,
Windows x86-64, or a Mac with Apple silicon and macOS 15. Blood calls its Windows version experimental, and nobody has
tried the Mac build yet.

```bash
blood/build.sh        # checks, tests, builds the library and prints its path
export RUSHES_NATIVE_LIB="$PWD/blood/dist/librushes_kernels.so"
export RUSHES_NATIVE=auto
uv run pytest -q tests/test_native.py tests/test_alpha.py tests/test_blood_engine.py
```

On Windows, run the script in Git Bash, with the Visual Studio Build Tools and the Windows SDK installed. The library is
`librushes_kernels.dll`.

Some Clang versions build loops wrongly (23.1.5 is one). Blood warns about them, and `build.sh` then stops. Set `BLOOD_CC`
to another Clang.

| `RUSHES_NATIVE` | What runs |
| --- | --- |
| `off` (default) | Python |
| `auto` | The library, or Python when it does not load |
| `shadow` | Both. Python's answer is used and the largest difference is noted in `rushes.native.differences` |
| `only` | The library, or an error. For tests |

## Files

| File | What it holds |
| --- | --- |
| `kernels/matte.blood` | Brightness, and the matte's smoothing over time |
| `kernels/guided.blood` | The guided filter's box averages and maps |
| `kernels/finish.blood` | The matte at full size, its soft edge and the 16-bit step |
| `kernels/median.blood` | The median over time, for the background without the subject |
| `kernels/grow.blood` | A mask grown by a round distance |
| `kernels/warp.blood` | A layer moved with the face |
| `kernels/strands.blood` | Which thin strands of the matte the picture supports |
| `kernels/*_tests.blood` | Blood's own tests |
| `kernels/abi.blood` | The functions Python calls |
| `engines/screen-blood/` | The program `rushes-engine-screen-blood`: which frames of a matte cannot fail the check for holes |
| `../src/rushes/native/__init__.py` | The loader, the switch and the fallback |
| `../tests/test_native.py` | Python and Blood compared |
| `../tests/test_blood_engine.py` | The program and the Python engine compared |

## The engine `qa_alpha/screen-blood`

It gives the same answer as Python's `qa_alpha/screen`: the frames of a matte that need no closer look for holes. The
largest accepted difference is none, because the answer is a list of frame numbers. It has no dependencies, uses no
network and writes no files.

`blood/build.sh` puts it in `blood/dist`. Rushes finds it on `PATH`, and only when a taste lists it in `plugins.allow`.
No step of a run asks for it yet: the check for holes still calls Python's engine directly.

It reads the matte as 16-bit PGM frames, one after another in one file, because it does not decode video. FFmpeg makes
such a file from a stored matte:

```bash
ffmpeg -i matte.mkv -f image2pipe -c:v pgm -pix_fmt gray16be matte.pgm
```

A frame may have up to 16,384 pixels on a side and 67,108,864 in all, and a request up to 1 MiB. Anything else is
answered with `bad_input` or `protocol`.

## Move another function

1. Measure first. Move a function only when its Python and NumPy time matters in a real run.
2. Write down the largest difference you accept before you port it. For a matte that is 2 levels of 65,535.
3. Put the maths in `kernels/`, the exported function in `abi.blood`, and raise `rushes_abi` and `ABI` together.
4. Keep the Python version under its own name and choose with `native.pick`.
5. Compare both in `tests/test_native.py`, on random input and on a clip.
6. Hand over only arrays that Rushes has decoded. Anything that reads a file belongs in a separate
   `rushes-engine-<id>` program ([ADR 0004](../docs/design/adr/0004-engine-ports-and-plugin-protocol.md)).
