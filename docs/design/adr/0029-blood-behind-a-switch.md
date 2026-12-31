# 0029: Compiled parts are written in Blood, behind a switch, with Python as the spare

## Status
Proposed.

## Date
2026-12-31

## Context
Some of the array maths is slow in NumPy because every step makes a new array. The maintainer wants Rushes to move to
[Blood](https://github.com/anomalyco/blood) where that is possible, while FFmpeg, the model libraries and the plugins
keep working as they do. Blood is a pre-alpha language. It promises no backward compatibility before 1.0, its check for
memory errors has known gaps, and its Windows version is experimental.

## Decision
- **Python stays complete.** Every function that moves keeps its Python version until gate B in
  [the plan](../plans/blood.md). `RUSHES_NATIVE` chooses, and is `off` by default.
- **Two ways in.** Maths on arrays Rushes has already decoded goes into one C library, loaded with `ctypes`. Whole
  engines, and anything that reads a file, are separate programs that speak the engine protocol (ADR 0004), so a
  memory error cannot reach the Rushes process.
- **A limit in place of equal bytes.** Each function has a largest accepted difference, written down before it is
  ported and tested. For a matte it is 2 levels of 65,535. Decisions (times, words, captions, layout, cuts, profiles)
  have no limit: they are the same as Python's to the last bit, so no cache key names the library for them.
- **One exact compiler version,** in `blood/BLOOD_VERSION`. An upgrade is its own change and must keep every limit.
- **No compiler on a user's computer.** A later change ships built libraries in an optional package. Until then the
  library exists only for people who build it.

## Alternatives
- Rewrite everything at once: nothing to fall back to while the language still changes.
- Rust, which the desktop app already uses: stable, but not the direction the maintainer chose. The seam is a plain C
  interface, so a part can still be redone in another language.
- Numba: no separate build, but a large dependency that compiles on the user's computer.

## Consequences
- Moved functions are maintained twice until gate B, and a change to one version needs the same change in the other.
- With the switch on, a matte can differ from Python's in the last bits. Its cache key therefore names the library that
  made it, so stored and new parts of one film come from one version. A single call that fails still falls back to
  Python, within the accepted difference.
