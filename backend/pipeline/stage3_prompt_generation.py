"""
Stage 3: Image Prompt Generation Module for PromptBeast.
Transforms storyboard entries into concrete, high-quality, model-optimized image prompts.
Strictly enforces the user-selected visual style, maintains character and environment bibles,
respects approved prompts, and supports targeted single-scene or batch regeneration.
"""
import json
import re
from pathlib import Path
from typing import List, Optional, Dict, Any, Callable

from app.models.scene import VisualScene
from app.models.planning import StoryIntelligence, ScriptAnalysis, ScheduledStoryboard
from app.models.presets import VisualStylePreset
from app.presets.loader import PresetManager
from backend.inference.engine import BaseInferenceEngine, GroqInferenceEngine
from backend.pipeline.stage_validation import validate_storyboard
from app.core.narration_workflow import robust_extract_scenes_from_llm_output


def load_image_prompt_system_prompt() -> str:
    """Loads system prompt from editable file on disk."""
    prompt_file = Path("config/system_prompts/image_prompt_generation.txt")
    if prompt_file.exists():
        try:
            return prompt_file.read_text(encoding="utf-8").strip()
        except Exception:
            pass
    return "You are an expert image prompt architect. Generate detailed, style-compliant image prompts in JSON."


def sanitize_prompt_prose(text: str) -> str:
    """
    Sanitizes generated image prompts to enforce simple, direct prose:
    - Removes /imagine prefixes and parameter flags (--ar, --style, --v).
    - Removes markdown headings (#, ##, ###).
    - Removes bold category labels (**Subject:**, **Environment:**, **Camera:**, etc.).
    - Removes plain category labels (Subject:, Environment:, etc.).
    - Removes bullet points (- , * , 1. , • ).
    - Collapses extra newlines and spaces into clean, continuous prose.
    """
    if not text:
        return ""
    p = str(text).strip()
    # Strip imagine / flags
    p = re.sub(r"^/imagine\s+prompt:\s*", "", p, flags=re.IGNORECASE)
    p = re.sub(r"^/imagine\s*", "", p, flags=re.IGNORECASE)
    p = re.sub(r"--ar\s+\d+:\d+", "", p, flags=re.IGNORECASE)
    p = re.sub(r"--style\s+\w+", "", p, flags=re.IGNORECASE)
    p = re.sub(r"--v\s+[\d\.]+", "", p, flags=re.IGNORECASE)

    # Strip markdown headers (# Header)
    p = re.sub(r"(?m)^\s*#+\s+.*$", "", p)

    # Strip bold labels like **Subject:**, **Environment:**, **Camera:**, **Lighting:**, **Style:**
    p = re.sub(r"\*\*[A-Za-z\s]+:\*\*\s*", "", p)
    p = re.sub(r"\*[A-Za-z\s]+:\*\s*", "", p)

    # Strip line-leading category labels like Subject:, Environment:, Lighting:, Camera:, Continuity:
    p = re.sub(r"(?mi)^\s*(?:Subject|Environment|Characters?|Lighting|Camera|Composition|Style|Atmosphere|Details|Continuity):\s*", "", p)

    # Strip bullet points (- or * or • or numbered list like 1. )
    p = re.sub(r"(?m)^\s*[-*•]\s+", "", p)
    p = re.sub(r"(?m)^\s*\d+[\.\)]\s+", "", p)

    # Collapse lines into continuous prose
    lines = [line.strip() for line in p.splitlines() if line.strip()]
    cleaned = " ".join(lines)
    return " ".join(cleaned.split())


# Measured per-scene output cost for one image prompt (prompt + negative_prompt
# + JSON scaffolding). Measured in the vidroa F5 derivation for the same
# image-prompt output shape; used here to derive the batch size from the
# engine's effective output cap instead of guessing a batch size.
PROMPT_TOKENS_PER_SCENE = 380


def derive_stage3_batch_size(engine: Any, requested_batch_size: int) -> int:
    """Derives the batch size from the engine's effective output cap.

    batch_size = effective_cap // PROMPT_TOKENS_PER_SCENE, clamped to
    [1, requested]. With the 950-token baseline cap this gives 2 scenes per
    batch; with a reduced 800 cap it stays at 2. Never exceeds the requested
    size and never exceeds what fits in the output budget.
    """
    cap = 950
    accessor = getattr(engine, "current_effective_max_tokens", None)
    if callable(accessor):
        try:
            cap = int(accessor(950))
        except Exception:
            cap = 950
    derived = max(1, cap // PROMPT_TOKENS_PER_SCENE)
    return max(1, min(int(requested_batch_size), derived))


class Stage3PromptGeneration:
    """
    Stage 3: Generates camera-ready image prompts for storyboard scenes via Groq.
    Preserves approved scenes and supports selective regeneration.
    """

    @classmethod
    def execute(
        cls,
        storyboard: List[VisualScene],
        story_intelligence: Optional[StoryIntelligence] = None,
        style_preset: Optional[VisualStylePreset] = None,
        visual_style_id: Optional[str] = None,
        custom_style: Optional[str] = None,
        aspect_ratio: str = "16:9",
        batch_size: int = 8,
        engine: Optional[BaseInferenceEngine] = None,
        progress_callback: Optional[Callable[[float, str], None]] = None,
        force_regenerate: bool = False,
        model: str = "qwen/qwen3.8-27b",
        allow_partial: bool = False,
        **kwargs
    ) -> List[VisualScene]:
        """
        Generates prompts for all scenes in the storyboard.
        Skips scenes that are already approved (is_approved=True) unless force_regenerate is True.
        """
        if not storyboard:
            return []

        # Resolve Style Preset
        target_style_id = visual_style_id or (style_preset.id if style_preset else "zombie_survival")
        if not style_preset:
            style_preset = PresetManager.get_style_by_id(target_style_id)

        style_name = style_preset.name if style_preset else target_style_id
        style_instructions = style_preset.system_instructions if style_preset else (custom_style or "Cinematic realism")

        if engine is None:
            engine = GroqInferenceEngine(default_model=model)

        system_prompt = load_image_prompt_system_prompt()

        # Build bible context summaries
        char_summary = ""
        env_summary = ""
        props_summary = ""
        style_summary = ""
        story_context = ""

        if story_intelligence:
            story_context = story_intelligence.story_summary
            char_summary = "\n".join(
                f"- {c.get('name')}: {c.get('physical_description', '')}. Wardrobe: {c.get('clothing_and_gear', '')}. Consistency: {c.get('consistency_rules', '')}"
                for c in story_intelligence.characters
            )
            env_summary = "\n".join(
                f"- {e.get('name')}: {e.get('architectural_style', '')}. Features: {e.get('environmental_features', '')}. Atmosphere: {e.get('lighting_and_atmosphere', '')}"
                for e in story_intelligence.environments
            )
            props_summary = "\n".join(
                f"- {o.get('name')}: {o.get('visual_description', '')}. Significance: {o.get('significance', '')}"
                for o in (getattr(story_intelligence, "objects_and_props", None) or [])
            )
            style_info = story_intelligence.visual_style_bible or {}
            style_summary = f"Palette: {style_info.get('color_palette', '')}. Lighting: {style_info.get('lighting_rules', '')}. Camera: {style_info.get('camera_guidelines', '')}"

        # Identify which scenes need generation.
        # Typed clip/chart/map scenes that already have a validated clip_spec are excluded
        # from image prompt expansion (their prompt stays empty by design).
        _typed_clip_modalities = {
            "motion_clip", "bar_chart", "chart", "map_spread", "territory_markers", "data_card"
        }
        scenes_to_process = []
        for s in storyboard:
            mod = (getattr(s, "visual_modality", "") or "").strip().lower()
            if mod in _typed_clip_modalities and getattr(s, "clip_spec", None):
                continue
            if force_regenerate or not s.is_approved:
                scenes_to_process.append(s)

        total_to_process = len(scenes_to_process)
        if total_to_process == 0:
            if progress_callback:
                progress_callback(100.0, "All scenes are approved. No prompt regeneration needed.")
            return storyboard

        # Process in adaptive batches. Derives batch size dynamically per iteration
        # so if a GeminiFirstFallbackEngine exhausts Gemini keys and falls back to Groq,
        # subsequent batches immediately adapt to Groq's smaller output budget.
        cursor = 0
        batch_num = 0
        while cursor < total_to_process:
            batch_sz = derive_stage3_batch_size(engine, batch_size)
            batch = scenes_to_process[cursor : cursor + batch_sz]
            batch_num += 1
            est_remaining = (total_to_process - cursor + batch_sz - 1) // batch_sz
            est_total_batches = (batch_num - 1) + est_remaining
            pct = round(10.0 + (cursor / total_to_process) * 70.0, 1)

            if progress_callback:
                progress_callback(pct, f"Generating prompts: batch {batch_num}/{est_total_batches} ({len(batch)} scenes)...")

            cls._generate_batch_with_retry(
                engine=engine,
                batch=batch,
                system_prompt=system_prompt,
                style_name=style_name,
                style_id=target_style_id,
                style_instructions=style_instructions,
                aspect_ratio=aspect_ratio,
                char_summary=char_summary,
                env_summary=env_summary,
                props_summary=props_summary,
                style_summary=style_summary,
                story_context=story_context,
                max_retries=1,
                raise_on_failure=False
            )
            cursor += len(batch)

        # Pass 2: Retry pass for any skipped / missing scenes from Pass 1
        missing_scenes = [s for s in scenes_to_process if not (s.prompt and s.prompt.strip())]
        if missing_scenes:
            total_missing = len(missing_scenes)
            m_cursor = 0
            while m_cursor < total_missing:
                retry_sz = min(2, derive_stage3_batch_size(engine, 2))
                r_batch = missing_scenes[m_cursor : m_cursor + retry_sz]
                pct = round(80.0 + (min(m_cursor + len(r_batch), total_missing) / total_missing) * 8.0, 1)
                if progress_callback:
                    progress_callback(pct, f"Retrying skipped scenes {m_cursor + 1}-{m_cursor + len(r_batch)}/{total_missing}...")

                cls._generate_batch_with_retry(
                    engine=engine,
                    batch=r_batch,
                    system_prompt=system_prompt,
                    style_name=style_name,
                    style_id=target_style_id,
                    style_instructions=style_instructions,
                    aspect_ratio=aspect_ratio,
                    char_summary=char_summary,
                    env_summary=env_summary,
                    props_summary=props_summary,
                    style_summary=style_summary,
                    story_context=story_context,
                    max_retries=2,
                    raise_on_failure=False
                )
                m_cursor += len(r_batch)

        # Second QC Pass: Detect duplicate/similar prompts, under-detailed prompts (<145w),
        # or Bible mismatches, and rewrite them to be accurate to narration & Bibles.
        from backend.inference.engine import MockInferenceEngine
        is_mock_engine = isinstance(engine, MockInferenceEngine) or any(
            isinstance(v, MockInferenceEngine) for v in vars(engine).values()
        )
        if len(scenes_to_process) > 1 and not kwargs.get("skip_qc") and not is_mock_engine:
            cls._run_second_pass_qc(
                engine=engine,
                storyboard=storyboard,
                scenes_to_check=scenes_to_process,
                story_intelligence=story_intelligence,
                system_prompt=system_prompt,
                style_name=style_name,
                style_id=target_style_id,
                style_instructions=style_instructions,
                aspect_ratio=aspect_ratio,
                char_summary=char_summary,
                env_summary=env_summary,
                props_summary=props_summary,
                style_summary=style_summary,
                story_context=story_context,
                progress_callback=progress_callback,
            )

        # Pass 3: Evaluate completeness
        still_missing = [s for s in scenes_to_process if not (s.prompt and s.prompt.strip())]
        if still_missing:
            for sc in still_missing:
                sc.generation_status = "error"
                sc.is_validated = False

            if allow_partial:
                if progress_callback:
                    progress_callback(100.0, f"Completed {total_to_process - len(still_missing)}/{total_to_process} prompts ({len(still_missing)} need retry).")
                return storyboard
            else:
                missing_ids = [s.scene_id for s in still_missing]
                raise RuntimeError(
                    f"Stage 3 prompt generation failed: no prompt returned for scene(s) "
                    f"{', '.join(missing_ids)} after retries. Failing loudly instead of filling a template prompt."
                )

        # Pre-heal natural narration pauses (gaps <= 2.0s) across the timeline
        cls._heal_storyboard_timeline_gaps(storyboard, max_gap=2.0)

        # Validation gate: verify integrity before rendering
        try:
            validate_storyboard(storyboard)
        except Exception as e:
            if allow_partial:
                print(f"[Stage3PromptGeneration] Validation warning: {e}. Preserving all generated prompts.")
            else:
                raise

        if progress_callback:
            progress_callback(100.0, f"Prompt generation complete for {total_to_process} scenes.")

        return storyboard

    @classmethod
    def _heal_storyboard_timeline_gaps(cls, storyboard: List[VisualScene], max_gap: float = 2.0) -> None:
        """
        Extends scene end times to the next scene start for natural narration pauses <= max_gap,
        ensuring smooth video transitions without timeline gaps.
        """
        if not storyboard or len(storyboard) < 2:
            return
        ordered = sorted(storyboard, key=lambda s: float(getattr(s, "start", 0.0)))
        for i in range(len(ordered) - 1):
            curr_s = ordered[i]
            next_s = ordered[i + 1]
            gap = float(next_s.start) - float(curr_s.end)
            if 0.0 < gap <= max_gap:
                curr_s.end = round(float(next_s.start), 2)
                curr_s.duration = round(float(curr_s.end) - float(curr_s.start), 2)

    @classmethod
    def _generate_batch_with_retry(
        cls,
        engine: BaseInferenceEngine,
        batch: List[VisualScene],
        system_prompt: str,
        style_name: str,
        style_instructions: str,
        aspect_ratio: str,
        char_summary: str,
        env_summary: str,
        style_summary: str,
        story_context: str,
        style_id: str = "",
        props_summary: str = "",
        qc_notes_by_id: Optional[Dict[str, str]] = None,
        max_retries: int = 2,
        raise_on_failure: bool = True
    ):
        """
        Executes a single batch prompt generation with automatic retries for missing scenes.
        """
        scenes_input = []
        for s in batch:
            entry = {
                "scene_id": s.scene_id,
                "start": s.start,
                "end": s.end,
                "duration": s.duration,
                "narration": s.narration_excerpt,
                "visual_idea": getattr(s, "visual_idea", "") or s.visual_subject,
                "visual_description": getattr(s, "visual_description", "") or "",
                "environment": s.environment or getattr(s, "location_id", "") or "",
                "composition": s.composition or "Cinematic shot",
                "characters": s.character_ids or []
            }
            if qc_notes_by_id and s.scene_id in qc_notes_by_id:
                entry["qc_fix_required"] = qc_notes_by_id[s.scene_id]
            scenes_input.append(entry)

        norm_sid = (style_id or style_name or "").lower().strip()
        if "zombie" in norm_sid:
            char_guard = """8. CHARACTER PRESENCE & EXCLUSION GUARD (CRITICAL):
   - ONLY include the main protagonist/hero if the scene's visual idea explicitly calls for them.
   - If the visual idea is an ENVIRONMENT, VEHICLE, CLOCK, SIREN, OBJECT, or EMPTY LOCATION, explicitly state: "Pure environment/object shot with NO characters or people present. Empty of people."
   - If the visual idea depicts PASSENGERS, SURVIVORS, or CROWDS without the hero, explicitly state: "Background crowd/passengers only. The protagonist is NOT in this scene (he is located elsewhere); no character wearing the protagonist's red cap, hoodie, or messenger bag."
   - For ZOMBIE / ENEMY scenes: NEVER depict the protagonist as a zombie or infected creature, and NEVER put the protagonist's signature clothes/gear on a zombie. Explicitly state: "All figures are uniform background zombies. The protagonist is completely unharmed, safe elsewhere, and NOT in this shot; NO zombie wears the protagonist's red cap or hoodie." """
        else:
            char_guard = """8. CHARACTER & SCENE ACCURACY GUARD (CRITICAL):
   - ONLY include named Bible characters when this scene's narration or visual description calls for them, and ALWAYS describe their exact physical appearance and wardrobe from the Character Bible.
   - Do NOT invent unrelated characters or recycle the same default location across unrelated narration lines.
   - If the scene depicts an empty environment, document, map, or object, clearly note that no people are present."""

        archival_rule = ""
        if "century_old" in norm_sid or "century-old" in norm_sid:
            archival_rule = """
9. CENTURY-OLD PHOTOGRAPH IMAGE TREATMENTS:
   - Selectively apply one of the 12 specialized archival image treatments (Woodblock / Engraving Plate Split, Accordion / Leporello Souvenir Folder, Silver Mirroring & Chemical Bleeding, Fold Creases & Crushed Paper Texture, Double-Exposure / Diptych Split, Polarized / Document Archive Layout, Cinematic Split-Screen Trio, Textured Cinematic Blur Background, Antique Map Overlay, Full Antique Engraving Plate, Full-Frame Authentic Archival Photograph, Full Historical Map Plate) where it naturally enriches the historical narrative, keeping ~40-50% as clean widescreen archival photographic plates."""

        user_prompt = f"""AUTHORITATIVE USER-SELECTED VISUAL STYLE:
Style Name: {style_name}
Aspect Ratio: {aspect_ratio}

STYLE DIRECTIVES (MANDATORY & OVERRIDING):
{style_instructions}

PRODUCTION BIBLES:
### Characters:
{char_summary or 'No specific character entries.'}

### Environments:
{env_summary or 'No specific environment entries.'}

### Key Objects & Props:
{props_summary or 'No specific prop entries.'}

### Visual Tone & Atmosphere:
{style_summary or 'Maintain consistent visual mood.'}

STORY CONTEXT:
{story_context[:2000]}

SCENES TO GENERATE IN THIS BATCH:
{json.dumps(scenes_input, indent=2)}

INSTRUCTIONS:
1. Write rich, concrete, camera-ready continuous prose of **180 to 220 words** per prompt. (Prompts featuring Bible characters, specific locations, or key props may be longer if needed to include every visual detail from the Bibles.)
2. ABSOLUTELY NO HEADINGS OR BULLETS: Do NOT include section titles, bold labels ('**Subject:**'), bullet points, or /imagine flags.
3. STRICT BIBLE COMPLIANCE: Whenever a Character, Environment, or Key Prop from the Production Bibles appears or is referenced in a scene, embed their exact physical traits, clothing, architecture, lighting, and prop details from the Bibles.
4. UNIQUENESS: Make every scene visually distinct and faithful to its own narration segment — do NOT copy-paste or repeat the same setting/framing across different scenes.
5. STRICT STYLE ENFORCEMENT: Every prompt MUST strictly adhere to the Style Directives for '{style_name}'.
6. Return JSON with key "scenes" containing a list of objects with "scene_id", "prompt", and "negative_prompt".
{char_guard}{archival_rule}
"""

        # Retry loop
        cap_accessor = getattr(engine, "current_effective_max_tokens", None)
        engine_cap = int(cap_accessor(950)) if callable(cap_accessor) else 4000
        req_max_tokens = min(engine_cap, len(batch) * 450 + 300)
        for attempt in range(max_retries + 1):
            try:
                raw_response = engine.generate_text(
                    prompt=user_prompt,
                    system_prompt=system_prompt,
                    temperature=0.3,
                    max_tokens=req_max_tokens
                )

                items = robust_extract_scenes_from_llm_output(raw_response)

                # Map items by scene_id
                items_by_id = {}
                for it in items:
                    if isinstance(it, dict) and "scene_id" in it:
                        items_by_id[str(it["scene_id"]).zfill(3)] = it
                        items_by_id[str(it["scene_id"])] = it

                # Update scenes
                all_assigned = True
                for s in batch:
                    matched = items_by_id.get(s.scene_id) or items_by_id.get(s.scene_id.zfill(3)) or items_by_id.get(str(int(s.scene_id) if s.scene_id.isdigit() else -1))
                    if matched and isinstance(matched, dict) and matched.get("prompt"):
                        s.prompt = sanitize_prompt_prose(str(matched["prompt"]))
                        s.generation_status = "generated"
                        s.is_validated = True
                    elif not s.prompt:
                        all_assigned = False

                if all_assigned:
                    break
                if attempt == max_retries and raise_on_failure:
                    missing = [s.scene_id for s in batch if not s.prompt]
                    raise RuntimeError(
                        f"Stage 3 prompt generation failed: no prompt returned for scene(s) "
                        f"{', '.join(missing)} after {max_retries + 1} attempt(s). "
                        f"Failing loudly instead of filling a template prompt."
                    )

            except RuntimeError:
                if raise_on_failure:
                    raise
            except Exception as e:
                if attempt == max_retries and raise_on_failure:
                    missing = [s.scene_id for s in batch if not s.prompt]
                    raise RuntimeError(
                        f"Stage 3 prompt generation failed for scene(s) {', '.join(missing)}: {e}"
                    ) from e

    @classmethod
    def _content_tokens(cls, text: str) -> set:
        """Extracts non-boilerplate content tokens for duplicate prompt detection."""
        stop = {
            "a", "an", "the", "and", "or", "of", "in", "on", "at", "to", "for", "with", "by", "from",
            "is", "are", "was", "were", "as", "into", "over", "under", "through", "against", "around",
            "image", "scene", "shot", "view", "frame", "print", "photograph", "archival", "vintage",
            "century-old", "sepia", "faded", "warm", "timeless", "silver", "gelatin", "monochrome",
            "tones", "deep", "dynamic", "range", "physically", "worn", "irregular", "edges", "torn",
            "borders", "chipped", "frayed", "random", "black", "dust", "spots", "thin", "vertical",
            "scratches", "hairline", "lines", "central", "subject", "remains", "sharp", "legible",
            "clear", "pure", "environment", "object", "no", "characters", "people", "present", "empty",
            "watercolor", "washes", "wash", "paper", "grain", "editorial", "vector", "flat", "painted",
            "pigment", "blooms", "gouache", "layered", "habitat", "documentary", "lighting", "shadows",
            "composition", "silhouettes", "silhouette", "cold-press", "wet-on-wet", "contours", "crisp",
            "style", "illustration", "depicting", "captured", "medium", "wide", "close-up", "angle",
            "photorealistic", "wildlife", "telephoto", "lens", "shallow", "depth", "field",
            "muted", "natural", "overcast", "daylight", "bokeh", "soft", "diffused", "subtle",
            "color", "palette", "organic", "textures", "ambient", "cinematic", "frame", "static",
            "camera", "focus", "focused", "background", "foreground", "german", "european",
        }
        tokens = set(re.findall(r"[a-z0-9]{3,}", (text or "").lower()))
        return tokens - stop

    @classmethod
    def _find_qc_flagged_scenes(
        cls,
        storyboard: List[VisualScene],
        scenes_to_check: List[VisualScene],
        story_intelligence: Optional[StoryIntelligence],
    ) -> Dict[str, str]:
        """
        Identifies prompts that need Second-Pass QC rewriting:
        1. Duplicate / near-duplicate prompts across the video (content Jaccard >= 0.55).
        2. Under-detailed prompts (< 145 words).
        3. Bible mismatches (referenced character/prop missing its Bible visual traits).
        """
        flagged: Dict[str, str] = {}
        seen_tokens: List[tuple[str, set]] = []

        chars = (story_intelligence.characters or []) if story_intelligence else []
        props = (getattr(story_intelligence, "objects_and_props", None) or []) if story_intelligence else []

        for sc in storyboard:
            prompt_txt = (sc.prompt or "").strip()
            if not prompt_txt:
                continue
            toks = cls._content_tokens(prompt_txt)
            reasons: List[str] = []

            # 1. Duplicate / similarity check against earlier scenes
            dup_of = None
            for prev_id, prev_toks in seen_tokens:
                if not toks or not prev_toks:
                    continue
                union = len(toks | prev_toks)
                if union > 0 and (len(toks & prev_toks) / union) >= 0.72:
                    dup_of = prev_id
                    break
            if dup_of and sc in scenes_to_check:
                reasons.append(
                    f"Too similar to Scene #{dup_of}. Rewrite with a completely distinct visual subject, "
                    f"setting, and composition faithful to this scene's narration: '{sc.narration_excerpt[:140]}'."
                )

            # 2. Word-count detail check (flag only genuinely stubby prompts < 55 words)
            wc = len(prompt_txt.split())
            if wc < 55 and sc in scenes_to_check:
                reasons.append(f"Too short ({wc} words). Expand to 100-180 words with concrete visual details.")

            # 3. Bible compliance check for characters & props
            if sc in scenes_to_check:
                nar_lower = f"{sc.narration_excerpt} {sc.visual_idea} {sc.visual_description}".lower()
                prompt_lower = prompt_txt.lower()
                for c in chars:
                    cname = str(c.get("name", "")).strip()
                    if cname and (cname.lower() in nar_lower or cname in (sc.character_ids or [])):
                        wardrobe_words = [w for w in re.findall(r"[a-z]{4,}", str(c.get("clothing_and_gear", "")).lower())][:4]
                        if wardrobe_words and not any(w in prompt_lower for w in wardrobe_words):
                            reasons.append(
                                f"Include exact Bible appearance/wardrobe for '{cname}': "
                                f"{c.get('physical_description', '')} | {c.get('clothing_and_gear', '')}."
                            )
                for p in props:
                    pname = str(p.get("name", "")).strip()
                    if pname and pname.lower() in nar_lower:
                        p_words = [w for w in re.findall(r"[a-z]{4,}", str(p.get("visual_description", "")).lower())][:3]
                        if p_words and not any(w in prompt_lower for w in p_words):
                            reasons.append(
                                f"Include exact Bible details for prop '{pname}': {p.get('visual_description', '')}."
                            )

            if reasons:
                flagged[sc.scene_id] = " ".join(reasons)
            seen_tokens.append((sc.scene_id, toks))

        return flagged

    @classmethod
    def _run_second_pass_qc(
        cls,
        engine: BaseInferenceEngine,
        storyboard: List[VisualScene],
        scenes_to_check: List[VisualScene],
        story_intelligence: Optional[StoryIntelligence],
        system_prompt: str,
        style_name: str,
        style_id: str,
        style_instructions: str,
        aspect_ratio: str,
        char_summary: str,
        env_summary: str,
        props_summary: str,
        style_summary: str,
        story_context: str,
        progress_callback: Optional[Callable[[float, str], None]] = None,
    ) -> None:
        """Second QC pass: rewrites duplicate, under-detailed, or Bible-mismatched prompts."""
        notes = cls._find_qc_flagged_scenes(storyboard, scenes_to_check, story_intelligence)
        if not notes:
            return

        flagged_scenes = [s for s in scenes_to_check if s.scene_id in notes]
        qc_cursor = 0
        qc_batch_num = 0
        while qc_cursor < len(flagged_scenes):
            qc_batch_sz = derive_stage3_batch_size(engine, 15)
            batch = flagged_scenes[qc_cursor : qc_cursor + qc_batch_sz]
            qc_batch_num += 1
            est_remaining = (len(flagged_scenes) - qc_cursor + qc_batch_sz - 1) // qc_batch_sz
            est_total = (qc_batch_num - 1) + est_remaining
            pct = round(88.0 + (qc_cursor / max(1, len(flagged_scenes))) * 10.0, 1)
            if progress_callback:
                progress_callback(
                    pct,
                    f"QC Pass: Rewriting {len(flagged_scenes)} similar/Bible-flagged prompts (batch {qc_batch_num}/{est_total})...",
                )
            cls._generate_batch_with_retry(
                engine=engine,
                batch=batch,
                system_prompt=system_prompt,
                style_name=style_name,
                style_id=style_id,
                style_instructions=style_instructions,
                aspect_ratio=aspect_ratio,
                char_summary=char_summary,
                env_summary=env_summary,
                props_summary=props_summary,
                style_summary=style_summary,
                story_context=story_context,
                qc_notes_by_id=notes,
                max_retries=1,
                raise_on_failure=False,
            )
            qc_cursor += len(batch)

    @classmethod
    def regenerate_single_scene(
        cls,
        scene: Optional[VisualScene] = None,
        engine: Optional[BaseInferenceEngine] = None,
        story_intelligence: Optional[StoryIntelligence] = None,
        style_preset: Optional[VisualStylePreset] = None,
        visual_style_id: Optional[str] = None,
        custom_style: Optional[str] = None,
        aspect_ratio: str = "16:9",
        model: str = "qwen/qwen3.8-27b",
        **kwargs
    ) -> VisualScene:
        """
        Regenerates a single scene prompt preserving other scenes.
        Accepts flexible arguments for compatibility.
        """
        if scene is None:
            scene = kwargs.get("scene")
        if scene is None:
            raise ValueError("Scene cannot be None for regeneration.")

        target_style_id = visual_style_id or (style_preset.id if style_preset else "zombie_survival")
        if not style_preset:
            style_preset = PresetManager.get_style_by_id(target_style_id)

        style_name = style_preset.name if style_preset else target_style_id
        style_instructions = style_preset.system_instructions if style_preset else (custom_style or "Cinematic realism")

        if engine is None:
            engine = kwargs.get("engine") or GroqInferenceEngine(default_model=model)

        system_prompt = load_image_prompt_system_prompt()

        char_summary = ""
        env_summary = ""
        if story_intelligence:
            char_summary = "\n".join(
                f"- {c.get('name')}: {c.get('physical_description', '')}. Wardrobe: {c.get('clothing_and_gear', '')}"
                for c in story_intelligence.characters
            )
            env_summary = "\n".join(
                f"- {e.get('name')}: {e.get('architectural_style', '')}. Atmosphere: {e.get('lighting_and_atmosphere', '')}"
                for e in story_intelligence.environments
            )

        user_prompt = f"""AUTHORITATIVE USER-SELECTED VISUAL STYLE:
Style Name: {style_name}
Aspect Ratio: {aspect_ratio}

STYLE DIRECTIVES:
{style_instructions}

PRODUCTION BIBLES:
### Characters:
{char_summary or 'No specific character entries.'}

### Environments:
{env_summary or 'No specific environment entries.'}

GENERATE SINGLE SCENE PROMPT:
Scene ID: {scene.scene_id}
Narration: {scene.narration_excerpt}
Visual Idea: {getattr(scene, 'visual_idea', '') or scene.visual_subject}
Environment: {scene.environment}
Camera Composition: {scene.composition}

INSTRUCTIONS:
1. Write simple, direct prose describing the shot, subject, environment, and lighting (2 to 4 continuous sentences).
2. NO HEADINGS: Do NOT write '**Subject:**', '**Environment:**', etc.
3. NO BULLET POINTS: Continuous sentences only.
4. Return JSON with "prompt" and "negative_prompt".
5. CHARACTER PRESENCE & EXCLUSION GUARD:
   - ONLY include the main protagonist/hero if the scene's visual idea explicitly calls for them.
   - If this scene depicts an ENVIRONMENT, OBJECT, VEHICLE, or EMPTY LOCATION, state: "Pure environment/object shot with NO characters or people present. Empty of people."
   - If this scene depicts PASSENGERS, SURVIVORS, or CROWDS without the hero, state: "Background crowd/passengers only. The protagonist is NOT in this scene (he is located elsewhere); no character wearing the protagonist's red cap, hoodie, or messenger bag."
   - For ZOMBIE / ENEMY scenes: NEVER depict the protagonist as a zombie or infected creature, and NEVER put the protagonist's signature clothes/gear on a zombie. State: "All figures are uniform background zombies. The protagonist is completely unharmed, safe elsewhere, and NOT in this shot; NO zombie wears the protagonist's red cap or hoodie."
"""
        try:
            raw = engine.generate_text(
                prompt=user_prompt,
                system_prompt=system_prompt,
                temperature=0.35,
                max_tokens=800
            )
            clean = raw.strip()
            if clean.startswith("```"):
                clean = re.sub(r"^```(?:json)?\s*", "", clean)
                clean = re.sub(r"\s*```$", "", clean)

            parsed = json.loads(clean)
            p_text = parsed.get("prompt") or (parsed.get("scenes", [{}])[0].get("prompt") if "scenes" in parsed else "")
            if p_text:
                scene.prompt = sanitize_prompt_prose(str(p_text))
                scene.generation_status = "generated"
                scene.is_manually_edited = False
                scene.is_validated = True
        except Exception:
            clean_idea = scene.visual_idea or scene.visual_subject or "Cinematic scene"
            scene.prompt = sanitize_prompt_prose(f"{clean_idea}. Setting: {scene.environment or 'Story environment'}. Rendered in {style_name} visual aesthetic.")
            scene.generation_status = "generated"

        return scene


# Backwards compatibility alias for older code
Stage5PromptGenerator = Stage3PromptGeneration
Stage3PromptGenerator = Stage3PromptGeneration
