# scan

**Layer:** safety

## What it does

Looks for secrets and personal data in what the edit keeps, before any picture work is done. It checks the kept transcript for API keys, tokens, private keys, spoken passwords, e-mail addresses, phone numbers and card numbers, plus any words you add. It can also OCR kept frames to catch a key or address shown on screen. What happens on a transcript hit is a profile choice: fail, warn, or cut the sentence. A hit found on screen is blurred in the render instead of failing the run (`scan.redact`), and you can add your own blur boxes in `edits.json`.

## Status

**Simple.** Built-in regular expressions, gitleaks when it is installed, and optional RapidOCR on kept frames. Microsoft Presidio for named-entity personal data (names, addresses) is on the roadmap. OCR reads each kept piece's first and last frame, a frame every `scan.ocr_step` seconds (3 by default), and a frame after every picture change (a scroll, pan, zoom or cut-away, found by ffmpeg's scene score on a small proxy, at most one a second). A hit is blurred from the sample before it to the sample after it, so text that appears or goes away between two samples is still covered; the cost is some extra blur around it. Text that is on screen for less than a step, away from a piece edge, with no picture change near it (a tooltip that fades in and out) can still be missed: lower `scan.ocr_step` for takes where that matters (1 s triples the OCR time). All samples of a rush are decoded in one ffmpeg pass (a `select` filter keeps just the sampled frames), each the very frame a seek to it would read. Each OCR line is checked on its own; a line is read together with the next only when the text wraps onto it (the next line starts just below and overlaps it), so a key or number split by a wrap is found and blurred over both lines, while two cells side by side in a table (a row ID beside a date) are never read as one phone number.

## Why this tool

- **Built-in patterns** cover common token formats and are always available. Card numbers are Luhn-checked to avoid false hits.
- **gitleaks** (MIT) adds a large maintained rule set, run on the text through standard input.
- **RapidOCR** (Apache-2.0, ONNX) reads on-screen text without a cloud service.

Alternatives:

| Tool | Licence | Note |
|---|---|---|
| Presidio analyzer | MIT | Roadmap: PII entities in transcript and OCR text. |
| Tesseract | Apache-2.0 | OCR. This stage does not use it. |
| TruffleHog | AGPL-3.0 | Not used: AGPL, and it verifies secrets over the network. |

## Profile keys it reads

The whole `[scan]` section.

| Key | Default | Meaning |
|---|---|---|
| `scan.enabled` | `true` | Scan the kept transcript before any picture work. |
| `scan.secrets` | `true` | API keys, tokens, private keys, passwords (built-in patterns, plus gitleaks when installed). |
| `scan.pii` | `true` | E-mail addresses, phone numbers, card numbers. |
| `scan.words` | `[]` | Extra words or phrases that must not be published (regexes, case-insensitive). |
| `scan.ocr` | `false` | Also OCR kept frames of every picture rush: the main rush and, when the take has one, the camera (needs `pip install "rushes[ocr]"`). Each rush adds one OCR pass, so a take with a camera takes about twice as long to scan. |
| `scan.ocr_step` | `3.0` | Seconds between OCR samples of a kept piece (0.25 to 10). The first and last frame and every picture change are read as well. Lower is safer and slower. |
| `scan.ocr_scene` | `0.04` | ffmpeg scene score (0 to 1) that adds an OCR sample after a picture change; `0` turns change samples off. |
| `scan.redact` | `true` | An on-screen hit (OCR) is blurred in the render and listed in `qa.json` (masked) instead of failing the run. With `false` an OCR hit fails the run like a transcript hit. |
| `scan.redact_pad` | `0.01` | Margin added around a blurred OCR hit, as a share of the frame. |
| `scan.on_hit` | `"fail"` | `fail` stops the run before render. `warn` reports and continues. `cut` drops the sentence, rebuilds the EDL and continues. |

## Inputs and outputs

- Input: `work/edl.json`, `work/sentences.json`, `work/ingest.json` (OCR samples each picture rush at its own picture offset), `edits.json`.
- `work/scan.json`: `{enabled, policy, hits, review}`. Each hit has a kind (`secret`, `pii`, `word`), the rule name, the matched text, and the sentence id or source time.
- With `on_hit = "cut"` the stage rewrites `work/edl.json` without the hit sentences. It checks every sentence of the transcript, not only the kept ones, and records the dropped ones in `work/scan.json` (`dropped_sentences`, with the `transcript_digest` they belong to). The cut applies them after every `keep` in `edits.json`, so a keep cannot bring a sentence with a secret back, and a cut re-run leaves it out too.
- `work/scan.json` `prohibited`: the source spans `[t0, t1, why]` no output may read (`scan` for a dropped sentence, `redact` for a redaction box).
- `work/redact.json`: `{boxes: [{rush, t0, t1, x, y, w, h, origin}]}`. Boxes are normalised to the source frame; `t0`/`t1` are **output** seconds (source time mapped through the EDL, so a hit that spans a cut becomes one box per kept piece). `origin` is `ocr` or `edits`. `rush` is the member the box blurs: `main`, or `cam` (blurred in the picture-in-picture). OCR boxes are padded by `scan.redact_pad`; boxes from `edits.json` are used as given.
- `work/scan.json` also has `redacted`: the blurred hits with their rule and a masked match (the fixed placeholder `[masked]`: neither text nor length); the secret text is not written for them. `qa` lists them under `info.redactions`.
- `work/scan.json` `coverage`: `{transcript: "complete", ocr: {<rush>: "off" | "sampled" | "failed"}}`. `failed` means OCR was on but no engine is installed: that rush was not checked, which is never the same as "nothing found".
- `work/scan_frames/` holds the frames used for OCR (`cam-` in front for the camera rush).
  The same pass also saves area-scaled framing proxies for main samples. The `main.json` index lets screen framing reuse the main recording's samples by presentation time.
  It stores line boxes and text, omitting the text for any frame with a privacy hit. Treat this folder as sensitive.

`qa` fails the `scan_clean` gate when `review` is not empty. Matched secrets are written to `work/scan.json`, so treat the work folder as sensitive.

## Manual redaction boxes

Add `redact` to `edits.json` (source seconds, normalised box). `rush` names the member (`main`, `cam`, or the rush's file name); a name that is not a picture rush of the take fails the scan rather than leaving the box out. They are blurred even when OCR is off, and are used as given (no pad):

```json
{"redact": [{"rush": "main", "t0": 12.0, "t1": 15.5, "x": 0.1, "y": 0.2, "w": 0.3, "h": 0.05}]}
```

`primary` is an old name for `main`. v1 and v2 edits files both load.

### Painting out a passing element (`patch`)

A box with `"patch": true` is for something that crosses the screen for a moment, such as a tooltip, a notification or a cursor: the box is painted from a clean frame of the same spot instead of being blurred. The scan looks at source frames 0.25 s apart, up to 10 s before `t0` or after `t1` (nearest first, before on a tie). It takes the first one where, against the first, middle and last frame of the span, the box has changed (the element is gone) and the ring around the box has not. The still is written to `work/patches/` and laid over the box for the whole window. The box in `work/redact.json` gets `patch: {file, src_t, reason}`.

The patch is refused, and the box is blurred as before, when the surroundings moved (the page scrolled, or the camera or window moved), or when no frame in reach shows the spot clean. The reason goes into the log and into `patch_refused` on the box. A refused patch never leaves a seam. A patch is a still, so it only suits a static background: check the result by eye.

The render blurs each box per window (see [render](render.md)): the region is shrunk 24 times, scaled back up and Gaussian-blurred, on the source picture before the picture plan and the fit (so pad, crop and the blurred-fill background all carry it), and so before graphics and captions: captions stay the last burned layer. Shorts apply the same boxes on their own frames, before their captions. Redaction boxes are not entries in the overlay manifest: captions may sit over a blurred region.

Limits: on-screen redaction needs `scan.ocr = true`; a secret spoken in the transcript is not blurrable and still follows `scan.on_hit`. A secret split over two OCR lines is blurred over both; when the OCR engine gives no place for a line, the hit has no box and still fails. The blur box is the text's place on the sampled frame: text that moves or scrolls (a terminal scrolling, a window being dragged) can leave the box between samples and stay sharp, so check such takes by eye or add manual boxes.

## GPU and hardware

OCR runs on the default ONNX Runtime provider. The hardware table lists ONNX backends for this stage (cuda, rocm, directml, metal, openvino, cpu), but the stage does not select among them yet.

## How to drive it

```
rushes run <take> --profile talking-head --only scan
rushes run <take> --profile talking-head --set scan.on_hit=cut --only cut scan
rushes run <take> --profile screen-tutorial --set scan.ocr=true --only scan
rushes run <take> --profile talking-head --set 'scan.words=["project falcon"]' --only scan
```

When the stage fails, the log names each hit's rule, time and sentence id (`work/scan.json` has the text). Add the id to `edits.json` in the take folder, then re-run:

```json
{"cut": [27]}
```

`cut` runs again because its cache key includes `edits.json`, then `scan` checks the new edit.

## How to update the tool

Registry ids: `gitleaks`, `rapidocr`, `microsoft-presidio` (roadmap).

```
rushes deps check gitleaks rapidocr
rushes deps bump gitleaks
```
