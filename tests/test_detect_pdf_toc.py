"""Unit tests for PDF TOC & outline auto-detection (scripts/detect_pdf_toc.py)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import pymupdf

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.detect_pdf_toc import (
    detect_pdf_toc_structure,
    format_toc_entries,
    normalize_toc_hierarchy,
)


def _new_doc_with_pages(n: int) -> pymupdf.Document:
    doc = pymupdf.open()
    for _ in range(n):
        doc.new_page(width=450, height=680)
    return doc


class TestNormalizeTocHierarchy(unittest.TestCase):
    def test_fixes_initial_level_and_jumps(self):
        raw = [
            [2, "Introduction", 1],
            [5, "Deep Section", 3],
            [2, "Chapter One", 5],
            [1, "Appendix", 10],
        ]
        norm = normalize_toc_hierarchy(raw)
        self.assertEqual(
            norm,
            [
                [1, "Introduction", 1],
                [2, "Deep Section", 3],
                [2, "Chapter One", 5],
                [1, "Appendix", 10],
            ],
        )

    def test_format_toc_entries(self):
        entries = [[1, "Vorwort", 1], [2, "Abschnitt A", 4], [3, "Detail", 7]]
        formatted = format_toc_entries(entries)
        self.assertEqual(
            formatted,
            "Vorwort ... 1\n  Abschnitt A ... 4\n    Detail ... 7",
        )


class TestDetectPdfTocStructure(unittest.TestCase):
    def test_existing_bookmarks_preferred(self):
        doc = _new_doc_with_pages(6)
        doc[0].insert_text((60, 100), "Body text here to ensure text layer exists.", fontsize=10)
        doc.set_toc([[1, "Teil I", 1], [2, "Unterpunkt", 3], [1, "Teil II", 5]])

        entries, src = detect_pdf_toc_structure(doc)
        doc.close()
        self.assertEqual(src, "existing_bookmarks")
        self.assertEqual(entries, [[1, "Teil I", 1], [2, "Unterpunkt", 3], [1, "Teil II", 5]])

    def test_printed_toc_with_offset_and_indentation(self):
        # Simulate 2 front pages, page 3 is printed TOC, body starts at PDF page 5 (printed page 1 => offset +4)
        doc = _new_doc_with_pages(15)
        toc_p = doc[2]
        toc_p.insert_text((180, 90), "Inhalt", fontsize=14)
        toc_p.insert_text((50, 130), "Schriftlehre ........................... 1", fontsize=10)
        toc_p.insert_text((66, 150), "Aussprache ........................... 2", fontsize=10)
        toc_p.insert_text((82, 170), "Vokale ............................... 3", fontsize=10)
        toc_p.insert_text((50, 190), "Lautlehre .............................. 5", fontsize=10)

        # Target page 5 (PDF 1-based page 5 == printed page 1 => offset = 4)
        doc[4].insert_text((180, 80), "Schriftlehre", fontsize=14)
        doc[4].insert_text((50, 110), "Dies ist der Beginn der Schriftlehre.", fontsize=10)

        entries, src = detect_pdf_toc_structure(doc)
        doc.close()
        self.assertEqual(src, "printed_toc")
        self.assertEqual(
            entries,
            [
                [1, "Schriftlehre", 5],
                [2, "Aussprache", 6],
                [3, "Vokale", 7],
                [1, "Lautlehre", 9],
            ],
        )

    def test_typographic_headings_excludes_running_headers(self):
        doc = _new_doc_with_pages(6)
        # Running header repeated on 4 pages inside y0 < 60pt
        for i in range(6):
            doc[i].insert_text((180, 32), "Handbuch der Grammatik", fontsize=10)
            doc[i].insert_text(
                (50, 220),
                "Dies ist ausreichend langer Fließtext in Grundschrift zur Kalibrierung des Medians.",
                fontsize=10,
            )

        doc[0].insert_text((50, 90), "1. Einleitung", fontsize=16)
        doc[1].insert_text((50, 120), "1.1 Quellenlage", fontsize=13)
        doc[3].insert_text((50, 90), "2. Morphologie", fontsize=16)
        doc[5].insert_text((50, 100), "Anhang", fontsize=16)

        entries, src = detect_pdf_toc_structure(doc)
        doc.close()
        self.assertEqual(src, "headings")
        titles = [e[1] for e in entries]
        self.assertNotIn("Handbuch der Grammatik", titles)
        self.assertEqual(
            entries,
            [
                [1, "1. Einleitung", 1],
                [2, "1.1 Quellenlage", 2],
                [1, "2. Morphologie", 4],
                [1, "Anhang", 6],
            ],
        )

    def test_no_text_layer(self):
        doc = _new_doc_with_pages(3)
        entries, src = detect_pdf_toc_structure(doc)
        doc.close()
        self.assertEqual(src, "no_text_layer")
        self.assertEqual(entries, [])

    def test_smoke_real_stenzler_pdf_if_present(self):
        stenzler_pdf = REPO_ROOT / "data" / "output" / "stenzler" / "stenzler.digital.pdf"
        if not stenzler_pdf.is_file():
            self.skipTest("stenzler.digital.pdf not present in workspace")
        doc = pymupdf.open(str(stenzler_pdf))
        entries, src = detect_pdf_toc_structure(doc)
        doc.close()
        self.assertIn(src, {"existing_bookmarks", "printed_toc", "headings"})
        self.assertGreaterEqual(len(entries), 5)


if __name__ == "__main__":
    unittest.main()
