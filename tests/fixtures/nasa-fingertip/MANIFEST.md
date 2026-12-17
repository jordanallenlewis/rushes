# NASA fingertip crop

| File | What | Licence |
|---|---|---|
| `fingertips-blur.npz` | `picture` (192x192x3 uint8 RGB) and `matte` (192x192 uint16, the matte stage's alpha after `drop_strands`): a motion-blurred hand in front of a bright window, a 384x384 crop of one 4K frame scaled to half size | Public domain (US federal government work) |

Source: NASA Earth Science Subject Matter Experts Interviews, NASA Scientific Visualization Studio item 14553,
https://svs.gsfc.nasa.gov/14553/ (the clip `examples/bench/MANIFEST.md` describes; the matte is the one Rushes made for
it). Used by `tests/test_camoverlay.py` (the cut-out edge raise must not add hard alpha steps, #301).

> Footage: NASA Goddard Space Flight Center / Scientific Visualization Studio (public domain). NASA does not endorse Rushes.
