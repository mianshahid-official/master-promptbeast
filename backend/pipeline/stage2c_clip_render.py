"""
Stage 2.6: Automatic Clip Rendering via maptempforpb `clips/render_clip.py`.

Reads `MAPTEMP_PATH` from environment or app settings. Never copies/vendors
maptempforpb code and never hard-codes an absolute path.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional

from app.config.settings import SettingsManager
from app.models.scene import VisualScene

_CLIP_TYPES = {"bar_chart", "chart", "data_card", "map_spread", "territory_markers", "motion_clip"}


def resolve_maptemp_path() -> Optional[Path]:
    raw = (os.getenv("MAPTEMP_PATH") or "").strip()
    if not raw:
        try:
            settings = SettingsManager.load_settings()
            raw = (getattr(settings, "maptemp_path", "") or "").strip()
        except Exception:
            raw = ""
    if raw:
        p = Path(raw).expanduser()
        if p.exists():
            return p
    # Fallback to bundled in-app clip_engine/ folder (safe even after external folder is deleted)
    bundled = Path(__file__).resolve().parent.parent.parent / "clip_engine"
    if (bundled / "clips" / "render_clip.py").exists():
        return bundled
    return None


class Stage2CClipRender:
    """Renders validated clip_specs to `<project_dir>/clips/scene_<id>.mp4`."""

    @classmethod
    def render_clips(
        cls,
        scenes: List[VisualScene],
        project_dir: Path,
        progress_callback: Optional[Callable[[float, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        include_motion_clips: bool = False,
    ) -> Dict[str, object]:
        maptemp = resolve_maptemp_path()
        if not maptemp:
            msg = "MAPTEMP_PATH is not configured or does not exist; skipping automatic clip rendering."
            print(f"[Stage2CClipRender] {msg}")
            if progress_callback:
                progress_callback(100.0, msg)
            return {"rendered": 0, "skipped": len(scenes), "failed": 0, "reason": msg}

        renderer_script = maptemp / "clips" / "render_clip.py"
        if not renderer_script.exists():
            msg = f"Clip renderer script not found: {renderer_script}"
            print(f"[Stage2CClipRender] {msg}")
            return {"rendered": 0, "skipped": 0, "failed": 0, "reason": msg}

        targets = [
            s for s in scenes
            if (s.visual_modality or "").strip().lower() in _CLIP_TYPES
            and isinstance(s.clip_spec, dict)
            and (include_motion_clips or (s.visual_modality or "").strip().lower() != "motion_clip")
        ]
        if not targets:
            return {"rendered": 0, "skipped": 0, "failed": 0}

        clips_dir = Path(project_dir) / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        by_id = {s.scene_id: s for s in scenes}

        rendered = 0
        skipped = 0
        failed = 0

        for idx, sc in enumerate(targets, start=1):
            if cancel_check and cancel_check():
                break
            vt = (sc.visual_modality or "").strip().lower()
            spec = dict(sc.clip_spec)
            spec["scene_id"] = sc.scene_id
            spec["visual_type"] = vt
            spec["duration"] = float(sc.duration)

            if vt == "motion_clip":
                src_id = str(spec.get("source_still_scene_id") or "").strip()
                src_scene = by_id.get(src_id)
                img_p = src_scene.image_path if src_scene else None
                if not img_p or not Path(img_p).exists():
                    skipped += 1
                    print(f"[Stage2CClipRender] Skipping motion_clip #{sc.scene_id}: source still image #{src_id} not available yet.")
                    continue
                spec["image_path"] = str(Path(img_p).resolve())

            out_mp4 = clips_dir / f"scene_{sc.scene_id}.mp4"
            if progress_callback:
                pct = round(((idx - 1) / len(targets)) * 100.0, 1)
                progress_callback(pct, f"Rendering {vt} clip {idx}/{len(targets)} (Scene #{sc.scene_id})...")

            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
                json.dump(spec, tf, ensure_ascii=False, indent=2)
                tmp_spec_path = Path(tf.name)

            try:
                proc = subprocess.run(
                    [sys.executable, str(renderer_script), "--spec", str(tmp_spec_path), "--out", str(out_mp4)],
                    capture_output=True,
                    text=True,
                    timeout=180,
                )
                if proc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 0:
                    sc.clip_path = str(out_mp4.resolve())
                    rendered += 1
                else:
                    failed += 1
                    err_txt = (proc.stderr or proc.stdout or "").strip()
                    print(f"[Stage2CClipRender] Failed clip #{sc.scene_id} ({vt}): {err_txt[:300]}")
            except Exception as exc:
                failed += 1
                print(f"[Stage2CClipRender] Exception rendering clip #{sc.scene_id}: {exc}")
            finally:
                try:
                    tmp_spec_path.unlink(missing_ok=True)
                except Exception:
                    pass

            if progress_callback:
                pct = round((idx / len(targets)) * 100.0, 1)
                progress_callback(pct, f"Rendered {rendered}/{len(targets)} data/map clip(s) (Scene #{sc.scene_id})")

        return {"rendered": rendered, "skipped": skipped, "failed": failed}
