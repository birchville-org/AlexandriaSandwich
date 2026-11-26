#!/usr/bin/env python3
"""
AlexandriaSandwich - Verify Page Parity
Validates that each original historical page corresponds 1:1 to exactly one PDF page.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf


def extract_body_text_and_spans(
    page: Any,
    header_y_limit: float = 45.0,
    min_x: Optional[float] = None,
) -> Tuple[str, Set[str]]:
    """Extract body text and trimmed span tokens inside bounding constraints (excluding running headers)."""
    chunks: List[str] = []
    span_tokens: Set[str] = set()

    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                bbox = span.get("bbox")
                if not bbox or bbox[1] < header_y_limit:
                    continue
                if min_x is not None and bbox[0] < min_x:
                    continue
                txt = span.get("text", "")
                stripped = txt.strip()
                if stripped:
                    chunks.append(stripped)
                    span_tokens.add(stripped)

    return " ".join(chunks), span_tokens


def verify_page_parity(
    pdf_path: Path,
    pages_data: List[Dict[str, Any]],
    front_matter_pages: int = 5,
    page_num_key: str = "page_num",
    items_key: str = "sutras",
    ref_extractor: Optional[Callable[[Dict[str, Any]], str]] = None,
    header_y_limit: float = 45.0,
    ref_min_x: Optional[float] = None,
    expected_total_pages: Optional[int] = None,
    body_start_marker: Optional[str] = None,
) -> bool:
    """Verifies that all expected items per page exist in the body zone of the corresponding PDF page."""
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        print(f"Error: PDF file {pdf_path} does not exist.", file=sys.stderr)
        return False

    doc = pymupdf.open(str(pdf_path))
    total_pages = len(doc)
    print("=" * 70)
    print(f"Page Parity Check: {pdf_path.name}")
    print(f"Total PDF pages: {total_pages} | Front matter: {front_matter_pages} | Expected body pages: {len(pages_data)}")
    print("=" * 70)

    def default_ref(item: Dict[str, Any]) -> str:
        if "adhyaya" in item and "pada" in item and "sutra_num" in item:
            return f"{item['adhyaya']}, {item['pada']}, {item['sutra_num']}."
        return str(item.get("ref", ""))

    extractor = ref_extractor or default_ref
    overflows = 0

    if expected_total_pages is not None and total_pages != expected_total_pages:
        print(
            f"FAIL: Total PDF pages {total_pages} != expected {expected_total_pages}.",
            file=sys.stderr,
        )
        overflows += 1

    if body_start_marker:
        if front_matter_pages >= total_pages:
            print(
                f"FAIL: Front matter page count ({front_matter_pages}) exceeds PDF pages ({total_pages}).",
                file=sys.stderr,
            )
            overflows += 1
        else:
            start_body_text, _ = extract_body_text_and_spans(
                doc[front_matter_pages], header_y_limit=header_y_limit
            )
            if body_start_marker not in start_body_text:
                print(
                    f"FAIL: Body start marker {body_start_marker!r} not found at PDF page {front_matter_pages + 1}.",
                    file=sys.stderr,
                )
                overflows += 1

    for p_info in pages_data:
        orig_p = p_info[page_num_key]
        pdf_idx = front_matter_pages + (orig_p - 1)
        if pdf_idx >= total_pages:
            print(f"FAIL: Original page {orig_p} is beyond end of PDF ({pdf_idx} >= {total_pages})!")
            overflows += 1
            continue

        body_text, span_tokens = extract_body_text_and_spans(
            doc[pdf_idx], header_y_limit=header_y_limit, min_x=ref_min_x
        )
        missing = []
        for item in p_info.get(items_key, []):
            ref_str = extractor(item)
            if not ref_str:
                continue
            if ref_min_x is not None:
                if ref_str not in span_tokens:
                    missing.append(ref_str)
            elif ref_str not in body_text:
                missing.append(ref_str)

        if missing:
            overflows += 1
            print(f"OVERFLOW on original page {orig_p} (PDF page {pdf_idx + 1}): Missing items: {missing}")

    doc.close()

    if overflows == 0:
        print("✓ EXAKTE 1:1-SEITENPARITÄT: All historical pages match 1 PDF page with 0 overflows.")
        print("=" * 70)
        return True
    else:
        print(f"FAIL: {overflows} page(s) with overflow or boundary mismatch.")
        print("=" * 70)
        return False


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify 1:1 Page Parity for AlexandriaSandwich")
    parser.add_argument("pdf", type=Path, help="Path to compiled PDF")
    parser.add_argument("--data", type=Path, required=True, help="Path to page data JSON")
    parser.add_argument("--front-matter", type=int, default=5, help="Number of front matter pages before body page 1")
    parser.add_argument("--header-y-limit", type=float, default=45.0, help="Exclude spans with y0 < header-y-limit")
    parser.add_argument("--ref-min-x", type=float, default=None, help="Restrict reference lookup to outer margin x0 >= ref-min-x")
    parser.add_argument("--expected-total-pages", type=int, default=None, help="Expected total PDF page count")
    parser.add_argument("--body-start-marker", type=str, default=None, help="Required marker string on body start page")
    args = parser.parse_args()

    with open(args.data, encoding="utf-8") as f:
        pages_data = json.load(f)

    success = verify_page_parity(
        args.pdf,
        pages_data,
        front_matter_pages=args.front_matter,
        header_y_limit=args.header_y_limit,
        ref_min_x=args.ref_min_x,
        expected_total_pages=args.expected_total_pages,
        body_start_marker=args.body_start_marker,
    )
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
