# Chat History & Development Summary — Script Beanie (PromptBeast Studio Pro)

## Recent Milestones & Fixes

### 1. Sub-Clause Scene Alignment, Multi-Key Persistence & Re-Plan (`8c2eb55`, `bc91cfc`)
- Fixed scene duration alignment so scenes follow natural clause/sentence boundaries (eliminating 21s+ and 0.80s skewed slices and auto-healing dummy 3.5s placeholders upon `speech.json` import).
- Persisted Groq multi-key pools in `config/user_settings.json` and `groq api.txt`, and wired functional **Re-Plan** in Studio.

### 2. Century-Old Photograph Archival Treatments (`1c8892e`)
- Integrated specialized archival image treatments (Woodblock/Engraving Plate Split, Accordion/Leporello Souvenir Folder, Silver Mirroring & Chemical Bleeding, Fold Creases & Crushed Paper Texture, Double-Exposure/Diptych Split, Polarized/Document Archive Layout, Cinematic Split-Screen Trio, Textured Cinematic Blur Background, Antique Map Overlay, plus Full Plate variants).

### 3. Two-Stage Setup Workflow & Live Progress
- Reorganized Setup (`NarrationWorkflowPanel`) into a clear flow:
  1. **Step 1**: Single **Select Project Assets Folder...** picker that auto-loads `.txt` script, `speech.json`, and audio (`.mp3`/`.wav`), while skipping `.srt` files.
  2. **Step 2**: Dedicated **Full Story Script** editor with live word count.
  3. **Step 3**: Visual Style selector + **Generate Bibles & Storyboard** button with real-time progress bar and Stop control (`BiblesAndStoryboardWorker`).
  4. **Step 4 & 5**: Auto-populated, editable **Production Bibles** (5 tabs) and **Storyboard** (`Visual N Words: ... Visual: ...`).
  5. **Step 6**: **Next: Review & Approve in Studio** for prompt expansion, image sync, and FFmpeg rendering.

### 4. Hybrid Gemini + Groq Multi-Key Pool (`gemini_engine.py`, `settings_page.py`)
- Added `GeminiKeyPool` and `GeminiEngine` (`gemini-3.5-flash-lite` default with automatic failover to `gemini-3.1-flash-lite`, `gemini-flash-lite-latest`, `gemini-3-flash-preview`, `gemini-3.8-flash`).
- Added the **Gemini Multi-Key Pool** section directly below the Groq API Key Pool in **Settings -> Groq & Gemini AI Engines**.
- Routed large-context **Stage 1 (Bibles)** and **Stage 2 (Storyboards, up to 40 scenes/batch)** to Gemini, while **Stage 3 (Prompt Expansion)** uses the Groq key pool.

### 5. Storyboard Grounding, 180–220w Prompt Expansion & Second-Pass QC
- Removed the fallback in `Stage2VisualStoryboard._enrich_scenes_with_intelligence` that forced `environments[0]` onto unrelated scenes, and added 2 progressive retry passes so no scenes keep `"Depicts: ..."` placeholders.
- Updated `Stage3PromptGeneration` to pass full `visual_description` + all 4 Bibles (Story, Character, Environment, Key Objects & Props), isolated Zombie Survival rules to `zombie_survival` only, and targeted **180–220 words** per prompt.
- Added **Second-Pass QC** (`_run_second_pass_qc`) to detect duplicate/similar prompts (&ge; 55% content overlap), under-detailed prompts (&lt; 145 words), and Bible mismatches, automatically rewriting flagged scenes.
