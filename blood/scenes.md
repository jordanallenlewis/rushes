# Drawn scenes, storyboards and reference pictures on interface 27

Linux, CPython 3.12, Blood 0.0.28, CPU only. Times are median process milliseconds over five warm calls on
a shared machine. The library columns include preparation, the call and reconstruction. The original Python
measurements were taken separately. These are timings of the requested decisions, with no encoding.

## N. Tableau

The paper scenes in `tests/test_scenes_tableau.py` supply resolved words, timings and the actual cutouts
from `tests/scene_pictures.py`. The trials use the first camera plan, 30 fps, 640 × 360 or 360 × 640,
and measured font boxes. The coffee scene has 305 things, the tree 232 and the cake 243. The four crowd
silhouettes have reaches from 0.608 to 0.614. These are much cheaper searches than with the fixed extents
in the initial profile. Every saved path, word, move and fact matched the original run.

| Scene | Original Director.run | Python | Blood | Search in Python | Search through Blood |
| --- | ---: | ---: | ---: | ---: | ---: |
| Coffee, landscape | 107.63 | 23.39 | 13.14 | 14.79 | 4.48 |
| Coffee, portrait | 56.05 | 13.69 | 12.20 | 5.48 | 3.28 |
| Tree, landscape | 129.80 | 29.46 | 11.35 | 24.15 | 5.91 |
| Tree, portrait | 41.03 | 7.38 | 7.23 | 1.90 | 2.20 |
| Cake, landscape | 88.43 | 14.64 | 8.81 | 9.30 | 2.92 |
| Cake, portrait | 195.80 | 24.61 | 9.53 | 18.30 | 3.79 |

The six search medians sum to 73.93 and 22.57 ms. The shortest search loses 0.30 ms to the call.
Python scores just the sampled crowd positions. It samples the camera once and retries blocked flights
together, reusing half-frame times, growth and visible words. Blood tests each path until the first collision.
The adapter peeks at PCG64 draws without changing the streams. Blood consumes the 32-bit halves for bounded
crown choices in order, including rejections. Only retry counts cross back. Python draws the winner, preserving
NumPy scalar types. After 160 failures a heap can lose an item. A counted flight keeps the last alternative.

The limits include 4,096 flights, 200,000 half-frame samples, four million word and sample pairs and
100 million clock and visibility steps. A near tangency that could depend on vector powers or the system
hypotenuse goes to Python. Exact axial contact with fixed size is clear. The independent checker sees
the actual silhouettes and never selects the library.

`tests/test_native_tableau.py` compares all 900 seeded scenes, including 600 with a search, against the
original one-flight rule and checks the random streams. A separate replay matched 500 crowd placements.
Temporarily switching to side entry after 2 trials instead of 40 failed the comparison in
`test_whole_flight_search`. The launch x changed from −686.29 to 268.85. The rule was restored and rebuilt.

## Y. Storyboards

One talking shot in both reads, no model or improvement, 100 or 300 sentences at 0.36 s per word
and 0.60 s between sentences, drawn from the workshop and coffee test vocabulary. The tests use
the offline profile. The two runs have 1,510 and 4,530 words, and 190 and 570 units.

| Phase | Short Python | Short Blood | Long Python | Long Blood |
| --- | ---: | ---: | ---: | ---: |
| English trims | 12.20 | 1.89 | 28.01 | 4.53 |
| Units including trims | 18.45 | 8.86 | 42.21 | 23.50 |
| Maker.make | 93.19 | 99.49 | 498.66 | 414.37 |

The original maker took 140.79 and 615.00 ms. Its calls include file writes and the unchanged
`edits.words_of` pass. They vary enough that the short run shows a loss even though its trim
call is faster. An earlier run of the maker took 87.46 and 351.76 ms with Python and 61.84 and
327.49 ms with Blood. The numbers for trims and units are from separate trials. The decision to
use `trim_candidates` is based on the trim pass itself.

Python reuses the forward sums for clause lengths, computes suffixes in the original order only for
plausible breaks and caches word normalization per recording. Splitting went from 11.72 and 24.98 ms
to 1.83 and 4.43 ms. Python alone is sufficient there. The proposal asks for one existing trim batch per
eligible recording. It still checks words under fillers. No number from that call supplies a rounded time.
The preview cache lives for one read. A first picture can fill in shot numbers on existing speech units.
New cut points require new units. Changes to the pictures, library, profile or plan invalidate the layout.
Layouts with inserts are rebuilt for the clip counter. Suggestions and styling run on independent documents.

The 610 seeded boards in `tests/test_native_storyboard.py` compare types, printed text and UTF-8 JSON.
A separate replay also matched every unit against the original Python. Recorded maker outputs matched
with elapsed time held fixed. The reuse tests change shots, words, profile and plan separately.

## J. Reference pictures

Each run uses 120 one-second RGB samples with seed 27. The noise samples have independent uniform
channels. In the mixed set every third frame is paper with a stripe, and all have black bars at the
top and bottom. The full `read._frame` timings include resizing, border and split tests and the report.

| Pictures | Original | Python | With Blood colours |
| --- | ---: | ---: | ---: |
| 160 × 90 noise | 188.61 | 11.41 | 9.30 |
| 160 × 90 mixed | 188.16 | 14.57 | 9.83 |
| 427 × 240 mixed | 1296.36 | 49.36 | 43.46 |

Python takes the minimum and maximum at each pixel once for both edges. Histograms give exact edge
medians, including half levels. OpenCV counts the inside pixels with inclusive integer bounds. The split
test converts to grey once and only tests the tips of the winning line. Keep these in Python. On the
larger mixed batch the trial inside count took 9.63 ms in Blood and 4.68 ms in OpenCV. The two split
scans took 4.37 and 11.14 ms in Blood against 4.10 and 4.13 ms in NumPy. Both trials were removed.

OpenCV writes the common 96 × 54 previews directly into one array. Over seven warm calls on the
mixed batches the colour decision alone took 5.84 and 5.64 ms in Python, 1.22 and 1.21 ms through the
adapter. Even with a separate copy to stack the previews, the call took 1.41 and 1.38 ms against
5.73 and 5.69 ms. Both sides visit bins in RGB order. Only the winning bin and its 26 neighbours
can contribute pixels. Blood returns twice each median and Python divides by two to recover the
original plain floats.

`tests/test_native_reference.py` checks 510 seeded portrait and landscape batches against the original
border and colour rules, including ties, half levels, and 3,214 versus 3,215 matching pixels.
The reports agree in type and JSON bytes. A separate replay matched the original split decisions too.
The finished-video comparison runs with a trap on library loading.

## Checks

The build passed 154 kernel tests and eight screen engine tests. The targeted Python run passed 116
tests on one CPU, including the encoded border and split fixtures. On this machine FFmpeg initially
failed to open three fixture encoders with the memory limit and all CPUs visible. Restricting CPU
affinity kept the same limit and all three fixtures passed. No Blood compiler or library defect was
observed.
