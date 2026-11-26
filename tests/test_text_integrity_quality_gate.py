"""
Tests for AlexandriaSandwich text integrity and quality gate extensions.
Verifies Unicode script whitelist auditing, placeholder detection,
and layout header symmetry inspection.
"""

import json
import sys
from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.quality_check import (
    audit_unicode_scripts,
    audit_placeholders_and_corruption,
    build_result,
)
from scripts.verify_page_parity import verify_page_parity
from scripts.audit_digital_layout import audit_pdf_layout
from scripts.font_preflight import find_missing_typst_fonts


def test_script_whitelist_allows_standard_latin():
    text = "Dies ist ein deutscher Text mit IAST: taparas tatkālasya."
    clean, violations = audit_unicode_scripts(text, "deu+eng")
    assert clean is True
    assert len(violations) == 0


def test_script_whitelist_allows_devanagari_for_sanskrit():
    text = "Sūtra 1.1.70: तपरस्तत्कालस्य ॥ ७० ॥"
    clean, violations = audit_unicode_scripts(text, "deu+san")
    assert clean is True
    assert len(violations) == 0


def test_script_whitelist_flags_hebrew_in_sanskrit_job():
    # Simulated Mistral OCR hallucination of Hebrew characters
    corrupted_text = "Ein Vocal mit folgendem ש bezeichnet nur den Vocal. שְׁמָה nur das kurze."
    clean, violations = audit_unicode_scripts(corrupted_text, "deu+san")
    assert clean is False
    assert any(v["script"] == "HEBREW" for v in violations)


def test_script_whitelist_flags_cjk_when_not_requested():
    text = "Text with CJK character 二 instead of equality sign."
    clean, violations = audit_unicode_scripts(text, "deu+eng")
    assert clean is False
    assert any("CJK" in v["script"] for v in violations)


def test_placeholder_detector_flags_sanskrit_tokens():
    text = "Die Regel bezeichnet [Sanskrit] und [OCR] Artefakte."
    clean, violations = audit_placeholders_and_corruption(text)
    assert clean is False
    assert "placeholder:Sanskrit" in violations
    assert "placeholder:OCR" in violations


def test_placeholder_detector_flags_orphan_punctuation():
    text = "Ein Vocal mit folgendem  bezeichnet das kurze , , nur das kurze."
    clean, violations = audit_placeholders_and_corruption(text)
    assert clean is False
    assert any("orphan_punctuation" in v for v in violations)


def test_build_result_fails_on_script_violation_even_with_high_confidence():
    confs = [99.0, 95.0, 98.0]
    script_violations = [{"script": "HEBREW", "count": 2, "sample_chars": ["ש"]}]
    res = build_result(confs, threshold=85.0, source="test.png", lang="deu+san", script_violations=script_violations)
    assert res["passed"] is False
    assert res["passed_confidence"] is True
    assert res["passed_scripts"] is False
    assert "foreign_scripts_detected" in res["note"]


def test_positive_whitelist_rejects_brahmi_and_bopomofo_in_sanskrit():
    corrupted = "An श्वगण auch 𑀘 und ㄣ oder ㄊ."
    clean, violations = audit_unicode_scripts(corrupted, "deu+san")
    assert clean is False
    scripts = {v["script"] for v in violations}
    assert "BRAHMI" in scripts
    assert "BOPOMOFO" in scripts


def test_verify_page_parity_ignores_running_header_and_inline_citations(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    pdf_path = tmp_path / "parity.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=500, height=700)
    # Running header in y < 45 contains "1, 1, 2." which must NOT mask missing body ref
    page.insert_text((60, 25), "1, 1, 2.", fontsize=10)
    # Body inline citation on left x=80 must be ignored when ref_min_x=350
    page.insert_text((80, 120), "vgl. 1, 1, 3.", fontsize=10)
    # Right-margin ref at x=410 in body area
    page.insert_text((410, 120), "1, 1, 1.", fontsize=10)
    doc.save(str(pdf_path))
    doc.close()

    # Body match fails when 1, 1, 2. only exists in running header (y < 45)
    pages_header_only = [{"page_num": 1, "sutras": [{"adhyaya": 1, "pada": 1, "sutra_num": 2}]}]
    assert verify_page_parity(pdf_path, pages_header_only, front_matter_pages=0) is False

    # Right-margin bounding ignores inline x=80 reference for 1, 1, 3.
    pages_inline_only = [{"page_num": 1, "sutras": [{"adhyaya": 1, "pada": 1, "sutra_num": 3}]}]
    assert verify_page_parity(pdf_path, pages_inline_only, front_matter_pages=0, ref_min_x=350.0) is False

    # Right-margin ref at x=410 passes
    pages_valid = [{"page_num": 1, "sutras": [{"adhyaya": 1, "pada": 1, "sutra_num": 1}]}]
    assert verify_page_parity(pdf_path, pages_valid, front_matter_pages=0, ref_min_x=350.0) is True


def test_audit_pdf_layout_detects_mirror_mismatch_and_disallowed_font(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    pdf_path = tmp_path / "headers.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=500, height=700)
    # Odd printed page number "3" placed on the left (verso position) -> mirror mismatch
    page.insert_text((40, 25), "3", fontsize=10)
    page.insert_text((390, 25), "1, 1, 5.", fontsize=10)
    page.insert_text((60, 120), "Sample body line for layout audit.", fontsize=10)
    doc.save(str(pdf_path))
    doc.close()

    report = audit_pdf_layout(pdf_path, disallowed_fonts=("Helvetica",))
    issues = report["issues"]
    assert any(it["issue"] == "verso_recto_mirror_mismatch" for it in issues["header_asymmetries"])
    assert any(it["issue"] == "fallback_font_detected" for it in issues["fallback_fonts"])


def test_find_missing_typst_fonts_detects_missing_family():
    missing = find_missing_typst_fonts(required_fonts=("NonExistentFontXYZ_12345",))
    assert missing == ["NonExistentFontXYZ_12345"]
