# Hide what must not be seen or heard

Before it works on the picture, Rushes looks for passwords, keys and personal data in the words you keep. It can also
read the screen and blur what it finds. It misses things, so watch the video yourself before you publish it.

## Know what is looked for

The check of the spoken words is on in every profile:

```bash
rushes run my-take --profile talking-head --to scan
```

```text
scan: 0 hit(s), policy fail, 0 redaction box(es)
```

| Looked for | Examples |
|---|---|
| Secrets | access keys and tokens of common services, private keys, "my password is ..." |
| Personal data | e-mail addresses, phone numbers of ten digits, with or without a country code, card numbers |
| Your own words | the list you give, below |

With the free tool `gitleaks` installed, its rules for secrets are used as well.

## Know what it cannot see

- **Names, street addresses and birthdays** are not recognised, and neither is a phone number written in another way.
  Add them as your own words.
- **Words the speech model heard wrong** are checked as they were written, not as they were said.
- **The screen** is not read unless you turn that on.
- **Faces, number plates and pictures** are never looked at.
- **Your recording and the folder `_rushes`** keep everything. The text that was found is in
  `my-take/_rushes/talking-head/work/scan.json`. Do not share that folder.

## Add your own words

```toml
[scan]
words = ["project falcon", "elm street"]
```

Put the lines in [your own profile](first-run-profile.md#make-a-profile), or give them for one run:

```bash
rushes run my-take --profile talking-head --set 'scan.words=["project falcon"]' --to scan
```

Capitals do not matter. Each entry is a search pattern, so `.` stands for any character.

## Decide what happens on a hit

By default the run stops before the picture work and names the sentence:

```text
scan: word raw recording at 3.88s (sentence 1)
The edit may include private information
Check the recording at 0:03 before continuing.
```

Take the sentence out with `edits.json` in the take folder, and run again:

```json
{"schema": "rushes.edits/2", "cut": [1]}
```

Or choose something else:

```toml
[scan]
on_hit = "cut"
```

| `on_hit` | What happens |
|---|---|
| `fail` | The run stops. This is the default. |
| `cut` | The whole sentence is taken out and the run goes on. `keep` in `edits.json` does not bring it back. |
| `warn` | It is written in the log, stays in the video, and the run goes on. |

A single word is never beeped or muted. The sentence goes, or it stays.

## Read the screen as well

This needs an extra:

```bash
pipx install "rushes[ocr]"
rushes run my-take --profile screen-tutorial --set scan.ocr=true --to scan
```

Add the extras you already use to the same brackets, such as `"rushes[asr,align,face,ocr]"`. An existing install needs
`pipx install --force`.

A hit on screen is blurred, and the run goes on. Rushes reads the first and last picture of each piece, one every three
seconds, and one after each change of the picture. Text that shows for less than that can be missed. `ocr_step = 1.0`
under `[scan]` reads three times as often and takes longer. Text that scrolls can leave its blur: check such places by
eye.

At the end, the finished video is read once more, one picture a second. Anything still readable there fails the last
check. If the extra is missing, the scan says "OCR coverage failed" and goes on, but the last check fails.

## Blur a place yourself

This works without the extra. Times are seconds in your recording. The box is measured from the top left corner, as a
share of the picture:

```json
{"schema": "rushes.edits/2",
 "redact": [{"rush": "main", "t0": 4.0, "t1": 6.5, "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.1}]}
```

```text
scan: 0 hit(s), policy fail, 1 redaction box(es)
```

Use `"rush": "cam"` for a separate camera file. The box stays in one place, so make it large enough for what moves. The
blur also covers Shorts. The sound is not changed.

When something was cut by the scan or blurred, Rushes writes no timeline for other editors, because a timeline points at
your untouched recording.

## Where next

- [Bring in your recordings](recordings.md) and [get the words right](words-and-names.md): the check reads those words.
- [Set the cuts and the pauses](cuts-and-pauses.md).
- The stage pages: [scan](../stages/scan.md) and [qa](../stages/qa.md), the last check.
