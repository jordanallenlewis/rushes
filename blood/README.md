# Blood kernels

Parts of Rushes written in [Blood](https://github.com/anomalyco/blood), built as a C library that Python loads: array
maths, and decisions such as where a clip and its words land on the output.
Python keeps its own version of everything here, and is what runs unless you ask for the library. The decision is in
[ADR 0029](../docs/design/adr/0029-blood-behind-a-switch.md), the order of work in
[the plan](../docs/design/plans/blood.md).

## Build

You need exactly the Blood version in `BLOOD_VERSION` (`BLOOD_SHA256` has the hash of its Linux download), Clang 16 or newer, and one of these systems: Linux x86-64,
Windows x86-64, or a Mac with Apple silicon and macOS 15. Blood calls its Windows version experimental, and nobody has
tried the Mac build yet.

```bash
blood/build.sh        # checks, tests, builds the library and prints its path
export RUSHES_NATIVE_LIB="$PWD/blood/dist/librushes_kernels.so"
export RUSHES_NATIVE=auto
uv run pytest -q tests/test_native.py tests/test_native_exact.py tests/test_alpha.py tests/test_timeline.py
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
| `kernels/timeline.blood` | Clips on the output, take time to output time, and the words on them |
| `kernels/python.blood` | Rounding, `min`, `max` and `sum` as Python does them |
| `kernels/text.blood` | How text is handed back, and what a call returns |
| `kernels/*_tests.blood` | Blood's own tests |
| `kernels/abi.blood` | The functions Python calls |
| `../src/rushes/native/__init__.py` | The loader, the switch and the fallback |
| `../src/rushes/native/exact.py` | The functions whose answers are the same as Python's |
| `../tests/test_native.py` | Python and Blood compared, within a limit |
| `../tests/test_native_exact.py` | Python and Blood compared, to the last bit |

## Text and JSON

A function that takes or gives text has this form in `abi.blood`, and Python calls it with `native.text(name, data)`:

```
pub fn c_name(json: [u8], mut out: [u8], mut need: u64) -> i32
```

Input and answer are UTF-8 bytes, JSON where they have structure. Python owns both buffers, so nothing has to be freed
across the border. Numbers cross as the shortest decimal that reads back as the same number.

| Returned | Meaning |
| --- | --- |
| 1 | Done. `need` is the length of the answer |
| 2 | `out` is too small and nothing was written. Python calls once more with `need` bytes |
| 3 | Python has to answer: a value the library does not take, or an input Python answers with an error |
| 4 | Done, and the answer is None (functions that give one number) |
| 0 | It stopped (a trap). Python answers, or with `only` it is an error |

## Move a decision

Times, words, captions, layout, cuts and profiles have to come out the same as Python's, to the last bit.

1. Put the function in `kernels/`, its exported form in `abi.blood`, and raise `rushes_abi` and `ABI` together.
2. Add the call to `native/exact.py`. Return None for every input the library does not take, so Python's own answer or
   error comes out.
3. Keep the Python version as `_<name>_python` and choose with `exact.pick`.
4. Compare both by `repr` in `tests/test_native_exact.py`: empty, very long, fractions, NTSC rates and non-Latin text.
   Then break a rule in the Blood code and see a test fail.
5. Import as `from .native.exact import name`. These answers are Python's, so no cache key names the library, and any
   other import would put the loader in every step's key.

## Move another array function

1. Measure first. Move a function only when its Python and NumPy time matters in a real run.
2. Write down the largest difference you accept before you port it. For a matte that is 2 levels of 65,535.
3. Put the maths in `kernels/`, the exported function in `abi.blood`, and raise `rushes_abi` and `ABI` together.
4. Keep the Python version under its own name and choose with `native.pick`.
5. Compare both in `tests/test_native.py`, on random input and on a clip.
6. Hand over only arrays that Rushes has decoded. Anything that reads a file belongs in a separate
   `rushes-engine-<id>` program ([ADR 0004](../docs/design/adr/0004-engine-ports-and-plugin-protocol.md)).
