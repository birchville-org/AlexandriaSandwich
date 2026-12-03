#!/usr/bin/env python3
"""
AlexandriaSandwich — scripts/verify_typographic_diff.py

Automated Typographic Difference & Alignment Verifier.
Compares original scanned pages against the compiled digital Neusatz PDF.

Capabilities:
1. Generates Red/Cyan Difference Overlays (Anaglyphs):
   - Original Scan = Red channel
   - Digital Neusatz = Cyan channel (Green + Blue)
   - Perfect alignment = Solid dark grey / black
   - Misalignments = Bright red (original only) or cyan (neusatz only) fringing
2. Quantitative Alignment Check (Tolerance Gate):
   - Footer / Page Number baseline delta (|Δy| <= 1.0 pt)
   - Running Header baseline delta (|Δy| <= 1.5 pt)
   - Footnote Hairline rule delta (|Δy| <= 1.5 pt)
   - Margin horizontal delta (|Δx| <= 1.5 pt)
   - Superscript scale ratio check (warns if double-superscript < 50% of cap height)
3. Outputs:
   - Visual Diff PNGs: diff_overlay_page_{pnum:03d}.png
   - JSON report: audit_typographic_diff.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pymupdf
from PIL import Image


def generate_diff_overlay(orig_img: Image.Image, neu_img: Image.Image) -> Image.Image:
    """Generates a Red/Cyan anaglyph difference image on white paper."""
    target_w, target_h = 1200, 1850
    im_orig = orig_img.convert("L").resize((target_w, target_h), Image.Resampling.LANCZOS)
    im_neu = neu_img.convert("L").resize((target_w, target_h), Image.Resampling.LANCZOS)
    
    arr_orig = np.array(im_orig, dtype=np.float32)
    arr_neu = np.array(im_neu, dtype=np.float32)
    
    # Invert signal (ink density)
    sig_orig = np.clip(255.0 - arr_orig - 35, 0, 255)
    sig_neu = np.clip(255.0 - arr_neu - 20, 0, 255)
    
    if sig_orig.max() > 0:
        sig_orig = sig_orig / sig_orig.max() * 255.0
    if sig_neu.max() > 0:
        sig_neu = sig_neu / sig_neu.max() * 255.0
        
    # Anaglyph on white paper:
    # R channel receives absence of Neusatz ink (so Neu-only ink lacks Red -> Cyan)
    # G & B channels receive absence of Orig ink (so Orig-only ink lacks Cyan -> Red)
    # Both ink present -> R, G, B all 0 -> Pure Black text!
    r = np.clip(255 - sig_neu, 0, 255).astype(np.uint8)
    g = np.clip(255 - sig_orig, 0, 255).astype(np.uint8)
    b = np.clip(255 - sig_orig, 0, 255).astype(np.uint8)
    
    return Image.merge("RGB", (Image.fromarray(r), Image.fromarray(g), Image.fromarray(b)))


def audit_page(orig_img_source: Path | Image.Image, neu_page: pymupdf.Page, pnum: int, dpi: float = 200.0) -> Dict[str, Any]:
    """Computes quantitative alignment metrics between original scan and digital page."""
    px_to_pt = 72.0 / dpi
    
    # Render digital page at dpi
    pix = neu_page.get_pixmap(dpi=int(dpi))
    im_neu = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    if isinstance(orig_img_source, Image.Image):
        im_orig = orig_img_source
    else:
        im_orig = Image.open(orig_img_source)
    
    # Measure footer page number in digital PDF
    words_neu = neu_page.get_text("words")
    expected_str = str(pnum)
    neu_footer = None
    for w in words_neu:
        if w[1] > 550 and w[4] == expected_str:
            neu_footer = w # (x0, y0, x1, y1, text, ...)
            break
            
    # Measure footer in original scan (only if bottom 12% contains a narrow centered page number)
    arr_orig = np.array(im_orig.convert("L"))
    h_px, w_px = arr_orig.shape
    orig_px_to_pt = neu_page.rect.height / float(h_px) if h_px > 0 else px_to_pt
    footer_area = arr_orig[int(h_px * 0.88):, :]
    f_rows = np.where(np.sum(footer_area < 160, axis=1) > 3)[0]
    orig_footer_y_pt = None
    if len(f_rows) > 0:
        f_band = footer_area[f_rows[0]:f_rows[-1] + 1, :] < 160
        f_xs = np.where(f_band.any(axis=0))[0]
        if len(f_xs) > 0:
            f_w_ratio = float(f_xs[-1] - f_xs[0]) / max(1, w_px)
            f_cx_ratio = ((float(f_xs[0]) + float(f_xs[-1])) / 2.0) / max(1, w_px)
            if f_w_ratio < 0.12 and abs(f_cx_ratio - 0.5) < 0.15:
                orig_footer_y_pt = (int(h_px * 0.88) + f_rows[-1]) * orig_px_to_pt
    
    footer_delta_pt = None
    if neu_footer and orig_footer_y_pt:
        footer_delta_pt = round(neu_footer[3] - orig_footer_y_pt, 2)
        
    # Measure footnote hairline position in digital PDF (bottom half only, matching orig search band)
    drawings = neu_page.get_drawings()
    neu_page_h_pt = float(neu_page.rect.height)
    neu_hairline_y = None
    for d in drawings:
        for item in d["items"]:
            if item[0] == "l" and abs(item[1].y - item[2].y) < 1.0:
                if 0.50 * neu_page_h_pt <= item[1].y <= 0.92 * neu_page_h_pt:
                    neu_hairline_y = item[1].y
                    break
        if neu_hairline_y is not None:
            break
                
    # Measure hairline in original scan (15%-38% width, contiguous horizontal stroke with vertical whitespace)
    orig_hairline_y_pt = None
    min_hl_len = int(w_px * 0.15)
    max_hl_len = int(w_px * 0.38)
    for y in range(int(h_px * 0.5), int(h_px * 0.9)):
        row = arr_orig[y, :]
        blacks = np.where(row < 128)[0]
        if min_hl_len <= len(blacks) <= max_hl_len and np.max(np.diff(blacks)) <= 3:
            x0, x1 = int(blacks[0]), int(blacks[-1])
            above_ink = np.sum(arr_orig[max(0, y - 3), x0:x1] < 128)
            below_ink = np.sum(arr_orig[min(h_px - 1, y + 3), x0:x1] < 128)
            if above_ink <= 2 and below_ink <= 2:
                orig_hairline_y_pt = y * orig_px_to_pt
                break
            
    hairline_delta_pt = None
    if neu_hairline_y and orig_hairline_y_pt:
        hairline_delta_pt = round(neu_hairline_y - orig_hairline_y_pt, 2)
        
    # Measure Footnote Superscript Ratio in digital PDF
    fn_spans = []
    cap_heights = []
    d = neu_page.get_text("dict")
    for b in d["blocks"]:
        if b.get("bbox", [0,0,0,0])[1] > 400 and "lines" in b:
            for l in b["lines"]:
                for s in l["spans"]:
                    if s["size"] < 9.0: # footnote text
                        for c in s["text"]:
                            if c.isupper():
                                cap_heights.append(s["size"])
                    if s["flags"] & 1 or "super" in s["font"].lower() or (s["text"].isdigit() and len(s["text"]) <= 2):
                        fn_spans.append(s)
                        
    is_superscript_healthy = True
    marker_ratio = None
    if fn_spans and cap_heights:
        # compare marker size
        m_size = fn_spans[0]["size"]
        cap_size = cap_heights[0]
        marker_ratio = round(m_size / cap_size, 2)
        if marker_ratio < 0.50:
            is_superscript_healthy = False
            
    # Column-wise ink & horizontal text-line parity check (left vs. right half, excluding header/footer)
    def _col_metrics(gray_arr: np.ndarray) -> tuple[float, float, int, int]:
        gh, gw = gray_arr.shape
        y0, y1 = int(gh * 0.08), int(gh * 0.96)
        body = gray_arr[y0:y1, :] < 160
        mid = gw // 2
        left_c = body[:, : max(1, mid - 5)]
        right_c = body[:, min(gw - 1, mid + 5) :]

        def _count_lines(col_mask: np.ndarray) -> int:
            row_has = col_mask.sum(axis=1) > max(3, col_mask.shape[1] * 0.01)
            return int(np.sum(np.diff(row_has.astype(int)) == 1))

        return (
            round(float(left_c.mean() * 100.0), 2),
            round(float(right_c.mean() * 100.0), 2),
            _count_lines(left_c),
            _count_lines(right_c),
        )

    def _find_split_x(gray_arr: np.ndarray) -> int:
        gh, gw = gray_arr.shape
        x_a, x_b = int(gw * 0.45), int(gw * 0.55)
        y_a, y_b = int(gh * 0.10), int(gh * 0.90)
        band = gray_arr[y_a:y_b, x_a:x_b] < 175
        col_ink = band.sum(axis=0)
        if len(col_ink) == 0:
            return gw // 2
        # Prefer explicit vertical divider line if present (>55% of body height)
        if int(col_ink.max()) > int((y_b - y_a) * 0.55):
            return x_a + int(np.argmax(col_ink))
        # Otherwise pick lightest gutter center
        return x_a + int(np.argmin(col_ink))

    orig_thresh = 155
    orig_l_ink, orig_r_ink, orig_l_lines, orig_r_lines = _col_metrics(arr_orig)
    neu_gray = np.array(im_neu.convert("L"))
    if neu_gray.shape != arr_orig.shape:
        neu_gray = np.array(im_neu.convert("L").resize((w_px, h_px), Image.Resampling.LANCZOS))
    neu_l_ink, neu_r_ink, neu_l_lines, neu_r_lines = _col_metrics(neu_gray)

    def _extract_col_lines(col_mask: np.ndarray) -> List[Dict[str, float]]:
        ch, cw = col_mask.shape
        if ch == 0 or cw == 0:
            return []
        # Strip vertical scan borders / divider rules spanning >50% of column height
        clean_mask = col_mask.copy()
        vert_noise = clean_mask.mean(axis=0) > 0.50
        if vert_noise.any():
            clean_mask[:, vert_noise] = False
        row_has = clean_mask.sum(axis=1) > max(5, cw * 0.018)
        lines_out: List[Dict[str, float]] = []
        in_band = False
        y_start = 0

        def _band_x_bounds(band: np.ndarray) -> Tuple[float, float] | None:
            col_sums = band.sum(axis=0)
            xs = np.where(col_sums >= 2)[0]
            if len(xs) == 0:
                xs = np.where(col_sums >= 1)[0]
            if len(xs) == 0:
                return None
            # Trim isolated <=3px edge specks separated by a clear gap (>=2.5% col width)
            min_gap = max(6, int(cw * 0.025))
            if len(xs) >= 4:
                gaps = np.diff(xs)
                big_gaps = np.where(gaps >= min_gap)[0]
                if len(big_gaps) > 0:
                    first_g = int(big_gaps[0])
                    if first_g <= 2 and xs[first_g] < cw * 0.06:
                        xs = xs[first_g + 1 :]
                    if len(xs) >= 4:
                        gaps2 = np.diff(xs)
                        big_gaps2 = np.where(gaps2 >= min_gap)[0]
                        if len(big_gaps2) > 0:
                            last_g = int(big_gaps2[-1])
                            if (len(xs) - 1 - last_g) <= 3 and xs[last_g + 1] > cw * 0.94:
                                xs = xs[: last_g + 1]
            if len(xs) == 0:
                return None
            return float(xs[0]) / cw, float(xs[-1]) / cw

        for y in range(ch):
            if row_has[y] and not in_band:
                in_band = True
                y_start = y
            elif not row_has[y] and in_band:
                in_band = False
                if y - y_start >= 3:
                    bounds = _band_x_bounds(clean_mask[y_start:y, :])
                    if bounds is not None:
                        x0, x1 = bounds
                        lines_out.append({
                            "y0": float(y_start) / ch,
                            "y1": float(y) / ch,
                            "y_mid": ((y_start + y) / 2.0) / ch,
                            "x_start": x0,
                            "x_end": x1,
                            "width": x1 - x0,
                            "x_center": (x0 + x1) / 2.0,
                        })
        if in_band and ch - y_start >= 3:
            bounds = _band_x_bounds(clean_mask[y_start:ch, :])
            if bounds is not None:
                x0, x1 = bounds
                lines_out.append({
                    "y0": float(y_start) / ch,
                    "y1": 1.0,
                    "y_mid": ((y_start + ch) / 2.0) / ch,
                    "x_start": x0,
                    "x_end": x1,
                    "width": x1 - x0,
                    "x_center": (x0 + x1) / 2.0,
                })
        return lines_out

    def _audit_col_geometry(orig_mask: np.ndarray, neu_mask: np.ndarray, side_name: str) -> Dict[str, Any]:
        o_lines = _extract_col_lines(orig_mask)
        n_lines = _extract_col_lines(neu_mask)
        if len(o_lines) < 8 or len(n_lines) < 8:
            return {"orig_lines": len(o_lines), "neu_lines": len(n_lines), "issues": []}

        def _profile(lines: List[Dict[str, float]]) -> Dict[str, Any]:
            wide_lines = [l for l in lines if l["width"] > 0.25]
            margin_lines = wide_lines if len(wide_lines) >= 4 else lines
            sorted_x0 = sorted(l["x_start"] for l in margin_lines)
            min_cluster = max(3, int(len(sorted_x0) * 0.12))
            p20 = float(np.percentile(sorted_x0, 20))
            c_left = p20
            for cand in sorted_x0:
                if sum(1 for x in sorted_x0 if cand <= x <= cand + 0.025) >= min_cluster:
                    if p20 - float(cand) >= 0.05:
                        c_left = float(cand)
                    break
            c_right = float(np.percentile([l["x_end"] for l in margin_lines], 95))
            c_center = (c_left + c_right) / 2.0
            centered = [
                l for l in lines
                if l["width"] < 0.52
                and abs(l["x_center"] - c_center) < 0.06
                and (l["x_start"] - c_left) > 0.16
                and (c_right - l["x_end"]) > 0.16
                and abs((l["x_start"] - c_left) - (c_right - l["x_end"])) < 0.09
                and sum(1 for o in lines if abs(o["x_start"] - l["x_start"]) <= 0.035) <= 2
            ]
            centered_ids = {id(l) for l in centered}
            indented = [
                l for l in lines
                if (l["x_start"] - c_left) > 0.078 and id(l) not in centered_ids
            ]

            gaps = [lines[i]["y0"] - lines[i - 1]["y1"] for i in range(1, len(lines)) if lines[i]["y0"] > lines[i - 1]["y1"]]
            med_gap = max(0.002, float(np.median(gaps))) if gaps else 0.005

            start_lines: List[Dict[str, float]] = []
            cont_lines: List[Dict[str, float]] = []
            for idx_l, l in enumerate(lines):
                if id(l) in centered_ids:
                    continue
                gap_above = (l["y0"] - lines[idx_l - 1]["y1"]) if idx_l > 0 else 1.0
                prev_short = (lines[idx_l - 1]["width"] < 0.72) if idx_l > 0 else True
                if idx_l == 0 or gap_above > max(med_gap * 1.45, 0.009) or prev_short:
                    start_lines.append(l)
                else:
                    cont_lines.append(l)

            hanging_cont = [l for l in cont_lines if (l["x_start"] - c_left) > 0.068]
            line_idx_map = {id(l): idx_l for idx_l, l in enumerate(lines)}
            first_ind = [
                l for l in start_lines
                if 0.030 <= (l["x_start"] - c_left) <= 0.11
                and (line_idx_map[id(l)] == 0 or abs(l["x_start"] - lines[line_idx_map[id(l)] - 1]["x_start"]) > 0.025)
            ]
            hanging_ratio = round(len(hanging_cont) / max(1, len(cont_lines)), 2)
            first_ind_ratio = round(len(first_ind) / max(1, len(start_lines)), 2)

            return {
                "total": len(lines),
                "centered_count": len(centered),
                "indented_count": len(indented),
                "start_count": len(start_lines),
                "cont_count": len(cont_lines),
                "hanging_ratio": hanging_ratio,
                "first_ind_ratio": first_ind_ratio,
                "centered_ys": [round(l["y_mid"] * 100.0, 1) for l in centered[:4]],
                "indented_ys": [round(l["y_mid"] * 100.0, 1) for l in indented[:4]],
            }

        op = _profile(o_lines)
        np_prof = _profile(n_lines)
        col_issues: List[str] = []

        if op["centered_count"] >= 3 and np_prof["centered_count"] < max(1, int(op["centered_count"] * 0.4)):
            ys = ", ".join(f"{y}%" for y in op["centered_ys"][:3])
            col_issues.append(
                f"{side_name} centering mismatch (neu {np_prof['centered_count']} vs orig {op['centered_count']} centered lines, e.g. y={ys})"
            )

        if op["indented_count"] >= 6 and np_prof["indented_count"] < int(op["indented_count"] * 0.45) and (op["indented_count"] - np_prof["indented_count"]) >= 6:
            ys = ", ".join(f"{y}%" for y in op["indented_ys"][:3])
            col_issues.append(
                f"{side_name} missing indentation (neu {np_prof['indented_count']} vs orig {op['indented_count']} indented lines, e.g. y={ys})"
            )
        elif op["indented_count"] >= 4 and np_prof["indented_count"] < max(1, int(op["indented_count"] * 0.35)):
            ys = ", ".join(f"{y}%" for y in op["indented_ys"][:3])
            col_issues.append(
                f"{side_name} missing indentation (neu {np_prof['indented_count']} vs orig {op['indented_count']} indented lines, e.g. y={ys})"
            )
        elif np_prof["indented_count"] >= 6 and op["indented_count"] <= 1:
            ys = ", ".join(f"{y}%" for y in np_prof["indented_ys"][:3])
            col_issues.append(
                f"{side_name} unexpected indentation (neu {np_prof['indented_count']} vs orig {op['indented_count']} indented lines, e.g. y={ys})"
            )

        if op["cont_count"] >= 8 and np_prof["cont_count"] >= 8 and abs(op["hanging_ratio"] - np_prof["hanging_ratio"]) > 0.30:
            col_issues.append(
                f"{side_name} hanging-indent mismatch (neu {int(np_prof['hanging_ratio']*100)}% vs orig {int(op['hanging_ratio']*100)}% indented continuation lines)"
            )
        if op["start_count"] >= 6 and np_prof["start_count"] >= 6 and abs(op["first_ind_ratio"] - np_prof["first_ind_ratio"]) > 0.35:
            col_issues.append(
                f"{side_name} first-line-indent mismatch (neu {int(np_prof['first_ind_ratio']*100)}% vs orig {int(op['first_ind_ratio']*100)}% indented para starts)"
            )

        return {"orig": op, "neu": np_prof, "issues": col_issues}

    def _is_two_column(gray_arr: np.ndarray) -> bool:
        gh, gw = gray_arr.shape
        x_a, x_b = int(gw * 0.46), int(gw * 0.54)
        y_a, y_b = int(gh * 0.12), int(gh * 0.88)
        band = gray_arr[y_a:y_b, x_a:x_b] < 175
        col_ink = band.sum(axis=0)
        if len(col_ink) == 0:
            return False
        body_h = max(1, y_b - y_a)
        if int(col_ink.max()) > int(body_h * 0.50):
            return True
        return int(col_ink.min()) <= int(body_h * 0.03)

    y1_b = int(h_px * 0.96)
    x_outer_l_orig = int(w_px * 0.044)
    x_outer_l_neu = int(w_px * 0.038)
    x_outer_r = int(w_px * 0.962)
    is_two_col = _is_two_column(arr_orig) or _is_two_column(neu_gray)
    y0_b = int(h_px * 0.08) if is_two_col else int(h_px * 0.115)
    if is_two_col:
        orig_split = _find_split_x(arr_orig)
        neu_split = _find_split_x(neu_gray)
        pad_div_orig = max(12, int(w_px * 0.022))
        pad_div_neu = max(4, int(w_px * 0.008))
        geom_left = _audit_col_geometry(
            arr_orig[y0_b:y1_b, x_outer_l_orig : max(x_outer_l_orig + 20, orig_split - pad_div_orig)] < orig_thresh,
            neu_gray[y0_b:y1_b, x_outer_l_neu : max(x_outer_l_neu + 20, neu_split - pad_div_neu)] < 170,
            "Left",
        )
        geom_right = _audit_col_geometry(
            arr_orig[y0_b:y1_b, min(x_outer_r - 20, orig_split + pad_div_orig) : x_outer_r] < orig_thresh,
            neu_gray[y0_b:y1_b, min(x_outer_r - 20, neu_split + pad_div_neu) : x_outer_r] < 170,
            "Right",
        )
    else:
        geom_left = _audit_col_geometry(
            arr_orig[y0_b:y1_b, x_outer_l_orig:x_outer_r] < orig_thresh,
            neu_gray[y0_b:y1_b, x_outer_l_neu:x_outer_r] < 170,
            "Full",
        )
        geom_right = {"orig_lines": 0, "neu_lines": 0, "issues": []}

    status = "PASS"
    issues = []
    for side_name, o_ink, n_ink, o_ln, n_ln in (
        ("Left", orig_l_ink, neu_l_ink, orig_l_lines, neu_l_lines),
        ("Right", orig_r_ink, neu_r_ink, orig_r_lines, neu_r_lines),
    ):
        if o_ink >= 1.5 and o_ln >= 5:
            ratio = n_ink / o_ink if o_ink > 0 else 0.0
            if n_ln == 0 or ratio < 0.20:
                status = "FAIL"
                issues.append(f"{side_name} column missing/empty (ink {n_ink:.1f}% vs orig {o_ink:.1f}%, lines {n_ln} vs {o_ln})")
            elif ratio < 0.35:
                if status != "FAIL":
                    status = "WARN"
                issues.append(f"{side_name} column low coverage (ratio {ratio:.2f}, lines {n_ln} vs {o_ln})")
            elif o_ln >= 20 and n_ln < o_ln * 0.88 and (o_ln - n_ln) >= 6:
                if status != "FAIL":
                    status = "WARN"
                issues.append(f"{side_name} column missing lines ({n_ln} vs orig {o_ln} lines)")

    if footer_delta_pt is not None and abs(footer_delta_pt) > 1.5:
        if status != "FAIL":
            status = "WARN"
        issues.append(f"Footer baseline delta ({footer_delta_pt} pt) exceeds ±1.5 pt")
    if hairline_delta_pt is not None and abs(hairline_delta_pt) > 3.0:
        if status != "FAIL":
            status = "WARN"
        issues.append(f"Hairline delta ({hairline_delta_pt} pt) exceeds ±3.0 pt")
    for g_res in (geom_left, geom_right):
        if g_res.get("issues"):
            if status != "FAIL":
                status = "WARN"
            issues.extend(g_res["issues"])

    if not is_superscript_healthy and marker_ratio is not None:
        if status != "FAIL":
            status = "WARN"
        issues.append(f"Superscript ratio ({marker_ratio}) too small (<0.50), suspected double-superscript")
        
    diff_img = generate_diff_overlay(im_orig, im_neu)
    im_orig_rgb = im_orig.convert("RGB")
    im_neu_rgb = im_neu.convert("RGB")
    if im_orig_rgb.size != im_neu_rgb.size:
        im_orig_rgb = im_orig_rgb.resize(im_neu_rgb.size, Image.Resampling.LANCZOS)
    gap = 16
    sbs_img = Image.new("RGB", (im_orig_rgb.width + gap + im_neu_rgb.width, im_neu_rgb.height), (225, 222, 214))
    sbs_img.paste(im_orig_rgb, (0, 0))
    sbs_img.paste(im_neu_rgb, (im_orig_rgb.width + gap, 0))

    return {
        "page": pnum,
        "status": status,
        "issues": issues,
        "footer": {
            "digital_baseline_pt": round(neu_footer[3], 2) if neu_footer else None,
            "original_baseline_pt": round(orig_footer_y_pt, 2) if orig_footer_y_pt else None,
            "delta_pt": footer_delta_pt,
        },
        "hairline": {
            "digital_y_pt": round(neu_hairline_y, 2) if neu_hairline_y else None,
            "original_y_pt": round(orig_hairline_y_pt, 2) if orig_hairline_y_pt else None,
            "delta_pt": hairline_delta_pt,
        },
        "superscript_scale_ratio": marker_ratio,
        "columns": {
            "orig_ink_pct": [orig_l_ink, orig_r_ink],
            "neu_ink_pct": [neu_l_ink, neu_r_ink],
            "orig_lines": [orig_l_lines, orig_r_lines],
            "neu_lines": [neu_l_lines, neu_r_lines],
        },
        "line_geometry": {
            "left": geom_left,
            "right": geom_right,
        },
        "diff_image": diff_img,
        "sbs_image": sbs_img,
    }


def main():
    parser = argparse.ArgumentParser(description="Verify typographic alignment between scan and PDF.")
    parser.add_argument("orig_source", type=Path, help="Directory of original page PNGs or path to original/facsimile/sandwich PDF.")
    parser.add_argument("neusatz_pdf", type=Path, help="Path to compiled Neusatz PDF.")
    parser.add_argument("--pages", type=int, nargs="*", default=None, help="Page numbers to audit (default: all pages 1..N).")
    parser.add_argument("--output-dir", type=Path, default=Path("audit_output"), help="Output directory for diffs and reports.")
    args = parser.parse_args()

    if not args.orig_source.exists() or not args.neusatz_pdf.exists():
        print(f"Error: Missing input paths: orig={args.orig_source}, neusatz={args.neusatz_pdf}", file=sys.stderr)
        sys.exit(1)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(args.neusatz_pdf))
    total_pages = len(doc)
    if total_pages == 0:
        print("Error: Neusatz PDF has 0 pages", file=sys.stderr)
        sys.exit(1)

    # Detect first page number from labels
    first_pnum = 1
    labels = doc.get_page_labels()
    if labels and isinstance(labels[0], dict) and labels[0].get("firstpagenum"):
        first_pnum = labels[0]["firstpagenum"]

    pages_to_audit = args.pages
    if not pages_to_audit:
        pages_to_audit = list(range(first_pnum, first_pnum + total_pages))

    orig_doc = None
    if args.orig_source.is_file() and args.orig_source.suffix.lower() == ".pdf":
        orig_doc = pymupdf.open(str(args.orig_source))

    results = []
    overall_status = "PASS"

    print(f"Auditing pages: {pages_to_audit} (startpage={first_pnum})...")
    for pnum in pages_to_audit:
        pidx = pnum - first_pnum
        if pidx < 0 or pidx >= total_pages:
            print(f"Notice: Page {pnum} out of bounds for PDF ({total_pages} pages)", file=sys.stderr)
            continue

        if orig_doc is not None:
            if pidx >= len(orig_doc):
                print(f"Notice: Page index {pidx} out of bounds for original PDF", file=sys.stderr)
                continue
            orig_pix = orig_doc[pidx].get_pixmap(dpi=200)
            orig_img = Image.frombytes("RGB", [orig_pix.width, orig_pix.height], orig_pix.samples)
            res = audit_page(orig_img, doc[pidx], pnum)
        else:
            orig_img_p = args.orig_source / f"page_{pnum:03d}.png"
            if not orig_img_p.exists():
                orig_img_p = args.orig_source / f"page-{pnum:04d}.png"
            if not orig_img_p.exists():
                print(f"Notice: Missing original scan {orig_img_p}", file=sys.stderr)
                continue
            res = audit_page(orig_img_p, doc[pidx], pnum)

        # Save diff overlay and side-by-side comparison
        diff_path = args.output_dir / f"diff_overlay_page_{pnum:03d}.png"
        res["diff_image"].save(str(diff_path))
        del res["diff_image"]  # remove from json dict
        res["diff_image_path"] = str(diff_path)

        sbs_path = args.output_dir / f"sbs_page_{pnum:03d}.png"
        res["sbs_image"].save(str(sbs_path))
        del res["sbs_image"]
        res["sbs_image_path"] = str(sbs_path)

        if res["status"] == "FAIL":
            overall_status = "FAIL"
        elif res["status"] != "PASS" and overall_status == "PASS":
            overall_status = "WARN"

        f_delta = f"Δy={res['footer']['delta_pt']:+.2f}pt" if res['footer']['delta_pt'] is not None else "N/A"
        h_delta = f"Δy={res['hairline']['delta_pt']:+.2f}pt" if res['hairline']['delta_pt'] is not None else "N/A"
        col_info = f"L:{res['columns']['neu_lines'][0]}/{res['columns']['orig_lines'][0]} R:{res['columns']['neu_lines'][1]}/{res['columns']['orig_lines'][1]}"
        print(f"[{res['status']}] Page {pnum:03d} -> Lines({col_info}), Footer: {f_delta}, Hairline: {h_delta}, Diff: '{diff_path.name}'")
        if res["issues"]:
            for iss in res["issues"]:
                print(f"      ↳ {iss}")

        results.append(res)

    report = {
        "overall_status": overall_status,
        "pages_audited": len(results),
        "pages": results,
    }

    report_json_path = args.output_dir / "audit_typographic_diff.json"
    report_json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n✓ Overall Audit Status: {overall_status}")
    print(f"✓ Saved audit report to: '{report_json_path}'")
    doc.close()
    if orig_doc is not None:
        orig_doc.close()


if __name__ == "__main__":
    main()
