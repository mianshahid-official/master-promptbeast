"""
Standalone Recovery & Complete Video Renderer for PromptBeast / Script Beanie.
Scans a project folder (images/, timeline.json, audio, narration_timestamps.json / speech.json),
verifies image count matches timeline.json, lets the user pick subtitle style (1-6),
camera motion, and transition style, and renders the final MP4 using VideoRenderer.
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.core.narration_workflow import import_script_json
from app.core.video_renderer import VideoRenderer
from app.models.scene import VisualScene
from app.models.timeline import NarrationData
from backend.pipeline.stage4_rendering import Stage4RenderingManager
from app.models.video_config import (
    AspectRatio,
    MotionPreset,
    SubtitleConfig,
    SubtitlePreset,
    TransitionStyle,
    VideoRenderSettings,
)


SUBTITLE_MENU: Dict[str, Tuple[str, SubtitlePreset]] = {
    "1": ("Neon Cyber (Cyan/Lime Electric Glow)", SubtitlePreset.NEON_CYBERPUNK),
    "2": ("Hormozi Karaoke (Bold Yellow Word Pop)", SubtitlePreset.HORMOZI_KARAOKE),
    "3": ("Cinematic Gold (Warm Gold Highlight)", SubtitlePreset.CINEMATIC_GOLD),
    "4": ("MrBeast Bold (Punchy Red & Yellow)", SubtitlePreset.MRBEAST_BOLD),
    "5": ("Minimalist Clean (Pure White Modern Sans)", SubtitlePreset.MINIMALIST_CLEAN),
    "6": ("No Subtitles", SubtitlePreset.NONE),
}

MOTION_MENU: Dict[str, Tuple[str, MotionPreset]] = {
    "1": ("Ken Burns (Smooth Pan & Zoom)", MotionPreset.SUBTLE_ALTERNATING),
    "2": ("Static (No Motion)", MotionPreset.STATIC),
}

TRANSITION_MENU: Dict[str, Tuple[str, TransitionStyle]] = {
    "1": ("Random Cinematic Transitions", TransitionStyle.RANDOM),
    "2": ("Crossfade / Soft Dissolve", TransitionStyle.CROSSFADE),
    "3": ("Dip to Black", TransitionStyle.DIP_TO_BLACK),
    "4": ("Hard Cut (No Transition)", TransitionStyle.CUT),
}


def _pick_folder_dialog() -> Optional[str]:
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        init_dir = str((BASE_DIR / "projects").resolve()) if (BASE_DIR / "projects").exists() else str(BASE_DIR)
        selected = filedialog.askdirectory(title="Select PromptBeast Project Folder", initialdir=init_dir)
        root.destroy()
        return selected or None
    except Exception:
        return None


def select_project_folder(cli_dir: Optional[str] = None) -> Path:
    if cli_dir:
        p = Path(cli_dir).expanduser().resolve()
        if not p.exists() or not p.is_dir():
            raise FileNotFoundError(f"Project folder not found: {p}")
        return p

    projects_root = BASE_DIR / "projects"
    candidates: List[Path] = []
    if projects_root.exists():
        candidates = sorted(
            [d for d in projects_root.iterdir() if d.is_dir() and not d.name.startswith(".")],
            key=lambda d: d.stat().st_mtime,
            reverse=True,
        )

    print("\nAvailable projects in projects/:")
    for idx, d in enumerate(candidates[:20], start=1):
        print(f"  [{idx}] {d.name}")
    print("  [B] Browse for folder...")

    while True:
        choice = input("\nEnter project number, paste full folder path, or press B to browse: ").strip().strip('"')
        if not choice or choice.lower() == "b":
            picked = _pick_folder_dialog()
            if picked:
                return Path(picked).resolve()
            print("No folder selected. Please try again.")
            continue
        if choice.isdigit() and 1 <= int(choice) <= len(candidates[:20]):
            return candidates[int(choice) - 1].resolve()
        p = Path(choice).expanduser()
        if p.exists() and p.is_dir():
            return p.resolve()
        print(f"Invalid selection or folder not found: {choice}")


def _natural_num_key(path: Path) -> Tuple[int, str]:
    m = re.search(r"(\d+)", path.stem)
    return (int(m.group(1)) if m else 10**9, path.name.lower())


def scan_project_assets(project_dir: Path) -> Tuple[List[VisualScene], str, Optional[NarrationData]]:
    """Loads timeline.json scenes, audio path, narration timestamps, and images, verifying exact image match."""
    timeline_path = project_dir / "timeline.json"
    if not timeline_path.exists():
        raise FileNotFoundError(f"timeline.json not found in {project_dir}")

    tl_data = json.loads(timeline_path.read_text(encoding="utf-8"))
    raw_items = tl_data.get("images") or tl_data.get("scenes") or []
    if not raw_items:
        raise ValueError(f"timeline.json contains no scenes/images: {timeline_path}")

    scenes: List[VisualScene] = []
    for idx, item in enumerate(raw_items, start=1):
        sid = str(item.get("image_id") or item.get("scene_id") or f"{idx:03d}").strip()
        start = float(item.get("start", 0.0))
        end = float(item.get("end", start + float(item.get("duration", 3.5))))
        dur = float(item.get("duration", max(0.5, end - start)))
        vtype = str(item.get("visual_type") or item.get("visual_modality") or "cinematic_scene").strip()
        raw_clip_spec = item.get("clip_spec") if isinstance(item.get("clip_spec"), dict) else None
        raw_clip_path = item.get("clip_path") or None
        scenes.append(
            VisualScene(
                scene_id=sid,
                index=idx,
                start=start,
                end=end,
                duration=dur,
                start_word_index=item.get("start_word_index"),
                end_word_index=item.get("end_word_index"),
                narration_excerpt=str(item.get("narration_excerpt") or ""),
                visual_subject=str(item.get("visual_subject") or f"Scene {sid}"),
                visual_modality=vtype,
                prompt=str(item.get("prompt") or ""),
                clip_spec=raw_clip_spec,
                clip_path=str(raw_clip_path) if raw_clip_path else None,
                generation_status="generated",
                is_approved=True,
            )
        )

    # Find audio file
    audio_path: Optional[Path] = None
    for name in ("narration.mp3", "speech.mp3", "narration.wav", "speech.wav"):
        cand = project_dir / name
        if cand.exists() and cand.is_file():
            audio_path = cand
            break
    if not audio_path:
        audio_cands = [f for f in project_dir.iterdir() if f.is_file() and f.suffix.lower() in (".mp3", ".wav", ".m4a", ".aac")]
        if audio_cands:
            audio_path = audio_cands[0]
    if not audio_path:
        raise FileNotFoundError(f"No audio file (.mp3/.wav/.m4a) found in {project_dir}")

    # Find narration timestamps JSON
    narration: Optional[NarrationData] = None
    for name in ("narration_timestamps.json", "speech.json", "narration.json", "transcript.json"):
        cand = project_dir / name
        if cand.exists() and cand.is_file():
            res = import_script_json(str(cand))
            if res.success and res.narration:
                narration = res.narration
                break

    # Bind clips/ for typed scenes (Animal Documentary charts/maps/data-cards/motion clips)
    typed_scenes = [sc for sc in scenes if VideoRenderer.is_typed_clip_scene(sc)]
    still_scenes = [sc for sc in scenes if not VideoRenderer.is_typed_clip_scene(sc)]
    clips_dir = project_dir / "clips"
    if typed_scenes and clips_dir.exists() and clips_dir.is_dir():
        clip_summary = Stage4RenderingManager.bind_clips_from_directory(scenes, str(clips_dir))
        print(
            f"  [OK] clips/        : {clip_summary.get('matched', 0)}/{len(typed_scenes)} "
            f"typed clip(s) bound"
        )
        missing_clips = clip_summary.get("missing", [])
        if missing_clips:
            print(
                f"  [WARN] Missing clip(s) for typed scene(s): {', '.join(missing_clips[:10])}"
                f"{'...' if len(missing_clips) > 10 else ''} (renderer will fall back to still/placeholder)"
            )
    elif typed_scenes:
        print(
            f"  [WARN] {len(typed_scenes)} typed clip scene(s) in timeline.json, but clips/ folder not found "
            "(renderer will fall back to still/placeholder)"
        )

    # Scan images/ folder (recursive fallback if nested, sorted naturally)
    images_dir = project_dir / "images"
    if still_scenes and not images_dir.exists():
        raise FileNotFoundError(f"images/ folder not found in {project_dir}")

    img_exts = {".png", ".jpg", ".jpeg", ".webp"}
    image_files = (
        sorted(
            [f for f in images_dir.rglob("*") if f.is_file() and f.suffix.lower() in img_exts],
            key=_natural_num_key,
        )
        if images_dir.exists()
        else []
    )

    if len(image_files) != len(still_scenes):
        raise RuntimeError(
            f"Image count mismatch! Found {len(image_files)} image(s) in '{images_dir}', "
            f"but timeline.json has {len(still_scenes)} still scene(s)"
            f"{f' (plus {len(typed_scenes)} typed clip scene(s))' if typed_scenes else ''}. "
            "Stopping render to prevent out-of-sync video."
        )

    # Map images by exact numeric scene index or sorted order across still scenes only
    by_num: Dict[int, Path] = {}
    for f in image_files:
        m = re.search(r"(\d+)", f.stem)
        if m:
            num = int(m.group(1))
            if num not in by_num:
                by_num[num] = f

    missing_indices: List[int] = []
    for seq_idx, sc in enumerate(still_scenes):
        scene_num = int(sc.scene_id) if str(sc.scene_id).isdigit() else sc.index
        matched = by_num.get(scene_num)
        if matched is None and len(by_num) == 0:
            matched = image_files[seq_idx]
        if matched is None:
            missing_indices.append(scene_num)
        else:
            sc.image_path = str(matched.resolve())

    if missing_indices:
        preview = ", ".join(str(i) for i in missing_indices[:10])
        raise RuntimeError(
            f"Missing numbered image(s) for still scene(s): {preview}"
            f"{'...' if len(missing_indices) > 10 else ''}. Stopping render."
        )

    return scenes, str(audio_path.resolve()), narration


def _prompt_choice(title: str, menu: Dict[str, Tuple[str, object]], default_key: str) -> Tuple[str, object]:
    print(f"\n{title}")
    for key, (label, _) in menu.items():
        mark = " (default)" if key == default_key else ""
        print(f"  [{key}] {label}{mark}")
    while True:
        ans = input(f"Select [1-{len(menu)}] (Enter for {default_key}): ").strip() or default_key
        if ans in menu:
            return menu[ans]
        print(f"Invalid choice '{ans}'. Please enter 1-{len(menu)}.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Complete/Recover Video Render from PromptBeast Project Folder")
    parser.add_argument("--project-dir", help="Path to project folder")
    parser.add_argument("--subtitle", choices=list(SUBTITLE_MENU.keys()), help="Subtitle preset 1-6")
    parser.add_argument("--motion", choices=list(MOTION_MENU.keys()), help="Motion preset 1-2")
    parser.add_argument("--transition", choices=list(TRANSITION_MENU.keys()), help="Transition style 1-4")
    parser.add_argument("--dry-run", action="store_true", help="Validate project assets without running FFmpeg")
    args = parser.parse_args()

    print("============================================================")
    print("  PromptBeast / Script Beanie - Complete Recovery Renderer")
    print("============================================================")

    project_dir = select_project_folder(args.project_dir)
    print(f"\nScanning project: {project_dir}")

    scenes, audio_path, narration = scan_project_assets(project_dir)
    typed_count = sum(1 for sc in scenes if VideoRenderer.is_typed_clip_scene(sc))
    still_count = len(scenes) - typed_count
    total_dur = scenes[-1].end if scenes else 0.0
    print(f"  [OK] timeline.json : {len(scenes)} scenes ({still_count} still, {typed_count} clip) ({total_dur:.1f}s)")
    print(f"  [OK] images/       : {still_count} matched still images")
    print(f"  [OK] audio         : {Path(audio_path).name}")
    print(f"  [OK] timestamps    : {'Loaded (' + str(len(narration.words)) + ' words)' if narration else 'Not found (subtitles disabled if selected)'}")

    if args.subtitle:
        sub_label, sub_preset = SUBTITLE_MENU[args.subtitle]
    else:
        sub_label, sub_preset = _prompt_choice("Choose Subtitle Style (1-6):", SUBTITLE_MENU, "1")

    if args.motion:
        mot_label, mot_preset = MOTION_MENU[args.motion]
    else:
        mot_label, mot_preset = _prompt_choice("Choose Camera Motion:", MOTION_MENU, "1")

    if args.transition:
        tr_label, tr_style = TRANSITION_MENU[args.transition]
    else:
        tr_label, tr_style = _prompt_choice("Choose Scene Transition Style:", TRANSITION_MENU, "1")

    if sub_preset != SubtitlePreset.NONE and not narration:
        print("\n[WARN] No narration_timestamps.json / speech.json found — rendering without burned-in subtitles.")
        sub_preset = SubtitlePreset.NONE

    output_path = project_dir / "renders" / f"{project_dir.name}_final.mp4"
    print("\n------------------------------------------------------------")
    print(f"  Subtitles  : {sub_label}")
    print(f"  Motion     : {mot_label}")
    print(f"  Transition : {tr_label}")
    print(f"  Output     : {output_path}")
    print("------------------------------------------------------------")

    if args.dry_run:
        print("\n[DRY-RUN] Verification complete. Ready to render.")
        return 0

    settings = VideoRenderSettings(
        aspect_ratio=AspectRatio.LANDSCAPE_16_9,
        fps=30,
        motion_preset=mot_preset,
        transition_style=tr_style,
        subtitle_config=SubtitleConfig(preset=sub_preset),
    )

    last_pct = [-1]

    def _on_progress(pct: float, msg: str):
        ipct = int(pct)
        if ipct != last_pct[0]:
            last_pct[0] = ipct
            print(f"  [{ipct:3d}%] {msg}")

    final_video = VideoRenderer.render_video(
        scenes=scenes,
        audio_path=audio_path,
        output_video_path=str(output_path),
        settings=settings,
        narration=narration,
        progress_callback=_on_progress,
    )
    print(f"\n[SUCCESS] Video rendered cleanly to:\n  {final_video}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"\n[ERROR] {exc}")
        raise SystemExit(1)
