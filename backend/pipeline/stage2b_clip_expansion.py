"""
Stage 2.5: Clip-Spec Expansion for `animal_documentary` typed scenes.

Runs ONE Groq call per typed scene (bar_chart, chart, data_card, map_spread,
territory_markers, motion_clip), validates deterministically (no invented numbers,
mandatory German labels/year labels, mandatory source_de, exact scene duration),
retries once with the exact error on failure, and downgrades to `still_image`
if still invalid.
"""
import inspect
import json
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from app.models.planning import StoryIntelligence
from app.models.scene import VisualScene
from backend.inference.engine import BaseInferenceEngine, GroqInferenceEngine
from backend.pipeline.animal_doc_planner import DATA_MAP_TYPES, TYPED_VISUAL_TYPES

TYPED_CLIP_TYPES = TYPED_VISUAL_TYPES - {"still_image"}
_NUM_EXTRACT_RE = re.compile(r"\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?")


def load_clip_spec_system_prompt() -> str:
    p = Path("config/system_prompts/clip_spec_expansion.txt")
    if p.exists():
        try:
            return p.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return (
        "You are a precise data-visualization clip spec architect for a German wildlife documentary. "
        "Return ONLY valid JSON matching the requested template schema. Never invent numbers or sources."
    )


def _normalize_number_str(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip().replace(" ", "").replace("\u00a0", "")
    if not s:
        return None
    # German thousands separator: 21.000 or 284.220
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", s):
        s = s.replace(".", "")
    elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", s):
        s = s.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:\.\d{3})+,\d+", s):
        s = s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _extract_allowed_numbers(text: str) -> Set[float]:
    nums: Set[float] = set()
    for match in _NUM_EXTRACT_RE.findall(text or ""):
        val = _normalize_number_str(match)
        if val is not None:
            nums.add(round(val, 4))
    return nums


def _build_allowed_corpus(scene: VisualScene, story_intelligence: Optional[StoryIntelligence]) -> str:
    parts = [scene.narration_excerpt or "", getattr(scene, "data_hint", "") or "", getattr(scene, "source_hint", "") or ""]
    if story_intelligence:
        parts.append(story_intelligence.story_summary or "")
        parts.append(json.dumps(story_intelligence.chronological_events or [], ensure_ascii=False))
        parts.append(json.dumps(story_intelligence.objects_and_props or [], ensure_ascii=False))
        parts.append(json.dumps(getattr(story_intelligence, "raw_response", {}) or {}, ensure_ascii=False)[:4000])
    return "\n".join(parts)


def validate_clip_spec(
    spec: Any,
    scene: VisualScene,
    story_intelligence: Optional[StoryIntelligence] = None,
) -> Tuple[bool, List[str]]:
    """
    Deterministic validation gate for a generated clip_spec.
    Returns (is_valid, list_of_errors).
    """
    errors: List[str] = []
    if not isinstance(spec, dict):
        return False, ["clip_spec must be a JSON object"]

    vt = (scene.visual_modality or "").strip().lower()
    if spec.get("visual_type") and str(spec.get("visual_type")).strip().lower() != vt:
        errors.append(f"visual_type mismatch: got '{spec.get('visual_type')}', expected '{vt}'")

    # Duration must match scene.duration (within 0.25s tolerance; we normalize exact value on accept)
    spec_dur = _normalize_number_str(spec.get("duration"))
    if spec_dur is None or abs(spec_dur - float(scene.duration)) > 0.25:
        errors.append(f"duration {spec.get('duration')} does not match scene duration {scene.duration}")

    corpus = _build_allowed_corpus(scene, story_intelligence)
    allowed_nums = _extract_allowed_numbers(corpus)

    def _check_num(val: Any, label: str):
        num = _normalize_number_str(val)
        if num is None:
            errors.append(f"{label} is not a valid number: {val!r}")
            return
        if not any(abs(num - a) <= max(0.01, abs(a) * 0.001) for a in allowed_nums):
            errors.append(f"invented number {val!r} in {label} not found in narration or Bibles")

    if vt in DATA_MAP_TYPES:
        src = str(spec.get("source_de") or "").strip()
        if not src:
            errors.append("source_de is required and cannot be empty for data/map scenes")

    # Validate year/range labels (e.g. '2003/04', '2024/25') against script corpus so corrupted labels like '2020-25' fail
    def _check_label_years(label_txt: str, ctx: str):
        for ym in re.findall(r"\b((?:19|20)\d{2}\s*[/-]\s*\d{2,4})\b", label_txt or ""):
            norm_ym = re.sub(r"\s+", "", ym).replace("-", "/")
            corpus_norm = re.sub(r"\s+", "", corpus).replace("-", "/")
            if norm_ym not in corpus_norm:
                errors.append(f"unverified year range '{ym}' in {ctx} not found in script/narration")

    if vt == "bar_chart":
        bars = spec.get("bars")
        if not isinstance(bars, list) or len(bars) < 2:
            errors.append("bar_chart requires 'bars' list with at least 2 items")
        else:
            for idx, b in enumerate(bars):
                if not isinstance(b, dict):
                    errors.append(f"bars[{idx}] must be an object")
                    continue
                if not str(b.get("label_de") or "").strip():
                    errors.append(f"bars[{idx}].label_de (year/category label) is mandatory")
                else:
                    _check_label_years(str(b.get("label_de")), f"bars[{idx}].label_de")
                _check_num(b.get("value"), f"bars[{idx}].value")
    elif vt == "chart":
        rows = spec.get("rows") or spec.get("points")
        if not isinstance(rows, list) or len(rows) < 2:
            errors.append("chart requires 'rows' (or 'points') list with at least 2 items")
        else:
            for idx, r in enumerate(rows):
                if not isinstance(r, dict):
                    errors.append(f"rows[{idx}] must be an object")
                    continue
                if not str(r.get("label_de") or "").strip():
                    errors.append(f"rows[{idx}].label_de is mandatory")
                else:
                    _check_label_years(str(r.get("label_de")), f"rows[{idx}].label_de")
                _check_num(r.get("value"), f"rows[{idx}].value")
    elif vt == "data_card":
        if not str(spec.get("label_de") or "").strip():
            errors.append("data_card requires non-empty label_de")
        else:
            _check_label_years(str(spec.get("label_de")), "data_card.label_de")
        _check_num(spec.get("value"), "data_card.value")
    elif vt == "map_spread":
        origins = spec.get("origins")
        if not isinstance(origins, list) or not origins:
            errors.append("map_spread requires non-empty 'origins' list")
        else:
            for idx, o in enumerate(origins):
                if not isinstance(o, dict):
                    errors.append(f"origins[{idx}] must be an object")
                    continue
                if _normalize_number_str(o.get("lon")) is None or _normalize_number_str(o.get("lat")) is None:
                    errors.append(f"origins[{idx}] requires numeric lon and lat")
                if not str(o.get("label_de") or "").strip():
                    errors.append(f"origins[{idx}].label_de is mandatory")
    elif vt == "territory_markers":
        markers = spec.get("markers")
        if not isinstance(markers, list) or not markers:
            errors.append("territory_markers requires non-empty 'markers' list")
        else:
            for idx, m in enumerate(markers):
                if not isinstance(m, dict):
                    errors.append(f"markers[{idx}] must be an object")
                    continue
                if _normalize_number_str(m.get("lon")) is None or _normalize_number_str(m.get("lat")) is None:
                    errors.append(f"markers[{idx}] requires numeric lon and lat")
                if not str(m.get("label_de") or "").strip():
                    errors.append(f"markers[{idx}].label_de is mandatory")
    elif vt == "motion_clip":
        if not str(spec.get("camera_move") or "").strip():
            errors.append("motion_clip requires camera_move")

    return (len(errors) == 0), errors


def _call_groq_single_spec(
    engine: BaseInferenceEngine,
    prompt: str,
    system_prompt: str,
) -> str:
    kwargs: Dict[str, Any] = {
        "prompt": prompt,
        "system_prompt": system_prompt,
        "temperature": 0.2,
        "max_tokens": 950,
    }
    try:
        sig = inspect.signature(engine.generate_text)
        if "stage_name" in sig.parameters:
            kwargs["stage_name"] = "CLIP_EXPANSION"
    except Exception:
        pass
    return engine.generate_text(**kwargs)


class Stage2BClipExpansion:
    """Stage 2.5: Expands typed `animal_documentary` scenes into validated JSON clip_specs via Groq."""

    @classmethod
    def execute(
        cls,
        scenes: List[VisualScene],
        story_intelligence: Optional[StoryIntelligence] = None,
        engine: Optional[BaseInferenceEngine] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        project_dir: Optional[Path] = None,
    ) -> List[VisualScene]:
        typed = [s for s in scenes if (s.visual_modality or "").strip().lower() in TYPED_CLIP_TYPES]
        if not typed:
            return scenes

        if engine is None:
            engine = GroqInferenceEngine()

        system_prompt = load_clip_spec_system_prompt()
        index_of = {s.scene_id: i for i, s in enumerate(scenes)}
        saved_specs: List[Dict[str, Any]] = []

        for idx, sc in enumerate(typed, start=1):
            if cancel_check and cancel_check():
                break
            if progress_callback:
                pct = round((idx / len(typed)) * 100.0, 1)
                progress_callback(pct, f"Expanding clip spec {idx}/{len(typed)} (Scene #{sc.scene_id}, {sc.visual_modality})...")

            pos = index_of.get(sc.scene_id, 0)
            prev_txt = scenes[pos - 1].narration_excerpt if pos > 0 else ""
            next_txt = scenes[pos + 1].narration_excerpt if pos + 1 < len(scenes) else ""

            base_payload = {
                "scene_id": sc.scene_id,
                "visual_type": sc.visual_modality,
                "duration": round(float(sc.duration), 2),
                "narration": sc.narration_excerpt,
                "data_hint": getattr(sc, "data_hint", "") or "",
                "source_hint": getattr(sc, "source_hint", "") or "",
                "visual_idea": sc.visual_idea,
                "context_before": prev_txt,
                "context_after": next_txt,
            }

            accepted: Optional[Dict[str, Any]] = None
            last_errors: List[str] = []

            for attempt in range(2):  # 1 initial call + 1 targeted retry on failure
                err_note = ""
                if attempt == 1 and last_errors:
                    err_note = f"\n\nPREVIOUS ATTEMPT FAILED VALIDATION:\n- " + "\n- ".join(last_errors) + "\nFix every error above and return valid JSON."
                user_prompt = f"SCENE DATA:\n{json.dumps(base_payload, indent=2, ensure_ascii=False)}{err_note}"
                try:
                    raw = _call_groq_single_spec(engine, user_prompt, system_prompt)
                    parsed = BaseInferenceEngine.repair_and_parse_json(raw)
                    ok, errs = validate_clip_spec(parsed, sc, story_intelligence)
                    if ok:
                        parsed["duration"] = round(float(sc.duration), 2)
                        parsed["scene_id"] = sc.scene_id
                        parsed["visual_type"] = sc.visual_modality
                        accepted = parsed
                        break
                    last_errors = errs
                except Exception as exc:
                    last_errors = [str(exc)]

            if accepted is not None:
                sc.clip_spec = accepted
                saved_specs.append(accepted)
            else:
                print(
                    f"[Stage2BClipExpansion] Scene #{sc.scene_id} ({sc.visual_modality}) failed validation "
                    f"after retry ({'; '.join(last_errors)}). Downgrading to still_image."
                )
                sc.visual_modality = "still_image"
                sc.clip_spec = None

        if project_dir and saved_specs:
            out_path = Path(project_dir) / "clip_specs.json"
            out_path.write_text(json.dumps({"clip_specs": saved_specs}, indent=2, ensure_ascii=False), encoding="utf-8")

        return scenes
