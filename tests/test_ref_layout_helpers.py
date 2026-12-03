"""Unit tests for scripts/ref_layout_helpers.py."""
from __future__ import annotations

import sys
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from ref_layout_helpers import (  # noqa: E402
    detect_ref_two_col_page,
    get_ref_block_alignment,
    get_ref_block_left_indent_pt,
    get_ref_heading_below_gap_pt,
    get_ref_page_top_offset,
    split_blocks_two_col_from_ref,
)


def _make_single_col_doc() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=450, height=700)
    page.insert_text((170, 110), "Centered Heading", fontsize=14)
    page.insert_text((60, 145), "Flush left first body line with enough words to define the right margin", fontsize=11)
    page.insert_text((90, 165), "Indented line starting at offset x position near the right margin", fontsize=11)
    page.insert_text((60, 185), "Closing flush left line extending to the right margin as well here", fontsize=11)
    return doc


def _make_two_col_doc() -> pymupdf.Document:
    doc = pymupdf.open()
    page = doc.new_page(width=500, height=700)
    for row in range(12):
        y = 90 + row * 24
        page.insert_text((50, y), f"Left col line {row} sample words", fontsize=10)
        page.insert_text((275, y), f"Right col line {row} sample words", fontsize=10)
    return doc


def test_top_offset_and_heading_gap() -> None:
    with _make_single_col_doc() as doc:
        page = doc[0]
        top_off = get_ref_page_top_offset(page, top_safe=63.0)
        assert 30.0 <= top_off <= 45.0
        gap = get_ref_heading_below_gap_pt("Centered Heading", page)
        assert 15.0 <= gap <= 30.0
    assert get_ref_page_top_offset(None, 63.0) == 0.0
    assert get_ref_heading_below_gap_pt("Missing", None) == 0.0


def test_alignment_and_left_indent() -> None:
    with _make_single_col_doc() as doc:
        page = doc[0]
        assert get_ref_block_alignment("Centered Heading", page) == "center"
        assert get_ref_block_alignment("Flush left first body line", page) == "flush"
        assert get_ref_block_alignment("Indented line starting", page) == "indent"
        indent = get_ref_block_left_indent_pt("Indented line starting", page)
        assert 28.0 <= indent <= 32.0
        assert get_ref_block_left_indent_pt("Flush left first body line", page) == 0.0


def test_two_col_detection_and_split() -> None:
    with _make_two_col_doc() as doc:
        info = detect_ref_two_col_page(doc[0])
        assert info is not None
        assert 180 <= info["gutter_x"] <= 280
        assert info["right_words"]
        blocks = [
            {"type": "h1", "text": "Title"},
            {"type": "p", "text": "Left col line 0 sample"},
            {"type": "p", "text": "Left col line 1 sample"},
            {"type": "p", "text": "Right col line 0 sample"},
            {"type": "p", "text": "Right col line 1 sample"},
        ]
        span, col1, col2 = split_blocks_two_col_from_ref(blocks, info)
        assert len(span) == 1
        assert [b["text"] for b in col1] == ["Left col line 0 sample", "Left col line 1 sample"]
        assert [b["text"] for b in col2] == ["Right col line 0 sample", "Right col line 1 sample"]

    with _make_single_col_doc() as single_doc:
        assert detect_ref_two_col_page(single_doc[0]) is None
