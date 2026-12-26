"""One inventory for preflight, the zip and the command line. None means carried directly."""

FORMATS = {"premiere": "xmeml", "resolve": "fcpxml", "fcp": "fcpxml", "kdenlive": "otio"}
EDITORS = {
    "premiere": (
        "Premiere Pro",
        "Import timeline.xml with File > Import.",
        "Import captions.srt if present and drag it onto the sequence.",
    ),
    "resolve": (
        "DaVinci Resolve",
        "Open timeline.fcpxml first with File > Import > Timeline.",
        "Try timeline.otio separately if needed. Its moves and levels are notes only.",
    ),
    "fcp": (
        "Final Cut Pro",
        "Choose File > Import > XML and open timeline.fcpxml.",
        "If asked to find files, choose the media folder.",
    ),
    "kdenlive": ("Kdenlive", "Import timeline.otio with OpenTimelineIO.", "Add captions.srt as subtitles if present."),
}


def _row(common: str | None = None, *, otio: str | None = None, premiere: str | None = None) -> dict:
    return {"fcpxml": common, "xmeml": premiere or common, "otio": otio or common}


LIMITS = {
    "cut": _row(
        "Opening and closing holds use the finished picture. Check speed changes, fades and dissolves against the finished video."
    ),
    "media": _row(
        "The zip includes whole recordings, even the parts you cut. If a clip opens offline, point the editor to the media folder."
    ),
    "moves": _row(otio="Camera moves, placement, fades and volume keys are notes. Set them by hand or use the finished video."),
    "picture": _row("Colour, skin work, blur and background treatments are in the finished video only."),
    "inserts": _row(
        "Extra footage keeps its layout and special transitions in the picture. Original insert tracks start switched off when available."
    ),
    "titles": _row(
        "Titles keep their look as pictures. Plain text copies start switched off.",
        otio="Title words are in clip notes. The design stays in the picture.",
    ),
    "captions": _row(
        "Check caption placement. The picture layer needs the saved caption design.",
        premiere="Import the subtitle file separately. The picture layer needs the saved caption design.",
        otio="Import the subtitle file if the text clips do not appear. The picture layer needs the saved caption design.",
    ),
    "sound": _row("Room sound, final loudness and extra music adjustments such as compression are in the finished mix only."),
    "links": _row(
        "Check links between picture and sound and check disabled tracks after import.",
        otio="Picture and sound share an identifier only. Link them again and check disabled tracks.",
    ),
    "records": _row("Planning, review history, unused suggestions and publishing files stay in Rushes."),
    "markers": _row("Reasons without a time appear at the start of the edit."),
}

INVENTORY = {
    name: family
    for family, names in {
        "cut": "edl edits master",
        "moves": "moves screen edits_moves",
        "picture": "picture matte skin bokeh mezz",
        "inserts": "overlays broll layout camoverlay edits_broll edits_layout",
        "titles": "spokentype graphics cards chapterstrip scenes type edits_cards",
        "captions": "captions words_out edits_captions",
        "sound": "audio music sfx voice_bus fx_bus mix music_bed mix_sfx",
        "links": "ingest voice cam_audio main_audio",
        "markers": "decisions",
        "records": """cut package short* analysis copy highlights qa-heal signs main voice16 voice_clean voice_edit voice_music mix_fit qa_audio qa_speech16 edit_log features feedback feedback_by feedback_log flags followed history keep meta
         notes_log pins plan plan_llm publish qa redact review_pack salience scan schedule selection sentences shorts signoff
         state storyboard storyboard_approved thread thumbnails titles transcribe trims utilization words""",
    }.items()
    for name in names.split()
}
KINDS = {
    ("broll", "broll"): "inserts",
    ("layout", "face"): "inserts",
    ("camoverlay", "camera"): "inserts",
    ("captions", "emphasis-caption"): "captions",
    ("chapterstrip", "chapter-strip"): "titles",
    ("graphics", "graphic"): "titles",
    ("graphics", "logo-card"): "titles",
    ("graphics", "credit"): "titles",
    ("cards", "source-card"): "titles",
    ("scenes", "drawn-scene"): "titles",
    ("spokentype", "spoken-type"): "titles",
    ("thumbnails", "thumbnail_scores"): "records",
    **{("cut", k): "markers" for k in ("beat", "shots", "cold_open", "hold", "word_end", "split")},
}


def guide(fmt: str) -> dict:
    editor, first, second = EDITORS[fmt]
    limits = [msg for row in LIMITS.values() if (msg := row[FORMATS[fmt]])]
    if fmt == "resolve":
        limits.extend(f"OTIO only — {row['otio']}" for row in LIMITS.values() if row["otio"] != row["fcpxml"])
    return {
        "editor": editor,
        "steps": ["Unzip the whole folder.", first, second],
        "limits": limits,
    }
