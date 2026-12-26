# How Rushes decides what to re-run

Video work is slow and iterative: you change one word of the edit, one caption setting, one gate threshold, and you
want the new master in seconds, not another hour of matting. Rushes gets there with two caches that answer different
questions, and with a rule that a cache key holds exactly what can change the result, no more and no less.

## Stage keys: "has anything this stage depends on changed?"

Every stage declares what it reads: the profile keys (`@stage(reads=...)`), the files (`inputs`), the external tool
(`tool`, keyed by its `-version` line) and, for stages with a port, the engine. Its key is a hash of:

- the stage's own code and version;
- the values of exactly the profile keys it reads (so `captions.max_chars` never re-runs the audio);
- its input files: a rush (your media) by its full content hash; a file another stage wrote by **that stage's key**,
  as recorded in `state.json` when it was written (falling back to a content sample if you edited it by hand);
- the engine fingerprint (id, version, weights, backend class) and the parameters its resolver chose, such as the
  concrete model behind `matte.params.model = "auto"`;
- the sections of `edits.json` the stage declares (`@stage(edits=...)`), so a changed caption never re-runs the cut. A
  section that is missing and one that is empty are the same. [What each edit makes again](../reference/edits.md) is
  printed from these declarations.

Compute sizing (`hardware.threads`, `hardware.reserve_cores`, `hardware.parallel`) and utilization sampling affect
only how work is scheduled and observed. They are deliberately absent from stage and range keys: changing a thread
count must leave the ordered output bytes unchanged and reuse the same cached result.

A stage runs when its key differs from the recorded one or an output is missing; otherwise it is skipped in
milliseconds. Keying a produced file by its producer's key rather than its bytes matters: several small JSON files are
indexes of large binary files they do not hash (`matte.json` lists the alpha clips). A re-matted alpha behind an
unchanged-looking index still re-runs bokeh and camoverlay.

### Keys are pure, and cheap to compute

Computing a key never changes anything. It does not record which model ran (that is written when an engine actually
runs), it does not ask a remote worker anything for a stage that is switched off (a disabled stage's key has no
engine part at all), and the thumbnails cut-out only looks up a matte engine when the take has a face to cut out.
This is what lets `rushes status` and every re-run decide quickly and identically.

### Backend class, not backend

GPU and CPU kernels can differ in the last bits, so a key holds the backend **class** (`cpu` or `gpu`, ADR 0011): a
run on another NVIDIA card reuses results, a CPU fallback does not. A machine whose "auto" resolves to another model
(a 16 GB GPU picks BiRefNet `portrait`, an 8 GB one `general-lite`) gets another key, never someone else's result.

### Finished work stays finished

Devices come and go: a worker is switched off, a GPU is added. When a stage is done, `state.json` records what was
decided from the devices present then, under `chosen`: the engine, its backend, its precision and the model behind
`"auto"`. A later run first checks the stage with that record instead of deciding again. While the engine version, the
inputs and your settings are the same, the stage is a cache hit and no device is needed for it, so a caption change
with the worker off does not redo the matte. If the stage must run again, the device is chosen fresh.

The same holds in the other direction: a result made on the CPU stays when a worker or a better engine appears. Use
`--force` to redo it. The exception is a fallback from a busy worker or GPU, which is redone once the device is free
(see [remote workers](../remote-workers.md)).

### An open edit survives an update

The code of a stage is in its key, so an update of Rushes changes every key. For the next edit that is right. An edit that
runs or waits for you is different: an hour of finished work would be made again because of code that changes nothing
about it. So while an edit is open, `<run>/open-edit.json` remembers the code of every Rushes that worked on it and the
built-in defaults it began with. A finished step made by one of them stands as long as its inputs, your settings, its
engine, its program (another FFmpeg makes its steps again) and the `version` of the stage are the same.

A new creative default (pacing, captions, sound, look) counts from the next edit on. Every other built-in setting is the one
of the Rushes that runs: a model, an address, a path, a plugin, publishing, a check. The record lies in the project folder,
which may come from someone else, so it can set only what `edits.json` can set too (`rushes.setkeys`), and never a key you
locked. A step made with another such setting is made again, and Rushes names it before the update.

The edit ends when the video is finished. The next change to it then follows the new version as a whole and says so. A step
that fails, a stop and a run of only a part (`--to`) leave the edit open: a failure costs the step that failed, not the
ones before it. When the fault lies in an earlier step, its `version` is raised, and that step is made again. `--force`
makes a step again in any case.

**A project from before this.** 0.3.0 to 0.4.0b2 kept no such record. Their projects still keep a finished step when its
key proves what made it: `src/rushes/data/released.json` has the code of those versions, and the key is computed again
with it. A step whose `version` was raised since is made again, and so is what follows from it, such as the cut of a
0.4.0b2 project and all that uses it. The run says so.

This puts a duty on whoever changes a stage. **When the results of the code before are wrong, raise `version` in
`@stage(...)`** and run `uv run python scripts/gen_steps.py`. It writes `src/rushes/data/steps.json`, which says per step
what its results are made from. Every release carries it (`latest.json` for the desktop app), so the Rushes that is
installed can compare the two before an update and name the finished steps the new one would make again. It looks at every
edit that is not finished: one that runs, one that waits for you, one you stopped and one that did only a part.

`steps.json` follows the functions and constants that `inputs` and `key_values` name in the stage's own module, and the
functions these call in other modules. What a function imports inside itself is not seen: raise `version` when such a
change matters.

## The take store: "has another profile of this take made it already?"

Run folders are per profile (`<take>/_rushes/<profile>/`), but some results depend only on the take and the stage's
own key: ingest, analyze and transcribe (`@stage(share=True)`). They keep a copy of what they produced in
`<take>/_rushes/.stages/<stage>/<key>/`. When another profile of the same take misses in its own folder, it looks there
first: a stored result with the same key is copied in, recorded as that stage's under that key (so everything after it
keys exactly as in the first profile) and reported as a cache hit with the note `take store`. Switching from one
profile to another never re-runs a 13-minute analyze unless a key it reads changed. Files are copied, never linked
(some writers truncate in place); the three newest keys per stage are kept. The store sits in the take whatever
`--out` says, under a dot name no profile can take (the GUI never lists it). A save copies into a private temporary
folder under a per-stage lock and renames it into place, so two profiles saving one key at once both succeed; the
manifest records each file's size and SHA-256, and a stored file that no longer matches is a miss. Delete `_rushes/`
to clear it.

## Earlier results: "did this run make it before?"

`state.json` holds one result per stage. Before a stage writes over its result, that result is copied to
`<run>/.stages/<stage>/<key>/` in the format of the take store. When you undo an edit, every key is the earlier one
again. The next run finds the copies, checks each file against its SHA-256 and puts them back before it chooses a device
or a model. So an undo runs no stage, and neither does a redo. A copy that is gone or damaged only means that its stage
runs, with the same result.

One run folder keeps up to 20 GB of earlier results, and the ones used longest ago go first. `RUSHES_UNDO_CACHE_GB` sets
another limit and `0` keeps nothing. Nothing is copied when less than 5 GB would stay free on the disk. Drafts keep
nothing. You can delete `<run>/.stages/` at any time: it holds no decision, only results.

## Running at once without confusing the cache

Stages run concurrently (ADR 0020), so the record of who wrote a file is kept inside each stage's declared footprint
(`outputs` and `writes`): a file a sibling wrote at the same time is never taken for this stage's. A missing
declaration costs a content key for the consumers (slower), never a wrong key; a test checks the declarations against
what the sample run really read and wrote. Every update of `state.json` and of the rush hash memo holds one lock.

## The range cache: "have I already processed these frames?"

Heavy engines (matte, depth, skin, bokeh) work per **piece** of the edit: a stretch of one rush between two cuts. Their
results go in a content-addressed store under `~/.cache/rushes/range/`, keyed by the rush's hash, the source frame
range, the engine fingerprint for the backend class, the resolved parameters and the padding. Each piece is padded by
the engine's `overlap_s` so temporal filters have context, then trimmed back to exactly the piece's frames.

So when you cut one sentence, the stage keys of matte, skin and bokeh change (the EDL changed), the stages run, and
every piece whose source range is unchanged is served from the range cache; only the pieces at the new cut are
computed. The store keeps a small record per entry with its last use and prunes least recently used entries to
`cache.range_max_gb` (20 GB by default; `rushes cache info`, `rushes cache gc`). Results are handed to a run as hard
links, so pruning never pulls a file from under it.

## Working files of a project: what goes by itself, and what stays

Two folders of a project hold files that only a running step needs:

- `work/scratch/`: files a step is just making, named after its process. A run that is stopped leaves them behind. The
  next run removes those whose process is gone before its first step; files of a program that still runs stay.
- `work/ranges/`: the matte and depth ranges the project was handed. The ones each step's last finished run asked for
  stay (`work/ranges/used.json` lists them). Of the others the oldest go at the start of a run, until the folder is
  within `cache.take_ranges_max_gb` (5 GB by default). A range that is wanted again comes from the range cache, or is
  made again.

The log names what goes before it goes. `rushes cache info <take>` shows both folders for every project of a take, and
`rushes cache gc <take>` clears what no project needs any more (`--dry-run` only lists it). Neither touches a project
that is running, a folder no run has worked in, or a file whose name is not one Rushes gives. Before its first step a run also says when it is likely to need more space than the disk has free,
with both numbers.

## Remote workers and the cache

With a remote GPU worker configured, the matte runs there and its result enters the same range cache, keyed with the
worker's backend class and the model chosen for the worker's GPU memory. A process asks each worker for its health
once and keeps the answer (and a worker that did not answer, after the optional wake command) for the rest of the
process, so a run probes and wakes a worker at most once rather than once per key. A long-lived program that uses
Rushes as a library and wants a fresh answer (the worker came back, or was swapped for a bigger GPU) calls
`rushes.engines.remote.reset_clients()`.

## Upgrading invalidates some keys once

A release that changes what a key holds re-runs the affected stages once, then caching works as before. In 0.2 the
key itself changed shape: a disabled engine stage no longer carries an engine fingerprint, and a parameter resolved
from `"auto"` is keyed by the concrete choice (the model name). Together with the new stage code, the first run of a
take made with 0.1 re-runs every stage once.

## When to bypass it

`--force` ignores both stage keys for the selected stages; `--only`, `--from` and `--to` pick stages. Deleting
`_rushes/<profile>/` starts the take from scratch; the range cache survives that and still serves the heavy pieces.
