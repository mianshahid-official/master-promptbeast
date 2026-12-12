"""
Deterministic typed storyboard planning, quota, spacing, and duration-floor enforcement
for the `animal_documentary` style.

All other visual styles bypass this module completely so their behaviour remains byte-identical.
"""
import re
from typing import Dict, List, Optional, Tuple

from app.models.scene import VisualScene

TYPED_VISUAL_TYPES = {
    "still_image",
    "motion_clip",
    "bar_chart",
    "chart",
    "map_spread",
    "territory_markers",
    "data_card",
}

DATA_CHART_TYPES = {"bar_chart", "chart", "data_card"}
MAP_TYPES = {"map_spread", "territory_markers"}
DATA_MAP_TYPES = DATA_CHART_TYPES | MAP_TYPES

HOOK_SECONDS = 30.0
MIN_DATA_SPACING_SECONDS = 25.0
DATA_MIN_DURATION = 4.0
DATA_MAX_DURATION = 6.0
MOTION_MIN_DURATION = 3.0
REF_DURATION_SECONDS = 720.0  # 12-minute documentary baseline

_NUMBER_RE = re.compile(r"\b\d{1,3}(?:[.,]\d{3})+|\b\d+(?:[.,]\d+)?\b")
_COMPARE_WORDS = (
    "vergleich", "stieg", "anstieg", "mehr als", "prozent", "%", "doppelt", "verdopp",
    "mal so", "während", "früher", "heute", "vs", "versus", "zuvor", "danach", "rückgang",
    "von ", "auf ", "growth", "increase", "compared", "times", "percent",
)
_SPREAD_WORDS = (
    "verbreit", "ausbreit", "ursprung", "ausgesetzt", "region", "deutschland", "bundesland",
    "edersee", "brandenburg", "bayern", "harz", "alpen", "revier", "sichtung", "gebiet",
    "karte", "standort", "spread", "origin", "territory", "germany", "nationwide",
)


def compute_quotas(duration_seconds: float) -> Dict[str, Tuple[int, int]]:
    """
    Computes pro-rata (min, max) visual quotas relative to a 12-minute (720s) documentary:
      factor = max(0.0, duration_seconds) / 720.0
      - data_charts (bar_chart, chart, data_card): 16-22 at 720s
      - maps (map_spread, territory_markers):         5-8  at 720s
      - motion_clips:                                 0    (disabled: bars/charts/maps or still_image only)
    """
    dur = max(0.0, float(duration_seconds or 0.0))
    if dur <= 0:
        return {"data_charts": (0, 0), "maps": (0, 0), "motion_clips": (0, 0)}

    factor = dur / REF_DURATION_SECONDS

    def _scale(lo: int, hi: int) -> Tuple[int, int]:
        s_lo = max(1 if dur >= 120.0 else 0, int(round(lo * factor)))
        s_hi = max(s_lo, int(round(hi * factor)))
        return (s_lo, s_hi)

    return {
        "data_charts": _scale(16, 22),
        "maps": _scale(5, 8),
        "motion_clips": (0, 0),
    }


def _has_explicit_number(text: str) -> bool:
    return bool(_NUMBER_RE.search(text or ""))


def _scene_score(sc: VisualScene, target_group: str) -> int:
    txt = f"{sc.narration_excerpt} {getattr(sc, 'data_hint', '')} {sc.visual_idea}".lower()
    score = 0
    if target_group == "data_charts":
        nums = _NUMBER_RE.findall(txt)
        score += len(nums) * 10
        if any(w in txt for w in _COMPARE_WORDS):
            score += 6
        if getattr(sc, "source_hint", ""):
            score += 5
        if sc.visual_modality in DATA_CHART_TYPES:
            score += 4
    elif target_group == "maps":
        hits = sum(1 for w in _SPREAD_WORDS if w in txt)
        score += hits * 6
        if _NUMBER_RE.search(txt):
            score += 3
        if sc.visual_modality in MAP_TYPES:
            score += 5
    elif target_group == "motion_clips":
        if sc.visual_modality == "motion_clip":
            score += 10
        if sc.duration >= MOTION_MIN_DURATION:
            score += 3
    return score


def _merge_with_next(cur: VisualScene, nxt: VisualScene) -> VisualScene:
    """Merges nxt into cur while preserving word indices and narration excerpt union."""
    new_end = round(float(nxt.end), 2)
    new_dur = round(max(0.5, new_end - float(cur.start)), 2)
    merged_excerpt = " ".join(
        p for p in ((cur.narration_excerpt or "").strip(), (nxt.narration_excerpt or "").strip()) if p
    ).strip()
    return cur.model_copy(
        update={
            "end": new_end,
            "duration": new_dur,
            "end_word_index": nxt.end_word_index if nxt.end_word_index is not None else cur.end_word_index,
            "end_word": nxt.end_word or cur.end_word,
            "narration_excerpt": merged_excerpt,
        }
    )


def enforce_quotas_spacing_and_durations(
    scenes: List[VisualScene],
    narration_duration: Optional[float] = None,
    min_spacing_seconds: float = MIN_DATA_SPACING_SECONDS,
) -> List[VisualScene]:
    """
    Deterministic Stage 2 post-pass for `animal_documentary`:
    - Normalizes visual_modality to the 7 allowed types.
    - Enforces hook rule (first 30s still/motion only unless explicit number).
    - Enforces pro-rata max quotas and promotes unused explicit-number/map scenes if under min.
    - Enforces spacing >= min_spacing_seconds and never two data/map scenes back-to-back.
    - Merges too-short (<4.0s) data/map scenes with the following beat, then renumbers once.
    """
    if not scenes:
        return []

    total_dur = float(narration_duration or scenes[-1].end or 0.0)
    quotas = compute_quotas(total_dur)
    dc_min, dc_max = quotas["data_charts"]
    mp_min, mp_max = quotas["maps"]
    mo_min, mo_max = quotas["motion_clips"]

    # 1. Normalize types + disable motion_clip + hook rule
    for sc in scenes:
        vt = (sc.visual_modality or "still_image").strip().lower()
        if vt not in TYPED_VISUAL_TYPES or vt == "motion_clip":
            vt = "still_image"
        if float(sc.start) < HOOK_SECONDS and vt in DATA_MAP_TYPES:
            # Allow opening hook animated clip whenever it has a verifiable number OR (for maps) a real place/spread word
            txt_check = f"{sc.narration_excerpt} {getattr(sc, 'data_hint', '')}".lower()
            has_place = any(w in txt_check for w in _SPREAD_WORDS)
            if vt in MAP_TYPES and not has_place:
                vt = "still_image"
            elif vt in DATA_CHART_TYPES and not _has_explicit_number(sc.narration_excerpt):
                vt = "still_image"
        if vt in DATA_CHART_TYPES and not _has_explicit_number(f"{sc.narration_excerpt} {getattr(sc, 'data_hint', '')}"):
            vt = "still_image"
        sc.visual_modality = vt

    # 2. Cap data_charts to max (keep strongest)
    chart_cands = sorted(
        [s for s in scenes if s.visual_modality in DATA_CHART_TYPES],
        key=lambda s: _scene_score(s, "data_charts"),
        reverse=True,
    )
    for sc in chart_cands[dc_max:]:
        sc.visual_modality = "still_image"

    # Promote unused explicit-number scenes if below dc_min (never fabricate if no numbers!)
    current_charts = sum(1 for s in scenes if s.visual_modality in DATA_CHART_TYPES)
    if current_charts < dc_min:
        promotable = [
            s for s in scenes
            if s.visual_modality == "still_image"
            and float(s.start) >= HOOK_SECONDS
            and _has_explicit_number(s.narration_excerpt)
        ]
        promotable.sort(key=lambda s: _scene_score(s, "data_charts"), reverse=True)
        for sc in promotable:
            if current_charts >= dc_min:
                break
            sc.visual_modality = "bar_chart" if any(w in sc.narration_excerpt.lower() for w in _COMPARE_WORDS) else "data_card"
            if not sc.data_hint:
                sc.data_hint = sc.narration_excerpt.strip()
            current_charts += 1

    # 3. Cap maps to max (keep strongest)
    map_cands = sorted(
        [s for s in scenes if s.visual_modality in MAP_TYPES],
        key=lambda s: _scene_score(s, "maps"),
        reverse=True,
    )
    for sc in map_cands[mp_max:]:
        sc.visual_modality = "still_image"

    # Promote unused spread/territory scenes if below mp_min
    current_maps = sum(1 for s in scenes if s.visual_modality in MAP_TYPES)
    if current_maps < mp_min:
        promotable_m = [
            s for s in scenes
            if s.visual_modality == "still_image"
            and float(s.start) >= HOOK_SECONDS
            and any(w in s.narration_excerpt.lower() for w in _SPREAD_WORDS)
        ]
        promotable_m.sort(key=lambda s: _scene_score(s, "maps"), reverse=True)
        for sc in promotable_m:
            if current_maps >= mp_min:
                break
            sc.visual_modality = "map_spread" if ("spread" in sc.narration_excerpt.lower() or "ausbreit" in sc.narration_excerpt.lower() or "verbreit" in sc.narration_excerpt.lower()) else "territory_markers"
            if not sc.data_hint:
                sc.data_hint = sc.narration_excerpt.strip()
            current_maps += 1

    # 4. Enforce spacing >= min_spacing_seconds & no two data/map scenes back-to-back
    last_data_start: Optional[float] = None
    prev_was_data = False
    for sc in scenes:
        if sc.visual_modality in DATA_MAP_TYPES:
            too_close = (last_data_start is not None) and ((float(sc.start) - last_data_start) < min_spacing_seconds)
            if prev_was_data or too_close:
                sc.visual_modality = "still_image"
                prev_was_data = False
            else:
                last_data_start = float(sc.start)
                prev_was_data = True
        else:
            prev_was_data = False

    # 5. Cap motion_clips to max
    motion_cands = sorted(
        [s for s in scenes if s.visual_modality == "motion_clip"],
        key=lambda s: _scene_score(s, "motion_clips"),
        reverse=True,
    )
    for sc in motion_cands[mo_max:]:
        sc.visual_modality = "still_image"

    # 6. Duration floor: merge too-short (<4.0s) data/map scenes with following beat
    merged_scenes: List[VisualScene] = []
    i = 0
    while i < len(scenes):
        cur = scenes[i]
        if cur.visual_modality in DATA_MAP_TYPES:
            while cur.duration < DATA_MIN_DURATION and (i + 1) < len(scenes):
                nxt = scenes[i + 1]
                if nxt.visual_modality in DATA_MAP_TYPES:
                    break
                cur = _merge_with_next(cur, nxt)
                i += 1
                if cur.duration >= DATA_MAX_DURATION:
                    break
        merged_scenes.append(cur)
        i += 1

    # 6b. No repeated identical counter figure + visual_type > 2x per film
    from backend.pipeline.script_truth import (
        enforce_no_repeated_counters,
        enforce_still_cadence,
        find_consecutive_similar_stills,
    )
    dropped_dups = enforce_no_repeated_counters(merged_scenes, max_same_figure_type=2)
    if dropped_dups:
        print(f"[AnimalDocPlanner] Downgraded duplicate counter scene(s): {', '.join(dropped_dups)}")

    # 6c. Cadence guard: split longest still beats if average still duration > 4.0s
    merged_scenes = enforce_still_cadence(merged_scenes, max_avg_still_duration=4.0)

    # 7. Renumber scene_id and index cleanly once
    for idx, sc in enumerate(merged_scenes, start=1):
        sc.scene_id = f"{idx:03d}"
        sc.index = idx

    dup_stills = find_consecutive_similar_stills(merged_scenes)
    if dup_stills:
        print(f"[AnimalDocPlanner] Warning: {len(dup_stills)} consecutive similar still pair(s) flagged: {dup_stills[:5]}")

    c_final = sum(1 for s in merged_scenes if s.visual_modality in DATA_CHART_TYPES)
    m_final = sum(1 for s in merged_scenes if s.visual_modality in MAP_TYPES)
    mo_final = sum(1 for s in merged_scenes if s.visual_modality == "motion_clip")
    still_durs = [s.duration for s in merged_scenes if s.visual_modality == "still_image"]
    avg_still = (sum(still_durs) / len(still_durs)) if still_durs else 0.0
    print(
        f"[AnimalDocPlanner] Planned {len(merged_scenes)} scenes "
        f"(charts/cards={c_final} [target {dc_min}-{dc_max}], "
        f"maps={m_final} [target {mp_min}-{mp_max}], "
        f"motion_clips={mo_final} [target {mo_min}-{mo_max}], "
        f"avg_still={avg_still:.2f}s)."
    )
    return merged_scenes
