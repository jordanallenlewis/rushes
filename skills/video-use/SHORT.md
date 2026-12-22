<!-- sha256 37acfc556e22d003258beba9399bfc4510a69736aebf306ab0739d183088dd54 -->

Follow the audio first. Compare verbatim word timestamps, including fillers, false starts and corrections.
Phrase subtitles hide the tiny gaps that distinguish a restart from a deliberate pause. Choose the complete
thought over a repeated fragment and inspect visuals at the decision point. Never cut inside a word. Snap both
edges to word boundaries and pad each by 30-200ms to absorb 50-100ms of timing drift. Use tighter padding for
fast delivery and more space for a reflective beat.

Listen for pops at every join. Check for 30ms fades in and out on each segment. Extract segments separately
and concatenate losslessly to avoid double encoding when adding overlays. Start each animation at its own
first frame when its window opens.

Check captions after concatenation. Calculate each cue from word.start minus segment start plus the segment
offset in the finished sequence. Using original timestamps after a removed take shifts every later cue. Apply
subtitles last so overlays cannot hide them. Tie sound effects to visible events instead of adding one at
every transition.
