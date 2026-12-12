"""Unit tests for the Animal Documentary typed storyboard, clip-spec expansion,
Stage 3 exclusion, exports, binding, and clip-segment rendering pipeline.
All tests use mocks and require no live API keys.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.asset_manager import AssetManager
from app.core.export import StoryboardExporter
from app.core.video_renderer import VideoRenderer
from app.models.planning import StoryIntelligence
from app.models.scene import VisualScene
from app.presets.loader import PresetManager
from backend.pipeline.animal_doc_planner import (
    compute_quotas,
    enforce_quotas_spacing_and_durations,
)
from backend.pipeline.stage2b_clip_expansion import (
    Stage2BClipExpansion,
    validate_clip_spec,
)
from backend.pipeline.stage3_prompt_generation import Stage3PromptGeneration
from backend.pipeline.stage_validation import validate_storyboard


def _make_scene(idx: int, start: float, dur: float, text: str = "", vtype: str = "still_image", **kwargs) -> VisualScene:
    return VisualScene(
        scene_id=f"{idx:03d}",
        index=idx,
        start=start,
        end=round(start + dur, 3),
        duration=dur,
        narration_excerpt=text,
        visual_modality=vtype,
        visual_subject=kwargs.pop("visual_subject", f"Subject {idx}"),
        visual_idea=kwargs.pop("visual_idea", f"Idea {idx}"),
        visual_description=kwargs.pop("visual_description", f"Desc {idx}"),
        **kwargs,
    )


class _MockEngine:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def generate(self, prompt, system_prompt="", temperature=0.2, max_tokens=950, **kwargs):
        self.calls.append({"prompt": prompt, "system_prompt": system_prompt, "kwargs": kwargs})
        if not self.responses:
            return "{}"
        return self.responses.pop(0)

    def generate_text(self, prompt, system_prompt="", temperature=0.2, max_tokens=950, **kwargs):
        return self.generate(prompt, system_prompt=system_prompt, temperature=temperature, max_tokens=max_tokens, **kwargs)


def test_compute_quotas_baseline_and_prorata():
    q12 = compute_quotas(720.0)
    assert q12["data_charts"] == (16, 22)
    assert q12["maps"] == (5, 8)
    assert q12["motion_clips"] == (0, 0)

    q6 = compute_quotas(360.0)
    assert q6["data_charts"] == (8, 11)
    assert q6["maps"] == (2, 4)
    assert q6["motion_clips"] == (0, 0)


def test_enforce_quotas_hook_spacing_and_duration_floor():
    scenes = [
        # Hook scene (<30s) with NO explicit number should be downgraded from bar_chart to still_image
        _make_scene(1, 0.0, 3.0, "Der Waschbaer lebt heute auf vielen Daechern.", vtype="bar_chart"),
        _make_scene(2, 3.0, 3.0, "Sein Fell ist dicht und grau.", vtype="still_image"),
        # After 30s, two consecutive bar_charts: first is kept & merged with next beat to hit >=4.0s
        _make_scene(3, 40.0, 2.5, "2003/04 waren es 21.000 Tiere, 2024/25 rund 284.220.", vtype="bar_chart", source_hint="DJV"),
        _make_scene(4, 42.5, 2.5, "Ein starker Anstieg laut Deutscher Jagdverband.", vtype="bar_chart"),
        # Too close (<45s) after scene 3
        _make_scene(5, 60.0, 4.5, "In Deutschland stieg die Zahl um 50 Prozent.", vtype="data_card"),
        # Well spaced (>=45s after 40s)
        _make_scene(6, 110.0, 4.5, "Von Edersee 1934 und Brandenburg 1945 breitete er sich aus.", vtype="map_spread", source_hint="BfN"),
    ]
    result = enforce_quotas_spacing_and_durations(scenes, narration_duration=240.0)

    # Scene 1 downgraded
    assert result[0].visual_modality == "still_image"

    # Merged beat means total scene count dropped by 1 and renumbered cleanly
    assert len(result) == len(scenes) - 1
    assert [s.scene_id for s in result] == [f"{i:03d}" for i in range(1, len(result) + 1)]

    # First data visual must be >= 4.0s duration and spaced >= 45s from the next data/map scene
    data_map = [s for s in result if s.visual_modality in {"bar_chart", "chart", "data_card", "map_spread", "territory_markers"}]
    assert len(data_map) >= 1
    for dm in data_map:
        assert dm.duration >= 4.0
    for prev, cur in zip(data_map, data_map[1:]):
        assert (cur.start - prev.start) >= 45.0


def test_validate_clip_spec_accepts_waschbaer_and_rejects_defects():
    scene = _make_scene(
        42,
        120.0,
        5.0,
        "Die Jagdstrecke stieg von 21.000 (2003/04) auf 284.220 (2024/25) laut DJV.",
        vtype="bar_chart",
        data_hint="21.000 (2003/04) vs 284.220 (2024/25)",
        source_hint="Deutscher Jagdverband",
    )
    good_spec = {
        "scene_id": "042",
        "visual_type": "bar_chart",
        "duration": 5.0,
        "template": "datacard_bars",
        "title_de": "Waschbär: Jagdstrecke in Deutschland",
        "bars": [
            {"label_de": "2003/04", "value": 21000, "display_de": "21.000", "color": "grey"},
            {"label_de": "2024/25", "value": 284220, "display_de": "284.220", "color": "gold"},
        ],
        "source_de": "Quelle: Deutscher Jagdverband, Jagdjahr 2024/25",
    }
    ok, errs = validate_clip_spec(good_spec, scene)
    assert ok, f"Expected valid spec, got errors: {errs}"

    # Invented number
    bad_num = json.loads(json.dumps(good_spec))
    bad_num["bars"][1]["value"] = 999999
    ok, errs = validate_clip_spec(bad_num, scene)
    assert not ok
    assert any("invented number" in e for e in errs)

    # Missing source_de
    bad_src = json.loads(json.dumps(good_spec))
    bad_src["source_de"] = ""
    ok, errs = validate_clip_spec(bad_src, scene)
    assert not ok
    assert any("source_de" in e for e in errs)

    # Missing bar label_de
    bad_lbl = json.loads(json.dumps(good_spec))
    bad_lbl["bars"][0]["label_de"] = ""
    ok, errs = validate_clip_spec(bad_lbl, scene)
    assert not ok
    assert any("label_de" in e for e in errs)


def test_stage2b_retries_once_then_downgrades_to_still_image(tmp_path):
    scene = _make_scene(10, 40.0, 5.0, "Es gibt 21.000 Tiere.", vtype="data_card")
    bad_json = json.dumps({
        "scene_id": "010",
        "visual_type": "data_card",
        "duration": 5.0,
        "template": "data_card",
        "title_de": "Test",
        "value": 999999,
        "display_de": "999.999",
        "label_de": "Tiere",
        "source_de": "",
    })
    engine = _MockEngine([bad_json, bad_json])
    out_scenes = Stage2BClipExpansion.execute(
        scenes=[scene],
        story_intelligence=StoryIntelligence(story_summary="Test"),
        engine=engine,
        project_dir=tmp_path,
    )
    assert len(engine.calls) == 2  # initial + 1 retry
    assert out_scenes[0].visual_modality == "still_image"
    assert out_scenes[0].clip_spec is None
    assert not (tmp_path / "clip_specs.json").exists()


def test_stage3_and_validation_exclude_typed_clip_scenes():
    still1 = _make_scene(1, 0.0, 3.0, "Ein Waschbaer auf dem Dach.")
    clip_scene = _make_scene(
        2, 3.0, 5.0, "21.000 auf 284.220.", vtype="bar_chart",
        clip_spec={"template": "datacard_bars", "visual_type": "bar_chart", "duration": 5.0},
    )
    still2 = _make_scene(3, 8.0, 3.0, "Die Nacht bricht herein.")
    scenes = [still1, clip_scene, still2]

    style = PresetManager.get_style_by_id("animal_documentary")
    assert style is not None
    assert style.id == "animal_documentary"

    # Mock Stage 3 engine returning prompts for ONLY the 2 still scenes (001 and 003)
    stage3_resp = json.dumps([
        {"scene_id": "001", "prompt": "Photorealistic raccoon on wet roof tiles at dusk, shallow depth of field."},
        {"scene_id": "003", "prompt": "Photorealistic German town rooftops at blue hour with muted natural lighting."},
    ])
    engine = _MockEngine([stage3_resp])
    res = Stage3PromptGeneration.execute(
        storyboard=scenes,
        story_intelligence=StoryIntelligence(story_summary="Waschbaer"),
        style_preset=style,
        engine=engine,
    )
    assert res[0].prompt
    assert res[1].prompt == ""  # excluded by design
    assert res[2].prompt

    # validate_storyboard passes (returns None, does not raise) with empty prompt on typed scene with clip_spec
    validate_storyboard(res)


def test_prompts_only_keeps_real_scene_ids_with_typed_gaps(tmp_path):
    scenes = [
        _make_scene(1, 0.0, 3.0, "Still 1", prompt="Prompt one"),
        _make_scene(
            2, 3.0, 5.0, "Chart", vtype="bar_chart", prompt="",
            clip_spec={"template": "datacard_bars", "visual_type": "bar_chart", "duration": 5.0},
        ),
        _make_scene(3, 8.0, 3.0, "Still 3", prompt="Prompt three"),
    ]
    text = StoryboardExporter.export_to_prompts_only(scenes)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    assert lines == ["001 Prompt one", "003 Prompt three"]


def test_auto_bind_images_skips_typed_scenes_without_shifting(tmp_path):
    (tmp_path / "alpha.png").write_bytes(b"img1")
    (tmp_path / "beta.png").write_bytes(b"img3")
    scenes = [
        _make_scene(1, 0.0, 3.0, "Still 1"),
        _make_scene(
            2, 3.0, 5.0, "Chart", vtype="bar_chart",
            clip_spec={"template": "datacard_bars", "visual_type": "bar_chart", "duration": 5.0},
        ),
        _make_scene(3, 8.0, 3.0, "Still 3"),
    ]
    bound_scenes, matched = AssetManager.auto_bind_images_to_scenes(scenes, str(tmp_path))
    assert matched == 2
    assert bound_scenes[0].image_path and bound_scenes[0].image_path.endswith("alpha.png")
    assert bound_scenes[1].image_path is None
    assert bound_scenes[2].image_path and bound_scenes[2].image_path.endswith("beta.png")


def test_build_clip_segment_cmd_uses_tpad_and_trim_without_zoompan():
    cmd = VideoRenderer.build_clip_segment_cmd(
        clip_path="clip_042.mp4",
        output_seg_path="seg_042.mp4",
        duration_sec=5.0,
        fps=30,
        target_w=1920,
        target_h=1080,
        clip_duration=4.0,
    )
    assert "-i" in cmd and "clip_042.mp4" in cmd
    vf = cmd[cmd.index("-vf") + 1]
    assert "tpad=stop_mode=clone" in vf
    assert "trim=duration=5.0000" in vf
    assert "zoompan" not in vf


def test_preset_aliases_and_existing_styles_intact():
    for alias in ("animal_documentary", "animal_doc", "wildlife_documentary", "tierdoku"):
        preset = PresetManager.get_style_by_id(alias)
        assert preset is not None and preset.id == "animal_documentary"

    wf = PresetManager.get_style_by_id("wildlife_flat_2d")
    assert wf is not None and wf.id == "wildlife_flat_2d"
    # Ensure wildlife_flat_2d still bans photorealism and was not overwritten
    assert "no photoreal" in wf.system_instructions.lower() or "flat 2d" in wf.system_instructions.lower()

    # is_typed_clip_scene sanity
    s_typed = _make_scene(1, 0.0, 4.0, vtype="bar_chart", clip_spec={"template": "datacard_bars"})
    s_still = _make_scene(2, 4.0, 3.0, vtype="still_image")
    assert VideoRenderer.is_typed_clip_scene(s_typed) is True
    assert VideoRenderer.is_typed_clip_scene(s_still) is False
