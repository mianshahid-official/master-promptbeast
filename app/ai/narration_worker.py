"""
Background QThread Workers for Narration-Aware Story Bible Extraction and Batch Prompt Generation.
"""
from pathlib import Path
from typing import List, Dict, Any, Optional
from PySide6.QtCore import QThread, Signal

from app.models.scene import VisualScene
from app.models.timeline import NarrationData
from app.models.project import ProjectConfig
from app.models.presets import SubjectPreset, VisualStylePreset
from app.presets.loader import PresetManager
from app.ai.groq_engine import GroqEngine
from app.ai.gemini_engine import get_gemini_engine
from backend.inference.engine import GroqInferenceEngine, GeminiInferenceEngine
from backend.pipeline.stage1_story_intelligence import Stage1StoryIntelligence
from backend.pipeline.stage2_visual_storyboard import Stage2VisualStoryboard
from app.core.narration_workflow import (
    extract_story_bibles_groq,
    generate_prompts_batch
)


class BibleExtractionWorker(QThread):
    """Asynchronously extracts dynamic story bibles via Groq."""
    extraction_finished = Signal(dict)
    extraction_failed = Signal(str)
    status_updated = Signal(str)

    def __init__(
        self,
        story_text: str,
        visual_ideas_summary: str = "",
        model: str = "qwen/qwen3.8-27b",
        parent=None
    ):
        super().__init__(parent)
        self.story_text = story_text
        self.visual_ideas_summary = visual_ideas_summary
        self.model = model
        self.engine = GroqEngine(default_model=model)

    def run(self):
        try:
            self.status_updated.emit("Contacting Groq AI to extract dynamic story bibles...")
            bibles = extract_story_bibles_groq(
                story_text=self.story_text,
                visual_ideas_summary=self.visual_ideas_summary,
                model=self.model,
                engine=self.engine
            )
            self.extraction_finished.emit(bibles)
        except Exception as e:
            self.extraction_failed.emit(str(e))


class BatchPromptGenerationWorker(QThread):
    """
    Asynchronously expands scenes into detailed image generation prompts in configurable batches,
    utilizing multi-key Groq rotation, rate-limit cooldowns, and retry logic.
    """
    progress_updated = Signal(int, int, str)  # (current_scenes_done, total_scenes, status_msg)
    batch_completed = Signal(list)            # (List of updated VisualScene)
    generation_finished = Signal(list)       # (Full list of VisualScene)
    generation_failed = Signal(str)
    scene_error = Signal(str, str)            # (scene_id, error_msg)

    def __init__(
        self,
        scenes: List[VisualScene],
        bibles: Dict[str, Any],
        story_context: str,
        visual_style_id: str = "zombie_survival",
        custom_style: Optional[str] = None,
        aspect_ratio: str = "16:9",
        model: str = "qwen/qwen3.8-27b",
        batch_size: int = 10,
        force_regenerate: bool = False,
        parent=None
    ):
        super().__init__(parent)
        self.scenes = scenes
        self.bibles = bibles
        self.story_context = story_context
        self.visual_style_id = visual_style_id
        self.custom_style = custom_style
        self.aspect_ratio = aspect_ratio
        self.model = model
        # Safe batch size clamp: 1 to 4 scenes per call prevents Groq token overflow and truncation
        self.batch_size = max(1, min(batch_size, 4))
        self.force_regenerate = force_regenerate
        self.engine = GroqEngine(default_model=model)
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        # Identify scenes that need generation
        scenes_to_process: List[VisualScene] = []
        for s in self.scenes:
            if self.force_regenerate:
                scenes_to_process.append(s)
            elif getattr(s, "is_approved", False):
                # Preserve approved prompts unless force_regenerate is requested
                continue
            elif not s.prompt or s.prompt.startswith("[Planned Visual"):
                scenes_to_process.append(s)
            else:
                scenes_to_process.append(s)

        total_to_gen = len(scenes_to_process)
        if total_to_gen == 0:
            self.progress_updated.emit(len(self.scenes), len(self.scenes), "All scenes are already generated or approved.")
            self.generation_finished.emit(self.scenes)
            return

        completed_count = 0
        scene_map = {s.scene_id: s for s in self.scenes}

        # Process in batches
        for i in range(0, total_to_gen, self.batch_size):
            if self._is_cancelled:
                break

            batch = scenes_to_process[i:i + self.batch_size]
            batch_num = (i // self.batch_size) + 1
            total_batches = (total_to_gen + self.batch_size - 1) // self.batch_size

            self.progress_updated.emit(
                completed_count,
                total_to_gen,
                f"Generating Batch {batch_num}/{total_batches} (Scenes {batch[0].scene_id} - {batch[-1].scene_id}) via Groq..."
            )

            # Attempt batch generation with retry
            max_retries = 3
            batch_success = False
            items = []

            for attempt in range(max_retries):
                if self._is_cancelled:
                    break
                try:
                    items = generate_prompts_batch(
                        scenes_batch=batch,
                        bibles=self.bibles,
                        story_context=self.story_context,
                        visual_style_id=self.visual_style_id,
                        custom_style=self.custom_style,
                        aspect_ratio=self.aspect_ratio,
                        model=self.model,
                        engine=self.engine
                    )
                    if items:
                        batch_success = True
                        break
                except Exception as e:
                    print(f"[BatchPromptWorker] Batch {batch_num} attempt {attempt+1} error: {e}")
                    if attempt < max_retries - 1:
                        self.engine.key_manager.rotate_key()

            if batch_success and items:
                updated_in_batch = []
                for item in items:
                    raw_id = str(item.get("scene_id") or "").strip()
                    target_sc = None
                    if raw_id in scene_map:
                        target_sc = scene_map[raw_id]
                    elif raw_id.zfill(3) in scene_map:
                        target_sc = scene_map[raw_id.zfill(3)]
                    elif raw_id.lstrip("0") in scene_map:
                        target_sc = scene_map[raw_id.lstrip("0")]
                    else:
                        for sid, sc_obj in scene_map.items():
                            if sid.isdigit() and raw_id.isdigit() and int(sid) == int(raw_id):
                                target_sc = sc_obj
                                break

                    if target_sc:
                        target_sc.prompt = item.get("prompt", target_sc.prompt)
                        if item.get("visual_subject"):
                            target_sc.visual_subject = item["visual_subject"]
                        target_sc.character_ids = item.get("characters", target_sc.character_ids)
                        target_sc.location_id = item.get("location", target_sc.location_id)
                        target_sc.continuity_tags = item.get("continuity_references", target_sc.continuity_tags)
                        target_sc.generation_status = "generated"
                        target_sc.is_validated = True
                        if target_sc not in updated_in_batch:
                            updated_in_batch.append(target_sc)

                # Recover any missed scenes in the batch
                missed = [s for s in batch if s not in updated_in_batch]
                if missed and not self._is_cancelled:
                    try:
                        missed_items = generate_prompts_batch(
                            scenes_batch=missed,
                            bibles=self.bibles,
                            story_context=self.story_context,
                            visual_style_id=self.visual_style_id,
                            custom_style=self.custom_style,
                            aspect_ratio=self.aspect_ratio,
                            model=self.model,
                            engine=self.engine
                        )
                        for it in missed_items:
                            rid = str(it.get("scene_id") or "").strip()
                            for m_sc in missed:
                                if m_sc.scene_id in (rid, rid.zfill(3), rid.lstrip("0")):
                                    m_sc.prompt = it.get("prompt", m_sc.prompt)
                                    m_sc.generation_status = "generated"
                                    m_sc.is_validated = True
                                    if m_sc not in updated_in_batch:
                                        updated_in_batch.append(m_sc)
                                    break
                    except Exception as me:
                        print(f"[BatchPromptWorker] Retry for {len(missed)} missed scenes notice: {me}")

                completed_count += len(batch)
                self.batch_completed.emit(updated_in_batch)
                self.progress_updated.emit(
                    completed_count,
                    total_to_gen,
                    f"Completed {completed_count}/{total_to_gen} scenes."
                )
            else:
                # Mark failed for this batch
                for b_scene in batch:
                    b_scene.generation_status = "failed"
                    self.scene_error.emit(b_scene.scene_id, "Failed after retries")
                completed_count += len(batch)

        self.progress_updated.emit(total_to_gen, total_to_gen, "Prompt expansion completed.")
        self.generation_finished.emit(self.scenes)


class BiblesAndStoryboardWorker(QThread):
    """
    Two-stage background worker for the Setup page:
    Stage 1: Generates Story, Character, Environment, Object & Style Bibles from the full script.
    Stage 2: Slices narration (using speech.json timestamps if available, or 2-4s/flex 6s script pacing)
             and writes concrete visual storyboard scenes with real-time progress.
    """
    progress_updated = Signal(int, str)       # (percent 0-100, status_message)
    bibles_ready = Signal(dict, object)       # (bibles_dict, StoryAnalysis)
    storyboard_ready = Signal(list)           # (List[VisualScene])
    generation_failed = Signal(str)
    generation_cancelled = Signal()

    def __init__(
        self,
        story_text: str,
        narration: Optional[NarrationData] = None,
        visual_style_id: str = "century_old_photograph",
        subject_id: str = "history",
        min_duration: float = 2.0,
        max_duration: float = 6.0,
        model: str = "qwen/qwen3.8-27b",
        project_dir: Optional[str] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.story_text = story_text
        self.narration = narration
        self.visual_style_id = visual_style_id
        self.subject_id = subject_id
        self.min_duration = min_duration
        self.max_duration = max_duration
        self.model = model
        self.project_dir = project_dir
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        try:
            model_name = "qwen/qwen3.8-27b" if "qwen3-30b" in (self.model or "").lower() else (self.model or "qwen/qwen3.8-27b")
            gemini_pool = get_gemini_engine()
            word_count = len((self.story_text or "").split())

            if gemini_pool.has_keys():
                engine = GeminiInferenceEngine()
                engine_label = f"Gemini ({gemini_pool.default_model})"
            elif word_count > 3500:
                raise RuntimeError(
                    f"Your script is {word_count} words, which exceeds Groq's 7,000 ITPM limit. "
                    "Please add your Gemini API key(s) in Settings -> 💎 Gemini Key Pool to process large scripts."
                )
            else:
                engine = GroqInferenceEngine(model_name=model_name)
                engine_label = "Groq"

            subject_preset = PresetManager.get_subject_by_id(self.subject_id) or SubjectPreset(
                id=self.subject_id,
                name=self.subject_id,
                description="Story focus",
                system_instructions="Maintain narrative and historical consistency."
            )
            style_preset = PresetManager.get_style_by_id(self.visual_style_id) or VisualStylePreset(
                id=self.visual_style_id,
                name=self.visual_style_id,
                description="Visual style",
                system_instructions="Consistent cinematic visual style."
            )
            config = ProjectConfig(
                subject_id=self.subject_id,
                visual_style_id=self.visual_style_id,
                min_duration=self.min_duration,
                preferred_duration=3.0,
                max_duration=self.max_duration,
                model_name=model_name,
            )

            if self._is_cancelled:
                self.generation_cancelled.emit()
                return

            # Stage 1: Bibles
            self.progress_updated.emit(10, f"Stage 1/2 [{engine_label}]: Extracting Story, Character, Environment & Object Bibles...")
            p_dir = Path(self.project_dir) if self.project_dir else None
            story_intel = Stage1StoryIntelligence.execute(
                engine=engine,
                story_text=self.story_text,
                narration=self.narration,
                subject_preset=subject_preset,
                style_preset=style_preset,
                project_dir=p_dir,
                model=model_name,
            )

            if self._is_cancelled:
                self.generation_cancelled.emit()
                return

            bibles_dict = {
                "story_bible": {
                    "logline": story_intel.story_summary,
                    "premise": story_intel.core_narrative_premise,
                    "genre_and_tone": story_intel.genre_and_tone,
                    "setting_period": story_intel.historical_or_setting_period,
                    "chronological_events": story_intel.chronological_events,
                },
                "characters": story_intel.characters,
                "environments": story_intel.environments,
                "key_objects": story_intel.objects_and_props,
                "visual_style_bible": story_intel.visual_style_bible,
                "thumbnail_headline": story_intel.thumbnail_headline,
                "thumbnail_prompt": story_intel.thumbnail_prompt,
            }
            analysis = story_intel.to_story_analysis()
            self.bibles_ready.emit(bibles_dict, analysis)
            self.progress_updated.emit(30, "Stage 2/2: Slicing narration & generating visual storyboard...")

            def _on_sb_progress(done: int, total: int, msg: str):
                pct = 30 + int((done / max(1, total)) * 68)
                self.progress_updated.emit(min(98, pct), f"Stage 2/2: {msg}")

            scenes = Stage2VisualStoryboard.execute(
                story_intelligence=story_intel,
                narration=self.narration,
                story_text=self.story_text,
                style_preset=style_preset,
                config=config,
                engine=engine,
                min_duration=self.min_duration,
                max_duration=self.max_duration,
                progress_callback=_on_sb_progress,
                cancel_check=lambda: self._is_cancelled,
            )

            if self._is_cancelled:
                self.generation_cancelled.emit()
                return

            self.progress_updated.emit(100, f"✅ Generated Bibles & {len(scenes)} Storyboard Scenes!")
            self.storyboard_ready.emit(scenes)
        except Exception as e:
            self.generation_failed.emit(str(e))


