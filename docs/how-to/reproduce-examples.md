# Reproduce and compare an example

**Open the example** in the studio downloads a 33-second excerpt from a
[NASA interview](../../examples/example-interview/MANIFEST.md) about Venus and Jupiter. The recording includes
the pauses and filler words you can hear before editing. NASA does not endorse Rushes.
The [download record](../../examples/example-interview/media.toml) pins the byte count and SHA-256.

List examples without using the network, then explicitly fetch one:

```bash
rushes examples list
rushes examples fetch example-interview
```

`fetch` is the only examples command that opens a network connection. It tries the official public HTTPS URL, then an
optional mirror, streams to `<name>.part`, verifies both pins, and atomically renames the file into the Rushes user
cache. It never writes media under the repository and never reads credentials. The command prints the cached path.

For examples that include an `expected` folder, you can compare a run with the recorded results.
The studio interview ships with the download record only.

```bash
rushes examples check <slug> <run>
rushes examples check <slug> <run> --json
```

The table reports `match`, `close`, or `differs`. Cut boundaries may move by two frames, every QA gate must pass,
and integrated loudness may differ by 0.5 LU. Deterministic decision ids must be equal. Titles and chapter names
from an optional model tier are reported but never fail the comparison.

Rushes compares words in order, ignoring case and keeping letters and accents from every script. The longest
sequence shared in order must cover at least 98% of the longer list. For each matched word with recorded times,
both the start and the end must be within 80 ms. Changes within these limits count as `close`. A missing time in
the run counts as `differs`. Older examples without times still compare by text. If neither file has
recognizable words, only two empty lists match.

If the words differ, check the run's `work/words_out.json`. The JSON result shows how many words matched in
order (`matched`), how many had times to compare (`timed`), and the largest shift (`max_drift_ms`, or `null`
when no times were compared). When a run belongs to a known example, `rushes doctor <run>` prints the check command.

## Edit a NASA interview

The [README loops](../assets/readme/MANIFEST.md) show a NASA interview. Here you can run Rushes on one answer from
it. The speaker explains temperature anomalies.
The recording includes fillers, false starts, pauses and quiet audio. A 30-second animated map shows the data.

Rushes made the edit below in one run with an earlier version of
[`examples/profiles/nasa-interview.toml`](../../examples/profiles/nasa-interview.toml). Today's version of that
taste draws no cards, so a new run has no link card and its numbers can differ from the table.

| | Original | Rushes |
|---|---|---|
| Length | 52.3 s | 46.1 s (10 cuts: pauses, fillers and a false start) |
| Loudness | -27.6 LUFS integrated | -14.0 LUFS, true peak -2.8 dBTP |
| Picture | as shot | background blur from a subject matte, slow push-ins, burned-in captions |
| B-roll | separate file | the map cut in when the speaker says "temperature anomalies", speaker in a corner card, a link card for the data source |

Footage: [NASA SVS 14553](https://svs.gsfc.nasa.gov/14553/) (the interview, 129.45-181.75 s) and
[NASA SVS 5207](https://svs.gsfc.nasa.gov/5207/) (the map), NASA Goddard Space Flight Center / Scientific
Visualization Studio, public domain (US government work). Robert B. Schmunk (NASA/GSFC GISS) provided the GISTEMP
map data. No NASA logo is shown or added, and NASA does not endorse Rushes.

SHA-256 of the two source files, before trimming or scaling

```text
035a49b9893665a3eb41139e03b67271a0afd2ae1c6116f67abb57d9d41d42db  Gavin_SVS_Final_Questions_2.mp4
888c5d450880de8fd0831a5809ce1c693108347ea0d98a3dde240a7de922a42e  2023GISTEMP_Map_HD.mp4
```

Re-make it from a checkout of this repository. `ffmpeg` range-seeks into NASA's file, so you download about the 52
seconds you need rather than the whole 5.9 GB interview. The taste uses word-level cuts, the filler aligner and the
subject matte, so install those extras and their models first (on a GPU with 10 GB or more, fetch the matte model
`rushes doctor` names instead of `birefnet-general-lite`):

```bash
pipx install --force "rushes[asr,align,face,serve,matte]"   # name every extra you use
rushes models fetch --core
rushes models fetch birefnet-general-lite
SVS=https://svs.gsfc.nasa.gov/vis
mkdir -p take
ffmpeg -y -ss 129.45 -to 181.75 -i "$SVS/a010000/a014500/a014553/Gavin_SVS_Final_Questions_2.mp4" \
  -vf scale=1920:1080 -c:v libx264 -crf 16 -c:a aac -b:a 256k take/cam.mp4
curl --fail --location -o take/screen-gistemp.mp4 "$SVS/a000000/a005200/a005207/2023GISTEMP_Map_HD.mp4"
rushes run ./take --taste nasa-interview --taste-path examples/profiles
rushes showcase ./take/_rushes/nasa-interview      # 60-90 s layer-by-layer reel of what each stage did
```

To compare the recording and your edit with a sliding divider, use
[`scripts/make_readme_demo.py`](../../scripts/make_readme_demo.py).

## Build the layer reel

After QA passes, build the deterministic 60-90 second progression:

```bash
rushes showcase <run>
rushes showcase <run> --length 75 --layers raw,cuts,audio,captions,final --out reel.mp4
```

Rushes selects high-change 3-8 second windows from the EDL, captions, moves, overlays, B-roll and sound decisions. It
starts with raw footage, then shows cuts, mastered audio, captions, moves, the combined matte/bokeh/camera-overlay layer,
the combined graphics/B-roll layer, soundscape and the final video. It skips layers your taste switched off. Combined
labels are intentional: those stages cannot always be demonstrated independently from their shared output.

Each clip is content-addressed in the same user range-cache area used by heavy stages. Repeating the command is a
cache hit. The reel gets small labels and short crossfades, and `showcase.json` beside it records every layer, label,
window and cache result. A missing or failed `out/qa.json` refuses the command before it writes output.

See [the source-record template](../templates/SOURCE.md) when registering another example.
