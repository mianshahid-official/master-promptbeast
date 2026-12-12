"""
Stage 2.6: Hybrid Clip Rendering:
  - Maps (`map_spread`, `territory_markers`) -> `clip_engine/kaz_map_adapter.py` (kaz-map-animation, 1920x1080@30fps, brand navy/gold)
  - Charts/Bars/Data Cards (`bar_chart`, `chart`, `data_card`) -> `clip_engine/clips/render_clip.py` (Inter fonts, brand navy/gold)

No silent failures: every failed clip is recorded in `failed_scenes` with its exact error message
so the UI can display a Retry Failed Clips button without losing any progress.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set

from app.config.settings import SettingsManager
from app.models.scene import VisualScene

_MAP_TYPES = {"map_spread", "territory_markers"}
_CHART_TYPES = {"bar_chart", "chart", "data_card"}
_CLIP_TYPES = _MAP_TYPES | _CHART_TYPES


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
        only_scene_ids: Optional[Set[str]] = None,
    ) -> Dict[str, object]:
        maptemp = resolve_maptemp_path()
        if not maptemp:
            msg = "Clip engine not found (clip_engine/ or MAPTEMP_PATH)."
            print(f"[Stage2CClipRender] ERROR: {msg}")
            if progress_callback:
                progress_callback(100.0, msg)
            return {"rendered": 0, "skipped": 0, "failed": 0, "failed_scenes": [], "reason": msg}

        renderer_script = maptemp / "clips" / "render_clip.py"
        targets = [
            s for s in scenes
            if (s.visual_modality or "").strip().lower() in _CLIP_TYPES
            and isinstance(s.clip_spec, dict)
            and (only_scene_ids is None or s.scene_id in only_scene_ids)
        ]
        if not targets:
            return {"rendered": 0, "skipped": 0, "failed": 0, "failed_scenes": []}

        clips_dir = Path(project_dir) / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)

        rendered = 0
        failed_scenes: List[Dict[str, str]] = []

        for idx, sc in enumerate(targets, start=1):
            if cancel_check and cancel_check():
                break
            vt = (sc.visual_modality or "").strip().lower()
            spec = dict(sc.clip_spec)
            spec["scene_id"] = sc.scene_id
            spec["visual_type"] = vt
            spec["duration"] = float(sc.duration)
            out_mp4 = clips_dir / f"scene_{sc.scene_id}.mp4"

            if progress_callback:
                pct = round(((idx - 1) / len(targets)) * 100.0, 1)
                engine_lbl = "KazMap" if vt in _MAP_TYPES else "DataCard"
                progress_callback(pct, f"Rendering {engine_lbl} {vt} {idx}/{len(targets)} (Scene #{sc.scene_id})...")

            ok = False
            err_msg = ""

            if vt in _MAP_TYPES:
                try:
                    from clip_engine.kaz_map_adapter import is_kaz_map_available, render_map_clip
                    if is_kaz_map_available():
                        ok, err_msg = render_map_clip(spec, out_mp4)
                    else:
                        err_msg = "kaz-map-animation runtime unavailable in clip_engine/kaz_map"
                except Exception as exc:
                    err_msg = str(exc)

                # If kaz-map failed, try Python render_clip.py as secondary attempt only if it wasn't missing geojson
                if not ok and renderer_script.exists():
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
                            ok = True
                            err_msg = ""
                        else:
                            err_msg = f"KazMap: {err_msg} | Fallback: {(proc.stderr or proc.stdout or '').strip()[:200]}"
                    except Exception as exc2:
                        err_msg = f"KazMap: {err_msg} | Fallback: {exc2}"
                    finally:
                        tmp_spec_path.unlink(missing_ok=True)
            else:
                if not renderer_script.exists():
                    err_msg = f"Clip renderer script not found: {renderer_script}"
                else:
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
                            ok = True
                        else:
                            err_msg = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()[:350]
                    except Exception as exc:
                        err_msg = str(exc)
                    finally:
                        tmp_spec_path.unlink(missing_ok=True)

            if ok:
                sc.clip_path = str(out_mp4.resolve())
                rendered += 1
            else:
                sc.clip_path = None
                failed_scenes.append({
                    "scene_id": sc.scene_id,
                    "visual_type": vt,
                    "error": err_msg or "Unknown clip rendering error",
                })
                print(f"[Stage2CClipRender] FAILED Scene #{sc.scene_id} ({vt}): {err_msg}")

            if progress_callback:
                pct = round((idx / len(targets)) * 100.0, 1)
                progress_callback(pct, f"Clips: {rendered} rendered, {len(failed_scenes)} failed ({idx}/{len(targets)})")

        # Persist failed clip report loudly in project folder (never silent!)
        report_path = Path(project_dir) / "clip_render_report.json"
        try:
            report_path.write_text(
                json.dumps(
                    {
                        "rendered": rendered,
                        "failed": len(failed_scenes),
                        "failed_scenes": failed_scenes,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

        return {
            "rendered": rendered,
            "skipped": 0,
            "failed": len(failed_scenes),
            "failed_scenes": failed_scenes,
        }
