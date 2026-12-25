# Changes of a storyboard

`rushes storyboard edit <take> --do '<JSON>'` changes a storyboard, and so does the agent tool `rushes_storyboard_edit`.
`--do` takes a list. All of it is carried out or none of it, and one undo (`rushes edits undo <take>`) takes it back.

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
| `large_words` | `part`, `word`, and `text`, `size`, `x` with `y`, `later`, or `to`: `off`, `auto` | Changes the words shown large that contain `word`: retypes them, makes them larger or smaller (0.4 to 2), puts their middle somewhere else (0 to 1), or shows them later (seconds). `off` shows captions instead, `auto` goes back to the proposal. Only in a style with `graphics.type.where`. |
| `picture` | `part`, `file`; optional `word`, `from`, `seconds` | Shows a file over the voice, in place of what was there. `file` is a name from `pictures` in the view, `word` is where it starts, `from` the second of the clip. |
| `no_picture` | `part` | Shows what was filmed. |
| `proposed_picture` | `part` | Goes back to the picture Rushes proposed. |
| `title` | `text` | Sets the title. |
| `brief` | `text` | Says what the video is for. Make the storyboard again to use it. |
| `music` | `to`: `none`, `calm`, `warm`, `upbeat`, `focus`, `auto` | Chooses the music. |
| `place` | `to`: `up`, `down`, `auto` | Makes the sound of the place louder or quieter. |
| `answer` | `question`, and `option` or `text` | Answers an open question. The option `you_decide` leaves it to Rushes. |
| `decide_rest` | | Leaves every open question to Rushes. |
| `use_newest` | | Goes on with the newest storyboard. |

A word that is said more than once in a part has to be given with the words next to it.

`rushes storyboard view` also says where each picture lands, how long it shows and how much of the clip does not fit. Its
`notices` say when the style changed after the storyboard was made.
