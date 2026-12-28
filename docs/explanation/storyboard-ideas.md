# How a storyboard earns “Ready for you”

Rushes starts with a playable sketch. It tries to tell at least three stories with different points,
openings and orders. A question travels with its answer. The edit must keep protected moments,
respect the requested length and use recorded words. Rushes compares every pair in both orders.
The viewer gets the title, words, timing, pictures described on the board, joins and cards.
With picture sharing enabled, a visual model can also compare changed stills. The viewer gets no
brief, reasons, revision names or earlier votes. The story with the most wins can take over
only if it beat the current cut both ways. A tie or a missing vote keeps the current cut.
When an older storyboard lacks a record of its inputs, Rushes checks the words and timings of both
kept and omitted passages before reusing it.

## Checks before approval

- A new viewer can say what the first lines promise, wants to stay and gets the promised payoff.
- Each beat adds something. The order makes sense, the pace gives it time and the last thought finishes.
- The recording supports the claims, including the title and cards. Conditions, exceptions and causes survive the cut.
- The pictures fit the words. With picture sharing enabled and a model that can see, the reviewer
  gets a still for each visual beat. A missing shot is brought to the maker.
- The cut follows the brief and style. It has a clear point, a fitting title and no open material faults or questions.

A repair can change a beat or rebuild the story using passages from other ideas. It has to win both
ways too. Every accepted change starts a fresh review of the whole video, including after the last win.
The search shares the profile's `llm.timeout` in seconds. Shorter requests cover smaller groups of beats
on a local model. When time runs out, a review is incomplete, too few different stories fit or no safe
new repair can be found, **Still to check** explains the gaps. Without a model, rules compare visible
faults in both directions. They can skip a greeting or a sound check but keep the first line that
could change the meaning. A score alone cannot justify a cut. Only a complete review can earn “Ready for you”.

## Comparison on ten recordings

The final reading gave **5 wins, 0 losses and 5 ties** against the earlier 0.4 proposal. Times are seconds.
A win means the same cut was preferred in both orders. Ties count once and stay out of the win share.

| Recording | Earlier | Revised | Ideas | Result | What decided it |
| --- | ---: | ---: | ---: | --- | --- |
| interview-adapter | 44.34 | 44.34 | 1 | Tie | Same explanation of the adapter. |
| interview-welding | 30.63 | 30.63 | 3 | Tie | Both go from the size of the assembly to the welds and final integration. |
| product-bottle | 75.02 | 68.56 | 3 | Win | The ruined notebook gives a reason to watch the leak test immediately. |
| product-lamp | 65.10 | 58.48 | 3 | Win | Six weeks of use establishes the test. The lift and the arm holding stay together. |
| screen-sheet | 66.47 | 57.88 | 3 | Win | The payment problem comes sooner and the recovered money closes the story. |
| screen-slow-page | 70.39 | 58.41 | 3 | Win | The grey hole on the page sets up the diagnosis without a recording check. |
| talk-bridge | 66.52 | 59.48 | 3 | Win | The bridge that opened for just two days replaces a microphone check. |
| talk-globe | 68.46 | 68.46 | 1 | Tie | Same demonstration. Other starts ran into the preceding speech. |
| vlog-lighthouse | 82.15 | 77.59 | 3 | Tie | Losing the early start saves time but costs context. Both keep a false start. |
| vlog-washcloth | 60.51 | 60.51 | 2 | Tie | Same experiment and explanation. |

Both sides used the CPU profile for each [recording](../../examples/taste/recordings.toml), its supplied
transcript and two threads, with `llm.provider=none` and detection off. The earlier side used
`storyboard/propose.py` from `953fe2d13`. Each side ran the light read and proposal in its own folder.
The comparison used the taste bench's storyboard views, timed words and numbered stills. Identical
decisions tied automatically. Other pairs were shuffled, labelled P and Q at random and read again in
reverse order before revealing the key. The questions were whether the start earned attention, the
sequence explained what was on screen and the ending paid off.

This is a development comparison with one reader. An earlier pass on these same examples gave
3 wins, 3 losses and 4 ties. It exposed changes that lost the motivation for a test or separated a
demonstration from its explanation. The revised proposals preserve that context. The repository's
exact 90% interval for the final five decided pairs is 54.9% to 100% (`scripts/taste/count.py`).
Reuse of the examples limits what that interval says about other footage. The connected model,
local model and image checks used controlled replies in tests. An independent
[blind benchmark](../how-to/taste-bench.md) with a connected judge remains unmeasured.
