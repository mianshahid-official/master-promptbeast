"""Spec-driven 16:9 (1920x1080 @ 30fps) documentary clip renderer for maptempforpb.

Usage:
    python clips/render_clip.py --spec <clip_spec.json> --out <scene_042.mp4>

Supported templates:
    - datacard_bars     : 2-4 vertical comparison bars with mandatory year/category labels & source
    - chart_rows        : horizontal multi-row bar chart with labels, German values & source
    - data_card         : single big hero number count-up with label & source
    - map_spread        : Natural Earth country dot-spread wave from origin coordinates
    - territory_markers : Natural Earth country map with pulsing German-labeled markers
    - motion_clip       : slow eased push-in (1.00->1.045) + subtle grain on a still image

All asset paths are resolved relative to the repository root:
    - Fonts  : engine/geostory/fonts/ (Inter family)
    - GeoJSON: engine/geo/data/countries.geojson (required for map templates; run setup if missing)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = REPO_ROOT / "engine" / "geostory" / "fonts"
GEO_PATH = REPO_ROOT / "engine" / "geo" / "data" / "countries.geojson"

W, H = 1920, 1080
FPS = 30
MIN_HOLD_SECONDS = 0.6

# Brand identity palette (flat dark navy, crisp ivory, muted grey, warm gold)
BG_RGB = (12, 20, 38)          # #0C1426
BG_BGR = (38, 20, 12)
LAND_BGR = (50, 29, 16)        # #101D32
BORDER_BGR = (132, 94, 62)     # #3E5E84
IVORY = (244, 246, 250)
MUTED = (146, 158, 178)
GREY_B = (132, 144, 162)
GOLD_B = (234, 186, 62)        # #EABA3E
GOLD_BGR = (62, 186, 234)
GOLD_HI_BGR = (145, 228, 255)
BASE_C = (72, 88, 114)
TRACK_C = (28, 40, 64)

TYPE_TO_TEMPLATE = {
    "bar_chart": "datacard_bars",
    "datacard_bars": "datacard_bars",
    "chart": "chart_rows",
    "chart_rows": "chart_rows",
    "data_card": "data_card",
    "map_spread": "map_spread",
    "territory_markers": "territory_markers",
    "motion_clip": "motion_clip",
}


class ClipSpecError(ValueError):
    """Raised when a clip spec is invalid or missing required assets."""


def clamp(x: float, a: float = 0.0, b: float = 1.0) -> float:
    return max(a, min(b, x))


def seg(t: float, t0: float, t1: float) -> float:
    return clamp((t - t0) / max(1e-6, t1 - t0))


def smoothstep(x: float) -> float:
    x = clamp(x)
    return x * x * (3.0 - 2.0 * x)


def ease_out_cubic(x: float) -> float:
    x = clamp(x)
    return 1.0 - (1.0 - x) ** 3


def ease_out_quart(x: float) -> float:
    x = clamp(x)
    return 1.0 - (1.0 - x) ** 4


def fmt_de(n: float, show_decimal: bool = False) -> str:
    """Formats numbers in German style. Whole numbers never show stray decimal commas during count-up."""
    if show_decimal:
        return f"{n:,.1f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{int(round(n)):,}".replace(",", ".")


def _is_decimal_display(display_text: str, target_val: float) -> bool:
    if abs(target_val - round(target_val)) > 1e-6:
        return True
    # Also respect explicit decimal comma like "1,6" or "66,4 %"
    return bool(__import__("re").search(r"\d,\d", display_text or ""))


def _is_range_or_text_display(display_text: str) -> bool:
    lo = (display_text or "").lower()
    return any(tok in lo for tok in (" bis ", "–", " - ", "ca.", "über ", "mehr als"))


def _load_font(filename: str, size: int) -> ImageFont.FreeTypeFont:
    font_path = FONTS_DIR / filename
    if not font_path.exists():
        raise ClipSpecError(
            f"Missing font file '{font_path}'. Expected Inter fonts under engine/geostory/fonts/."
        )
    return ImageFont.truetype(str(font_path), size)


def _require_geojson() -> Dict[str, Any]:
    if not GEO_PATH.exists():
        raise ClipSpecError(
            f"Missing Natural Earth GeoJSON at '{GEO_PATH}'. "
            "Run setup to fetch engine/geo/data/countries.geojson before rendering map templates."
        )
    with open(GEO_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _draw_centered_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    cx: float,
    cy: float,
    rgb: Tuple[int, int, int],
    alpha: float = 1.0,
    scale: float = 1.0,
    base_img: Optional[Image.Image] = None,
) -> None:
    if not text or alpha <= 0.005:
        return
    a = int(round(clamp(alpha) * 255))
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    if abs(scale - 1.0) < 0.002 or base_img is None:
        x = cx - tw / 2 - bbox[0]
        y = cy - th / 2 - bbox[1]
        draw.text((x, y), text, font=font, fill=(rgb[0], rgb[1], rgb[2], a))
        return
    pad = 24
    lw, lh = tw + pad * 2, th + pad * 2
    tmp = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    td = ImageDraw.Draw(tmp)
    td.text((pad - bbox[0], pad - bbox[1]), text, font=font, fill=(rgb[0], rgb[1], rgb[2], a))
    sw, sh = max(1, int(round(lw * scale))), max(1, int(round(lh * scale)))
    tmp = tmp.resize((sw, sh), Image.Resampling.LANCZOS)
    base_img.alpha_composite(tmp, (int(round(cx - sw / 2)), int(round(cy - sh / 2))))


def _draw_left_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    x: float,
    cy: float,
    rgb: Tuple[int, int, int],
    alpha: float = 1.0,
) -> None:
    if not text or alpha <= 0.005:
        return
    a = int(round(clamp(alpha) * 255))
    bbox = draw.textbbox((0, 0), text, font=font)
    th = bbox[3] - bbox[1]
    draw.text((x - bbox[0], cy - th / 2 - bbox[1]), text, font=font, fill=(rgb[0], rgb[1], rgb[2], a))


def _open_ffmpeg(out_path: Path, pix_fmt: str = "rgb24") -> subprocess.Popen:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-pix_fmt", pix_fmt, "-s", f"{W}x{H}", "-r", str(FPS),
        "-i", "-",
        "-c:v", "libx264", "-preset", "slow", "-crf", "15",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(out_path),
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE)


def _scale_duration(spec: Dict[str, Any]) -> Tuple[float, int, float]:
    try:
        dur = float(spec.get("duration", 4.0))
    except (TypeError, ValueError) as exc:
        raise ClipSpecError(f"Invalid duration value: {spec.get('duration')!r}") from exc
    if dur < 1.0 or dur > 60.0:
        raise ClipSpecError(f"Duration must be between 1.0s and 60.0s, got {dur}")
    n_frames = max(1, int(round(FPS * dur)))
    # Reserve >= 0.6s hold at end of animation
    active_end = max(0.5, dur - MIN_HOLD_SECONDS)
    scale = active_end / 3.4  # baseline timeline designed around 3.4s active + 0.6s hold = 4.0s
    return dur, n_frames, scale


def _bar_color(name: str, is_last: bool) -> Tuple[int, int, int]:
    key = str(name or "").strip().lower()
    if key in ("gold", "accent", "highlight", "yellow"):
        return GOLD_B
    if key in ("grey", "gray", "muted", "slate"):
        return GREY_B
    return GOLD_B if is_last else GREY_B


def _validate_non_empty_source(spec: Dict[str, Any], template: str) -> str:
    src = str(spec.get("source_de") or spec.get("source") or "").strip()
    if not src:
        raise ClipSpecError(f"Template '{template}' requires non-empty 'source_de'.")
    return src


def _render_datacard_bars(spec: Dict[str, Any], out_path: Path) -> None:
    title = str(spec.get("title_de") or spec.get("title") or "").strip()
    bars = spec.get("bars")
    if not isinstance(bars, list) or len(bars) < 2:
        raise ClipSpecError("Template 'datacard_bars' requires 'bars' list with at least 2 entries.")
    source = _validate_non_empty_source(spec, "datacard_bars")

    parsed_bars: List[Dict[str, Any]] = []
    for idx, b in enumerate(bars):
        if not isinstance(b, dict):
            raise ClipSpecError(f"Bar #{idx + 1} must be an object.")
        label = str(b.get("label_de") or b.get("label") or "").strip()
        if not label:
            raise ClipSpecError(f"Bar #{idx + 1} is missing required year/category 'label_de'.")
        try:
            val = float(b["value"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ClipSpecError(f"Bar #{idx + 1} has invalid numeric 'value': {b.get('value')!r}") from exc
        parsed_bars.append({
            "label_de": label,
            "value": val,
            "display_de": str(b.get("display_de") or fmt_de(val)).strip(),
            "color": _bar_color(b.get("color", ""), idx == len(bars) - 1),
        })

    dur, n_frames, ts = _scale_duration(spec)

    # Guard against incompatible-unit comparisons (e.g., '1.020 Schadensfälle' vs '850.000 Schaden (Euro)'):
    # render as crisp side-by-side dual stat cards instead of a distorted bar sliver.
    def _has_currency_or_pct(lbl: str) -> bool:
        lo = (lbl or "").lower()
        return any(u in lo for u in ("euro", "eur", "€", "prozent", "%", "meter", "km", "hektar"))

    if len(parsed_bars) == 2 and (
        _has_currency_or_pct(parsed_bars[0]["label_de"]) != _has_currency_or_pct(parsed_bars[1]["label_de"])
    ):
        f_title = _load_font("Inter-SemiBold.otf", 52 if len(title) < 42 else 44)
        f_big = _load_font("Inter-ExtraBold.otf", 112)
        f_lbl = _load_font("Inter-SemiBold.otf", 36)
        f_src = _load_font("Inter-Medium.otf", 26)
        proc = _open_ffmpeg(out_path, pix_fmt="rgb24")
        assert proc.stdin is not None
        try:
            for i in range(n_frames):
                t = i / FPS
                img = Image.new("RGBA", (W, H), (*BG_RGB, 255))
                draw = ImageDraw.Draw(img, "RGBA")
                _draw_centered_text(draw, title, f_title, W / 2, 160, IVORY, smoothstep(seg(t, 0.10 * ts, 0.45 * ts)))

                for idx, b in enumerate(parsed_bars):
                    cx = 540 if idx == 0 else 1380
                    b_t0 = (0.35 + idx * 0.30) * ts
                    p = ease_out_quart(seg(t, b_t0, b_t0 + 1.15 * ts))
                    a = smoothstep(seg(t, b_t0, b_t0 + 0.25 * ts))
                    # Subtle brand card panel
                    card_col = (20, 32, 56, int(215 * a))
                    border_col = (*GOLD_B, int(190 * a)) if idx == 0 else (*BASE_C, int(180 * a))
                    draw.rounded_rectangle([cx - 330, 310, cx + 330, 740], radius=22, fill=card_col, outline=border_col, width=3)
                    txt = b["display_de"] if p >= 0.985 else fmt_de(b["value"] * p, _is_decimal_display(b["display_de"], b["value"]))
                    num_col = GOLD_B if idx == 0 else IVORY
                    _draw_centered_text(draw, txt, f_big, cx, 490, num_col, a)
                    _draw_centered_text(draw, b["label_de"], f_lbl, cx, 625, IVORY, a)

                _draw_centered_text(draw, source, f_src, W / 2, 930, MUTED, smoothstep(seg(t, 1.10 * ts, 1.55 * ts)))
                proc.stdin.write(img.convert("RGB").tobytes())
        finally:
            proc.stdin.close()
            rc = proc.wait()
            if rc != 0:
                raise RuntimeError(f"ffmpeg failed with exit code {rc} rendering {out_path}")
        return

    max_val = max(max(b["value"] for b in parsed_bars), 1e-6)

    f_title = _load_font("Inter-SemiBold.otf", 52 if len(title) < 42 else 44)
    f_num_l = _load_font("Inter-Bold.otf", 58 if len(parsed_bars) <= 2 else 46)
    f_num_s = _load_font("Inter-SemiBold.otf", 48 if len(parsed_bars) <= 2 else 40)
    f_label = _load_font("Inter-SemiBold.otf", 34 if len(parsed_bars) <= 3 else 28)
    f_src = _load_font("Inter-Medium.otf", 26)

    baseline_y = 790
    max_bar_h = 460
    count = len(parsed_bars)
    bar_w = 240 if count == 2 else (190 if count == 3 else 150)
    gap = 300 if count == 2 else (150 if count == 3 else 95)
    total_w = count * bar_w + (count - 1) * gap
    start_x = (W - total_w) / 2.0

    # Schedule staggered bar growth inside active window; fade source in early (~45% of clip)
    t_title_in = 0.12 * ts
    t_title_end = 0.48 * ts
    t_bars_start = 0.50 * ts
    t_bars_end = 2.65 * ts
    t_src_in = 1.25 * ts
    t_src_end = 1.70 * ts
    span = max(0.3, t_bars_end - t_bars_start)
    per_bar = span / max(1, count)

    proc = _open_ffmpeg(out_path, pix_fmt="rgb24")
    assert proc.stdin is not None
    try:
        for i in range(n_frames):
            t = i / FPS
            img = Image.new("RGBA", (W, H), (*BG_RGB, 255))
            draw = ImageDraw.Draw(img, "RGBA")

            a_title = smoothstep(seg(t, t_title_in, t_title_end))
            _draw_centered_text(draw, title, f_title, W / 2, 138, IVORY, a_title)

            a_base = smoothstep(seg(t, t_title_in + 0.08 * ts, t_title_end + 0.08 * ts))
            if a_base > 0.01:
                line_pad = 140
                draw.rectangle(
                    [max(180, int(start_x - line_pad)), baseline_y, min(W - 180, int(start_x + total_w + line_pad)), baseline_y + 3],
                    fill=(*BASE_C, int(255 * a_base)),
                )

            for idx, b in enumerate(parsed_bars):
                cx = start_x + idx * (bar_w + gap) + bar_w / 2.0
                b_t0 = t_bars_start + idx * per_bar * 0.85
                b_t1 = min(t_bars_end, b_t0 + max(0.45 * ts, per_bar * 0.92))
                is_last = idx == count - 1
                prog = ease_out_quart(seg(t, b_t0, b_t1)) if is_last else ease_out_cubic(seg(t, b_t0, b_t1))

                # Always draw year/category label under every bar (fixes legacy datacard defect)
                a_lbl = smoothstep(seg(t, t_bars_start - 0.10 * ts, t_bars_start + 0.25 * ts))
                _draw_centered_text(draw, b["label_de"], f_label, cx, baseline_y + 46, IVORY, a_lbl)

                if prog > 0.0:
                    target_h = max(36, int(round(max_bar_h * (b["value"] / max_val))))
                    h_now = max(2, int(round(target_h * prog)))
                    x0 = int(round(cx - bar_w / 2.0))
                    draw.rectangle([x0, baseline_y - h_now, x0 + bar_w, baseline_y], fill=(*b["color"], 255))

                    num_text = b["display_de"] if prog >= 0.985 else fmt_de(b["value"] * prog, _is_decimal_display(b["display_de"], b["value"]))
                    a_num = smoothstep(seg(t, b_t0, b_t0 + 0.18 * ts))
                    pop_u = seg(t, b_t1 - 0.05 * ts, b_t1 + 0.30 * ts) if is_last else 0.0
                    scale_pop = (
                        1.0 + 0.10 * math.sin(math.pi * pop_u) * math.exp(-pop_u * 2.2)
                        if 0.0 < pop_u < 1.0
                        else 1.0
                    )
                    num_col = GOLD_B if b["color"] == GOLD_B else IVORY
                    _draw_centered_text(
                        draw,
                        num_text,
                        f_num_l if is_last else f_num_s,
                        cx,
                        baseline_y - h_now - (48 if is_last else 42),
                        num_col,
                        a_num,
                        scale=scale_pop,
                        base_img=img,
                    )

            a_src = smoothstep(seg(t, t_src_in, t_src_end))
            _draw_centered_text(draw, source, f_src, W / 2, 955, MUTED, a_src)

            proc.stdin.write(img.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed with exit code {rc} rendering {out_path}")


def _render_chart_rows(spec: Dict[str, Any], out_path: Path) -> None:
    title = str(spec.get("title_de") or spec.get("title") or "").strip()
    rows = spec.get("rows") or spec.get("bars") or spec.get("points")
    if not isinstance(rows, list) or len(rows) < 2:
        raise ClipSpecError("Template 'chart_rows' requires 'rows' (or 'bars'/'points') with at least 2 entries.")
    source = _validate_non_empty_source(spec, "chart_rows")

    parsed: List[Dict[str, Any]] = []
    for idx, r in enumerate(rows):
        label = str(r.get("label_de") or r.get("label") or "").strip()
        if not label:
            raise ClipSpecError(f"Row #{idx + 1} is missing required 'label_de'.")
        val = float(r["value"])
        parsed.append({
            "label_de": label,
            "value": val,
            "display_de": str(r.get("display_de") or fmt_de(val)).strip(),
            "color": _bar_color(r.get("color", ""), idx == len(rows) - 1),
        })

    _, n_frames, ts = _scale_duration(spec)
    max_val = max(max(r["value"] for r in parsed), 1e-6)

    f_title = _load_font("Inter-SemiBold.otf", 50 if len(title) < 44 else 42)
    f_label = _load_font("Inter-SemiBold.otf", 34 if len(parsed) <= 5 else 28)
    f_val = _load_font("Inter-Bold.otf", 34 if len(parsed) <= 5 else 28)
    f_src = _load_font("Inter-Medium.otf", 26)

    left_label_x = 180
    bar_x0 = 560
    bar_max_w = 960
    top_y = 285
    avail_h = 560
    row_step = avail_h / max(1, len(parsed))
    bar_h = min(64, int(row_step * 0.56))

    proc = _open_ffmpeg(out_path, pix_fmt="rgb24")
    assert proc.stdin is not None
    try:
        for i in range(n_frames):
            t = i / FPS
            img = Image.new("RGBA", (W, H), (*BG_RGB, 255))
            draw = ImageDraw.Draw(img, "RGBA")

            a_title = smoothstep(seg(t, 0.12 * ts, 0.48 * ts))
            _draw_centered_text(draw, title, f_title, W / 2, 138, IVORY, a_title)

            for idx, r in enumerate(parsed):
                cy = top_y + idx * row_step + row_step / 2.0
                r_t0 = (0.45 + idx * 0.22) * ts
                r_t1 = min(2.75 * ts, r_t0 + 0.95 * ts)
                prog = ease_out_cubic(seg(t, r_t0, r_t1))

                a_lbl = smoothstep(seg(t, 0.30 * ts, 0.65 * ts))
                _draw_left_text(draw, r["label_de"], f_label, left_label_x, cy, IVORY, a_lbl)

                y0 = int(round(cy - bar_h / 2.0))
                draw.rectangle([bar_x0, y0, bar_x0 + bar_max_w, y0 + bar_h], fill=(*TRACK_C, int(210 * a_lbl)))
                if prog > 0.0:
                    w_now = max(4, int(round(bar_max_w * (r["value"] / max_val) * prog)))
                    draw.rectangle([bar_x0, y0, bar_x0 + w_now, y0 + bar_h], fill=(*r["color"], 255))
                    val_txt = r["display_de"] if prog >= 0.985 else fmt_de(r["value"] * prog, _is_decimal_display(r["display_de"], r["value"]))
                    val_col = GOLD_B if r["color"] == GOLD_B else IVORY
                    _draw_left_text(draw, val_txt, f_val, bar_x0 + w_now + 26, cy, val_col, smoothstep(seg(t, r_t0, r_t0 + 0.20 * ts)))

            a_src = smoothstep(seg(t, 2.80 * ts, 3.25 * ts))
            _draw_centered_text(draw, source, f_src, W / 2, 955, MUTED, a_src)
            proc.stdin.write(img.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed with exit code {rc} rendering {out_path}")


def _render_data_card(spec: Dict[str, Any], out_path: Path) -> None:
    title = str(spec.get("title_de") or spec.get("title") or "").strip()
    label = str(spec.get("label_de") or spec.get("label") or "").strip()
    if not label:
        raise ClipSpecError("Template 'data_card' requires non-empty 'label_de'.")
    try:
        target_val = float(spec["value"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ClipSpecError(f"Template 'data_card' has invalid 'value': {spec.get('value')!r}") from exc
    display_final = str(spec.get("display_de") or fmt_de(target_val)).strip()
    source = _validate_non_empty_source(spec, "data_card")

    _, n_frames, ts = _scale_duration(spec)
    f_title = _load_font("Inter-SemiBold.otf", 48)
    f_big = _load_font("Inter-ExtraBold.otf", 180 if len(display_final) <= 8 else 132)
    f_lbl = _load_font("Inter-SemiBold.otf", 44)
    f_src = _load_font("Inter-Medium.otf", 26)

    proc = _open_ffmpeg(out_path, pix_fmt="rgb24")
    assert proc.stdin is not None
    try:
        for i in range(n_frames):
            t = i / FPS
            img = Image.new("RGBA", (W, H), (*BG_RGB, 255))
            draw = ImageDraw.Draw(img, "RGBA")

            a_title = smoothstep(seg(t, 0.12 * ts, 0.48 * ts))
            _draw_centered_text(draw, title, f_title, W / 2, 230, IVORY, a_title)

            # Subtle gold divider
            a_line = smoothstep(seg(t, 0.25 * ts, 0.65 * ts))
            if a_line > 0.01:
                half = int(round(120 * a_line))
                draw.rectangle([W // 2 - half, 315, W // 2 + half, 319], fill=(*GOLD_B, int(255 * a_line)))

            p_num = ease_out_quart(seg(t, 0.45 * ts, 2.25 * ts))
            a_num = smoothstep(seg(t, 0.42 * ts, 0.68 * ts))
            if _is_range_or_text_display(display_final):
                # Never count up to 19,7 and snap to "20 bis 30" — fade & pop cleanly instead!
                txt = display_final
                pop_u = seg(t, 0.45 * ts, 0.95 * ts)
                scale_pop = (
                    0.92 + 0.08 * ease_out_cubic(pop_u)
                    if 0.0 < pop_u < 1.0
                    else 1.0
                )
            else:
                show_dec = _is_decimal_display(display_final, target_val)
                txt = display_final if p_num >= 0.985 else fmt_de(target_val * p_num, show_dec)
                pop_u = seg(t, 2.20 * ts, 2.65 * ts)
                scale_pop = (
                    1.0 + 0.08 * math.sin(math.pi * pop_u) * math.exp(-pop_u * 2.2)
                    if 0.0 < pop_u < 1.0
                    else 1.0
                )
            _draw_centered_text(draw, txt, f_big, W / 2, 505, GOLD_B, a_num, scale=scale_pop, base_img=img)

            a_lbl = smoothstep(seg(t, 1.45 * ts, 1.95 * ts))
            _draw_centered_text(draw, label, f_lbl, W / 2, 685, IVORY, a_lbl)

            a_src = smoothstep(seg(t, 1.20 * ts, 1.65 * ts))
            _draw_centered_text(draw, source, f_src, W / 2, 945, MUTED, a_src)

            proc.stdin.write(img.convert("RGB").tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed with exit code {rc} rendering {out_path}")


def _merc(lon: float, lat: float) -> Tuple[float, float]:
    lat = max(-85.0, min(85.0, lat))
    return math.radians(lon), math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0))


def _load_country_canvas(region_name: str):
    import cv2

    gj = _require_geojson()
    feat = next(
        (f for f in gj.get("features", []) if str(f.get("properties", {}).get("name", "")).lower() == region_name.lower()),
        None,
    )
    if feat is None:
        raise ClipSpecError(f"Region '{region_name}' not found in '{GEO_PATH}'.")
    geom = feat["geometry"]
    polys = [geom["coordinates"]] if geom["type"] == "Polygon" else geom["coordinates"]

    all_pts = [_merc(p[0], p[1]) for poly in polys for p in poly[0]]
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    fit_h = H * 0.78
    fit_w = W * 0.72
    scale = min(fit_h / max(1e-6, max_y - min_y), fit_w / max(1e-6, max_x - min_x))
    cx_m = (min_x + max_x) / 2.0
    cy_m = (min_y + max_y) / 2.0

    def to_px(lon: float, lat: float) -> Tuple[float, float]:
        mx, my = _merc(lon, lat)
        return W / 2.0 + (mx - cx_m) * scale, H / 2.0 + 18.0 - (my - cy_m) * scale

    s = 2
    mask_hr = np.zeros((H * s, W * s), dtype=np.uint8)
    rings_hr = []
    for poly in polys:
        pts_outer = np.array([[to_px(lon, lat)[0] * s, to_px(lon, lat)[1] * s] for lon, lat in poly[0]], dtype=np.int32)
        rings_hr.append(pts_outer)
        cv2.fillPoly(mask_hr, [pts_outer], 255)
        for hole in poly[1:]:
            pts_hole = np.array([[to_px(lon, lat)[0] * s, to_px(lon, lat)[1] * s] for lon, lat in hole], dtype=np.int32)
            cv2.fillPoly(mask_hr, [pts_hole], 0)

    base_hr = np.zeros((H * s, W * s, 3), dtype=np.uint8)
    base_hr[:] = BG_BGR
    base_hr[mask_hr > 127] = LAND_BGR
    for pts in rings_hr:
        cv2.polylines(base_hr, [pts], True, BORDER_BGR, thickness=3, lineType=cv2.LINE_AA)
    base = cv2.resize(base_hr, (W, H), interpolation=cv2.INTER_AREA).astype(np.float32)
    mask = cv2.resize(mask_hr, (W, H), interpolation=cv2.INTER_AREA) > 127
    return base, mask, to_px


def _draw_glow_dot(canvas: np.ndarray, x: float, y: float, r: float, color: Tuple[int, int, int], alpha: float, glow_mul: float = 1.0) -> None:
    import cv2

    if alpha <= 0.005:
        return
    a = min(1.0, alpha)
    gr = int(max(4, round(r * 2.8 * glow_mul)))
    x0, y0 = max(0, int(x - gr)), max(0, int(y - gr))
    x1, y1 = min(W, int(x + gr + 1)), min(H, int(y + gr + 1))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    dd = np.sqrt((xx - x) ** 2 + (yy - y) ** 2)
    sigma = max(1.2, r * 1.15 * glow_mul)
    halo = np.exp(-(dd ** 2) / (2.0 * sigma * sigma)) * 0.42 * a
    for c in range(3):
        canvas[y0:y1, x0:x1, c] = np.clip(canvas[y0:y1, x0:x1, c] + color[c] * halo, 0, 255)
    roi_ov = canvas[y0:y1, x0:x1].copy()
    cv2.circle(
        roi_ov,
        (int(round((x - x0) * 16)), int(round((y - y0) * 16))),
        int(round(r * 16)),
        color,
        -1,
        cv2.LINE_AA,
        shift=4,
    )
    canvas[y0:y1, x0:x1] = canvas[y0:y1, x0:x1] * (1.0 - a) + roi_ov * a


def _draw_origin_pulse(canvas: np.ndarray, ox: float, oy: float, t: float, delay: float = 0.0) -> None:
    import cv2

    tt = t - delay
    if tt < 0.0:
        return
    fade_in = min(1.0, max(0.0, tt / 0.18))
    if 0.15 <= tt <= 0.85:
        u = (tt - 0.15) / 0.70
        ease = 1.0 - (1.0 - u) ** 3
        rad = 11.0 + 48.0 * ease
        ring_a = (1.0 - u) ** 1.6 * 0.85
        ov = canvas.copy()
        cv2.circle(ov, (int(round(ox)), int(round(oy))), int(round(rad)), GOLD_HI_BGR, 2, cv2.LINE_AA)
        canvas[:] = canvas * (1.0 - ring_a) + ov * ring_a
    pulse_s = 1.0 + 0.28 * math.exp(-((tt - 0.30) / 0.13) ** 2)
    _draw_glow_dot(canvas, ox, oy, 9.5 * pulse_s, GOLD_BGR, fade_in, glow_mul=1.55)
    _draw_glow_dot(canvas, ox, oy, 4.8 * pulse_s, GOLD_HI_BGR, fade_in, glow_mul=0.8)


def _overlay_map_chrome(frame_bgr: np.ndarray, title: str, source: str, t: float, ts: float, labels: List[Tuple[float, float, str, float]]):
    f_title = _load_font("Inter-SemiBold.otf", 44)
    f_src = _load_font("Inter-Medium.otf", 24)
    f_lbl = _load_font("Inter-SemiBold.otf", 24)

    rgb = frame_bgr[:, :, ::-1]
    img = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8), mode="RGB").convert("RGBA")
    draw = ImageDraw.Draw(img, "RGBA")

    if title:
        _draw_centered_text(draw, title, f_title, W / 2, 74, IVORY, smoothstep(seg(t, 0.10 * ts, 0.48 * ts)))
    for lx, ly, ltxt, la in labels:
        if ltxt and la > 0.01:
            _draw_left_text(draw, ltxt, f_lbl, lx + 18, ly - 18, IVORY, la)
    if source:
        _draw_centered_text(draw, source, f_src, W / 2, 1020, MUTED, smoothstep(seg(t, 2.55 * ts, 3.05 * ts)))
    return np.array(img.convert("RGB"))[:, :, ::-1]


def _render_map_spread(spec: Dict[str, Any], out_path: Path) -> None:
    import cv2

    region = str(spec.get("region") or "Germany").strip()
    origins_raw = spec.get("origins")
    if not isinstance(origins_raw, list) or not origins_raw:
        raise ClipSpecError("Template 'map_spread' requires non-empty 'origins' list of {lon, lat, label_de}.")
    dot_count = int(spec.get("dot_count", 740))
    seed = int(spec.get("seed", 17))
    title = str(spec.get("title_de") or "").strip()
    source = str(spec.get("source_de") or "").strip()

    _, n_frames, ts = _scale_duration(spec)
    base, mask, to_px = _load_country_canvas(region)
    dist_in = cv2.distanceTransform(mask.astype(np.uint8), cv2.DIST_L2, 5)
    max_din = float(dist_in.max()) if dist_in.size else 1.0

    origins = []
    origin_labels = []
    for o in origins_raw:
        ox, oy = to_px(float(o["lon"]), float(o["lat"]))
        origins.append((ox, oy))
        origin_labels.append((ox, oy, str(o.get("label_de") or "").strip()))

    rng = np.random.default_rng(seed)
    ys_in, xs_in = np.where(mask)
    n_total = len(xs_in)
    dots: List[List[float]] = []

    def add_dot(x: float, y: float, min_dist: float) -> bool:
        md2 = min_dist * min_dist
        for dx0, dy0, _, _, _ in dots:
            if (x - dx0) ** 2 + (y - dy0) ** 2 < md2:
                return False
        return True

    core_target = int(round(dot_count * 0.6))
    tries = 0
    while len(dots) < core_target and tries < 30000 and n_total > 0:
        tries += 1
        idx = rng.integers(0, n_total)
        x, y = float(xs_in[idx]), float(ys_in[idx])
        d_norm = dist_in[int(y), int(x)] / max(1e-6, max_din)
        if rng.random() > (0.28 + 0.72 * (d_norm ** 0.7)):
            continue
        if add_dot(x, y, 10.5 + (1.0 - d_norm) * 7.5):
            dots.append([x, y, float(rng.uniform(3.2, 5.2)), 0.0, float(rng.uniform(0.82, 1.0))])

    border_mask = mask & (dist_in <= max_din * 0.48)
    by_in, bx_in = np.where(border_mask)
    nb = len(by_in)
    tries = 0
    while len(dots) < dot_count and tries < 40000 and nb > 0:
        tries += 1
        idx = rng.integers(0, nb)
        x, y = float(bx_in[idx]), float(by_in[idx])
        if add_dot(x, y, 12.5):
            dots.append([x, y, float(rng.uniform(2.8, 4.6)), 0.0, float(rng.uniform(0.75, 0.98))])

    dists = [min(math.hypot(d[0] - ox, d[1] - oy) for ox, oy in origins) for d in dots]
    max_wave = max(dists) if dists else 1.0
    t_start = 0.58 * ts
    t_end = 3.35 * ts
    for d, dist in zip(dots, dists):
        frac = dist / max(1e-6, max_wave)
        jitter = float(rng.uniform(-0.06, 0.06)) * ts
        d[3] = max(t_start, min(t_end, t_start + (t_end - t_start) * (frac ** 0.92) + jitter))

    proc = _open_ffmpeg(out_path, pix_fmt="bgr24")
    assert proc.stdin is not None
    try:
        for i in range(n_frames):
            t = i / FPS
            frame = base.copy()
            for x, y, r, ta, bri in dots:
                if t < ta:
                    continue
                u = min(1.0, (t - ta) / max(0.05, 0.22 * ts))
                ease = 1.0 - (1.0 - u) ** 2.5
                col = (int(GOLD_BGR[0] * bri), int(GOLD_BGR[1] * bri), int(GOLD_BGR[2] * bri))
                _draw_glow_dot(frame, x, y, r * (0.65 + 0.35 * ease), col, ease, glow_mul=0.95)
            for ox, oy in origins:
                _draw_origin_pulse(frame, ox, oy, t)

            lbl_a = smoothstep(seg(t, 0.20 * ts, 0.55 * ts))
            out_bgr = _overlay_map_chrome(
                frame, title, source, t, ts,
                [(lx, ly, ltxt, lbl_a) for lx, ly, ltxt in origin_labels if ltxt],
            )
            proc.stdin.write(np.clip(out_bgr, 0, 255).astype(np.uint8).tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed with exit code {rc} rendering {out_path}")


def _render_territory_markers(spec: Dict[str, Any], out_path: Path) -> None:
    region = str(spec.get("region") or "Germany").strip()
    markers_raw = spec.get("markers")
    if not isinstance(markers_raw, list) or not markers_raw:
        raise ClipSpecError("Template 'territory_markers' requires non-empty 'markers' list.")
    title = str(spec.get("title_de") or "").strip()
    source = str(spec.get("source_de") or "").strip()

    _, n_frames, ts = _scale_duration(spec)
    base, _mask, to_px = _load_country_canvas(region)

    markers = []
    for idx, m in enumerate(markers_raw):
        mx, my = to_px(float(m["lon"]), float(m["lat"]))
        markers.append((mx, my, str(m.get("label_de") or "").strip(), (0.25 + idx * 0.35) * ts))

    proc = _open_ffmpeg(out_path, pix_fmt="bgr24")
    assert proc.stdin is not None
    try:
        for i in range(n_frames):
            t = i / FPS
            frame = base.copy()
            lbls = []
            for mx, my, ltxt, delay in markers:
                _draw_origin_pulse(frame, mx, my, t, delay=delay)
                lbls.append((mx, my, ltxt, smoothstep(seg(t, delay + 0.15 * ts, delay + 0.48 * ts))))
            out_bgr = _overlay_map_chrome(frame, title, source, t, ts, lbls)
            proc.stdin.write(np.clip(out_bgr, 0, 255).astype(np.uint8).tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed with exit code {rc} rendering {out_path}")


def _render_motion_clip(spec: Dict[str, Any], out_path: Path) -> None:
    import cv2

    img_raw = str(spec.get("image_path") or spec.get("source_image") or "").strip()
    if not img_raw:
        raise ClipSpecError("Template 'motion_clip' requires 'image_path' (or 'source_image').")
    img_path = Path(img_raw)
    if not img_path.exists():
        raise ClipSpecError(f"Source image not found for motion_clip: '{img_path}'")
    img = cv2.imread(str(img_path))
    if img is None:
        raise ClipSpecError(f"Failed to read source image: '{img_path}'")

    _, n_frames, _ = _scale_duration(spec)
    seed = int(spec.get("seed", 42))
    rng = np.random.default_rng(seed)

    work_w, work_h = 2240, 1260
    base = cv2.resize(img, (work_w, work_h), interpolation=cv2.INTER_LANCZOS4).astype(np.float32)

    zoom_end = float(spec.get("zoom_end", 1.045))
    focus_x = float(spec.get("focus_x", 0.50))
    focus_y = float(spec.get("focus_y", 0.50))

    proc = _open_ffmpeg(out_path, pix_fmt="bgr24")
    assert proc.stdin is not None
    try:
        for i in range(n_frames):
            t = i / FPS
            u = i / max(1, n_frames - 1)
            e = u * u * (3.0 - 2.0 * u)
            zoom = 1.00 + (zoom_end - 1.00) * e

            dx_cam = 2.4 * math.sin(2.0 * math.pi * 0.28 * t + 0.4) + 1.0 * math.sin(2.0 * math.pi * 0.63 * t)
            dy_cam = 1.8 * math.sin(2.0 * math.pi * 0.35 * t + 1.1) + 0.8 * math.cos(2.0 * math.pi * 0.52 * t)

            crop_w = work_w / zoom
            crop_h = work_h / zoom
            cx = work_w * (0.50 + (focus_x - 0.50) * e) + dx_cam
            cy = work_h * (0.50 + (focus_y - 0.50) * e) + dy_cam
            x0 = float(np.clip(cx - crop_w / 2.0, 0.0, work_w - crop_w))
            y0 = float(np.clip(cy - crop_h / 2.0, 0.0, work_h - crop_h))

            m = np.float32([
                [W / crop_w, 0.0, -x0 * (W / crop_w)],
                [0.0, H / crop_h, -y0 * (H / crop_h)],
            ])
            frame = cv2.warpAffine(base, m, (W, H), flags=cv2.INTER_CUBIC)
            grain = rng.normal(0.0, 1.25, (H, W, 1)).astype(np.float32)
            frame = np.clip(frame + grain, 0, 255).astype(np.uint8)
            proc.stdin.write(frame.tobytes())
    finally:
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed with exit code {rc} rendering {out_path}")


def render_from_spec(spec: Dict[str, Any], out_path: Path) -> None:
    if not isinstance(spec, dict):
        raise ClipSpecError("Clip spec JSON must be an object.")
    raw_tpl = str(spec.get("template") or spec.get("visual_type") or "").strip().lower()
    template = TYPE_TO_TEMPLATE.get(raw_tpl)
    if not template:
        raise ClipSpecError(
            f"Unsupported template/visual_type '{raw_tpl}'. "
            f"Expected one of: {', '.join(sorted(set(TYPE_TO_TEMPLATE.values())))}"
        )

    dispatch = {
        "datacard_bars": _render_datacard_bars,
        "chart_rows": _render_chart_rows,
        "data_card": _render_data_card,
        "map_spread": _render_map_spread,
        "territory_markers": _render_territory_markers,
        "motion_clip": _render_motion_clip,
    }
    dispatch[template](spec, out_path)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Render a parameterized 1920x1080@30fps documentary clip from JSON spec.")
    parser.add_argument("--spec", required=True, help="Path to clip_spec.json")
    parser.add_argument("--out", required=True, help="Output MP4 path")
    args = parser.parse_args(argv)

    spec_path = Path(args.spec)
    out_path = Path(args.out)
    if not spec_path.exists():
        print(f"[ERROR] Spec file not found: {spec_path}", file=sys.stderr)
        return 2

    try:
        spec = json.loads(spec_path.read_text(encoding="utf-8-sig"))
        render_from_spec(spec, out_path)
    except ClipSpecError as exc:
        print(f"[ERROR] Invalid clip spec: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"[ERROR] Clip render failed: {exc}", file=sys.stderr)
        return 1

    sz_mb = out_path.stat().st_size / (1024 * 1024)
    print(f"Rendered {out_path}: {sz_mb:.2f} MB ({W}x{H} @ {FPS}fps)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
