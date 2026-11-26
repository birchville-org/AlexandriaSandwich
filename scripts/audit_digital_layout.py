#!/usr/bin/env python3
"""
AlexandriaSandwich — scripts/audit_digital_layout.py
Automated Optical & Vector Quality Auditor for Digital PDFs (Artifact 3).
Audits layout geometry, row clumping / collisions, font scaling, and page concordance.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import pymupdf
except ImportError:
    print("Error: PyMuPDF is required. Please install via: pip install pymupdf", file=sys.stderr)
    sys.exit(2)

FALLBACK_FONT_SUBSTRINGS: Tuple[str, ...] = ("LastResort", "AppleSymbols", "NotoSansSymbols2")


def _base_font_family(font_name: str) -> str:
    """Normalize subset prefix and weight/italic suffixes to base font family."""
    clean = font_name.split("+")[-1]
    return clean.split("-")[0]


def audit_pdf_layout(
    pdf_path: Path,
    reference_pdf: Optional[Path] = None,
    collision_threshold: int = 12,
    min_width_ratio: float = 0.25,
    min_font_pt: float = 5.5,
    disallowed_fonts: Sequence[str] = (),
) -> Dict[str, Any]:
    """
    Audits a digital PDF for visual layout glitches:
    - Text overlap collisions (rows collapsed on identical y-coordinate)
    - Narrow text column anomalies (e.g. single-word vertical threads)
    - Extreme font shrinkage (scale factor crushed text below readable threshold)
    - Fallback / tofu font detection (LastResort, AppleSymbols, disallowed fonts)
    - Running header style & verso/recto mirror symmetry
    - 1:1 page count concordance against reference PDF (if provided)
    """
    if not pdf_path.exists():
        raise FileNotFoundError(f"PDF not found: {pdf_path}")

    doc = pymupdf.open(pdf_path)
    total_pages = len(doc)

    ref_pages = None
    if reference_pdf and reference_pdf.exists():
        ref_doc = pymupdf.open(reference_pdf)
        ref_pages = len(ref_doc)
        ref_doc.close()

    collision_pages: List[Dict[str, Any]] = []
    narrow_pages: List[Dict[str, Any]] = []
    extreme_font_pages: List[Dict[str, Any]] = []
    fallback_font_pages: List[Dict[str, Any]] = []
    header_asymmetry_pages: List[Dict[str, Any]] = []

    even_header_families: Dict[str, int] = {}
    odd_header_families: Dict[str, int] = {}
    even_header_colors: Dict[int, int] = {}
    odd_header_colors: Dict[int, int] = {}
    fallback_targets = tuple(s.lower() for s in (*FALLBACK_FONT_SUBSTRINGS, *disallowed_fonts))

    for pno in range(total_pages):
        page = doc[pno]
        rect = page.rect
        p_num = pno + 1

        words = page.get_text("words")
        blocks = page.get_text("blocks")
        page_dict = page.get_text("dict")

        # 1. Collision Check: detect physical text overlap (clashing words on same vertical band)
        y_buckets: Dict[float, List[Any]] = {}
        for w in words:
            b_y = round(w[1] / 1.5) * 1.5
            y_buckets.setdefault(b_y, []).append(w)

        clash_pairs = 0
        clash_y = 0.0
        clash_samples: List[str] = []
        for b_y, b_words in y_buckets.items():
            if len(b_words) < 2:
                continue
            b_words.sort(key=lambda w: w[0])
            for i in range(len(b_words) - 1):
                w1 = b_words[i]
                w2 = b_words[i + 1]
                overlap = min(w1[2], w2[2]) - max(w1[0], w2[0])
                if overlap > 3.0:
                    clash_pairs += 1
                    clash_y = b_y
                    if len(clash_samples) < 4:
                        clash_samples.append(f"{w1[4]} & {w2[4]}")

        if clash_pairs >= 2:
            collision_pages.append({
                "page": p_num,
                "clash_pairs": clash_pairs,
                "y": clash_y,
                "sample": ", ".join(clash_samples),
            })

        # 2. Narrow Column Check: detect text width span < 25% of printable width
        text_blocks = [b for b in blocks if len(b[4].strip()) > 8]
        if text_blocks and len(words) >= 25:
            min_x = min(b[0] for b in text_blocks)
            max_x = max(b[2] for b in text_blocks)
            w_span = max_x - min_x
            w_ratio = w_span / rect.width if rect.width > 0 else 1.0

            if w_ratio < min_width_ratio:
                narrow_pages.append({
                    "page": p_num,
                    "width_pt": round(w_span, 1),
                    "page_width_pt": round(rect.width, 1),
                    "width_ratio_pct": round(w_ratio * 100, 1),
                    "words_count": len(words),
                })

        # Collect spans once for font shrinkage, fallback detection, and header audit
        all_spans: List[Dict[str, Any]] = []
        header_spans: List[Dict[str, Any]] = []
        seen_fallback_fonts: set[str] = set()

        for b in page_dict.get("blocks", []):
            for l in b.get("lines", []):
                for s in l.get("spans", []):
                    txt = s.get("text", "").strip()
                    if not txt:
                        continue
                    all_spans.append(s)
                    if s["bbox"][1] < 45.0:
                        header_spans.append(s)
                    font_name = s.get("font", "")
                    if any(fb in font_name.lower() for fb in fallback_targets) and font_name not in seen_fallback_fonts:
                        seen_fallback_fonts.add(font_name)
                        fallback_font_pages.append({
                            "page": p_num,
                            "font": font_name,
                            "sample": txt[:40],
                            "issue": "fallback_font_detected",
                        })

        # 3. Extreme Font Shrinkage Check: text scaled below readable threshold
        if len(words) >= 15 and all_spans:
            min_f = min(s.get("size", 10.0) for s in all_spans)
            if min_f < min_font_pt:
                extreme_font_pages.append({
                    "page": p_num,
                    "min_font_pt": round(min_f, 1),
                    "words_count": len(words),
                })

        # 4. Header Symmetry & Style Check: upright posture, verso/recto mirror, consistent family/color
        for s in header_spans:
            txt = s.get("text", "")
            flags = s.get("flags", 0)
            is_italic = bool(flags & 2)
            if is_italic and p_num % 2 == 1 and len(txt) > 3 and not txt.isdigit():
                header_asymmetry_pages.append({
                    "page": p_num,
                    "text": txt,
                    "font": s.get("font", ""),
                    "flags": flags,
                    "issue": "italic_header_detected",
                })

        if len(header_spans) >= 2:
            sorted_hdr = sorted(header_spans, key=lambda sp: sp["bbox"][0])
            left_txt = sorted_hdr[0].get("text", "").strip()
            right_txt = sorted_hdr[-1].get("text", "").strip()

            parity: Optional[int] = None
            if left_txt.isdigit() and not right_txt.isdigit():
                printed_num = int(left_txt)
                parity = printed_num % 2
                if parity == 1:
                    header_asymmetry_pages.append({
                        "page": p_num,
                        "text": f"{left_txt} | {right_txt}",
                        "issue": "verso_recto_mirror_mismatch",
                    })
            elif right_txt.isdigit() and not left_txt.isdigit():
                printed_num = int(right_txt)
                parity = printed_num % 2
                if parity == 0:
                    header_asymmetry_pages.append({
                        "page": p_num,
                        "text": f"{left_txt} | {right_txt}",
                        "issue": "verso_recto_mirror_mismatch",
                    })
            else:
                parity = p_num % 2

            fam_bucket = even_header_families if parity == 0 else odd_header_families
            col_bucket = even_header_colors if parity == 0 else odd_header_colors
            for s in header_spans:
                fam = _base_font_family(s.get("font", ""))
                if fam:
                    fam_bucket[fam] = fam_bucket.get(fam, 0) + 1
                col = int(s.get("color", 0))
                col_bucket[col] = col_bucket.get(col, 0) + 1

    if even_header_families and odd_header_families:
        top_even_fam = max(even_header_families, key=lambda k: even_header_families[k])
        top_odd_fam = max(odd_header_families, key=lambda k: odd_header_families[k])
        if top_even_fam != top_odd_fam:
            header_asymmetry_pages.append({
                "page": 0,
                "even_font": top_even_fam,
                "odd_font": top_odd_fam,
                "issue": "verso_recto_font_mismatch",
            })

    if even_header_colors and odd_header_colors:
        top_even_col = max(even_header_colors, key=lambda k: even_header_colors[k])
        top_odd_col = max(odd_header_colors, key=lambda k: odd_header_colors[k])
        if top_even_col != top_odd_col:
            header_asymmetry_pages.append({
                "page": 0,
                "even_color": hex(top_even_col),
                "odd_color": hex(top_odd_col),
                "issue": "verso_recto_color_mismatch",
            })

    doc.close()

    faulty_pages_set = (
        {p["page"] for p in collision_pages}
        | {p["page"] for p in narrow_pages}
        | {p["page"] for p in extreme_font_pages}
        | {p["page"] for p in fallback_font_pages}
        | {p["page"] for p in header_asymmetry_pages if p.get("page", 0) > 0}
    )
    clean_pages_count = total_pages - len(faulty_pages_set)
    quality_score = round(clean_pages_count / total_pages * 100, 2) if total_pages > 0 else 100.0

    concordance_ok = (ref_pages is None) or (ref_pages == total_pages)

    return {
        "pdf": str(pdf_path),
        "total_pages": total_pages,
        "reference_pages": ref_pages,
        "concordance_ok": concordance_ok,
        "clean_pages": clean_pages_count,
        "quality_score_pct": quality_score,
        "collisions_count": len(collision_pages),
        "narrow_columns_count": len(narrow_pages),
        "extreme_font_count": len(extreme_font_pages),
        "fallback_fonts_count": len(fallback_font_pages),
        "header_asymmetries_count": len(header_asymmetry_pages),
        "issues": {
            "collisions": collision_pages,
            "narrow_columns": narrow_pages,
            "extreme_font": extreme_font_pages,
            "fallback_fonts": fallback_font_pages,
            "header_asymmetries": header_asymmetry_pages,
        }
    }


def main():
    parser = argparse.ArgumentParser(description="Audit digital PDF layout for collisions, squashed columns, and font anomalies")
    parser.add_argument("--pdf", "-p", required=True, help="Path to digital PDF to audit")
    parser.add_argument("--reference", "-r", help="Path to reference aligned/facsimile PDF")
    parser.add_argument("--json", action="store_true", help="Output raw JSON metrics")
    parser.add_argument("--threshold-collision", type=int, default=12, help="Word count threshold on same Y-bucket (default: 12)")
    parser.add_argument("--disallow-font", action="append", default=[], help="Additional font family substring to flag if embedded")
    args = parser.parse_args()

    pdf_p = Path(args.pdf)
    ref_p = Path(args.reference) if args.reference else None

    result = audit_pdf_layout(
        pdf_path=pdf_p,
        reference_pdf=ref_p,
        collision_threshold=args.threshold_collision,
        disallowed_fonts=args.disallow_font,
    )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    print("=" * 68)
    print(f"📖 Layout Audit Report: {pdf_p.name}")
    print("=" * 68)
    print(f"Total Pages:      {result['total_pages']}")
    if result['reference_pages'] is not None:
        status_c = "✅ Concordant" if result['concordance_ok'] else "❌ Mismatch"
        print(f"Reference Pages:  {result['reference_pages']} ({status_c})")
    print(f"Clean Pages:      {result['clean_pages']} / {result['total_pages']} ({result['quality_score_pct']} %)")
    print(f"Collisions:       {result['collisions_count']} pages")
    print(f"Narrow Columns:   {result['narrow_columns_count']} pages")
    print(f"Extreme Scaling:  {result['extreme_font_count']} pages")
    print(f"Fallback Fonts:   {result['fallback_fonts_count']} hits")
    print(f"Header Issues:    {result['header_asymmetries_count']} hits")
    print("-" * 68)

    issues = result["issues"]
    if issues["collisions"]:
        print("\n⚠️ Row Collisions (Overlapping Text):")
        for item in issues["collisions"][:10]:
            print(f"  • Page {item['page']:3d}: {item['clash_pairs']} clashing pairs at y={item['y']} pt ({item['sample']})")
        if len(issues["collisions"]) > 10:
            print(f"  ... and {len(issues['collisions']) - 10} more pages.")

    if issues["narrow_columns"]:
        print("\n⚠️ Narrow Text Columns (< 25 % Width):")
        for item in issues["narrow_columns"][:10]:
            print(f"  • Page {item['page']:3d}: span {item['width_pt']} pt ({item['width_ratio_pct']} % of page, {item['words_count']} words)")
        if len(issues["narrow_columns"]) > 10:
            print(f"  ... and {len(issues['narrow_columns']) - 10} more pages.")

    if issues["extreme_font"]:
        print("\n⚠️ Extreme Font Shrinkage (< 5.5 pt):")
        for item in issues["extreme_font"][:10]:
            print(f"  • Page {item['page']:3d}: min font {item['min_font_pt']} pt")
        if len(issues["extreme_font"]) > 10:
            print(f"  ... and {len(issues['extreme_font']) - 10} more pages.")

    if issues["fallback_fonts"]:
        print("\n⚠️ Fallback / Tofu Fonts Detected:")
        for item in issues["fallback_fonts"][:10]:
            print(f"  • Page {item['page']:3d}: {item['font']} ({item['sample']})")
        if len(issues["fallback_fonts"]) > 10:
            print(f"  ... and {len(issues['fallback_fonts']) - 10} more entries.")

    if issues["header_asymmetries"]:
        print("\n⚠️ Header Style / Symmetry Issues:")
        for item in issues["header_asymmetries"][:10]:
            print(f"  • Page {item['page']:3d}: {item['issue']} ({item.get('text', item)})")
        if len(issues["header_asymmetries"]) > 10:
            print(f"  ... and {len(issues['header_asymmetries']) - 10} more entries.")

    if not any(issues.values()):
        print("\n✓ All pages verified with 0 layout, fallback-font, or header issues.")
    print("=" * 68)
