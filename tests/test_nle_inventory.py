"""Discover what the producers write independently of the timeline readers."""

import ast
import inspect
from pathlib import Path

from rushes import artifacts, credit, logos, nle_limits
from rushes.pipeline import load_stages


def test_every_output_has_a_destination_or_a_limit():
    known = set(nle_limits.INVENTORY)
    assert set(artifacts.artifact_names()) <= known
    for stage in load_stages().values():
        for path in stage.outputs:
            assert Path(path).stem in known, path
        for path in stage.writes or []:
            if path.startswith("work/") and path.endswith((".json", ".wav", ".ass")):
                assert Path(path).stem in known, path
    for source, family in nle_limits.INVENTORY.items():
        row = nle_limits.LIMITS[family]
        assert row.keys() == {"otio", "xmeml", "fcpxml"}, source
        assert all(value is None or len(value.split()) >= 4 for value in row.values()), source


def test_every_overlay_and_recorded_decision_is_accounted_for():
    import rushes.stages

    found = set()
    for path in Path(inspect.getfile(rushes.stages)).parent.glob("*.py"):
        for call in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(call, ast.Call):
                continue
            name = ast.unparse(call.func)
            if name == "ctx.w" and call.args and isinstance(call.args[0], ast.Constant):
                output = Path(call.args[0].value)
                if output.suffix in (".json", ".wav", ".ass"):
                    assert output.stem in nle_limits.INVENTORY, (path.name, output)
            if name in ("overlays.register", "overlays_mod.register"):
                kind = call.args[2]
                value = (
                    ast.literal_eval(kind)
                    if isinstance(kind, ast.Constant)
                    else {"LG.KIND": logos.KIND, "CR.KIND": credit.KIND}[ast.unparse(kind)]
                )
                found.add((path.stem, value))
            if name == "decisions.record":
                fields = call.args[1]
                for key, val in zip(fields.keys, fields.values, strict=True):
                    if key and key.value == "kind":
                        found.add((path.stem, ast.literal_eval(val)))
    assert found == set(nle_limits.KINDS)
    assert set(nle_limits.KINDS.values()) <= nle_limits.LIMITS.keys()


def test_audio_beds_buses_and_cut_decisions_are_covered():
    from rushes.audio import chain, soundrun
    from rushes.stages import audio

    def fields(module, var):
        return {
            node.slice.value
            for node in ast.walk(ast.parse(inspect.getsource(module)))
            if isinstance(node, ast.Subscript)
            and isinstance(node.ctx, ast.Store)
            and isinstance(node.value, ast.Name)
            and node.value.id == var
            and isinstance(node.slice, ast.Constant)
        }

    assert fields(soundrun, "info") == {"music", "ambience"}
    assert fields(chain, "S") == set(
        """
        sparse_speech deplosive floor_at_work denoise floor_plan breaths expander warmth deesser air speech_leveller
        leveler tone_match peak_catcher boom_match input_prescale_db pregain_db voice_bus tail music sound fx
        music_carry music_silent master
    """.split()
    )
    assert set(audio.BUSES) <= nle_limits.INVENTORY.keys()
    assert set(artifacts._schema("edl")["properties"]["pieces"]["items"]["properties"]) == set(
        "rush src0 src1 out0 out1 f0 f1 sids cold_open reason loud hold cam_hold split".split()
    )


def test_new_decision_types_need_a_writer_or_a_limit():
    for artifact, key, kinds in (
        (
            "moves",
            "moves",
            "push-in punch-in ken-burns screen-reframe region-punch-in reaction-punch-in cut-cover pull-out drift",
        ),
        (
            "sfx",
            "events",
            "graphic transition punch-in push-in ken-burns punchline impact hit fail win reveal scene-change laughter scene type",
        ),
    ):
        item = artifacts._schema(artifact)["properties"][key]["items"]
        assert set(item["properties"]["kind"]["enum"]) == set(kinds.split())
    fields = {
        "edl": """schema engine fps out_fps source pieces joins runtime source_duration cut_sentences kept_sentences
            chapters topic intro cold_open trimmed_words caption_dropped_words stray_words pauses left_out cut_reasons
            edges lead_s tail_s tail_pad_s end_card_at master_offset_s master_tail_s lead_pad_s fade_in_s fade_out_s reject warnings""",
        "picture": "schema layout fit pre cam_pre exposure width height pip plugins_skipped",
        "moves": """schema style over_headroom max_upscale max_per_min headroom fps frames moves cuts warnings min_gap_s
            min_salience flow close_up min_cut_step source_size idle_s screen_max_zoom dissolves""",
        "sfx": "schema style cap density min_gap_s mix reason events skipped assets family main hushes voice_gain limiter_max_db ref_m under_db",
        "overlays": "id kind owner out0 out1 box style content clip z layer fade plate corner reason params broll pop credit text_px",
    }
    for name, expected in fields.items():
        props = artifacts._schema(name)["properties"]
        if name == "overlays":
            props = props[name]["items"]["properties"]
        assert set(props) == set(expected.split()), name
