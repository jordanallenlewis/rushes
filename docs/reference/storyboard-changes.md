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
| `large_words` | `part`, `word`, and `text`, `size`, `x` with `y`, `later`, or `to`: `off`, `auto` | Changes the words shown large that contain `word`: retypes them, makes them larger or smaller (0.4 to 2), puts their middle somewhere else (0 to 1), or shows them later (up to 5 seconds; a minus sign shows them earlier). `off` shows captions instead, `auto` goes back to the proposal. Only in a style with `graphics.type.where`. |
| `picture` | `part`, `file`; optional `word`, `from`, `seconds`, `which`, `also` | Shows a file over the voice, in place of every picture that was there. `file` is a name from `pictures` in the view, `word` is where it starts, `from` the second of the clip. With `also: true` the others stay. With `which` it changes one picture of the part (1 is the first): another `file`, another `word`, more or fewer `seconds`; what you leave out stays as it is. |
| `no_picture` | `part`; optional `which` | Shows what was filmed. With `which` only that picture goes. |
| `numbers` | `part`, and `data`, or `file` and `text`; optional `word`, `until` | Draws a chart or a map from a table over the part, or from `word` to `until`. `data` is the document, `text` a request in words that writes it: [data pictures](../stages/data-pictures.md). |
| `no_numbers` | `part` | Takes it away. |
| `proposed_picture` | `part` | Goes back to the picture Rushes proposed. |
| `take_offer` | `offer`; `part` for an offer without one | Shows a picture from `offers` in the view on its part. |
| `leave_offer` | `offer` | Leaves it out. It is not offered again. |
| `title` | `text` | Sets the title. |
| `brief` | `text` | Says what the video is for. Make the storyboard again to use it. |
| `music` | `to`: `none`, `calm`, `warm`, `upbeat`, `focus`, `auto` | Chooses the music. |
| `place` | `to`: `up`, `down`, `auto` | Makes the sound of the place louder or quieter. |
| `answer` | `question`, and `option` or `text` | Answers an open question. The option `you_decide` leaves it to Rushes. |
| `decide_rest` | | Leaves every open question to Rushes. |
| `use_newest` | | Goes on with the newest storyboard. |

A word that is said more than once in a part has to be given with the words next to it.

`rushes storyboard view` also says where each picture lands, how long it shows and how much of the clip does not fit. A
picture less than a second away from the next one runs up to it, whatever `seconds` says; where its file is too short, the
next one starts earlier. The `note` of each picture that changed says so. Its
`notices` say when the style changed after the storyboard was made, when the video cannot start or end well at the chosen
place (with the nearest line that can), and where somebody speaks but the words were not understood.

`offers` lists pictures the storyboard could show and does not: those of the style that were added or changed after it was
made (`of: style`), and new files in the footage folder (`of: folder`). `part` is where the words of the picture are said; a
new file whose name nobody says has none. An approved storyboard stays as it is until you take an offer and approve it again.

```sh
rushes storyboard edit harbour --do '[
  {"do": "picture", "part": 3, "which": 2, "file": "map.png"},
  {"do": "take_offer", "offer": "1f0c9a2b"}
]'
```
