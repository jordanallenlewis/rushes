# Recordings for comparing two versions: provenance and licence

`scripts/taste_bench.py` ([guide](../../docs/how-to/taste-bench.md)) lets two versions of Rushes work on the same ten
recordings of five kinds. **No footage is in this folder.** Six recordings are drawn by a script; four are cut from
public-domain footage that is fetched once and checked against its checksum (`recordings.toml`).

| Recording | Kind | Source | Licence |
|---|---|---|---|
| `interview-adapter` | interview | NASA image library, https://images.nasa.gov/details/MSFC_SLS_07172020_LVSA_Rollout_Keith_Higginbotham, 0 to 45.6 s and 62.8 to 87.4 s | public domain |
| `interview-welding` | interview | NASA image library, https://images.nasa.gov/details/MSFC_SLS_07172020_Jennifer_Takeshita_TBE_LVSA_Rollout, 0 to 20.4 s and 45.2 to 78.2 s | public domain |
| `talk-globe` | talk | NASA image library, https://images.nasa.gov/details/jsc2024m000115-STEMonstrations_Momentum_and_Impulse_social, 111.4 to 193.4 s | public domain |
| `vlog-washcloth` | vlog | NASA image library, https://images.nasa.gov/details/jsc2023m000117-STEMonstrations_Properties_of_Water_social, 185.6 to 257.2 s | public domain |
| `talk-bridge` | talk | drawn by `scripts/taste/made.py` | CC0-1.0 |
| `vlog-lighthouse` | vlog | drawn by `scripts/taste/made.py` | CC0-1.0 |
| `screen-sheet` | screen recording | drawn by `scripts/taste/made.py` | CC0-1.0 |
| `screen-slow-page` | screen recording | drawn by `scripts/taste/made.py` | CC0-1.0 |
| `product-lamp` | product | drawn by `scripts/taste/made.py` | CC0-1.0 |
| `product-bottle` | product | drawn by `scripts/taste/made.py` | CC0-1.0 |

## The footage

All four films were made and published by NASA. NASA says that its media are generally not subject to copyright in the
United States (https://www.nasa.gov/nasa-brand-center/images-and-media/); people and logos in them may still be protected
when they are used commercially. The speaker of `talk-globe` is an astronaut of the European Space Agency, the one of
`interview-welding` works for a company that builds for NASA. The addresses of two films contain the name of the speaker.
Nothing of the footage is passed on here: everybody who runs the comparison fetches it from NASA, about 240 MB once, and
about 50 MB of parts are kept. The parts are scaled to 1280x720 at 30 frames a second and otherwise
unchanged. The seconds between the parts are left out because a company is named there.

- Credit line for any place where a picture of it is shown: "Footage: NASA (public domain). NASA does not endorse Rushes."
- The people in it are real. The footage is for this comparison only: no picture of them goes into the README, the
  website or a post, and no name of a speaker into a graphic or a page.
- `words/*.json` holds the spoken words with their times: heard with faster-whisper (MIT) and its `small.en` model (MIT),
  corrected by hand against the captions NASA publishes with the footage. Both versions read these words, so that no
  speech model is needed and a difference never comes from another transcript.

## The drawn recordings

Pictures, words and sound are made by the script alone. The sound is shaped noise under the words, no voice of anybody.
Everything told in them is made up. They have what raw footage has: a slow start, false starts, slips and a tangent.

A new recording needs the same: CC0 or public domain, its source here, at most about 100 seconds, no private data.
