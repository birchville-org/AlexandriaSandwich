#!/usr/bin/env python3
"""
AlexandriaSandwich — scripts/consolidate_book.py
Consolidates per-page OCR outputs (hOCR, Mistral Markdown, or corrected text)
into a unified, structured book representation:
  1. data/output/books/<job>/book.json (structured AST with metadata, pages, blocks)
  2. data/output/books/<job>/book.md (clean Markdown with YAML frontmatter)
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional


def log(msg: str):
    ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
    print(f"[{ts}] [consolidate_book] {msg}", file=sys.stderr)


def parse_hocr_page(hocr_path: Path) -> Dict[str, Any]:
    """Parse hOCR file and extract page geometry and structural blocks."""
    tree = ET.parse(hocr_path)
    root = tree.getroot()
    # Handle XHTML namespace if present
    ns = {"html": "http://www.w3.org/1999/xhtml"} if "http://www.w3.org/1999/xhtml" in root.tag else {}
    
    def find_all(tag: str):
        if ns:
            return root.findall(f".//html:{tag}", ns)
        return root.findall(f".//{tag}")

    pages = find_all("div")
    page_div = None
    for d in pages:
        if "ocr_page" in d.get("class", ""):
            page_div = d
            break

    facs_img = ""
    page_bbox = [0, 0, 0, 0]
    if page_div is not None:
        title = page_div.get("title", "")
        m_img = re.search(r'image\s+"([^"]+)"', title)
        if m_img:
            facs_img = Path(m_img.group(1)).name
        m_box = re.search(r'bbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)', title)
        if m_box:
            page_bbox = [int(g) for g in m_box.groups()]

    blocks = []
    # Find all paragraph containers
    p_nodes = find_all("p")
    for p in p_nodes:
        if "ocr_par" in p.get("class", ""):
            p_text = " ".join("".join(p.itertext()).split()).strip()
            if not p_text:
                continue
            
            p_box = [0, 0, 0, 0]
            title = p.get("title", "")
            m_box = re.search(r'bbox\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)', title)
            if m_box:
                p_box = [int(g) for g in m_box.groups()]
            
            blocks.append({
                "type": "p",
                "text": p_text,
                "bbox": p_box
            })

    # If no ocr_par found, fallback to full text
    if not blocks:
        full_text = " ".join("".join(root.itertext()).split()).strip()
        if full_text:
            blocks.append({
                "type": "p",
                "text": full_text,
                "bbox": page_bbox
            })

    return {
        "facs": facs_img,
        "bbox": page_bbox,
        "blocks": blocks
    }


def clean_tok(s: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]", "", s).lower()


def _parse_markdown_lines(lines: List[str], sideheads: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Parse raw markdown lines into structured blocks with sidehead awareness."""
    blocks = []
    sh_targets: Dict[str, Dict[str, Any]] = {}
    if sideheads:
        for sh in sideheads:
            raw_t = sh.get("text") or sh.get("raw_text") or ""
            tok = clean_tok(raw_t)
            if tok:
                sh_targets[tok] = sh

    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        # Lookahead for sidehead match (up to 4 lines)
        matched_sh = None
        matched_k = 0
        chunk_text = ""
        if sh_targets:
            for k in range(1, 5):
                if i + k > len(lines):
                    break
                chunk = " ".join(re.sub(r"^#+\s*", "", lines[i + j].strip()) for j in range(k))
                tok = clean_tok(chunk)
                if tok in sh_targets:
                    matched_sh = sh_targets[tok]
                    matched_k = k
                    chunk_text = chunk
                    break

        if matched_sh:
            blocks.append({
                "type": "sidehead",
                "text": matched_sh.get("text") or chunk_text,
                "bbox": matched_sh.get("bbox", [0, 0, 0, 0]),
            })
            i += matched_k
            continue

        if line.startswith("#"):
            m = re.match(r"^(#+)\s+(.+)$", line)
            if m:
                level = len(m.group(1))
                blocks.append({"type": f"h{level}", "text": m.group(2).strip(), "bbox": [0, 0, 0, 0]})
            else:
                blocks.append({"type": "h1", "text": line.lstrip("#").strip(), "bbox": [0, 0, 0, 0]})
        elif line.startswith("|") and line.endswith("|"):
            blocks.append({"type": "table_row", "text": line, "bbox": [0, 0, 0, 0]})
        elif re.match(r"^(\d+[\.\)]|[a-zA-Z][\.\)]|[-*•])\s+", line):
            blocks.append({"type": "p", "text": line, "bbox": [0, 0, 0, 0]})
        else:
            p_lines = [line]
            while i + 1 < len(lines):
                next_l = lines[i + 1].strip()
                if not next_l or next_l.startswith("#") or (next_l.startswith("|") and next_l.endswith("|")):
                    break
                if re.match(r"^(\d+[\.\)]|[a-zA-Z][\.\)]|[-*•])\s+", next_l):
                    break
                # Check if next_l starts a known sidehead
                is_next_sh = False
                if sh_targets:
                    for k in range(1, 4):
                        if i + 1 + k > len(lines):
                            break
                        c_chk = " ".join(re.sub(r"^#+\s*", "", lines[i + 1 + j].strip()) for j in range(k))
                        if clean_tok(c_chk) in sh_targets:
                            is_next_sh = True
                            break
                if is_next_sh:
                    break
                i += 1
                p_lines.append(next_l)
            # Preserve line breaks for structured prosody blocks (Def./Sch. G./Ex.) and Devanagari verses
            is_structured_verse = (
                any(re.match(r"^(?:Def\.|Sch\.(?:\s+[A-Z]+\.)?|Ex\.)\s+", pl) for pl in p_lines)
                or (
                    len(p_lines) >= 2
                    and sum(bool(re.search(r"[\u0900-\u097F]", pl)) for pl in p_lines) >= 2
                    and any("।" in pl or "॥" in pl or pl.rstrip().endswith("-") for pl in p_lines)
                    and not any("[" in pl and "]" in pl for pl in p_lines)
                )
            )
            if is_structured_verse:
                p_text = "\n".join(pl.strip() for pl in p_lines)
            else:
                # Join p_lines with soft-hyphen de-hyphenation awareness
                p_text = ""
                for pl in p_lines:
                    pl_s = pl.strip()
                    if not p_text:
                        p_text = pl_s
                    elif p_text.endswith("-") and len(p_text) > 1 and p_text[-2].isalpha() and pl_s and pl_s[0].isalpha():
                        p_text = p_text[:-1] + pl_s
                    else:
                        p_text += " " + pl_s
            blocks.append({"type": "p", "text": p_text, "bbox": [0, 0, 0, 0]})
        i += 1
    return blocks


def parse_markdown_page(md_path: Path, sideheads: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Parse a single page markdown file (e.g. from Mistral OCR) with layout sidehead awareness."""
    text = md_path.read_text(encoding="utf-8")
    # De-hyphenate soft line-break hyphens from printed page
    text = re.sub(r"([A-Za-z\u00C0-\u024F\u1E00-\u1EFF]+)-\n\s*([A-Za-z\u00C0-\u024F\u1E00-\u1EFF]+)", r"\1\2", text)
    lines = text.splitlines()
    blocks = _parse_markdown_lines(lines, sideheads=sideheads)

    return {
        "facs": md_path.stem.replace(".mistral", "") + ".png",
        "bbox": [0, 0, 0, 0],
        "blocks": blocks,
    }


def parse_mistral_json_page(
    json_path: Path,
    sideheads: Optional[List[Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """Parse a Mistral OCR JSON output file and extract structured geometry, dimensions, and blocks."""
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # 1. Resolve page object
    pages = data.get("pages") or []
    page_obj = pages[0] if (pages and isinstance(pages[0], dict)) else {}

    # 2. Extract dimensions
    dims = page_obj.get("dimensions") or data.get("dimensions") or {}
    w = int(round(dims.get("width", 0)))
    h = int(round(dims.get("height", 0)))
    page_bbox = [0, 0, w, h] if (w > 0 and h > 0) else [0, 0, 0, 0]

    # 3. Facsimile image
    facs = json_path.stem.replace(".mistral", "") + ".png"
    if data.get("source"):
        src_name = Path(data["source"]).name
        if src_name.lower().endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp")):
            facs = src_name

    sh_targets: Dict[str, Dict[str, Any]] = {}
    if sideheads:
        for sh in sideheads:
            raw_t = sh.get("text") or sh.get("raw_text") or ""
            tok = clean_tok(raw_t)
            if tok:
                sh_targets[tok] = sh

    raw_blocks = page_obj.get("blocks") if isinstance(page_obj, dict) else None

    blocks = []
    if raw_blocks and isinstance(raw_blocks, list):
        for b in raw_blocks:
            if not isinstance(b, dict):
                continue
            content = (b.get("content") or "").strip()
            if not content:
                continue
            # De-hyphenate soft line-break hyphens from scan
            content = re.sub(r"([A-Za-z\u00C0-\u024F\u1E00-\u1EFF]+)-\n\s*([A-Za-z\u00C0-\u024F\u1E00-\u1EFF]+)", r"\1\2", content)

            b_type = (b.get("type") or "text").lower()
            x0 = int(round(b.get("top_left_x", 0)))
            y0 = int(round(b.get("top_left_y", 0)))
            x1 = int(round(b.get("bottom_right_x", 0)))
            y1 = int(round(b.get("bottom_right_y", 0)))
            bbox = [x0, y0, x1, y1]

            # Sidehead check
            tok = clean_tok(content)
            matched_sh = sh_targets.get(tok)
            if matched_sh:
                blocks.append({
                    "type": "sidehead",
                    "text": matched_sh.get("text") or content,
                    "bbox": bbox if bbox != [0, 0, 0, 0] else matched_sh.get("bbox", [0, 0, 0, 0]),
                })
                continue

            # Heading check
            if content.startswith("#"):
                m = re.match(r"^(#+)\s+(.+)$", content, flags=re.DOTALL)
                if m:
                    level = len(m.group(1))
                    blocks.append({
                        "type": f"h{level}",
                        "text": m.group(2).strip(),
                        "bbox": bbox,
                    })
                else:
                    blocks.append({
                        "type": "h1",
                        "text": content.lstrip("#").strip(),
                        "bbox": bbox,
                    })
            elif b_type in ("title", "header"):
                clean_h = re.sub(r"^#+\s*", "", content).strip()
                h_level = "h1" if b_type == "title" else "h2"
                blocks.append({
                    "type": h_level,
                    "text": clean_h,
                    "bbox": bbox,
                })
            elif b_type == "table":
                tbl_lines = [l.strip() for l in content.splitlines() if l.strip()]
                for l in tbl_lines:
                    if l.startswith("|") and l.endswith("|"):
                        blocks.append({"type": "table_row", "text": l, "bbox": bbox})
                    else:
                        blocks.append({"type": "p", "text": l, "bbox": bbox})
            elif (content.startswith("|") and content.endswith("|")) or "\n|" in content:
                tbl_lines = [l.strip() for l in content.splitlines() if l.strip()]
                if all(l.startswith("|") for l in tbl_lines):
                    for l in tbl_lines:
                        blocks.append({"type": "table_row", "text": l, "bbox": bbox})
                else:
                    blocks.append({
                        "type": "p",
                        "text": content,
                        "bbox": bbox,
                    })
            elif b_type == "image":
                blocks.append({
                    "type": "image",
                    "text": content,
                    "bbox": bbox,
                    "image_id": b.get("image_id"),
                })
            else:
                blocks.append({
                    "type": "p",
                    "text": content,
                    "bbox": bbox,
                })
    else:
        # Fallback to markdown text if blocks was empty or missing
        md_text = page_obj.get("markdown") or data.get("markdown") or ""
        if md_text:
            lines = md_text.splitlines()
            blocks = _parse_markdown_lines(lines, sideheads=sideheads)

    return {
        "facs": facs,
        "bbox": page_bbox,
        "blocks": blocks,
    }


BOILERPLATE_PATTERNS = [
    re.compile(r"universit[äa]ts[-\s]*bibliothek\s+heidelberg", re.IGNORECASE),
    re.compile(r"badische\s+landesbibliothek", re.IGNORECASE),
    re.compile(r"bayerische\s+staatsbibliothek", re.IGNORECASE),
    re.compile(r"staatsbibliothek\s+zu\s+berlin", re.IGNORECASE),
    re.compile(r"digi\.ub\.uni-heidelberg\.de", re.IGNORECASE),
    re.compile(r"gef[öo]rdert\s+durch", re.IGNORECASE),
    re.compile(r"baden-w[üu]rttemberg", re.IGNORECASE),
    re.compile(r"^\[LOGO\]", re.IGNORECASE),
    re.compile(r"©\s*universit[äa]tsbibliothek", re.IGNORECASE),
]

ROGUE_SCRIPTS_PATTERN = re.compile(r"[\u0590-\u05FF\u0C00-\u0C7F]+")


def clean_page_artifacts(
    pages: List[Dict[str, Any]],
    language: str = "",
    heuristics: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """
    Remove repetitive running headers, footers, standalone page numbers,
    prompt evaluation hallucinations, library boilerplates, and rogue script drift.
    """
    heur = heuristics or {}
    strip_boilerplates = heur.get("strip_library_boilerplates", False)
    strip_rogue = heur.get("strip_rogue_scripts", False)

    is_cjk_expected = any(l in (language or "").lower() for l in ["chi", "zho", "zh", "kor", "jpn"])
    for page in pages:
        cleaned_blocks = []
        num_blocks = len(page["blocks"])
        seen_texts: Dict[str, int] = {}
        
        for idx, block in enumerate(page["blocks"]):
            text = block["text"].strip()
            if not text:
                continue

            # Filter model hallucination loops on blank/noisy pages
            t_lower = text.lower()
            if "ground truth image displays" in t_lower or "underscore & line rules" in t_lower:
                continue

            # Strip library scan banners and stamps if requested by heuristic
            if strip_boilerplates:
                if any(p.search(text) for p in BOILERPLATE_PATTERNS):
                    continue

            # Strip rogue non-Sanskrit script tokens (Hebrew/Telugu noise on diacritics)
            if strip_rogue:
                text = ROGUE_SCRIPTS_PATTERN.sub("", text).strip()
                if not text:
                    continue
                block["text"] = text

            # Filter CJK hallucinations when language is non-CJK (e.g. eng+san, deu)
            if not is_cjk_expected:
                cjk_count = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
                if cjk_count > 0 and cjk_count / len(text) > 0.15:
                    continue
            
            # Filter repetition loops (identical block repeated > 3 times on one page)
            seen_texts[text] = seen_texts.get(text, 0) + 1
            if seen_texts[text] > 3:
                continue

            # If preceding block is a title/heading and this is a bracketed number (e.g. [ १ ]), it's a section header
            is_section_header = idx > 0 and page["blocks"][idx - 1].get("type") in ("h1", "h2") and bool(re.match(r'^[\[\(]\s*([०-९\d]+|[ivxlcdm]+)\s*[\]\)]$', text, re.I))

            # Check if block is a standalone page number (e.g., "12", "- 12 -", "[12]")
            is_standalone_page_no = not is_section_header and bool(re.match(r'^[-–—\[\(]?\s*\d{1,4}\s*[-–—\]\)]?$', text))
            
            # If it's near the top (first or second block) or near the bottom (last or second-to-last block), strip it
            if is_standalone_page_no and (idx <= 1 or idx >= max(0, num_blocks - 2)):
                if not page.get("printed_page"):
                    m_num = re.search(r'\d{1,4}', text)
                    if m_num:
                        page["printed_page"] = m_num.group(0)
                continue
            
            cleaned_blocks.append(block)
        page["blocks"] = cleaned_blocks
    return pages



def load_job_config(
    job_name: str,
    config_path: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    input_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """Search for and load job.config.json if available."""
    candidates = []
    if config_path:
        candidates.append(config_path)
    if input_dir:
        candidates.append(input_dir / "job.config.json")
    if data_dir:
        candidates.append(data_dir / "input" / job_name / "job.config.json")
        candidates.append(data_dir / "output" / job_name / "job.config.json")

    for cand in candidates:
        if cand and cand.is_file():
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                log(f"Loaded job profile from: {cand}")
                return cfg
            except Exception as e:
                log(f"Warning: could not parse job profile {cand}: {e}")
    return {}


def consolidate_job(
    job_name: str,
    input_dir: Path,
    output_dir: Path,
    markdown_dir: Optional[Path] = None,
    title: Optional[str] = None,
    author: Optional[str] = None,
    language: str = "deu+eng",
    config_path: Optional[Path] = None,
    data_dir: Optional[Path] = None
) -> Dict[str, Any]:
    """Consolidate OCR files into book.json and book.md."""
    output_dir.mkdir(parents=True, exist_ok=True)

    job_cfg = load_job_config(job_name, config_path=config_path, data_dir=data_dir, input_dir=input_dir)

    doc_title = title or job_cfg.get("title") or job_name.replace("_", " ").title()
    doc_author = author or job_cfg.get("author") or "Alexandria Archive"
    if language == "deu+eng" and "lang" in job_cfg:
        language = job_cfg["lang"]

    heuristics = job_cfg.get("heuristics", {})

    # 1. Discover all page stems
    stems = set()
    for f in input_dir.glob("*.hocr"):
        stems.add(f.name.replace(".corrected.hocr", "").replace(".hocr", ""))
    for f in input_dir.glob("*.tsv"):
        stems.add(f.stem)
    for f in input_dir.glob("*.png"):
        stems.add(f.stem)
    for f in input_dir.glob("*.mistral.json"):
        stems.add(f.name.replace(".mistral.json", ""))
    for f in input_dir.glob("*.mistral.md"):
        stems.add(f.name.replace(".mistral.md", ""))
    if markdown_dir and markdown_dir.is_dir():
        for f in markdown_dir.glob("*.mistral.json"):
            stems.add(f.name.replace(".mistral.json", ""))
        for f in markdown_dir.glob("*.md"):
            stems.add(f.name.replace(".mistral.md", "").replace(".md", ""))

    sorted_stems = sorted(stems)
    log(f"Found {len(sorted_stems)} total page(s) for job '{job_name}'")

    # 1. Discover layout profile if available
    layout_profile = None
    layout_profile_cands = [
        output_dir / "layout.profile.json",
        input_dir / "layout.profile.json",
        (data_dir / "output" / job_name / "layout.profile.json") if data_dir else None,
        (data_dir / "input" / job_name / "layout.profile.json") if data_dir else None,
    ]
    for cand in layout_profile_cands:
        if cand and cand.is_file():
            try:
                with open(cand, "r", encoding="utf-8") as f:
                    layout_profile = json.load(f)
                log(f"Loaded layout profile from: {cand} (macro_layout={layout_profile.get('macro_layout')})")
                break
            except Exception:
                pass

    pages_data = []
    for idx, base in enumerate(sorted_stems, start=1):
        # 1. Check for Mistral JSON (HIGHEST GEOMETRIC & TEXT PRECISION)
        mistral_json_file = None
        json_candidates = [
            input_dir / f"{base}.mistral.json",
            input_dir / f"{base}.json",
            (markdown_dir / f"{base}.mistral.json") if (markdown_dir and markdown_dir.is_dir()) else None,
            (markdown_dir / f"{base}.json") if (markdown_dir and markdown_dir.is_dir()) else None,
            (data_dir / "processing" / "quality" / job_name / f"{base}.mistral.json") if data_dir else None,
            (data_dir / "processing" / job_name / f"{base}.mistral.json") if data_dir else None,
            (data_dir / "processing" / "quality" / job_name / f"page-{idx:03d}.mistral.json") if data_dir else None,
            (data_dir / "processing" / "quality" / job_name / f"page-{idx}.mistral.json") if data_dir else None,
        ]
        for cand in json_candidates:
            if cand and cand.is_file() and cand.stat().st_size > 0:
                mistral_json_file = cand
                break

        # 2. Check for Mistral Markdown (FALLBACK TEXT)
        md_file = None
        if markdown_dir and markdown_dir.is_dir():
            if (markdown_dir / f"{base}.mistral.md").is_file():
                md_file = markdown_dir / f"{base}.mistral.md"
            elif (markdown_dir / f"{base}.md").is_file():
                md_file = markdown_dir / f"{base}.md"
        if not md_file:
            if (input_dir / f"{base}.mistral.md").is_file():
                md_file = input_dir / f"{base}.mistral.md"
            elif (input_dir / f"{base}.md").is_file():
                md_file = input_dir / f"{base}.md"

        # 3. Check for hOCR
        hocr_file = None
        if (input_dir / f"{base}.corrected.hocr").is_file():
            hocr_file = input_dir / f"{base}.corrected.hocr"
        elif (input_dir / f"{base}.hocr").is_file():
            hocr_file = input_dir / f"{base}.hocr"

        page_sh = []
        if layout_profile and "pages" in layout_profile and layout_profile.get("macro_layout") == "marginal_sideheads":
            page_sh = layout_profile["pages"].get(str(idx), {}).get("sideheads", [])

        if mistral_json_file:
            log(f"page {base}: using high-precision Mistral JSON geometry ({mistral_json_file.name})")
            p = parse_mistral_json_page(mistral_json_file, sideheads=page_sh)
            p["page_num"] = idx
            # If hOCR exists and page bbox or facs was empty, inherit from hOCR
            if hocr_file:
                try:
                    h_info = parse_hocr_page(hocr_file)
                    if p.get("bbox") == [0, 0, 0, 0] and h_info.get("bbox") != [0, 0, 0, 0]:
                        p["bbox"] = h_info["bbox"]
                    if not p.get("facs") and h_info.get("facs"):
                        p["facs"] = h_info["facs"]
                except Exception:
                    pass
            pages_data.append(p)
        elif md_file:
            log(f"page {base}: using high-precision Mistral markdown ({md_file.name})")
            p = parse_markdown_page(md_file, sideheads=page_sh)
            p["page_num"] = idx
            # If hOCR exists, inherit geometry
            if hocr_file:
                try:
                    h_info = parse_hocr_page(hocr_file)
                    p["bbox"] = h_info.get("bbox", [0, 0, 0, 0])
                    p["facs"] = h_info.get("facs", p["facs"])
                except Exception:
                    pass
            pages_data.append(p)
        elif hocr_file:
            log(f"page {base}: using Tesseract hOCR ({hocr_file.name})")
            p = parse_hocr_page(hocr_file)
            p["page_num"] = idx
            if not p["facs"]:
                p["facs"] = f"{base}.png"
            pages_data.append(p)
        else:
            txt_file = input_dir / f"{base}.txt"
            if txt_file.is_file():
                content = txt_file.read_text(encoding="utf-8").strip()
                pages_data.append({
                    "page_num": idx,
                    "facs": f"{base}.png",
                    "bbox": [0, 0, 0, 0],
                    "blocks": [{"type": "p", "text": content, "bbox": [0, 0, 0, 0]}] if content else []
                })
            else:
                log(f"Warning: No OCR artifacts found for page {base}")

    # 2. Discover IIIF page mappings if present
    iiif_pages_map: Dict[str, str] = {}
    for cand_iiif in (
        input_dir / "iiif_pages.json",
        (data_dir / "input" / job_name / "iiif_pages.json") if data_dir else None,
        (data_dir / "processing" / job_name / "iiif_pages.json") if data_dir else None,
    ):
        if cand_iiif and cand_iiif.is_file():
            try:
                with open(cand_iiif, "r", encoding="utf-8") as f:
                    raw_iiif = json.load(f)
                if isinstance(raw_iiif, list):
                    for i, item in enumerate(raw_iiif, start=1):
                        url = item.get("image_url") or item.get("url") or ""
                        p_num = str(item.get("page_num", i))
                        if url:
                            iiif_pages_map[p_num] = url
                elif isinstance(raw_iiif, dict):
                    for k, v in raw_iiif.items():
                        if isinstance(v, str):
                            iiif_pages_map[str(k)] = v
                        elif isinstance(v, dict):
                            url = v.get("image_url") or v.get("url") or ""
                            if url:
                                iiif_pages_map[str(k)] = url
                log(f"Loaded {len(iiif_pages_map)} IIIF page mapping(s) from {cand_iiif.name}")
                break
            except Exception as e:
                log(f"Warning: could not parse {cand_iiif}: {e}")

    iiif_template = job_cfg.get("iiif_template", "")
    for idx, page in enumerate(pages_data, start=1):
        p_num_str = str(page.get("page_num", idx))
        if p_num_str in iiif_pages_map:
            page["facs"] = iiif_pages_map[p_num_str]
            page["iiif_url"] = iiif_pages_map[p_num_str]
        elif iiif_template:
            tpl = iiif_template.replace("{page}", p_num_str).replace("{p}", p_num_str)
            tpl = re.sub(r"\{p:0?(\d+)d\}", lambda m: f"{int(p_num_str):0{int(m.group(1))}d}", tpl)
            tpl = re.sub(r"\{page:0?(\d+)d\}", lambda m: f"{int(p_num_str):0{int(m.group(1))}d}", tpl)
            page["facs"] = tpl
            page["iiif_url"] = tpl

    # 3. Filter artifacts (running headers/footers, non-matching scripts, boilerplates)
    pages_data = clean_page_artifacts(pages_data, language=language, heuristics=heuristics)

    # 4. Build book structure with declarative profile metadata
    meta_dict: Dict[str, Any] = {
        "job": job_name,
        "title": doc_title,
        "author": doc_author,
        "language": language,
        "page_count": len(pages_data),
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "pipeline": "AlexandriaSandwich"
    }
    for field in ("book", "editor", "year", "publisher", "iiif_manifest", "iiif_template", "canonical_reference"):
        if field in job_cfg:
            meta_dict[field] = job_cfg[field]
    if heuristics:
        meta_dict["heuristics"] = heuristics
    if layout_profile:
        meta_dict["layout_profile"] = layout_profile

    book_data = {
        "metadata": meta_dict,
        "pages": pages_data
    }

    # 4. Write book.json
    json_path = output_dir / "book.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(book_data, f, indent=2, ensure_ascii=False)
    log(f"Wrote structured AST: {json_path}")

    # 5. Write book.md with YAML frontmatter
    md_path = output_dir / "book.md"
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("---\n")
        f.write(f"title: \"{doc_title}\"\n")
        f.write(f"author: \"{doc_author}\"\n")
        if "editor" in meta_dict:
            f.write(f"editor: \"{meta_dict['editor']}\"\n")
        if "year" in meta_dict:
            f.write(f"year: {meta_dict['year']}\n")
        f.write(f"job: \"{job_name}\"\n")
        f.write(f"language: \"{language}\"\n")
        f.write(f"pages: {len(pages_data)}\n")
        f.write(f"date: \"{datetime.date.today().isoformat()}\"\n")
        f.write("---\n\n")

        for page in pages_data:
            p_num = page.get("page_num", 1)
            facs = page.get("facs", "")
            f.write(f"<!-- page: {p_num} facs: {facs} -->\n\n")
            
            for block in page.get("blocks", []):
                b_type = block.get("type", "p")
                text = block.get("text", "")
                if b_type.startswith("h") and len(b_type) == 2 and b_type[1].isdigit():
                    level = int(b_type[1])
                    f.write(f"{'#' * level} {text}\n\n")
                elif b_type == "table_row":
                    f.write(f"{text}\n")
                else:
                    f.write(f"{text}\n\n")
            f.write("\n")

    log(f"Wrote consolidated Markdown: {md_path}")
    return book_data


def main():
    parser = argparse.ArgumentParser(description="Consolidate OCR page outputs into unified book.json and book.md")
    parser.add_argument("--job", "-j", required=True, help="Job name (e.g. e2e_m1)")
    parser.add_argument("--input-dir", "-i", help="Directory containing OCR page files (default: /data/processing/quality/<job>)")
    parser.add_argument("--markdown-dir", "-m", help="Directory containing Mistral markdown files (default: /data/output/markdown/<job>)")
    parser.add_argument("--output-dir", "-o", help="Output directory (default: /data/output/<job>)")
    parser.add_argument("--config", "-c", help="Path to job.config.json declarative profile")
    parser.add_argument("--title", help="Book title")
    parser.add_argument("--author", help="Book author")
    parser.add_argument("--lang", default="deu+eng", help="Document language")

    args = parser.parse_args()

    data_dir = Path(os.getenv("DATA_DIR", "/data"))
    if not data_dir.exists() and Path("data").exists():
        data_dir = Path("data").resolve()

    if args.input_dir:
        input_dir = Path(args.input_dir)
    else:
        input_dir = data_dir / "processing" / "quality" / args.job

    if args.markdown_dir:
        markdown_dir = Path(args.markdown_dir)
    else:
        cand_md = data_dir / "output" / args.job / "markdown"
        if not cand_md.is_dir():
            cand_md = data_dir / "output" / "markdown" / args.job
        markdown_dir = cand_md if cand_md.is_dir() else None

    if args.output_dir:
        output_dir = Path(args.output_dir)
    else:
        output_dir = data_dir / "output" / args.job

    config_path = Path(args.config) if args.config else None

    consolidate_job(
        job_name=args.job,
        input_dir=input_dir,
        output_dir=output_dir,
        markdown_dir=markdown_dir,
        title=args.title,
        author=args.author,
        language=args.lang,
        config_path=config_path,
        data_dir=data_dir
    )


if __name__ == "__main__":
    main()
