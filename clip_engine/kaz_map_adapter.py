"""
Brand-matched adapter from PromptBeast `clip_spec` (map_spread / territory_markers)
to `clip_engine/kaz_map` (Playwright + SVG -> 1920x1080@30fps MP4).

Brand palette (matches clip_engine/clips/render_clip.py):
  - Ocean / Canvas : #0C1426 (deep navy)
  - Land           : #16233D (slate navy)
  - Borders        : #3E5E84 (crisp muted slate)
  - Gold accent    : #EABA3E (warm gold)
  - Ivory text     : #F4F6FA
  - Muted source   : #929EB2
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

KAZ_MAP_ROOT = Path(__file__).resolve().parent / "kaz_map"
RENDER_MJS = KAZ_MAP_ROOT / "scripts" / "render.mjs"

# Brand colours
OCEAN_BG = "#0C1426"
OCEAN_DEEP = "#070D1A"
LAND_FILL = "#16233D"
BORDER_COL = "#3E5E84"
GOLD = "#EABA3E"
GOLD_SOFT = "rgba(234, 186, 62, 0.34)"
IVORY = "#F4F6FA"
MUTED = "#929EB2"

# Known region -> (lon, lat, span_deg, highlight_country_names)
REGION_PRESETS: Dict[str, Tuple[float, float, float, List[str]]] = {
    "germany": (10.45, 51.16, 17.5, ["Germany"]),
    "deutschland": (10.45, 51.16, 17.5, ["Germany"]),
    "switzerland": (8.23, 46.82, 9.5, ["Switzerland"]),
    "schweiz": (8.23, 46.82, 9.5, ["Switzerland"]),
    "austria": (14.55, 47.52, 12.0, ["Austria"]),
    "österreich": (14.55, 47.52, 12.0, ["Austria"]),
    "dach": (10.5, 49.0, 22.0, ["Germany", "Switzerland", "Austria"]),
    "europe": (11.0, 52.0, 46.0, []),
    "europa": (11.0, 52.0, 46.0, []),
    "central europe": (11.0, 50.0, 26.0, ["Germany", "Switzerland", "Austria", "France", "Poland"]),
    "devon": (-3.53, 50.72, 10.5, ["United Kingdom"]),
    "united kingdom": (-2.5, 54.0, 18.0, ["United Kingdom"]),
    "uk": (-2.5, 54.0, 18.0, ["United Kingdom"]),
    "france": (2.3, 46.6, 20.0, ["France"]),
    "bavaria": (11.5, 48.9, 12.0, ["Germany"]),
    "bayern": (11.5, 48.9, 12.0, ["Germany"]),
    "hessen": (9.0, 50.6, 11.0, ["Germany"]),
    "hesse": (9.0, 50.6, 11.0, ["Germany"]),
    "brandenburg": (13.4, 52.5, 11.0, ["Germany"]),
}


def is_kaz_map_available() -> bool:
    return RENDER_MJS.exists() and (KAZ_MAP_ROOT / "node_modules" / "playwright").exists()


def _resolve_camera(region: str, points: List[Dict[str, Any]]) -> Tuple[float, float, float, List[str]]:
    key = (region or "").strip().lower()
    if key in REGION_PRESETS:
        return REGION_PRESETS[key]
    if points:
        lons = [float(p["lon"]) for p in points if "lon" in p]
        lats = [float(p["lat"]) for p in points if "lat" in p]
        if lons and lats:
            clon = sum(lons) / len(lons)
            clat = sum(lats) / len(lats)
            span = max(9.0, min(52.0, max(max(lons) - min(lons), max(lats) - min(lats)) * 2.3 + 6.0))
            return (clon, clat, span, [])
    return (10.45, 51.16, 20.0, ["Germany"])


def build_kaz_scene_json(spec: Dict[str, Any]) -> Dict[str, Any]:
    vt = str(spec.get("visual_type") or spec.get("template") or "territory_markers").strip().lower()
    dur = max(2.0, float(spec.get("duration", 5.0)))
    region = str(spec.get("region") or "Germany").strip()
    title = str(spec.get("title_de") or "").strip()
    source = str(spec.get("source_de") or "").strip()
    count_chip = str(spec.get("count_chip_de") or "").strip()

    raw_pts = spec.get("origins") if vt == "map_spread" else (spec.get("markers") or spec.get("origins") or [])
    if not isinstance(raw_pts, list):
        raw_pts = []

    clon, clat, span, hl_countries = _resolve_camera(region, raw_pts)
    start_span = min(68.0, round(span * 1.28, 2))
    end_span = round(span, 2)

    elements: List[Dict[str, Any]] = []

    # Subtle spotlight + brand-gold highlight on focal country (neighbors remain visible in muted slate navy!)
    if hl_countries:
        elements.append({
            "type": "region",
            "set": "countries",
            "names": hl_countries,
            "style": "tint",
            "fill": GOLD_SOFT,
            "opacity": 0.42,
            "outline": GOLD,
            "outlineWidth": 2.4,
            "reveal": "fade",
            "t0": 0.05,
            "dur": 0.55,
            "spotlight": 0.28,
        })

    # Markers / Origins with radar pings & crisp German labels
    pts_coords: List[Tuple[float, float]] = []
    for idx, pt in enumerate(raw_pts):
        try:
            lon = float(pt["lon"])
            lat = float(pt["lat"])
        except (KeyError, TypeError, ValueError):
            continue
        pts_coords.append((lon, lat))
        lbl = str(pt.get("label_de") or "").strip()
        t0 = round(0.25 + idx * 0.28, 2)
        elements.append({
            "type": "dot",
            "lon": lon,
            "lat": lat,
            "r": 10,
            "color": GOLD,
            "ping": True,
            "t0": t0,
            "dur": 0.45,
            "label": lbl,
            "labelDx": 0,
            "labelDy": -28,
        })

    # Animated curved spread arrows connecting origins for map_spread (or multi-point territory routes)
    if vt == "map_spread" and len(pts_coords) >= 2:
        for idx in range(len(pts_coords) - 1):
            a_lon, a_lat = pts_coords[idx]
            b_lon, b_lat = pts_coords[idx + 1]
            elements.append({
                "type": "arrow",
                "from": {"lon": a_lon, "lat": a_lat},
                "to": {"lon": b_lon, "lat": b_lat},
                "bend": 0.22 if idx % 2 == 0 else -0.22,
                "color": GOLD,
                "width": 4,
                "t0": round(0.65 + idx * 0.35, 2),
                "dur": min(1.3, round(dur * 0.28, 2)),
            })
    elif vt == "map_spread" and len(pts_coords) == 1:
        # Subtle expanding ring around single origin
        o_lon, o_lat = pts_coords[0]
        elements.append({
            "type": "circle",
            "lon": o_lon,
            "lat": o_lat,
            "r": 110,
            "color": GOLD,
            "width": 2.5,
            "t0": 0.55,
            "dur": 0.9,
        })

    # Clean brand title banner (top-left, crisp navy pill + gold accent)
    if title:
        elements.append({
            "type": "tag",
            "text": title,
            "x": 64,
            "y": 64,
            "bg": "rgba(12, 20, 38, 0.88)",
            "color": IVORY,
            "t0": 0.1,
            "dur": 0.4,
        })

    # Optional count chip badge (e.g. "16 Biberreviere", "13 Dämme")
    if count_chip:
        elements.append({
            "type": "tag",
            "text": count_chip,
            "x": 64,
            "y": 134,
            "bg": "rgba(234, 186, 62, 0.22)",
            "color": GOLD,
            "t0": 0.45,
            "dur": 0.4,
        })

    # Source line visible early (during second half of clip, never cut late)
    if source:
        elements.append({
            "type": "label",
            "x": 960,
            "y": 1030,
            "text": source,
            "size": 24,
            "color": MUTED,
            "anchor": "middle",
            "pop": False,
            "t0": round(min(1.1, dur * 0.30), 2),
            "dur": 0.45,
        })

    return {
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "projection": "mercator",
        "basemap": {
            "style": "flat",
            "ocean": OCEAN_BG,
            "oceanDeep": OCEAN_DEEP,
            "shelf": "#1A2C4E",
            "land": LAND_FILL,
            "grain": 0.06,
            "vignette": 0.42,
        },
        "borders": {
            "countries": True,
            "states": False,
            "color": BORDER_COL,
            "width": 1.3,
        },
        "autoSfx": False,
        "shots": [
            {
                "start": 0.0,
                "end": round(dur, 2),
                "bg": "map",
                "cam": {
                    "from": {"lon": clon, "lat": clat, "span": start_span},
                    "to": {"lon": clon, "lat": clat, "span": end_span},
                    "ease": "inOut",
                    "t0": 0.0,
                    "dur": round(dur * 0.82, 2),
                },
                "fadeIn": 0.25,
                "elements": elements,
            }
        ],
    }


def render_map_clip(spec: Dict[str, Any], out_mp4: Path, timeout_sec: int = 300) -> Tuple[bool, str]:
    """Renders a map_spread / territory_markers clip using kaz-map-animation."""
    if not is_kaz_map_available():
        return False, "kaz-map-animation runtime (scripts/render.mjs or playwright) not found in clip_engine/kaz_map"

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    scene_data = build_kaz_scene_json(spec)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tf:
        json.dump(scene_data, tf, ensure_ascii=False, indent=2)
        scene_path = Path(tf.name)

    import os
    env = os.environ.copy()
    if not env.get("KAZ_CHROME_PATH"):
        # Auto-reuse any installed ms-playwright chromium or system Chrome
        ms_pw = Path(os.getenv("LOCALAPPDATA", "")) / "ms-playwright"
        cands = sorted(ms_pw.glob("chromium-*/chrome-win*/chrome.exe"), reverse=True) if ms_pw.exists() else []
        for sys_chrome in (
            Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
            Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        ):
            if sys_chrome.exists():
                cands.append(sys_chrome)
        if cands:
            env["KAZ_CHROME_PATH"] = str(cands[0])

    try:
        proc = subprocess.run(
            ["node", str(RENDER_MJS), str(scene_path), str(out_mp4.resolve()), "--no-sfx"],
            cwd=str(KAZ_MAP_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
        if proc.returncode == 0 and out_mp4.exists() and out_mp4.stat().st_size > 0:
            return True, ""
        err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        return False, err[:400]
    except Exception as exc:
        return False, str(exc)
    finally:
        try:
            scene_path.unlink(missing_ok=True)
        except Exception:
            pass
