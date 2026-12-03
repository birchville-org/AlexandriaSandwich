#!/usr/bin/env python3
"""
Golden Regression Suite for AlexandriaSandwich Digital Typesetting.

Verifies that changes to render_digital_pdf.py, templates/book.typ, or
verify_typographic_diff.py do not regress reference books:
1. kundalini_tattva (Golden Reference: single-column 15pt Devanagari prose + footnotes)
   - Rendered via temporary copy so data/output/kundalini_tattva stays untouched.
2. apte2 (Non-Regression Ratchet: 2-column Sanskrit/English prosody + tables + hanging indents)
   - Verifies 31/31 clean pages (0 collisions, 0 overscaled) and 31/31 PASS in verify_typographic_diff.py.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List, Tuple

import pymupdf

ROOT = Path(__file__).resolve().parent.parent


def _run(cmd: List[str], label: str) -> str:
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"[{label}] failed (rc={proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout + "\n" + proc.stderr


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _stage_temp_job(src_dir: Path, tmp_dir: Path, sw_filename: str) -> str:
    """Copy minimal inputs and symlink heavy assets into a temporary regression job dir."""
    job_name = tmp_dir.name
    shutil.copy2(src_dir / "book.json", tmp_dir / "book.json")
    for optional in ("book.md", "layout.profile.json"):
        if (src_dir / optional).exists():
            shutil.copy2(src_dir / optional, tmp_dir / optional)
    sw_src = src_dir / sw_filename
    if sw_src.exists():
        (tmp_dir / f"{job_name}.perfect_sandwich.pdf").symlink_to(sw_src)
    if (src_dir / "images").exists():
        (tmp_dir / "images").symlink_to(src_dir / "images")
    return job_name


def _parse_layout_audit(output: str) -> Tuple[int, int, int, int]:
    m = re.search(
        r"Layout Audit:\s*(\d+)/(\d+)\s*clean pages.*?(\d+)\s*collisions.*?(\d+)\s*overscaled",
        output,
    )
    if not m:
        raise RuntimeError(f"Could not parse Layout Audit line from output:\n{output}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))


def check_kundalini_reference() -> None:
    """Render kundalini_tattva into a temporary job dir and verify golden invariants."""
    ref_dir = ROOT / "data" / "output" / "kundalini_tattva"
    if not (ref_dir / "book.json").exists():
        print(f"[SKIP] kundalini_tattva: reference job directory missing ({ref_dir})")
        return

    with tempfile.TemporaryDirectory(prefix="reg_kt_", dir=ROOT / "data" / "output") as tmp_str:
        tmp_dir = Path(tmp_str)
        job_name = _stage_temp_job(ref_dir, tmp_dir, "kundalini_tattva.perfect_sandwich.pdf")

        out_pdf = tmp_dir / f"{job_name}.digital.pdf"
        out_typ = tmp_dir / f"{job_name}.digital.typ"
        out = _run(
            [
                sys.executable,
                "scripts/render_digital_pdf.py",
                "--job",
                job_name,
                "--typeset-mode",
                "reconstructed_1to1",
                "--preserve-pages",
            ],
            "kundalini_tattva render",
        )
        clean, total, collisions, overscaled = _parse_layout_audit(out)
        _require(total == 14, f"kundalini_tattva expected 14 pages, got {total}")
        _require(
            clean == 14 and collisions == 0 and overscaled == 0,
            f"kundalini_tattva Layout Audit regression: {clean}/{total} clean, "
            f"{collisions} collisions, {overscaled} overscaled",
        )

        typ_src = out_typ.read_text(encoding="utf-8")
        _require("font_size: 15.0pt," in typ_src, "kundalini_tattva lost 15.0pt body font_size")
        _require("leading: 9.5pt," in typ_src, "kundalini_tattva lost 9.5pt body leading")
        _require(
            "inset: (left: 4.15em)" not in typ_src,
            "kundalini_tattva regressed: Hindi prose misclassified as 4.15em verse block",
        )
        _require("#v(-7pt)" not in typ_src, "kundalini_tattva regressed: negative #v(-7pt) before footnote")
        _require(
            "first-line-indent: 0pt, hanging-indent:" in typ_src,
            "kundalini_tattva regressed: footnote missing first-line-indent: 0pt before hanging-indent",
        )

        fn_sizes = [float(x) for x in re.findall(r"#set text\(size:\s*([0-9.]+)pt\)", typ_src)]
        _require(
            bool(fn_sizes) and min(fn_sizes) >= 11.0,
            f"kundalini_tattva footnote font size too small (expected >= 11.0pt): {fn_sizes}",
        )

        with pymupdf.open(out_pdf) as doc:
            _require(len(doc) == 14, f"kundalini_tattva PDF page count mismatch: {len(doc)}")
        print("[PASS] kundalini_tattva: 14/14 clean, 15.0pt/9.5pt, 0 false verse blocks, footnotes >= 11.0pt")


def check_apte2_ratchet(run_diff: bool = True) -> None:
    """Render apte2 in a temporary directory and verify non-regression ratchet."""
    apte_dir = ROOT / "data" / "output" / "apte2"
    if not (apte_dir / "book.json").exists():
        print(f"[SKIP] apte2: reference job directory missing ({apte_dir})")
        return

    with tempfile.TemporaryDirectory(prefix="reg_apte2_", dir=ROOT / "data" / "output") as tmp_str:
        tmp_dir = Path(tmp_str)
        job_name = _stage_temp_job(apte_dir, tmp_dir, "apte2.perfect_sandwich.pdf")

        out = _run(
            [
                sys.executable,
                "scripts/render_digital_pdf.py",
                "--job",
                job_name,
                "--typeset-mode",
                "reconstructed_1to1",
                "--preserve-pages",
            ],
            "apte2 render",
        )
        clean, total, collisions, overscaled = _parse_layout_audit(out)
        _require(total == 31, f"apte2 expected 31 pages, got {total}")
        _require(
            clean == 31 and collisions == 0 and overscaled == 0,
            f"apte2 Layout Audit regression: {clean}/{total} clean, "
            f"{collisions} collisions, {overscaled} overscaled",
        )

        if run_diff:
            diff_dir = tmp_dir / "diff_audit"
            diff_dir.mkdir(exist_ok=True)
            _run(
                [
                    sys.executable,
                    "scripts/verify_typographic_diff.py",
                    str(apte_dir / "apte2.perfect_sandwich.pdf"),
                    str(tmp_dir / f"{job_name}.digital.pdf"),
                    "--output-dir",
                    str(diff_dir),
                ],
                "apte2 verify_typographic_diff",
            )
            report = json.loads((diff_dir / "audit_typographic_diff.json").read_text(encoding="utf-8"))
            pages_list = report.get("pages", [])
            pass_count = sum(1 for p in pages_list if p.get("status") == "PASS")
            _require(
                report.get("overall_status") == "PASS" and pass_count == 31 and len(pages_list) == 31,
                f"apte2 typographic diff regression: overall={report.get('overall_status')}, pass={pass_count}/{len(pages_list)}",
            )
    print("[PASS] apte2: 31/31 clean (0 collisions, 0 overscaled)" + (" + 31/31 diff PASS" if run_diff else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description="Run AlexandriaSandwich golden regression suite.")
    parser.add_argument("--only", choices=["all", "kundalini", "apte2"], default="all")
    parser.add_argument("--skip-diff", action="store_true", help="Skip verify_typographic_diff.py on apte2")
    args = parser.parse_args()

    if args.only in ("all", "kundalini"):
        check_kundalini_reference()
    if args.only in ("all", "apte2"):
        check_apte2_ratchet(run_diff=not args.skip_diff)
    print("✓ All golden regression checks passed.")


if __name__ == "__main__":
    main()
