# Changes of a storyboard

`rushes storyboard edit <take> --do '<JSON>'` changes a storyboard, and so does the agent tool `rushes_storyboard_edit`.
`--do` takes a list of 1 to 40 changes, also for a single one. All of it is carried out or none of it, and one undo (`rushes edits undo <take>`) takes it back.

```sh
rushes storyboard view harbour
rushes storyboard edit harbour --do '[
  {"do": "leave_out", "part": 2},
  {"do": "end_at", "part": 3, "word": "the wall"},
  {"do": "picture", "part": 4, "file": "low-water.mp4", "word": "tide"}
]'
```

`part` is the number of a part as `rushes storyboard view` shows it before the call, or its id. A part that was left out
has only an id.

| `do` | Needs | What it does |
| --- | --- | --- |
| `leave_out` | `part` | Takes the part out of the video. |
| `bring_back` | `part` | Puts a part back that was left out. |
| `move` | `part`, and `after` or `before` another part, or `to`: `first`, `last` | Moves the part. |
| `start_at` | `part`, `word` | The part starts with this word or phrase. |
| `end_at` | `part`, `word` | The part ends with this word or phrase. |
| `whole` | `part` | Undoes `start_at` and `end_at`. |
| `camera` | `part`, `to`: `push-in`, `still`, `auto` | Moves in, holds still, or leaves it to the storyboard. |
| `large_words` | `part`, `word`, and `text`, `size`, `x` with `y`, `later`, or `to`: `off`, `auto` | Changes the words shown large that contain `word`: retypes them, makes them larger or smaller (0.4 to 2), puts their middle somewhere else (0 to 1), or shows them later (up to 5 seconds; a minus sign shows them earlier). `off` shows captions instead, `auto` goes back to the proposal. Only in a taste with `graphics.type.where`. |
| `picture` | `part`, `file`; optional `word`, `from`, `seconds`, `speaker`, `which`, `also` | Shows a file over the voice, in place of every picture that was there. `file` is a name from `pictures` in the view, `word` is where it starts, `from` the second of the clip (without it the part that fits the words). `speaker: false` hides the speaker while it shows, `true` keeps them over it. With `also: true` the others stay. With `which` it changes one picture of the part (1 is the first): another `file`, another `word`, more or fewer `seconds`; what you leave out stays as it is. |
| `no_picture` | `part`; optional `which` | Shows what was filmed. With `which` only that picture goes. |
| `numbers` | `part`, and `data`, or `file` and `text`; optional `word`, `until` | Draws a chart or a map from a table over the part, or from `word` to `until`. `data` is the document, `text` a request in words that writes it: [data pictures](../stages/data-pictures.md). |
| `no_numbers` | `part` | Takes it away. |
| `proposed_picture` | `part` | Goes back to the picture Rushes proposed. |
| `page` | `part`, and `address`, `page` or `file`; optional `line`, `area`, `look`, `word`, `seconds`, `which`, `also` | Shows a web page over the voice, moves to a place on it and marks a line. See [below](#show-a-page). |
| `take_offer` | `offer`; `part` for an offer without one | Shows a picture from `offers` in the view on its part. |
| `leave_offer` | `offer` | Leaves it out. It is not offered again. |
| `title` | `text` | Sets the title. |
| `brief` | `text` | Says what the video is for. Make the storyboard again to use it. |
| `music` | `to`: `none`, `calm`, `warm`, `upbeat`, `focus`, `auto` | Chooses the music. |
| `place` | `to`: `up`, `down`, `auto` | Makes the sound of the place louder or quieter. |
| `answer` | `question`, and `option` or `text` | Answers an open question. The option `you_decide` leaves it to Rushes. |
| `decide_rest` | | Leaves every open question to Rushes. |
| `use_newest` | | Goes on with the newest storyboard. |

When a part gets shorter or longer, or a picture beside a clip changes, the clip shows the years that fit the words again. One
whose `from` you gave stays, unless that was the second the words had chosen, or 0 where they choose none. This is worked out
anew each time, also after you undo an older change or go on with a newer storyboard, and it never counts as pictures you
chose.
A clip you add before its years are known starts at 0 and does not move by itself when they are known: give `from`, or remove
it and add it again once its years are known (`years` in the view). Only the storyboard page and `rushes storyboard make`
read the years in a picture.

A word that is said more than once in a part has to be given with the words next to it.

`rushes storyboard view` also says where each picture lands, how long it shows, how much of the clip does not fit, the
first and the last second of the clip that shows (`from`, `to`), the `years` there when the clip runs through some, and
whether the `speaker` stays over it. A
picture less than a second away from the next one runs up to it, whatever `seconds` says; where its file is too short, the
next one starts earlier. The `note` of each picture that changed says so. Its
`notices` say when the taste changed after the storyboard was made, when the video cannot start or end well at the chosen
place (with the nearest line that can), and where somebody speaks but the words were not understood.

`offers` lists pictures the storyboard could show and does not: those of the taste that were added or changed after it was
made (`of: style`), and new files in the footage folder (`of: folder`). `part` is where the words of the picture are said; a
new file whose name nobody says has none. A picture you took off a part, or put another one in the place of, is not offered
there again. An approved storyboard stays as it is until you take an offer and approve it again.

```sh
rushes storyboard edit harbour --do '[
  {"do": "picture", "part": 3, "which": 2, "file": "map.png"},
  {"do": "take_offer", "offer": "1f0c9a2b"}
]'
```

## Show a page

```sh
rushes storyboard page harbour --address https://example.org/tides --look light
rushes storyboard edit harbour --do '[
  {"do": "page", "part": 3, "address": "https://example.org/tides", "look": "light",
   "line": "Low water is at half past four", "word": "low water"}
]'
```

The first command opens the page and prints its lines, so you can choose one. The agent tool is `rushes_storyboard_page`. The
second shows it: `address` is opened if it was not opened today, `page` is the id the first command printed, and `file` is a
screenshot of your own in the project folder (with `address`, if you want it kept; one that is refused is left out, and the answer says so). `line` is a part of the words of one line; it
is marked. `area` is the part to show as x, y, width and height, in the pixels `--json` gives the lines in; without it the part
around the line shows. `look` is `dark` or `light`. The rest is as for `picture`.

`offers` in the view also lists pages (`of: page`): places where a name is said whose address the taste or the project
knows. `heard: true` means that the address itself was only heard and may be spelled another way. `take_offer` opens the page
and shows it, from the word where the name was found; add `line` to mark one.

With `--json` the first command also says `notices` (how many cookie notices were taken off), `notice_left` (one may still be in the
picture), `cut_off` (the page is longer than 12,000 pixels or scrolls inside a box of its own, and its end is missing) and `note` (what became of a refused address).

The picture goes to `pages/` in the project, beside it a `.json` with the address and the day. Addresses with a sign-in or a
key, private addresses and the local network are refused. The limits are those of [source cards](../stages/cards.md#network-capture-and-containment).
Opening an address needs Linux and `pip install 'rushes[cards]' && playwright install chromium`; a screenshot works everywhere.

## Choose a plugin for a part

`rushes storyboard view` gives the plugin ID and version, what it adds for the viewer and an alternative.
A person can make a `plugin` change at the terminal or in the studio. For example, to accept
the title offered for part 1 and keep the recording if it cannot be drawn, use

```sh
rushes storyboard edit harbour --do '[{"do":"plugin","part":1,"id":"graphics/cinetic","to":"use","fallback":"recording"}]'
```

For a [3D orbit or three layers](../how-to/plugins.md#choose-what-helps-on-one-part), use `graphics/bloodshot`
and the part number that offers it. The default fallback is `stop`. Install the offered version first.
Approval is a separate step.
Set `to` to `scene` to decline on this part, `video` to decline throughout this edit or
`always` to hide the plugin on this computer. Use `undo` to clear the choice for a part.
Ordinary history undo and redo also work. Reset suggestions in Settings → Plugins.
