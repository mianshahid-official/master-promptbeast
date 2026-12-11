# PromptBeast (Script Beanie) — Project Memory & Engineering Rules

## 1. Repository & Security Rules
- **Active Repository**: `D:\AntiGravity\script-beanie-main` &rarr; `https://github.com/mianshahid-official/master-promptbeast.git` (`main`).
- **Separate Repo Isolation**: Never mix changes with `D:\AntiGravity\PromptBeast` (`Vidroa`) unless explicitly instructed.
- **Secrets Protection**: Store all API keys in `.env` (`GROQ_API_KEYS`, `GEMINI_API_KEYS`). Never commit `.env`, `config/user_settings.json`, or any key files (all excluded via `.gitignore`).

## 2. Pipeline Architecture & Hybrid AI Routing
- **Step 1 — Single-Folder Asset Ingestion** (`NarrationWorkflowPanel.load_assets_folder`):
  - Loads `.txt` story script, `speech.json` word timestamps, and audio (`.mp3` / `.wav` / `.m4a`) from one folder.
  - Explicitly skips `.srt` files and helper `bibles.txt` / `prompts*.txt` files.
- **Stage 1 (Story Intelligence & Bibles) & Stage 2 (Visual Storyboard)**:
  - Routed to **Gemini Multi-Key Pool** (`GeminiEngine` / `GeminiInferenceEngine`, default `gemini-3.5-flash-lite` with automatic `503`/`429`/timeout fallback across `gemini-3.1-flash-lite`, `gemini-flash-lite-latest`, `gemini-3-flash-preview`, `gemini-3.8-flash`) to handle 6k+ word scripts in one call without Groq's 7,000 ITPM cap.
  - Note: Legacy sampling params (`temperature`) are omitted on Gemini 3.6+ / Gemini 4 models.
  - Stage 2 slices narration into 2.0–4.0s (flex 6.0s) beats, batches **up to 40 scenes per Gemini call**, grounds `environment`, `characters`, and `visual_description` in Stage 1 Bibles, never forces `environments[0]` onto unrelated scenes, and runs progressive retry passes (`10` &rarr; `3`) so no `"Depicts: ..."` placeholders remain.
- **Stage 3 (Image Prompt Expansion & Second-Pass QC)**:
  - Routed to **Groq Multi-Key Pool** (`GroqInferenceEngine`, `PROMPT_TOKENS_PER_SCENE = 380`).
  - Receives full `visual_description`, `narration`, and all 4 Bibles (Story, Character, Environment, Key Objects & Props) targeting **180–220 words** of continuous prose (longer when Bible details require it).
  - Zombie Survival protagonist/zombie exclusion rules are strictly isolated to `zombie_survival` style only.
  - Century-Old Photograph includes all **12 archival treatments**.
  - **Second-Pass QC** (`_run_second_pass_qc`) automatically flags and rewrites duplicate/similar prompts (&ge; 55% content overlap), short prompts (&lt; 145 words), and Bible wardrobe/prop mismatches.

## 3. Standalone Utilities & Rendering Rules
- **Settings UI**: Both Groq and Gemini key pools live in `SettingsProfilesPage` (`app/ui/widgets/settings_page.py`, tab `⚡ Groq & Gemini AI Engines`) and `SettingsDialog` (`app/ui/dialogs/settings_dialog.py`).
- **One-Click Updater (`update.bat`)**: Syncs local files from `master-promptbeast` (via `git` or direct GitHub `main.zip` + `robocopy`) while preserving API keys, `user_settings.json`, and `projects/`.
- **Recovery Renderer (`complete-render.bat` + `scripts/complete_render.py`)**: Scans a project folder (`timeline.json`, `images/`, audio, `narration_timestamps.json` / `speech.json`), stops on image-count mismatch, prompts for Subtitle Style (1–6), Motion (Ken Burns / Static), and Transitions (Random / Crossfade / Dip to Black / Cut), and renders via `VideoRenderer`.

## 4. Verification Standard
- Run `pytest --ignore=tests/test_real_e2e_pipeline.py -q` before pushing (44 unit tests must pass; `test_real_e2e_pipeline.py` requires external local `audio and files/Bibles.txt`).
