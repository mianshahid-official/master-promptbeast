"""Acceptance tests for script-as-truth alignment, deduplication, real-person face
guards, repeated-counter cap, still cadence, and Animal Documentary QC fixes.
"""
import json
from pathlib import Path

from app.models.scene import VisualScene
from backend.pipeline.animal_doc_planner import compute_quotas
from backend.pipeline.script_truth import (
    align_scenes_to_script,
    check_and_sanitize_real_person_faces,
    deduplicate_repeated_phrases,
    enforce_no_repeated_counters,
    enforce_still_cadence,
    find_repeated_phrase_in_text,
)
from backend.pipeline.stage2b_clip_expansion import validate_clip_spec
from backend.pipeline.stage3_prompt_generation import Stage3PromptGeneration

PROJECT_DIR = Path(__file__).resolve().parent.parent / "projects" / "Am_Morgen_des_12_20261213_0033"


def _scene(idx: int, start: float, dur: float, text: str, vtype: str = "still_image", **kw) -> VisualScene:
    return VisualScene(
        scene_id=f"{idx:03d}",
        index=idx,
        start=start,
        end=round(start + dur, 2),
        duration=dur,
        narration_excerpt=text,
        visual_subject=kw.pop("visual_subject", f"Subject {idx}"),
        visual_modality=vtype,
        **kw,
    )


def test_dedup_and_repeated_phrase_detection():
    noisy = "im Kurs der letzten Kriegstage, im Kurs der letzten Kriegstage, entkamen rund zwei Dutzend"
    cleaned = deduplicate_repeated_phrases(noisy)
    assert find_repeated_phrase_in_text(cleaned, min_words=4) is None
    assert "im Kurs der letzten Kriegstage" in cleaned

    bad = "so ist der Waschbär in deutschen Köpfen so ist der Waschbär in deutschen Köpfen"
    assert find_repeated_phrase_in_text(bad, min_words=4) is not None


def test_waschbaer_script_alignment_restores_exact_spelling_and_dates():
    if not (PROJECT_DIR / "story.txt").exists() or not (PROJECT_DIR / "timeline.json").exists():
        return
    script_text = (PROJECT_DIR / "story.txt").read_text(encoding="utf-8")
    # Build synthetic scenes containing the exact ASR errors the user reported
    asr_scenes = [
        _scene(1, 0.0, 4.0, "Am Morgen des 12. April 1934 am Südufer des Ederses in Nordhessen"),
        _scene(2, 4.0, 4.0, "Forstmeister Wilhelm Sittig, Freiherr von Berlebsch, öffnete ihre Transportkisten"),
        _scene(3, 8.0, 4.0, "Zwei bekannte Zodirektoren, Heinrich Hagenbeck und Lutz Heck"),
        _scene(4, 12.0, 4.0, "Der Waschbär -Spulwurm bei Lisaskaris Prozionis"),
        _scene(5, 16.0, 4.0, "Im Jagdjahr 2003 -04 wurden rund Erlegte Tiere erfasst. 2020 -25 meldete der Deutsche Jagdverband 284 .220"),
        _scene(6, 20.0, 4.0, "Im November 2020 teilte die Bundesregierung dem Bundestag mit"),
    ]
    aligned = align_scenes_to_script(asr_scenes, script_text)
    full_joined = " ".join(s.narration_excerpt for s in aligned)
    assert "Berlepsch" in full_joined
    assert "Edersee" in full_joined
    assert "Baylisascaris procyonis" in full_joined
    assert "21.000" in full_joined
    assert "284.220" in full_joined
    assert "2024/25" in full_joined
    assert "November 2026" in full_joined
    for s in aligned:
        assert find_repeated_phrase_in_text(s.narration_excerpt, min_words=4) is None


def test_hunting_bag_spec_validates_against_script_and_rejects_corrupted_year():
    script_seg = "Im Jagdjahr 2003/04 wurden rund 21.000 erlegte Tiere erfasst. 2024/25 meldete der Deutsche Jagdverband 284.220."
    sc = _scene(119, 500.0, 5.0, script_seg, vtype="bar_chart", source_hint="Deutscher Jagdverband")
    good = {
        "scene_id": "119",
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
    ok, errs = validate_clip_spec(good, sc)
    assert ok, f"Expected valid hunting-bag spec, got: {errs}"

    corrupted = json.loads(json.dumps(good))
    corrupted["bars"][1]["label_de"] = "2020-25"
    ok2, errs2 = validate_clip_spec(corrupted, sc)
    assert not ok2
    assert any("2020-25" in e for e in errs2)


def test_no_generated_faces_of_real_named_people():
    script = (
        "Die Tiere stammten von Rolf Haag. Forstmeister Wilhelm Sittich Freiherr von Berlepsch "
        "öffnete ihre Transportkisten."
    )
    scenes = [
        _scene(
            3, 10.0, 3.5, "Berlepsch öffnete die Kiste.",
            visual_description="Middle-aged forester Wilhelm Sittich Freiherr von Berlepsch, weathered face turned toward the ground.",
        ),
        _scene(
            4, 13.5, 3.5, "Rolf Haag stand daneben.",
            visual_description="A portrait close-up of rural breeder Rolf Haag standing beside wooden crates.",
        ),
        _scene(
            5, 17.0, 3.0, "Ein Waschbär klettert.",
            visual_description="A raccoon climbs wet red roof tiles at dusk, telephoto lens.",
        ),
    ]
    flagged = check_and_sanitize_real_person_faces(scenes, script, sanitize=True)
    assert "003" in flagged
    assert "004" in flagged
    assert "005" not in flagged
    assert "NO GENERATED FACE" in scenes[0].visual_description
    assert "NO GENERATED FACE" in scenes[1].visual_description


def test_repeated_counter_cap_and_still_cadence_and_quota_range():
    scenes = [
        _scene(1, 0.0, 6.0, "Eichenwald am Morgen mit Nebel.", vtype="still_image"),
        _scene(2, 6.0, 5.0, "2 Millionen Waschbären in Deutschland.", vtype="data_card"),
        _scene(3, 11.0, 6.0, "Raccoon climbs across wet tiles.", vtype="still_image"),
        _scene(4, 17.0, 5.0, "2 Millionen geschätzte Tiere.", vtype="data_card"),
        _scene(5, 22.0, 6.0, "Forest floor damp oak leaves.", vtype="still_image"),
        _scene(6, 28.0, 5.0, "Bis zu 2 Millionen Waschbären.", vtype="data_card"),
    ]
    dropped = enforce_no_repeated_counters(scenes, max_same_figure_type=2)
    assert dropped == ["006"]
    assert scenes[5].visual_modality == "still_image"

    balanced = enforce_still_cadence(scenes, max_avg_still_duration=4.0)
    still_durs = [s.duration for s in balanced if s.visual_modality == "still_image"]
    assert (sum(still_durs) / len(still_durs)) <= 4.0
    # Data cards kept intact
    data_cards = [s for s in balanced if s.visual_modality == "data_card"]
    assert len(data_cards) == 2

    q = compute_quotas(720.0)
    min_total = q["data_charts"][0] + q["maps"][0] + q["motion_clips"][0]
    max_total = q["data_charts"][1] + q["maps"][1] + q["motion_clips"][1]
    assert 19 <= min_total <= 21
    assert 25 <= max_total <= 28


def test_stage3_qc_does_not_flag_normal_80_word_wildlife_prompts():
    p1 = (
        "Captured on a telephoto lens from a static eye-level perspective, a dense ancient European mixed "
        "forest emerges at dawn along the Edersee southern shore. Gnarled oak trunks covered in soft "
        "morning mist rise from damp leaf litter and decaying wood, creating deep organic textures. "
        "Cool muted natural light filters through the canopy, illuminating the quiet woodland floor. "
        "Earthy browns, muted forest greens, and neutral gray mist with shallow depth of field and bokeh."
    )
    p2 = (
        "Photorealistic wildlife shot of a solitary adult raccoon cautiously scaling wet red clay roof "
        "tiles toward a weathered brick chimney in a Kassel suburb during blue-hour twilight. Soft "
        "streetlamp reflections shimmer on damp terracotta shingles while warm interior window glow "
        "appears far below. Crisp whiskers and distinct dark facial mask remain sharp against the muted "
        "evening sky, captured with natural lens compression and authentic documentary realism."
    )
    s1 = _scene(1, 0.0, 3.5, "Eichenwald am Edersee.", prompt=p1)
    s2 = _scene(2, 3.5, 3.5, "Waschbär auf dem Dach in Kassel.", prompt=p2)
    flagged = Stage3PromptGeneration._find_qc_flagged_scenes([s1, s2], [s1, s2], None)
    assert flagged == {}
