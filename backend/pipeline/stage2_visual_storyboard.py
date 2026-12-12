"""
Stage 2: Visual Storyboard Module for PromptBeast.
Converts narration and visual ideas into an optimized structured storyboard
with precise timestamps, concrete visual descriptions, camera framing, and bible references.
Does NOT generate image prompts at this stage.
"""
import json
import math
import re
from pathlib import Path
from typing import List, Optional, Dict, Any, Callable

from app.models.scene import VisualScene
from app.models.planning import StoryIntelligence, ScriptAnalysis
from app.models.timeline import NarrationData
from app.models.presets import VisualStylePreset
from app.models.project import ProjectConfig
from app.core.narration_workflow import parse_visual_breakdown_text, align_visuals_with_timestamps
from backend.inference.engine import BaseInferenceEngine


class Stage2VisualStoryboard:
    """
    Stage 2: Builds an optimized visual storyboard matching visuals to narration timing,
    preserving character and environment continuity without generating image prompts.
    """

    @classmethod
    def execute(
        cls,
        story_intelligence: StoryIntelligence,
        narration: Optional[NarrationData] = None,
        story_text: str = "",
        user_visual_ideas: Optional[str] = None,
        style_preset: Optional[VisualStylePreset] = None,
        config: Optional[ProjectConfig] = None,
        engine: Optional[BaseInferenceEngine] = None,
        min_duration: float = 2.0,
        max_duration: float = 6.0,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> List[VisualScene]:
        """
        Builds the complete structured visual storyboard.
        """
        # Determine duration limits from config if available
        if config:
            min_dur = getattr(config, "min_duration", min_duration) or min_duration
            max_dur = getattr(config, "max_duration", max_duration) or max_duration
        else:
            min_dur = min_duration
            max_dur = max_duration

        scenes: List[VisualScene] = []

        # Case A: User supplied visual breakdown ideas (e.g. sample data.txt)
        if user_visual_ideas and user_visual_ideas.strip():
            items = parse_visual_breakdown_text(user_visual_ideas.strip())
            if items:
                scenes = align_visuals_with_timestamps(
                    visual_items=items,
                    narration=narration,
                    total_audio_duration=narration.duration_seconds if narration else None
                )

        # Case B: No user breakdown, plan scenes dynamically from narration segments / sentences
        used_auto_plan = False
        if not scenes:
            used_auto_plan = True
            scenes = cls._plan_scenes_from_narration(
                story_intelligence=story_intelligence,
                narration=narration,
                story_text=story_text,
                min_dur=min_dur,
                max_dur=max_dur
            )

        is_animal_doc = bool(style_preset and getattr(style_preset, "id", "") == "animal_documentary")

        # Animal Documentary: align scene Words strictly to master script BEFORE LLM planning
        # (transcript speech.json is used for timing boundaries only, never for numbers/names/text).
        if is_animal_doc and scenes and (story_text or "").strip():
            from backend.pipeline.script_truth import align_scenes_to_script
            scenes = align_scenes_to_script(scenes, story_text)

        # If scenes were sliced automatically and an LLM engine is available,
        # write concrete visual scene descriptions with ±3 lines of context and bible awareness.
        if used_auto_plan and scenes and engine is not None:
            cls._write_visual_scenes_with_llm(
                scenes=scenes,
                story_intelligence=story_intelligence,
                style_preset=style_preset,
                engine=engine,
                progress_callback=progress_callback,
                cancel_check=cancel_check,
            )

        # Enhance scenes with bible references, characters, environments, and visual descriptions
        cls._enrich_scenes_with_intelligence(scenes, story_intelligence)

        # Animal Documentary only: sanitize real-person faces + enforce quotas/spacing/cadence/unique stills
        if is_animal_doc and scenes:
            from backend.pipeline.animal_doc_planner import enforce_quotas_spacing_and_durations
            from backend.pipeline.script_truth import check_and_sanitize_real_person_faces
            if (story_text or "").strip():
                flagged_faces = check_and_sanitize_real_person_faces(scenes, story_text, sanitize=True)
                if flagged_faces:
                    print(f"[Stage2VisualStoryboard] Sanitized real-person face descriptions in scenes: {', '.join(flagged_faces)}")
            nar_dur = narration.duration_seconds if narration and narration.duration_seconds else (scenes[-1].end if scenes else 0.0)
            scenes = enforce_quotas_spacing_and_durations(scenes, narration_duration=nar_dur)

        # Seamless timeline: heal natural sentence pauses (gaps <= 2.0s) between scenes
        for i in range(len(scenes) - 1):
            curr_s = scenes[i]
            next_s = scenes[i + 1]
            gap = float(next_s.start) - float(curr_s.end)
            if 0.0 < gap <= 2.0:
                curr_s.end = round(float(next_s.start), 2)
                curr_s.duration = round(float(curr_s.end) - float(curr_s.start), 2)

        return scenes

    @classmethod
    def _plan_scenes_from_narration(
        cls,
        story_intelligence: StoryIntelligence,
        narration: Optional[NarrationData],
        story_text: str,
        min_dur: float,
        max_dur: float
    ) -> List[VisualScene]:
        scenes: List[VisualScene] = []

        if narration and narration.words:
            # Group words into 2.0s - 4.0s visual pacing chunks
            words = narration.words
            chunk_words = []
            chunk_start = words[0].start
            w_start_idx = 0

            for idx, w in enumerate(words):
                chunk_words.append(w.word)
                curr_dur = w.end - chunk_start
                is_sentence_end = w.word.rstrip().endswith((".", "!", "?"))
                is_clause_end = w.word.rstrip().endswith((",", ";", ":"))
                is_last_word = (idx == len(words) - 1)

                should_split = False
                if curr_dur >= max_dur:
                    should_split = True
                elif curr_dur >= min_dur and (is_sentence_end or is_clause_end):
                    should_split = True
                elif is_last_word:
                    should_split = True

                if should_split and chunk_words:
                    s_id = f"{len(scenes) + 1:03d}"
                    seg_text = " ".join(chunk_words).strip()
                    end_time = w.end
                    dur = max(0.5, round(end_time - chunk_start, 2))

                    scenes.append(VisualScene(
                        scene_id=s_id,
                        index=len(scenes) + 1,
                        start=round(chunk_start, 2),
                        end=round(end_time, 2),
                        duration=dur,
                        start_word_index=w_start_idx,
                        end_word_index=idx,
                        narration_excerpt=seg_text,
                        visual_subject=f"Visual scene: {seg_text[:70]}",
                        visual_idea=f"Depicts: {seg_text}",
                        visual_description=f"Action and environment illustrating {seg_text}",
                        prompt="",
                        generation_status="pending"
                    ))

                    # Reset for next chunk
                    chunk_words = []
                    w_start_idx = idx + 1
                    if idx + 1 < len(words):
                        chunk_start = words[idx + 1].start
        else:
            # Script-only mode: slice sentences on clause boundaries and 6-9 word beats (2.0s - 4.0s)
            text = story_text or story_intelligence.story_summary
            raw_clauses = [c.strip() for c in re.split(r"(?<=[.!?,;:\u2014])\s+", text) if c.strip()]
            if not raw_clauses:
                raw_clauses = [text] if text else ["Opening establishing shot."]

            # Target 5-10 words (2-4s) on clause boundaries, flexible up to 14 words (~5.6s) to keep phrases intact
            chunks: List[str] = []
            buf: List[str] = []
            for clause in raw_clauses:
                c_words = clause.split()
                if len(c_words) > 14:
                    if buf:
                        chunks.append(" ".join(buf))
                        buf = []
                    for j in range(0, len(c_words), 10):
                        sub = c_words[j:j + 10]
                        if len(sub) < 4 and chunks:
                            chunks[-1] = chunks[-1] + " " + " ".join(sub)
                        else:
                            chunks.append(" ".join(sub))
                else:
                    if buf and len(buf) + len(c_words) <= 10:
                        buf.extend(c_words)
                    else:
                        if buf:
                            chunks.append(" ".join(buf))
                        buf = list(c_words)
            if buf:
                if len(buf) < 4 and chunks:
                    chunks[-1] = chunks[-1] + " " + " ".join(buf)
                else:
                    chunks.append(" ".join(buf))

            curr_t = 0.0
            words_per_sec = 2.5
            for i, chunk_text in enumerate(chunks):
                s_id = f"{i + 1:03d}"
                est_dur = round(max(min_dur, min(max_dur, len(chunk_text.split()) / words_per_sec)), 2)
                start_t = curr_t
                end_t = curr_t + est_dur
                curr_t = end_t
                scenes.append(VisualScene(
                    scene_id=s_id,
                    index=i + 1,
                    start=round(start_t, 2),
                    end=round(end_t, 2),
                    duration=est_dur,
                    narration_excerpt=chunk_text,
                    visual_subject=f"Visual scene: {chunk_text[:70]}",
                    visual_idea=f"Depicts: {chunk_text}",
                    visual_description=f"Action and environment illustrating {chunk_text}",
                    prompt="",
                    generation_status="pending"
                ))

        # Seamless timeline: heal natural sentence pauses (gaps <= 2.0s) between scenes
        for i in range(len(scenes) - 1):
            curr_s = scenes[i]
            next_s = scenes[i + 1]
            gap = float(next_s.start) - float(curr_s.end)
            if 0.0 < gap <= 2.0:
                curr_s.end = round(float(next_s.start), 2)
                curr_s.duration = round(float(curr_s.end) - float(curr_s.start), 2)

        return scenes

    @classmethod
    def _enrich_scenes_with_intelligence(
        cls,
        scenes: List[VisualScene],
        story_intelligence: StoryIntelligence
    ):
        """
        Attaches character tags, environment IDs, and camera framing suggestions
        from StoryIntelligence to each scene based on narrative matching.
        """
        chars = story_intelligence.characters or []
        envs = story_intelligence.environments or []

        for idx, scene in enumerate(scenes):
            combined_text = f"{scene.narration_excerpt} {scene.visual_idea} {scene.visual_subject} {scene.visual_description}".lower()

            # Detect characters (preserve LLM-assigned characters if present)
            if not scene.character_ids:
                found_chars = []
                for c in chars:
                    c_name = str(c.get("name", "")).strip()
                    if c_name and c_name.lower() in combined_text:
                        found_chars.append(c_name)
                scene.character_ids = found_chars

            # Detect primary location (never force envs[0] onto unrelated scenes!)
            if not scene.environment or scene.environment == "Story environment":
                found_env = None
                for e in envs:
                    e_name = str(e.get("name", "")).strip()
                    if e_name and e_name.lower() in combined_text:
                        found_env = e_name
                        break
                scene.location_id = found_env or scene.location_id
                scene.environment = found_env or ""
            elif not scene.location_id:
                scene.location_id = scene.environment

            # Enrich visual description and composition
            if not scene.visual_description:
                scene.visual_description = scene.visual_idea or f"Visual depiction of: {scene.narration_excerpt[:80]}"

            if not scene.composition:
                # Alternate dynamic camera compositions
                shot_rotations = [
                    "Wide cinematic establishing shot, eye-level framing",
                    "Medium shot capturing physical action and immediate surroundings",
                    "Close-up focal shot emphasizing tension, expression, or key prop",
                    "Low-angle dramatic perspective emphasizing scale and atmosphere",
                    "Over-the-shoulder perspective framing subject against environment"
                ]
                scene.composition = shot_rotations[idx % len(shot_rotations)]

    @classmethod
    def _format_bible_context(cls, intel: StoryIntelligence) -> str:
        """Summarizes Stage 1 StoryIntelligence into compact context for storyboard writing."""
        parts = []
        if intel.story_summary:
            parts.append(f"Summary: {intel.story_summary[:400]}")
        if intel.historical_or_setting_period:
            parts.append(f"Setting/Period: {intel.historical_or_setting_period}")
        if intel.characters:
            char_lines = [
                f"- {c.get('name', 'Character')}: {c.get('physical_description', '')} | Gear: {c.get('clothing_and_gear', '')}".strip()
                for c in intel.characters[:8]
            ]
            parts.append("Characters:\n" + "\n".join(char_lines))
        if intel.environments:
            env_lines = [
                f"- {e.get('name', 'Location')}: {e.get('architectural_style', '')} | {e.get('lighting_and_atmosphere', '')}".strip()
                for e in intel.environments[:8]
            ]
            parts.append("Environments:\n" + "\n".join(env_lines))
        if intel.objects_and_props:
            obj_lines = [
                f"- {o.get('name', 'Object')}: {o.get('visual_description', '')}".strip()
                for o in intel.objects_and_props[:8]
            ]
            parts.append("Key Props:\n" + "\n".join(obj_lines))
        if intel.visual_continuity_rules:
            parts.append("Continuity Rules: " + "; ".join(str(r) for r in intel.visual_continuity_rules[:6]))
        return "\n".join(parts) or "(No additional bible context)"

    @classmethod
    def _load_animal_doc_system_prompt(cls) -> str:
        prompt_file = Path("config/system_prompts/animal_documentary_storyboard.txt")
        if prompt_file.exists():
            try:
                return prompt_file.read_text(encoding="utf-8").strip()
            except Exception:
                pass
        return (
            "You are a master storyboard director for a photorealistic German wildlife documentary channel. "
            "Assign each scene a visual_type (still_image, motion_clip, bar_chart, chart, map_spread, "
            "territory_markers, data_card) and return ONLY a valid JSON array."
        )

    @classmethod
    def _describe_scene_batch(
        cls,
        batch: List[VisualScene],
        all_scenes: List[VisualScene],
        index_of: Dict[str, int],
        bible_ctx: str,
        engine: BaseInferenceEngine,
        context_window: int = 3,
        is_animal_doc: bool = False,
    ) -> Dict[str, Dict[str, Any]]:
        """Requests concrete visual descriptions for one batch with ±context_window lines."""
        first_idx = index_of[batch[0].scene_id]
        last_idx = index_of[batch[-1].scene_id]
        before = all_scenes[max(0, first_idx - context_window):first_idx]
        after = all_scenes[last_idx + 1:last_idx + 1 + context_window]

        ctx_before = "\n".join(f"  ({s.scene_id}) {s.narration_excerpt}" for s in before) or "  (start of story)"
        ctx_after = "\n".join(f"  ({s.scene_id}) {s.narration_excerpt}" for s in after) or "  (end of story)"
        target_lines = "\n".join(f"{s.scene_id}: {s.narration_excerpt}" for s in batch)

        if is_animal_doc:
            system_prompt = cls._load_animal_doc_system_prompt()
            user_prompt = f"""STORY & PRODUCTION BIBLE:
{bible_ctx}

CONTEXT BEFORE (read-only, do not output):
{ctx_before}

LINES TO STORYBOARD (answer EVERY scene_id):
{target_lines}

CONTEXT AFTER (read-only, do not output):
{ctx_after}

Return ONLY a JSON array of objects, one per target line:
[{{"scene_id": "001", "visual_type": "still_image|motion_clip|bar_chart|chart|map_spread|territory_markers|data_card", "data_hint": "exact numbers/labels/places from narration or empty", "source_hint": "exact Quelle from script/Bible or empty", "environment": "exact German habitat or data card", "characters": ["species/character if present"], "visual_subject": "short concrete subject", "visual_idea": "one-line visual concept", "visual_description": "concrete present-tense visual scene", "camera_framing": "shot type & angle"}}]"""
        else:
            system_prompt = (
                "You are a master visual storyboard director. For each numbered narration line, "
                "design a concrete, distinct on-screen visual scene grounded in the Production Bibles. "
                "NEVER repeat or copy the narration text. Return ONLY a valid JSON array."
            )
            user_prompt = f"""STORY & PRODUCTION BIBLE:
{bible_ctx}

RULES:
1. Show the literal, concrete visual content of THAT narration line: specific subject, action, environment, lighting, weather, and named Bible props. NEVER write generic placeholders or echo the narration ("Depicts: ...").
2. Ground characters, locations, and props in the Production Bible above whenever applicable, and vary locations accurately as the story moves (do NOT repeat the same location for unrelated lines).
3. Abstract facts, numbers, dates, or transitions -> translate into one concrete, specific visual (e.g., ledgers, newspapers, maps, brass plaques, architecture, crowds, machinery) that fits the exact era and setting.
4. Maintain continuity of location, wardrobe, lighting, and characters with neighbouring lines unless the narration shifts.
5. NEVER include written text instructions, speech bubbles, split panels, or art-style/medium words (no "photorealistic", "3D", "cartoon", "illustration").
6. Keep visual_description to 2-3 vivid present-tense sentences (35-65 words).

CONTEXT BEFORE (read-only, do not output):
{ctx_before}

LINES TO STORYBOARD (answer EVERY scene_id):
{target_lines}

CONTEXT AFTER (read-only, do not output):
{ctx_after}

Return ONLY a JSON array of objects, one per target line:
[{{"scene_id": "001", "environment": "exact Bible location or specific setting", "characters": ["Bible character name if present"], "visual_subject": "short concrete subject", "visual_idea": "one-line visual concept", "visual_description": "concrete present-tense visual scene", "camera_framing": "shot type & angle"}}]"""

        raw = engine.generate_text(
            prompt=user_prompt,
            system_prompt=system_prompt,
            temperature=0.3,
            max_tokens=16384,
        )
        parsed = BaseInferenceEngine.repair_and_parse_json(raw)
        items = parsed.get("items", parsed) if isinstance(parsed, dict) else parsed
        if isinstance(parsed, dict) and not isinstance(items, list):
            for v in parsed.values():
                if isinstance(v, list):
                    items = v
                    break

        wanted = {s.scene_id for s in batch}
        out: Dict[str, Dict[str, Any]] = {}
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                sid = str(item.get("scene_id", "")).strip()
                if sid not in wanted and sid.isdigit():
                    sid = f"{int(sid):03d}"
                if sid in wanted and item.get("visual_description"):
                    raw_chars = item.get("characters") or []
                    if isinstance(raw_chars, str):
                        raw_chars = [c.strip() for c in raw_chars.split(",") if c.strip()]
                    out[sid] = {
                        "visual_type": str(item.get("visual_type", "")).strip(),
                        "data_hint": str(item.get("data_hint", "")).strip(),
                        "source_hint": str(item.get("source_hint", "")).strip(),
                        "environment": str(item.get("environment", "")).strip(),
                        "characters": [str(c).strip() for c in raw_chars if str(c).strip()] if isinstance(raw_chars, list) else [],
                        "visual_subject": str(item.get("visual_subject", "")).strip(),
                        "visual_idea": str(item.get("visual_idea", "")).strip(),
                        "visual_description": str(item.get("visual_description", "")).strip(),
                        "camera_framing": str(item.get("camera_framing", "")).strip(),
                    }
        return out

    @classmethod
    def _derive_batch_size(cls, engine: BaseInferenceEngine, requested: int = 30) -> int:
        """Derives storyboard batch size from the engine's current output token cap (up to 30 for Gemini)."""
        cap = 950
        accessor = getattr(engine, "current_effective_max_tokens", None)
        if callable(accessor):
            try:
                cap = int(accessor(950))
            except Exception:
                cap = 950
        # ~190 output tokens per storyboard scene JSON object
        return max(2, min(int(requested), cap // 190))

    @classmethod
    def _write_visual_scenes_with_llm(
        cls,
        scenes: List[VisualScene],
        story_intelligence: StoryIntelligence,
        style_preset: Optional[VisualStylePreset],
        engine: BaseInferenceEngine,
        batch_size: int = 30,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Populates concrete visual descriptions on sliced scenes using batched LLM calls."""
        is_animal_doc = bool(style_preset and getattr(style_preset, "id", "") == "animal_documentary")
        bible_ctx = cls._format_bible_context(story_intelligence)
        index_of = {s.scene_id: i for i, s in enumerate(scenes)}
        results: Dict[str, Dict[str, Any]] = {}
        total = len(scenes)

        idx = 0
        while idx < total:
            if cancel_check and cancel_check():
                return
            step = cls._derive_batch_size(engine, batch_size)
            batch = scenes[idx:idx + step]
            try:
                results.update(cls._describe_scene_batch(batch, scenes, index_of, bible_ctx, engine, is_animal_doc=is_animal_doc))
            except Exception as exc:
                print(f"[Stage2VisualStoryboard] Batch {batch[0].scene_id}-{batch[-1].scene_id} failed: {exc}")
            idx += len(batch)
            if progress_callback:
                progress_callback(min(idx, total), total, f"Writing storyboard scenes ({min(idx, total)}/{total})...")

        # Retry passes for any scenes missed in pass 1 (progressively smaller batches)
        for retry_cap in (10, 3):
            missing = [s for s in scenes if s.scene_id not in results]
            if not missing:
                break
            retry_idx = 0
            while retry_idx < len(missing):
                if cancel_check and cancel_check():
                    return
                step = min(retry_cap, cls._derive_batch_size(engine, retry_cap))
                batch = missing[retry_idx:retry_idx + step]
                try:
                    results.update(cls._describe_scene_batch(batch, scenes, index_of, bible_ctx, engine, is_animal_doc=is_animal_doc))
                except Exception as exc:
                    print(f"[Stage2VisualStoryboard] Retry batch failed: {exc}")
                retry_idx += len(batch)
                if progress_callback:
                    progress_callback(len(results), total, f"Refining storyboard scenes ({len(results)}/{total})...")

        for scene in scenes:
            data = results.get(scene.scene_id)
            if not data:
                continue
            if is_animal_doc and data.get("visual_type"):
                scene.visual_modality = data["visual_type"]
            if is_animal_doc and data.get("data_hint"):
                scene.data_hint = data["data_hint"]
            if is_animal_doc and data.get("source_hint"):
                scene.source_hint = data["source_hint"]
            if data.get("environment"):
                scene.environment = data["environment"]
                scene.location_id = data["environment"]
            if data.get("characters"):
                scene.character_ids = data["characters"]
            if data.get("visual_subject"):
                scene.visual_subject = data["visual_subject"]
            if data.get("visual_idea"):
                scene.visual_idea = data["visual_idea"]
            if data.get("visual_description"):
                scene.visual_description = data["visual_description"]
            if data.get("camera_framing"):
                scene.composition = data["camera_framing"]

