# Show a source while you talk about it

Name a page or a document in your talk, and Rushes shows it: a tilted card over your blurred picture, with a marker that
runs along the words you say and a line that names the source. This is experimental and off by default.

## Install what it needs

The card itself is drawn by a graphics engine:

```bash
rushes tools install hyperframes
```

With a picture of the page, that is all. To let Rushes open a web page or an HTML file, it also needs a browser:

```bash
pipx install --force --include-deps "rushes[asr,align,face,serve,cards]"
playwright install chromium
```

Name every extra you use: the new list replaces the old one ([extras](install.md#extras)).
The second option there puts the `playwright` command on your path.

## Show a screenshot

This is the simplest way, and it works on every system and without a network. Put the picture next to your profile and
add the source to the profile:

```toml
[cards]
enabled = true
sources = [
  { phrase = "every cut lands on a word boundary", url = "https://example.com/notes", screenshot = "sources/page.png" },
]
```

- `phrase` is what you say, word for word as in the transcript. It decides when the card comes in.
- `url` is needed too. It names the source on the card.
- `screenshot` starts at the folder of the profile file.

Then run it:

```bash
rushes run my-take --profile ./profiles/my-show.toml
```

On a screenshot Rushes cannot read where the words are, so the marker runs along the lower part of the picture.

## Show a saved page or a live one

```toml
[cards]
enabled = true
sources = [
  { phrase = "the field note", url = "https://example.com/notes/field", html = "sources/field.html" },
  { phrase = "the release notes", url = "https://example.com/releases" },
]
```

- With `html`, Rushes opens the saved file. It does not go online.
- With only a `url`, Rushes fetches the page and what that page loads, also from other public addresses.
  That works on Linux only. On other systems the card is left out.
- The words of `phrase` have to be on the page. If they are not, there is no card, because the marker would point at the
  wrong place.

A web address you say in full, one that stands in the transcript as `https://...`, gets a card without an entry.

## Change how long and how it looks

```toml
[cards]
min_s = 3.0
max_s = 6.0
tilt_deg = 4.5
accent = "#e7c85b"
```

A card stays inside the sentence that names the source. If that sentence is shorter than `min_s`, there is no card.
`min_s` and `max_s` can be 3 to 6 seconds, the tilt 3 to 6 degrees. `accent` is the colour of the marker. Captions stay
where they are: the card makes room for them.

## Leave one card out

Take the id from the review list (`card:...`) and reject it, as with [one zoom](zooms.md#take-back-one-move).

## When no card appears

`work/cards.json` in the run folder lists every card that was left out, with its `reason`. Missing programs are in the
log too.

| You see | What to do |
|---|---|
| `graphics engine unavailable` | `rushes tools install hyperframes` |
| `Playwright is not installed` | Install the browser as above, or use a screenshot. If no other card is left, the run stops here. |
| `shorter than cards.min_s` | Say a longer sentence there, or name the source in the next one. |
| `the trigger phrase was not found in the captured page text` | Choose a phrase that is on the page. |
| `no source trigger placed a card` | The phrase is not in the edit. Compare it with the transcript. |

## Where next

- [Source cards](../stages/cards.md): limits, safety and files.
- [Lay footage over the talk](broll-interview.md) with your own clips.
- [Add cards with text](graphics.md): titles, lists and names.
