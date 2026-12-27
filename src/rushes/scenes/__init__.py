"""Explainer scenes drawn for the words (#1048): one continuous picture, each part growing out of the one before.

A scene is a small document (`doc`): objects, and the steps that change them, each on a spoken word. Rules read it out
of the words (`say`, `plan`) or a connected model writes it (`write`); `doc.problems` checks it against the words either
way. `build` turns a checked document into a *score*: outlines and keyframes in output frames, all that is needed to
draw it. `play` works out one moment of a score, `draw` paints it, `check` looks at every frame of it. The storyboard's
player (``ui/src/lib/scenePlayer.ts``) reads the same score with the same few formulas."""
