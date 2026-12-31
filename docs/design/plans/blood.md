# Moving Rushes to Blood

Tracked in [#1357](https://github.com/jordanallenlewis/rushes/issues/1357).

The decision and its limits are in [ADR 0029](../adr/0029-blood-behind-a-switch.md). How to build and add a function is
in [blood/README.md](../../../blood/README.md).

## What must not change
Command line and its JSON, profiles, artifacts, the engine and plugin protocol, `pip install rushes` on Python 3.11 and
newer, and FFmpeg, the model libraries, HyperFrames and Node as separate tools. A system without a Blood build uses Python.

## Steps

### 1. The seam and the first functions
- [x] Loader, switch, trap check and fallback (`src/rushes/native`)
- [x] Brightness of RGB pixels and the matte's smoothing over time (`picture/alpha.py`)
- [x] The guided filter's low-resolution half (`guided_lo`)
- [x] Builds and passes on Linux x86-64 and Windows x86-64
- [ ] A build on a Mac
- [ ] Profile the sample take, a 10-minute 1080p take and a 4K take with a matte. Rank functions by time in Python and NumPy
- [x] A CI job that builds the library on Linux and runs `tests/test_native.py` (`.github/workflows/blood.yml`)
- [ ] The version that made a matte in its cache key
- [ ] Full takes in `shadow`, with the largest difference written down

### 2. More maths, and one engine
- [ ] The rest of `MattePost`: the full-resolution half of the guided filter, feather, the 16-bit step
- [ ] What the profile puts next, one function per change. Candidates: `picture/pockets.py`, `picture/dropout.py`, `audio/beats.py`
- [ ] One whole `rushes-engine-<id>` in Blood that passes `rushes.testing.engine_contract`
- [ ] Built libraries in an optional package, with their hashes in `components/registry.yaml`
- [ ] `auto` as the default, one system at a time, after a release in `shadow`

### 3. Decisions: time, words, captions, layout, cuts, profiles
Work starts now, behind the switch. Text and JSON results have to be the same as Python's. `stages/qa.py` stays in Python, so the check
does not change together with what it checks.

### 4. The core: stage graph, command line, local server
Work starts once step 3 has moved the parts it calls. A project has to open in the release before and after the change.

## Gates
The gates do not hold up the writing of Blood code. They decide when it may run by default and when Python code may go:
the logic of step 3 becomes the default at gate A, the core of step 4 at gate B.

| Gate | Conditions |
| --- | --- |
| **A** | Step 2 runs by default on Linux and one other system. Three Blood upgrades in a row kept every limit. Blood no longer calls its Windows version experimental |
| **B** | Blood 1.0 or a written promise of compatibility. No warning about unsafe programs in its README. A tested Blood build for every system Rushes supports |

No Python version is deleted before gate B.

## What stays
FFmpeg, CTranslate2, ONNX Runtime, PyTorch, MediaPipe, OpenCV, the Svelte studio, the Tauri shell, pairing, uploads and
update signatures.

## First results
One thread on a busy Core i9-11900K with Windows 11 and OpenCV installed. Made-up 1080p frames whose matte is full size,
so a real take can differ.

| Work | Python | Blood | Faster | Difference |
| --- | ---: | ---: | ---: | --- |
| Brightness, one frame | 9.6 ms | 1.9 ms | 5.1x | None |
| Smoothing over time, 64 tiles | 6.6 ms | 1.5 ms | 4.3x | Last bits |
| Guided filter's maps, one frame | 107 ms | 55 ms | 1.9x | None |
| All of `MattePost`, one frame | 313 ms | 183 ms | 1.7x | At most 1 level of 65,535 |
# Moving Rushes to Blood

Tracked in [#1357](https://github.com/jordanallenlewis/rushes/issues/1357).

The decision and its limits are in [ADR 0029](../adr/0029-blood-behind-a-switch.md). How to build and add a function is
in [blood/README.md](../../../blood/README.md).

## What must not change
Command line and its JSON, profiles, artifacts, the engine and plugin protocol, `pip install rushes` on Python 3.11 and
newer, and FFmpeg, the model libraries, HyperFrames and Node as separate tools. A system without a Blood build uses Python.

## Steps

### 1. The seam and the first functions
- [x] Loader, switch, trap check and fallback (`src/rushes/native`)
- [x] Brightness of RGB pixels and the matte's smoothing over time (`picture/alpha.py`)
- [x] The guided filter's low-resolution half (`guided_lo`)
- [x] Builds and passes on Linux x86-64 and Windows x86-64
- [ ] A build on a Mac
- [ ] Profile the sample take, a 10-minute 1080p take and a 4K take with a matte. Rank functions by time in Python and NumPy
- [ ] A CI job that builds the library on Linux and runs `tests/test_native.py`
- [ ] The version that made a matte in its cache key
- [ ] Full takes in `shadow`, with the largest difference written down

### 2. More maths, and one engine
- [ ] The rest of `MattePost`: the full-resolution half of the guided filter, feather, the 16-bit step
- [ ] What the profile puts next, one function per change. Candidates: `picture/pockets.py`, `picture/dropout.py`, `audio/beats.py`
- [ ] One whole `rushes-engine-<id>` in Blood that passes `rushes.testing.engine_contract`
- [ ] Built libraries in an optional package, with their hashes in `components/registry.yaml`
- [ ] `auto` as the default, one system at a time, after a release in `shadow`

### 3. Decisions: time, words, captions, layout, cuts, profiles
Work starts now, behind the switch. Text and JSON results have to be the same as Python's. `stages/qa.py` stays in Python, so the check
does not change together with what it checks.

### 4. The core: stage graph, command line, local server
Work starts once step 3 has moved the parts it calls. A project has to open in the release before and after the change.

## Gates
The gates do not hold up the writing of Blood code. They decide when it may run by default and when Python code may go:
the logic of step 3 becomes the default at gate A, the core of step 4 at gate B.

| Gate | Conditions |
| --- | --- |
| **A** | Step 2 runs by default on Linux and one other system. Three Blood upgrades in a row kept every limit. Blood no longer calls its Windows version experimental |
| **B** | Blood 1.0 or a written promise of compatibility. No warning about unsafe programs in its README. A tested Blood build for every system Rushes supports |

No Python version is deleted before gate B.

## What stays
FFmpeg, CTranslate2, ONNX Runtime, PyTorch, MediaPipe, OpenCV, the Svelte studio, the Tauri shell, pairing, uploads and
update signatures.

## First results
One thread on a busy Core i9-11900K with Windows 11 and OpenCV installed. Made-up 1080p frames whose matte is full size,
so a real take can differ.

| Work | Python | Blood | Faster | Difference |
| --- | ---: | ---: | ---: | --- |
| Brightness, one frame | 9.6 ms | 1.9 ms | 5.1x | None |
| Smoothing over time, 64 tiles | 6.6 ms | 1.5 ms | 4.3x | Last bits |
| Guided filter's maps, one frame | 107 ms | 55 ms | 1.9x | None |
| All of `MattePost`, one frame | 313 ms | 183 ms | 1.7x | At most 1 level of 65,535 |
