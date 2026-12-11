# Script Beanie (PromptBeast Studio Pro) ⚡
### *Narration-Aware Story-to-Video Production Workstation with Hybrid Gemini + Groq AI Pools*

[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![UI Framework](https://img.shields.io/badge/GUI-PySide6%20(Qt6)-red.svg)](https://wiki.qt.io/Qt_for_Python)
[![Inference Engine](https://img.shields.io/badge/LLM-Gemini%20%2B%20Groq%20Hybrid-orange.svg)](https://groq.com/)
[![Video Engine](https://img.shields.io/badge/Render-Native%20FFmpeg-red.svg)](https://ffmpeg.org/)
[![License](https://img.shields.io/badge/license-MIT-purple.svg)](LICENSE)

---

### 🖥️ Application UI Layout & Production Studio

![PromptBeast Desktop Studio UI](assets/promptbeast_ui_layout.png)

*PromptBeast Production Studio — FrameForge-inspired Red & Black studio with single-folder asset ingestion, two-stage Bible & Storyboard generation, hybrid Gemini + Groq multi-key pools, Second-Pass QC, and native FFmpeg video synthesis.*

---

**Script Beanie** (powered by PromptBeast) is a desktop production studio that turns a full story script, voiceover audio, and word-level timestamps into production Bibles, time-aligned visual storyboards, 180–220 word style-locked image prompts, and a fully rendered MP4 video with Ken Burns motion, transitions, and animated karaoke subtitles.

```
Select Assets Folder (.txt + speech.json + .mp3) ➔ Choose Style ➔ Generate Bibles & Storyboard (Gemini) ➔ Review in Studio ➔ Expand 180–220w Prompts + 2nd-Pass QC (Groq) ➔ Image Sync ➔ Local FFmpeg Render
```

---

## 📑 Table of Contents
1. [Core Features](#-core-features)
2. [4-Stage Hybrid Production Pipeline](#-4-stage-hybrid-production-pipeline)
3. [Visual Art Styles](#-visual-art-styles)
4. [Hybrid Gemini + Groq Multi-Key Pools](#-hybrid-gemini--groq-multi-key-pools)
5. [Standalone Utilities (`update.bat` & `complete-render.bat`)](#-standalone-utilities)
6. [Installation & Setup](#-installation--setup)
7. [Quick Launch & Testing](#-quick-launch--testing)

---

## ⚡ Core Features

- **Single-Folder Asset Ingestion**: Click **Select Project Assets Folder...** in Step 1 to automatically load your story script (`.txt`), word-level timestamps (`speech.json`), and voiceover audio (`.mp3` / `.wav` / `.m4a`) in one click — `.srt` files are automatically skipped.
- **Two-Stage Setup with Real-Time Progress**: Paste or load your full script, select a visual style, and click **Generate Bibles & Storyboard**. A live progress bar updates per batch and populates both the **Production Bibles** (5 editable tabs) and **Storyboard** editor before moving to Studio.
- **Hybrid Gemini + Groq AI Routing**:
  - **Large Requests (Bibles & 40-Scene Storyboard Batches)** route to the **Gemini Multi-Key Pool** (`gemini-3.5-flash-lite` with 1M+ token context and automatic `503`/`429` model fallback), avoiding Groq's 7,000 ITPM limit on 6,000+ word scripts.
  - **Prompt Expansion Batches** route to the **Groq Multi-Key Pool** for fast parallel generation.
- **180–220 Word Prompts + Second-Pass QC**:
  - Stage 3 embeds Character, Environment, and Key Objects & Props Bibles into rich 180–220 word continuous prose prompts.
  - **Second-Pass QC** automatically scans all generated prompts for duplicates/near-duplicates (&ge; 55% content overlap), short prompts (&lt; 145 words), and Bible wardrobe/prop mismatches, rewriting flagged scenes to stay unique and narration-accurate.
- **Dynamic Spoken Word Karaoke Zoom**: Burned-in ASS subtitles highlight and zoom the active spoken word (`{\fscx150\fscy150}`) in sync with `speech.json` / Whisper word timestamps across 10+ presets (Neon Cyber, Hormozi Karaoke, Cinematic Gold, MrBeast Bold, Minimalist Clean, etc.).
- **Local FFmpeg Video Compilation**: Zero cloud GPU dependencies. Combines assigned images, audio, Ken Burns pan/zoom motion, random/crossfade/dip-to-black transitions, and karaoke subtitles into an upload-ready MP4.

---

## 🏗️ 4-Stage Hybrid Production Pipeline

```mermaid
graph TD
    A["Step 1-3: Assets Folder, Script & Style"] --> B["Stage 1: Story & Production Bibles (Gemini)"]
    B --> C["Stage 2: Visual Storyboard - 40-Scene Batches (Gemini)"]
    C --> D["Stage 3: 180-220w Image Prompts + 2nd-Pass QC (Groq)"]
    D --> E["Stage 4: Image Sync & Local FFmpeg Render"]
```

1. **Stage 1 — Story Intelligence (`Gemini`)**: Extracts Story, Character, Environment, Key Objects & Props, and Visual Style Bibles plus thumbnail headline/prompt, with automatic follow-up completion if any section is missing.
2. **Stage 2 — Visual Storyboard (`Gemini`)**: Slices narration into 2.0–4.0s (flex 6.0s) beats aligned to word timestamps (or 2.5 words/sec in script-only mode), writing concrete visual descriptions, locations, and character tags in batches of up to **40 scenes** with progressive retry passes.
3. **Stage 3 — Image Prompt Generation + QC (`Groq`)**: Expands each scene's full `visual_description` and Bible context into 180–220 word prompts adhering strictly to the active visual style, followed by Second-Pass QC deduplication and Bible verification.
4. **Stage 4 — Asset Assignment & Video Rendering (`FFmpeg`)**: Matches generated images to scene timings, applies Ken Burns motion and transitions, burns in ASS karaoke subtitles, and outputs the final MP4.

---

## 🎨 Visual Art Styles

Visual styles are loaded from `config/visual_styles/*.json` and paired with Master AI Prompts in `config/ai_prompts/`:

| Style ID | Style Name | Category | Key Visual Rules |
| :--- | :--- | :--- | :--- |
| `zombie_survival` | **Zombie Survival** | 2D Animation / Survival | Flat 2D cartoon, heavy `#1A1A1A` outlines, locked hero & uniform olive-green horde, zero blood/gore. |
| `whatif_flat_vector` | **What-If Flat Vector** | 2D Vector | Minimalist black stick figure with locked bright RED hoodie (`#FF0000`), midnight navy night-world, zero gradients. |
| `century_old_photograph` | **Century-Old Photograph** | Historical Archival | Warm faded sepia / silver gelatin monochrome, torn edges, dust specks, vertical scratches, **12 archival image treatments** (including Full Antique Engraving Plate, Full-Frame Authentic Archival Photograph, Full Historical Map Plate), zero modern RGB colors. |
| `3d_red_blue_stickman` | **3D Red & Blue Stickman** | 3D Animation | Stylized 3D CGI toy aesthetic with strict Red (attackers) vs. Blue (defenders) faction separation. |
| `wildlife_flat_2d` | **Wildlife Flat 2D** | 2D Documentary | Crisp flat 2D editorial vector illustration for birds, animals, and insects documentaries with species-accurate silhouettes, layered botanical habitats, and macro-to-wide framing. |

---

## 🔑 Hybrid Gemini + Groq Multi-Key Pools

Configure both pools in **⚙️ Settings &rarr; ⚡ Groq & Gemini AI Engines**, or in a `.env` file in the repo root:

```env
GROQ_API_KEYS=gsk_key1,gsk_key2
GEMINI_API_KEYS=AIza_key1,AIza_key2
```

- **Gemini Key Pool** (`GEMINI_API_KEYS` in `.env` / Settings): Used for full-script Bibles & Storyboards. Default model: `gemini-3.5-flash-lite` (auto-fallbacks: `gemini-3.1-flash-lite`, `gemini-flash-lite-latest`, `gemini-3-flash-preview`, `gemini-3.8-flash`).
- **Groq Key Pool** (`GROQ_API_KEYS` in `.env` / Settings): Used for Prompt Expansion batches and Groq Whisper transcription, with automatic round-robin rotation and `429` cooldowns.

---

## 🛠️ Standalone Utilities

- **`update.bat`**: One-click updater that syncs local application files from `master-promptbeast` (using `git` if present, or downloading GitHub `main.zip` directly) while preserving `.env`, `config/user_settings.json`, and `projects/`.
- **`complete-render.bat`** (`scripts/complete_render.py`): Recovery & standalone renderer. Select a project folder, verifies that `images/` matches `timeline.json` scene count, lets you choose **Subtitle Style (1–6)**, **Camera Motion**, and **Transition Style**, and renders the final MP4 straight to `<project_dir>/renders/`.

---

## 💻 Installation & Setup

### Prerequisites
- **Python 3.10+** (Python 3.11 or 3.12 recommended)
- **FFmpeg** installed and available on system `PATH` (`ffmpeg -version`)

### Setup Steps
```bash
git clone https://github.com/mianshahid-official/master-promptbeast.git
cd master-promptbeast
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```
Add your API keys via **⚙️ Settings** in the app (which saves to `.env`) or create `.env` in the repo root with `GROQ_API_KEYS` and `GEMINI_API_KEYS`.

---

## 🚀 Quick Launch & Testing

```bash
# Launch desktop studio
run.bat
# or:
python app/main.py

# Run automated unit tests
pytest --ignore=tests/test_real_e2e_pipeline.py -q
```

---

## 📄 License
This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.

[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![UI Framework](https://img.shields.io/badge/GUI-PySide6%20(Qt6)-red.svg)](https://wiki.qt.io/Qt_for_Python)
[![Inference Engine](https://img.shields.io/badge/LLM-Gemini%20%2B%20Groq%20Hybrid-orange.svg)](https://groq.com/)
[![Video Engine](https://img.shields.io/badge/Render-Native%20FFmpeg-red.svg)](https://ffmpeg.org/)
[![License](https://img.shields.io/badge/license-MIT-purple.svg)](LICENSE)

---

### 🖥️ Application UI Layout & Production Studio

![PromptBeast Desktop Studio UI](assets/promptbeast_ui_layout.png)

*PromptBeast Production Studio — FrameForge-inspired Red & Black studio with single-folder asset ingestion, two-stage Bible & Storyboard generation, hybrid Gemini + Groq multi-key pools, Second-Pass QC, and native FFmpeg video synthesis.*

---

**Script Beanie** (powered by PromptBeast) is a desktop production studio that turns a full story script, voiceover audio, and word-level timestamps into production Bibles, time-aligned visual storyboards, 180–220 word style-locked image prompts, and a fully rendered MP4 video with Ken Burns motion, transitions, and animated karaoke subtitles.

```
Select Assets Folder (.txt + speech.json + .mp3) ➔ Choose Style ➔ Generate Bibles & Storyboard (Gemini) ➔ Review in Studio ➔ Expand 180–220w Prompts + 2nd-Pass QC (Groq) ➔ Image Sync ➔ Local FFmpeg Render
```

---

## 📑 Table of Contents
1. [Core Features](#-core-features)
2. [4-Stage Hybrid Production Pipeline](#-4-stage-hybrid-production-pipeline)
3. [Visual Art Styles](#-visual-art-styles)
4. [Hybrid Gemini + Groq Multi-Key Pools](#-hybrid-gemini--groq-multi-key-pools)
5. [Standalone Utilities (`update.bat` & `complete-render.bat`)](#-standalone-utilities)
6. [Installation & Setup](#-installation--setup)
7. [Quick Launch & Testing](#-quick-launch--testing)

---

## ⚡ Core Features

- **Single-Folder Asset Ingestion**: Click **Select Project Assets Folder...** in Step 1 to automatically load your story script (`.txt`), word-level timestamps (`speech.json`), and voiceover audio (`.mp3` / `.wav` / `.m4a`) in one click — `.srt` files are automatically skipped.
- **Two-Stage Setup with Real-Time Progress**: Paste or load your full script, select a visual style, and click **Generate Bibles & Storyboard**. A live progress bar updates per batch and populates both the **Production Bibles** (5 editable tabs) and **Storyboard** editor before moving to Studio.
- **Hybrid Gemini + Groq AI Routing**:
  - **Large Requests (Bibles & 40-Scene Storyboard Batches)** route to the **Gemini Multi-Key Pool** (`gemini-3.5-flash-lite` with 1M+ token context and automatic `503`/`429` model fallback), avoiding Groq's 7,000 ITPM limit on 6,000+ word scripts.
  - **Prompt Expansion Batches** route to the **Groq Multi-Key Pool** for fast parallel generation.
- **180–220 Word Prompts + Second-Pass QC**:
  - Stage 3 embeds Character, Environment, and Key Objects & Props Bibles into rich 180–220 word continuous prose prompts.
  - **Second-Pass QC** automatically scans all generated prompts for duplicates/near-duplicates (&ge; 55% content overlap), short prompts (&lt; 145 words), and Bible wardrobe/prop mismatches, rewriting flagged scenes to stay unique and narration-accurate.
- **Dynamic Spoken Word Karaoke Zoom**: Burned-in ASS subtitles highlight and zoom the active spoken word (`{\fscx150\fscy150}`) in sync with `speech.json` / Whisper word timestamps across 10+ presets (Neon Cyber, Hormozi Karaoke, Cinematic Gold, MrBeast Bold, Minimalist Clean, etc.).
- **Local FFmpeg Video Compilation**: Zero cloud GPU dependencies. Combines assigned images, audio, Ken Burns pan/zoom motion, random/crossfade/dip-to-black transitions, and karaoke subtitles into an upload-ready MP4.

---

## 🏗️ 4-Stage Hybrid Production Pipeline

```mermaid
graph TD
    A["Step 1-3: Assets Folder, Script & Style"] --> B["Stage 1: Story & Production Bibles (Gemini)"]
    B --> C["Stage 2: Visual Storyboard - 40-Scene Batches (Gemini)"]
    C --> D["Stage 3: 180-220w Image Prompts + 2nd-Pass QC (Groq)"]
    D --> E["Stage 4: Image Sync & Local FFmpeg Render"]
```

1. **Stage 1 — Story Intelligence (`Gemini`)**: Extracts Story, Character, Environment, Key Objects & Props, and Visual Style Bibles plus thumbnail headline/prompt, with automatic follow-up completion if any section is missing.
2. **Stage 2 — Visual Storyboard (`Gemini`)**: Slices narration into 2.0–4.0s (flex 6.0s) beats aligned to word timestamps (or 2.5 words/sec in script-only mode), writing concrete visual descriptions, locations, and character tags in batches of up to **40 scenes** with progressive retry passes.
3. **Stage 3 — Image Prompt Generation + QC (`Groq`)**: Expands each scene's full `visual_description` and Bible context into 180–220 word prompts adhering strictly to the active visual style, followed by Second-Pass QC deduplication and Bible verification.
4. **Stage 4 — Asset Assignment & Video Rendering (`FFmpeg`)**: Matches generated images to scene timings, applies Ken Burns motion and transitions, burns in ASS karaoke subtitles, and outputs the final MP4.

---

## 🎨 Visual Art Styles

Visual styles are loaded from `config/visual_styles/*.json` and paired with Master AI Prompts in `config/ai_prompts/`:

| Style ID | Style Name | Category | Key Visual Rules |
| :--- | :--- | :--- | :--- |
| `zombie_survival` | **Zombie Survival** | 2D Animation / Survival | Flat 2D cartoon, heavy `#1A1A1A` outlines, locked hero & uniform olive-green horde, zero blood/gore. |
| `whatif_flat_vector` | **What-If Flat Vector** | 2D Vector | Minimalist black stick figure with locked bright RED hoodie (`#FF0000`), midnight navy night-world, zero gradients. |
| `century_old_photograph` | **Century-Old Photograph** | Historical Archival | Warm faded sepia / silver gelatin monochrome, torn edges, dust specks, vertical scratches, **12 archival image treatments** (including Full Antique Engraving Plate, Full-Frame Authentic Archival Photograph, Full Historical Map Plate), zero modern RGB colors. |
| `3d_red_blue_stickman` | **3D Red & Blue Stickman** | 3D Animation | Stylized 3D CGI toy aesthetic with strict Red (attackers) vs. Blue (defenders) faction separation. |
| `wildlife_flat_2d` | **Wildlife Flat 2D** | 2D Documentary | Crisp flat 2D editorial vector illustration for birds, animals, and insects documentaries with species-accurate silhouettes, layered botanical habitats, and macro-to-wide framing. |

---

## 🔑 Hybrid Gemini + Groq Multi-Key Pools

Configure both pools in **⚙️ Settings &rarr; ⚡ Groq & Gemini AI Engines**, or in a `.env` file in the repo root:

```env
GROQ_API_KEYS=gsk_key1,gsk_key2
GEMINI_API_KEYS=AIza_key1,AIza_key2
```

- **Gemini Key Pool** (`GEMINI_API_KEYS` in `.env` / Settings): Used for full-script Bibles & Storyboards. Default model: `gemini-3.5-flash-lite` (auto-fallbacks: `gemini-3.1-flash-lite`, `gemini-flash-lite-latest`, `gemini-3-flash-preview`, `gemini-3.8-flash`).
- **Groq Key Pool** (`GROQ_API_KEYS` in `.env` / Settings): Used for Prompt Expansion batches and Groq Whisper transcription, with automatic round-robin rotation and `429` cooldowns.

---

## 🛠️ Standalone Utilities

- **`update.bat`**: One-click updater that syncs local application files from `master-promptbeast` (using `git` if present, or downloading GitHub `main.zip` directly) while preserving `.env`, `config/user_settings.json`, and `projects/`.
- **`complete-render.bat`** (`scripts/complete_render.py`): Recovery & standalone renderer. Select a project folder, verifies that `images/` matches `timeline.json` scene count, lets you choose **Subtitle Style (1–6)**, **Camera Motion**, and **Transition Style**, and renders the final MP4 straight to `<project_dir>/renders/`.

---

## 💻 Installation & Setup

### Prerequisites
- **Python 3.10+** (Python 3.11 or 3.12 recommended)
- **FFmpeg** installed and available on system `PATH` (`ffmpeg -version`)

### Setup Steps
```bash
git clone https://github.com/mianshahid-official/master-promptbeast.git
cd master-promptbeast
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```
Add your API keys via **⚙️ Settings** in the app (which saves to `.env`) or create `.env` in the repo root with `GROQ_API_KEYS` and `GEMINI_API_KEYS`.

---

## 🚀 Quick Launch & Testing

```bash
# Launch desktop studio
run.bat
# or:
python app/main.py

# Run automated unit tests
pytest --ignore=tests/test_real_e2e_pipeline.py -q
```

---

## 📄 License
This project is licensed under the MIT License — see [LICENSE](LICENSE) for details.
