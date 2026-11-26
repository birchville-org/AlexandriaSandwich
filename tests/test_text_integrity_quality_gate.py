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
