"""Distinct real-frame thumbnails directed through one validated compositor path.

- `pick`: which frames of the take (eye contact relative to the take's median pose, face size, sharpness).
- `cutout`: the subject of each chosen frame as head-and-shoulders RGBA through the ``matte`` port.
- `creative`: a schema-checked direction using grounded words and offered asset ids.
- `assemble`: deterministic geometry and asset preparation for ``rushes.thumb-brief/1``.
- `compositor`: the sole renderer and owner of hard output gates.

Missing models or providers fall back to an honest procedural layout marked ``needs_a_look``.
"""
