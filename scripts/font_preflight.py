#!/usr/bin/env python3
"""
AlexandriaSandwich - Typst Font Preflight Gate
Verifies that all required fonts are visible to `typst fonts` prior to compilation
so missing fonts never cause silent glyph-width drift or 1:1 parity breakage.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

DEFAULT_REQUIRED_FONTS: Tuple[str, ...] = ("STIX Two Text", "Noto Serif Devanagari")


def find_missing_typst_fonts(
    required_fonts: Sequence[str] = DEFAULT_REQUIRED_FONTS,
    font_path: Optional[Path] = None,
) -> List[str]:
    """Query `typst fonts` (with optional --font-path) and return missing font family names."""
    cmd = ["typst", "fonts"]
    if font_path is not None and Path(font_path).is_dir():
        cmd.extend(["--font-path", str(font_path)])

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise RuntimeError("`typst` binary not found on PATH.") from exc

    if res.returncode != 0:
        raise RuntimeError(f"`typst fonts` failed: {res.stderr.strip()}")

    available = res.stdout
    return [font for font in required_fonts if font not in available]


def verify_required_fonts(
    required_fonts: Sequence[str] = DEFAULT_REQUIRED_FONTS,
    font_path: Optional[Path] = None,
) -> None:
    """Abort with exit code 1 and an actionable message if any required font is missing."""
    try:
        missing = find_missing_typst_fonts(required_fonts=required_fonts, font_path=font_path)
    except RuntimeError as exc:
        print(f"FEHLER: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc

    if missing:
        hint_dir = Path(font_path) if font_path else Path("data/fonts")
        print(
            "FEHLER: Erforderliche Schriften fehlen für Typst: "
            + ", ".join(missing)
            + ".\nOhne diese Schriften verschieben sich Glyphenmetriken und die 1:1-Seitenparität bricht.\n"
            + f"Schriften per `--font-path {hint_dir}` bereitstellen oder systemweit installieren "
            + "(z. B. `brew install --cask font-stix-two-text font-noto-serif-devanagari`).",
            file=sys.stderr,
        )
        raise SystemExit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Verify required Typst fonts are installed")
    parser.add_argument("--font-path", type=Path, default=None, help="Optional directory containing bundled TTF/OTF fonts")
    parser.add_argument(
        "--font",
        action="append",
        dest="fonts",
        help="Required font family name (repeatable; defaults to STIX Two Text and Noto Serif Devanagari)",
    )
    args = parser.parse_args()

    req = tuple(args.fonts) if args.fonts else DEFAULT_REQUIRED_FONTS
    verify_required_fonts(required_fonts=req, font_path=args.font_path)
    print(f"✓ Typst Font Preflight passed: {', '.join(req)}")


if __name__ == "__main__":
    main()
