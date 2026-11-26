#!/usr/bin/env python3
"""
AlexandriaSandwich - Quality Check
Compute Tesseract OCR confidence and gate the hybrid quality loop.

Default threshold: 85 (per .gsd/SPEC.md).
Exit codes:
  0 = pass (score >= threshold)
  1 = fail / low confidence (trigger Mistral / HITL)
  2 = usage / input / dependency error
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

DEFAULT_THRESHOLD = 85.0
TITLE_CONF_RE = re.compile(r"\bx_wconf\s+(-?\d+(?:\.\d+)?)")


def die(msg: str, code: int = 2) -> None:
    print(f"Error: {msg}", file=sys.stderr)
    raise SystemExit(code)


def parse_tsv_confidences(text: str) -> List[float]:
    """Parse Tesseract TSV output; conf is last column, -1 means non-word/separator."""
    confs: List[float] = []
    lines = text.splitlines()
    if not lines:
        return confs
    # Skip header if present
    start = 1 if lines[0].lower().startswith("level\t") or "conf" in lines[0].lower().split("\t") else 0
    for line in lines[start:]:
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) < 12:
            continue
        try:
            conf = float(parts[10] if len(parts) == 12 else parts[-2])
        except ValueError:
            # classic TSV: level page_num block_num par_num line_num word_num left top width height conf text
            try:
                conf = float(parts[10])
            except (ValueError, IndexError):
                continue
        text_val = parts[-1].strip() if parts else ""
        # Drop separators and empty tokens
        if conf < 0 or not text_val:
            continue
        confs.append(conf)
    return confs


def parse_hocr_confidences(text: str) -> List[float]:
    """Extract x_wconf values from hOCR title attributes."""
    confs: List[float] = []
    # Robust to namespaces
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        # fallback: regex over raw text
        return [float(m.group(1)) for m in TITLE_CONF_RE.finditer(text)]

    for el in root.iter():
        title = el.attrib.get("title") or ""
        cls = el.attrib.get("class") or ""
        if "ocrx_word" not in cls and "ocr_word" not in cls and "x_wconf" not in title:
            # still allow any title with x_wconf
            if "x_wconf" not in title:
                continue
        m = TITLE_CONF_RE.search(title)
        if not m:
            continue
        conf = float(m.group(1))
        word = (el.text or "").strip()
        if conf < 0:
            continue
        # keep word conf even if text empty (some engines still score boxes)
        confs.append(conf)
    if confs:
        return confs
    return [float(m.group(1)) for m in TITLE_CONF_RE.finditer(text)]


def mean(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    return sum(values) / len(values)


def run_tesseract(
    image: Path,
    lang: str,
    psm: Optional[int],
    out_base: Path,
) -> Tuple[str, str]:
    """Run tesseract producing .tsv and .hocr next to out_base."""
    bin_path = shutil.which("tesseract")
    if not bin_path:
        die("tesseract not found on PATH")

    cmd = [bin_path, str(image), str(out_base), "-l", lang]
    if psm is not None:
        cmd.extend(["--psm", str(psm)])
    # TSV + hOCR
    cmd.extend(["tsv", "hocr"])
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
        )
    except OSError as exc:
        die(f"failed to execute tesseract: {exc}")

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()
        die(f"tesseract failed ({proc.returncode}): {err}")

    tsv_path = Path(str(out_base) + ".tsv")
    hocr_path = Path(str(out_base) + ".hocr")
    # some builds use .html for hocr
    if not hocr_path.exists():
        alt = Path(str(out_base) + ".html")
        if alt.exists():
            hocr_path = alt
    tsv = tsv_path.read_text(encoding="utf-8", errors="replace") if tsv_path.exists() else ""
    hocr = hocr_path.read_text(encoding="utf-8", errors="replace") if hocr_path.exists() else ""
    if not tsv and not hocr:
        die("tesseract produced neither TSV nor hOCR output")
    return tsv, hocr


def extract_text_from_tsv(text: str) -> str:
    """Extract plain text from Tesseract TSV output."""
    words: List[str] = []
    lines = text.splitlines()
    start = 1 if lines and (lines[0].lower().startswith("level\t") or "conf" in lines[0].lower().split("\t")) else 0
    for line in lines[start:]:
        parts = line.split("\t")
        if len(parts) >= 12:
            w = parts[-1].strip()
            if w:
                words.append(w)
    return " ".join(words)


def extract_text_from_hocr(text: str) -> str:
    """Extract plain text words from hOCR XML/HTML."""
    try:
        root = ET.fromstring(text)
        words: List[str] = []
        for el in root.iter():
            cls = el.attrib.get("class") or ""
            if "ocrx_word" in cls or "ocr_word" in cls:
                w = (el.text or "").strip()
                if w:
                    words.append(w)
        if words:
            return " ".join(words)
    except Exception:
        pass
    return re.sub(r"<[^>]+>", " ", text)


def audit_unicode_scripts(
    text: str,
    allowed_langs: str = "deu+eng",
) -> Tuple[bool, List[Dict[str, Any]]]:
    """
    Audit text using a positive Unicode category (L*, M*, N*) script whitelist derived from allowed_langs.
    Permitted by default: Latin (incl. IAST), Combining/Modifier marks, and standard numerals.
    Extends letter/mark and numeral prefixes based on language codes in allowed_langs.
    """
    lang_set = set(re.split(r"[+_, -]+", allowed_langs.lower()))

    letter_prefixes: List[str] = ["LATIN", "COMBINING", "MODIFIER"]
    number_prefixes: List[str] = ["DIGIT", "SUPERSCRIPT", "SUBSCRIPT", "VULGAR", "ROMAN"]

    if lang_set.intersection({"san", "hin", "mar", "nep", "sanskrit", "hindi"}):
        letter_prefixes.extend(["DEVANAGARI", "VEDIC"])
        number_prefixes.append("DEVANAGARI")
    if lang_set.intersection({"grc", "ell", "gre", "greek"}):
        letter_prefixes.extend(["GREEK", "COPTIC"])
    if lang_set.intersection({"heb", "hebrew"}):
        letter_prefixes.append("HEBREW")
    if lang_set.intersection({"ara", "arabic", "fas", "urd"}):
        letter_prefixes.append("ARABIC")
        number_prefixes.extend(["ARABIC", "EXTENDED ARABIC"])
    if lang_set.intersection({"rus", "ukr", "bel", "bul", "srp", "cyr", "cyrillic"}):
        letter_prefixes.append("CYRILLIC")
    if lang_set.intersection({"chi", "chi_sim", "chi_tra", "zho", "jpn", "kor", "cjk"}):
        letter_prefixes.extend([
            "CJK", "HIRAGANA", "KATAKANA", "HANGUL",
            "BOPOMOFO", "IDEOGRAPHIC", "HALFWIDTH", "FULLWIDTH",
        ])
        number_prefixes.extend(["CJK", "IDEOGRAPHIC", "FULLWIDTH"])
    if lang_set.intersection({"tel", "telugu"}):
        letter_prefixes.append("TELUGU")
        number_prefixes.append("TELUGU")
    if lang_set.intersection({"tam", "tamil"}):
        letter_prefixes.append("TAMIL")
        number_prefixes.append("TAMIL")
    if lang_set.intersection({"ben", "bengali"}):
        letter_prefixes.append("BENGALI")
        number_prefixes.append("BENGALI")
    if lang_set.intersection({"mal", "malayalam"}):
        letter_prefixes.append("MALAYALAM")
        number_prefixes.append("MALAYALAM")
    if lang_set.intersection({"kan", "kannada"}):
        letter_prefixes.append("KANNADA")
        number_prefixes.append("KANNADA")
    if lang_set.intersection({"tib", "bod", "tibetan"}):
        letter_prefixes.append("TIBETAN")
        number_prefixes.append("TIBETAN")

    letter_tuple = tuple(letter_prefixes)
    number_tuple = tuple(number_prefixes)

    violations: Dict[str, Dict[str, Any]] = {}
    for ch in text:
        cat = unicodedata.category(ch)
        if not cat or cat[0] not in ("L", "M", "N"):
            continue
        name = unicodedata.name(ch, f"UNNAMED_{ord(ch):04X}")
        allowed = (
            name.startswith(letter_tuple)
            if cat[0] in ("L", "M")
            else name.startswith(number_tuple)
        )
        if not allowed:
            script_key = "CJK" if name.startswith("CJK") else name.split()[0]
            if script_key not in violations:
                violations[script_key] = {"script": script_key, "count": 0, "sample_chars": []}
            violations[script_key]["count"] += 1
            if ch not in violations[script_key]["sample_chars"]:
                violations[script_key]["sample_chars"].append(ch)

    is_clean = len(violations) == 0
    return is_clean, list(violations.values())


def audit_placeholders_and_corruption(text: str) -> Tuple[bool, List[str]]:
    """
    Detect forbidden placeholder tokens ([OCR], [Sanskrit], ???, TODO, FIXME)
    and orphan punctuation anomalies (e.g. ' , ' or ', , ') caused by silent letter deletion.
    """
    violations: List[str] = []
    placeholder_re = re.compile(r"\[(Sanskrit|OCR|TODO|FIXME)\]|\?\?\?", re.IGNORECASE)
    m_placeholders = placeholder_re.findall(text)
    if m_placeholders:
        violations.extend([f"placeholder:{p}" for p in sorted(set(m_placeholders))])

    orphan_re = re.compile(r"\s+,\s+|, ,|\(\s*,|[a-zA-ZäöüÄÖÜß]\s{2,},")
    m_orphans = orphan_re.findall(text)
    if m_orphans:
        violations.extend([f"orphan_punctuation:{o.strip()}" for o in sorted(set(m_orphans))])

    return len(violations) == 0, violations


def collect_from_file(path: Path) -> Tuple[List[float], str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    suffix = path.suffix.lower()
    raw_text = ""
    if suffix == ".tsv":
        raw_text = extract_text_from_tsv(text)
        return parse_tsv_confidences(text), raw_text
    if suffix in {".hocr", ".html", ".xml"}:
        raw_text = extract_text_from_hocr(text)
        return parse_hocr_confidences(text), raw_text
    # sniff
    if "ocrx_word" in text or "x_wconf" in text or "<html" in text.lower():
        raw_text = extract_text_from_hocr(text)
        return parse_hocr_confidences(text), raw_text
    if "\t" in text and "conf" in text.splitlines()[0].lower():
        raw_text = extract_text_from_tsv(text)
        return parse_tsv_confidences(text), raw_text
    # default try both
    confs = parse_tsv_confidences(text)
    raw_text = extract_text_from_tsv(text) if confs else extract_text_from_hocr(text)
    return (confs or parse_hocr_confidences(text)), raw_text


def build_result(
    confs: List[float],
    threshold: float,
    source: str,
    lang: Optional[str] = None,
    script_violations: Optional[List[Dict[str, Any]]] = None,
    corruption_violations: Optional[List[str]] = None,
) -> dict:
    avg = mean(confs)
    count = len(confs)
    script_violations = script_violations or []
    corruption_violations = corruption_violations or []

    passed_conf = avg is not None and round(avg, 3) >= threshold
    passed_scripts = len(script_violations) == 0
    passed_corruption = len(corruption_violations) == 0

    passed = passed_conf and passed_scripts and passed_corruption

    if avg is None:
        score = 0.0
        note = "no_word_confidences"
    elif not passed_scripts:
        score = round(avg, 3)
        note = f"foreign_scripts_detected: {[v['script'] for v in script_violations]}"
    elif not passed_corruption:
        score = round(avg, 3)
        note = f"corruption_detected: {corruption_violations}"
    elif not passed_conf:
        score = round(avg, 3)
        note = "low_confidence"
    else:
        score = round(avg, 3)
        note = "ok"

    low = sorted(confs)[:5] if confs else []
    return {
        "source": source,
        "lang": lang,
        "word_count": count,
        "mean_confidence": score,
        "min_confidence": round(min(confs), 3) if confs else None,
        "max_confidence": round(max(confs), 3) if confs else None,
        "threshold": threshold,
        "passed": passed,
        "passed_confidence": passed_conf,
        "passed_scripts": passed_scripts,
        "passed_corruption": passed_corruption,
        "script_violations": script_violations,
        "corruption_violations": corruption_violations,
        "decision": "pass" if passed else "fallback",
        "low_samples": [round(x, 3) for x in low],
        "note": note,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="AlexandriaSandwich Tesseract quality/confidence gate and integrity auditor"
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("-i", "--image", type=Path, help="Image to OCR with Tesseract")
    src.add_argument("-f", "--file", type=Path, help="Existing Tesseract TSV or hOCR file")
    parser.add_argument(
        "-t",
        "--threshold",
        type=float,
        default=float(os.environ.get("OCR_CONFIDENCE_THRESHOLD", DEFAULT_THRESHOLD)),
        help=f"Pass threshold (default {DEFAULT_THRESHOLD} or $OCR_CONFIDENCE_THRESHOLD)",
    )
    parser.add_argument(
        "-l",
        "--lang",
        default=os.environ.get("OCR_LANG", "deu+eng"),
        help="Tesseract languages (default deu+eng or $OCR_LANG)",
    )
    parser.add_argument("--psm", type=int, default=None, help="Tesseract page segmentation mode")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON on stdout",
    )
    parser.add_argument(
        "--keep-ocr",
        type=Path,
        default=None,
        help="Optional directory to keep generated .tsv/.hocr when using --image",
    )
    parser.add_argument(
        "--no-script-check",
        action="store_true",
        help="Disable Unicode script whitelist auditing",
    )
    parser.add_argument(
        "--no-corruption-check",
        action="store_true",
        help="Disable placeholder and orphan punctuation auditing",
    )
    parser.add_argument(
        "--quarantine",
        type=Path,
        default=None,
        help="Append failed validation events to quarantine JSON file",
    )
    args = parser.parse_args(argv)

    if args.threshold < 0 or args.threshold > 100:
        die("threshold must be between 0 and 100")

    confs: List[float] = []
    raw_text = ""
    source = ""

    if args.file:
        if not args.file.is_file():
            die(f"file not found: {args.file}")
        confs, raw_text = collect_from_file(args.file)
        source = str(args.file)
    else:
        image = args.image
        if image is None or not image.is_file():
            die(f"image not found: {image}")
        if args.keep_ocr:
            args.keep_ocr.mkdir(parents=True, exist_ok=True)
            out_base = args.keep_ocr / image.stem
            tsv, hocr = run_tesseract(image, args.lang, args.psm, out_base)
        else:
            with tempfile.TemporaryDirectory(prefix="as-qc-") as tmp:
                out_base = Path(tmp) / image.stem
                tsv, hocr = run_tesseract(image, args.lang, args.psm, out_base)
        confs = parse_tsv_confidences(tsv)
        raw_text = extract_text_from_tsv(tsv)
        if not confs:
            confs = parse_hocr_confidences(hocr)
            raw_text = extract_text_from_hocr(hocr)
        source = str(image)

    script_violations: List[Dict[str, Any]] = []
    if not args.no_script_check and raw_text:
        _, script_violations = audit_unicode_scripts(raw_text, args.lang)

    corruption_violations: List[str] = []
    if not args.no_corruption_check and raw_text:
        _, corruption_violations = audit_placeholders_and_corruption(raw_text)

    result = build_result(
        confs,
        args.threshold,
        source=source,
        lang=args.lang,
        script_violations=script_violations,
        corruption_violations=corruption_violations,
    )

    if args.quarantine and not result["passed"]:
        try:
            q_path = args.quarantine
            q_events = []
            if q_path.exists():
                try:
                    q_events = json.loads(q_path.read_text(encoding="utf-8"))
                    if not isinstance(q_events, list):
                        q_events = [q_events]
                except Exception:
                    q_events = []
            q_events.append({
                "source": source,
                "lang": args.lang,
                "note": result["note"],
                "script_violations": script_violations,
                "corruption_violations": corruption_violations,
                "mean_confidence": result["mean_confidence"],
            })
            q_path.parent.mkdir(parents=True, exist_ok=True)
            q_path.write_text(json.dumps(q_events, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            print(f"Warning: failed to write quarantine log: {e}", file=sys.stderr)

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        status = "PASS" if result["passed"] else "FALLBACK"
        print(f"[{status}] mean_confidence={result['mean_confidence']} "
              f"threshold={result['threshold']} words={result['word_count']} "
              f"source={result['source']}")
        if result["note"] != "ok":
            print(f"note: {result['note']}")

    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
