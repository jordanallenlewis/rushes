"""A whole video from one sentence, without a recording (#904, docs/design/plans/904-idea-to-video.md).

``script`` is the document: which words are said, and what is wished for over them. ``write`` lets a model write it, or
takes the person's own sentence apart. ``speak`` makes one small recording per line. From there it is an ordinary
project: ``rushes.storyboard.scripted`` hands the script's parts to the storyboard, ``film`` runs what was approved.
"""
