"""Reusable PyMuPDF structure detector for TOC Studio."""
from __future__ import annotations

from collections import Counter
import re
import statistics
from typing import Any

import pymupdf

_TOC_HEADING_RE = re.compile(
    r"\b(?:Inhalt(?:sverzeichnis)?|Contents|Table\s+of\s+Contents|Übersicht|Sommaire|Índice)\b",
    re.IGNORECASE,
)
_TOC_ENTRY_RE = re.compile(
    r"^(.+?)\s*(?:\.{2,}|…|\s{3,})\s*(\d+|[ivxlcdm]+)$",
    re.IGNORECASE,
)
_STRUCTURAL_HEADING_RE = re.compile(
    r"^(?:Kapitel|Chapter|Teil|Part|Buch|Book|Abschnitt|Section|Vorwort|Einleitung|Anhang|"
    r"Literatur|Inhalt|Wörterbuch|Lesestücke|Abkürzungen|Register|Index|Bibliography|"
    r"Appendix|Introduction|Preface|[IVX]+\.\s+[A-ZÄÖÜ]|\d+(?:\.\d+){0,2}\.?\s+[A-ZÄÖÜ])"
)
_ROMAN_RE = re.compile(
    r"^(?:x{0,3})(?:ix|iv|v?i{0,3})$",
    re.IGNORECASE,
)
_PURE_NUM_PUNCT_RE = re.compile(r"^[\d\s.\-–—•·:;()\[\]/]+$")


def _roman_to_int(s: str) -> int | None:
    """Convert a Roman numeral string to int, or None if invalid/zero."""
    vals = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
    s_low = s.strip().lower()
    if not s_low or any(c not in vals for c in s_low):
        return None
    total = 0
    prev = 0
    for ch in reversed(s_low):
        v = vals[ch]
        if v < prev:
            total -= v
        else:
            total += v
            prev = v
    return total if total > 0 else None


def normalize_toc_hierarchy(entries: list[list[Any]]) -> list[list[Any]]:
    """Ensure valid PyMuPDF outline hierarchy: lvl >= 1, start at 1, no jumps > +1."""
    normalized: list[list[Any]] = []
    prev_lvl = 0
    for item in entries:
        if not isinstance(item, (list, tuple)) or len(item) < 3:
            continue
        try:
            lvl = max(1, int(item[0]))
            title = str(item[1]).strip()
            page = int(item[2])
        except (ValueError, TypeError):
            continue
        if not title or page < 1:
            continue
        if not normalized:
            lvl = 1
        elif lvl > prev_lvl + 1:
            lvl = prev_lvl + 1
        normalized.append([lvl, title, page])
        prev_lvl = lvl
    return normalized


def format_toc_entries(entries: list[list[Any]]) -> str:
    """Format TOC entries as indented `Title ... page` lines for the editor."""
    lines: list[str] = []
    for item in entries:
        if len(item) < 3:
            continue
        lvl = max(1, int(item[0]))
        title = str(item[1]).strip()
        page = int(item[2])
        indent = "  " * (lvl - 1)
        lines.append(f"{indent}{title} ... {page}")
    return "\n".join(lines)


def _extract_visual_lines(page: pymupdf.Page) -> list[dict[str, Any]]:
    """Extract visual lines sorted top-to-bottom by clustering spans within 4pt y0."""
    raw_spans: list[dict[str, Any]] = []
    pdict = page.get_text("dict")
    for blk in pdict.get("blocks", []):
        if blk.get("type", 0) != 0:
            continue
        for ln in blk.get("lines", []):
            for sp in ln.get("spans", []):
                txt = sp.get("text", "")
                if not txt or not txt.strip():
                    continue
                bbox = sp.get("bbox", (0.0, 0.0, 0.0, 0.0))
                raw_spans.append({
                    "x0": float(bbox[0]),
                    "y0": float(bbox[1]),
                    "x1": float(bbox[2]),
                    "y1": float(bbox[3]),
                    "size": float(sp.get("size", 0.0)),
                    "flags": int(sp.get("flags", 0)),
                    "font": str(sp.get("font", "")),
                    "text": txt,
                })

    if not raw_spans:
        return []

    raw_spans.sort(key=lambda s: (s["y0"], s["x0"]))
    clusters: list[list[dict[str, Any]]] = []
    for sp in raw_spans:
        if not clusters or abs(sp["y0"] - clusters[-1][0]["y0"]) > 4.0:
            clusters.append([sp])
        else:
            clusters[-1].append(sp)

    visual_lines: list[dict[str, Any]] = []
    for cl in clusters:
        cl.sort(key=lambda s: s["x0"])
        parts: list[str] = []
        prev_x1: float | None = None
        max_size = 0.0
        weighted_size = 0.0
        char_total = 0
        all_bold = True
        any_bold = False
        for sp in cl:
            t = sp["text"].strip()
            if not t:
                continue
            if prev_x1 is not None:
                gap = sp["x0"] - prev_x1
                if gap >= 12.0:
                    parts.append("   ")
                elif gap >= 1.5:
                    parts.append(" ")
            parts.append(t)
            prev_x1 = max(prev_x1 or 0.0, sp["x1"])
            sz = sp["size"]
            max_size = max(max_size, sz)
            weighted_size += sz * len(t)
            char_total += len(t)
            is_sp_bold = bool(sp["flags"] & 16) or ("bold" in sp["font"].lower())
            any_bold = any_bold or is_sp_bold
            all_bold = all_bold and is_sp_bold

        line_text = "".join(parts).strip()
        if not line_text:
            continue
        visual_lines.append({
            "x0": min(s["x0"] for s in cl),
            "y0": min(s["y0"] for s in cl),
            "x1": max(s["x1"] for s in cl),
            "y1": max(s["y1"] for s in cl),
            "text": line_text,
            "max_size": max_size,
            "avg_size": (weighted_size / char_total) if char_total else max_size,
            "is_bold": all_bold or any_bold,
            "char_count": char_total,
        })
    return visual_lines


def _estimate_printed_offset(
    doc: pymupdf.Document,
    raw_items: list[tuple[float, str, int, bool]],
    excluded_pidxs: set[int] | None = None,
) -> int:
    """Estimate PDF page offset for Arabic printed page numbers via multi-candidate majority vote."""
    total_pages = len(doc)
    skip = excluded_pidxs or set()
    offsets: list[int] = []
    tested = 0
    for _, title, p_num, is_roman in raw_items:
        if is_roman:
            continue
        alpha_chars = sum(c.isalpha() for c in title)
        if alpha_chars < 4:
            continue
        tested += 1
        needle = re.sub(r"\s+", " ", title).strip().lower()
        # Strip leading numbering like "1. " for more resilient matching
        needle_core = re.sub(r"^(?:\d+(?:\.\d+)*\.?\s+|[ivxlcdm]+\.\s+)", "", needle, flags=re.I).strip()
        search_terms = [needle] + ([needle_core] if len(needle_core) >= 4 and needle_core != needle else [])
        start_pdf = max(1, p_num)
        end_pdf = min(total_pages, p_num + 40)
        for pdf_p in range(start_pdf, end_pdf + 1):
            if (pdf_p - 1) in skip:
                continue
            page = doc[pdf_p - 1]
            top_limit = float(page.rect.height) * 0.55
            top_words = [
                w[4] for w in page.get_text("words")
                if w[1] < top_limit
            ]
            haystack = re.sub(r"\s+", " ", " ".join(top_words)).lower()
            if any(term in haystack for term in search_terms):
                offsets.append(pdf_p - p_num)
                break
        if tested >= 5:
            break
    if not offsets:
        return 0
    return Counter(offsets).most_common(1)[0][0]


def _detect_printed_toc(doc: pymupdf.Document) -> list[list[Any]]:
    """Strategy 2: Parse printed TOC pages with dot leaders/spaced columns and x0 indentation."""
    total_pages = len(doc)
    if total_pages == 0:
        return []

    front_indices = list(range(0, min(30, total_pages)))
    back_indices = [i for i in range(max(0, total_pages - 8), total_pages) if i not in front_indices]

    page_cache: dict[int, list[dict[str, Any]]] = {}

    def _get_lines(pidx: int) -> list[dict[str, Any]]:
        if pidx not in page_cache:
            page_cache[pidx] = _extract_visual_lines(doc[pidx])
        return page_cache[pidx]

    def _matched_toc_lines(pidx: int) -> tuple[bool, list[tuple[float, str, str]]]:
        vlines = _get_lines(pidx)
        h = float(doc[pidx].rect.height)
        has_hdr = False
        matches: list[tuple[float, str, str]] = []
        for ln in vlines:
            txt = ln["text"].strip()
            if ln["y0"] < 42.0 or ln["y1"] > h - 38.0:
                continue
            if _TOC_HEADING_RE.search(txt) and len(txt) <= 45:
                has_hdr = True
                continue
            if _PURE_NUM_PUNCT_RE.match(txt):
                continue
            m = _TOC_ENTRY_RE.match(txt)
            if not m:
                continue
            raw_title = m.group(1).strip(" .…\t-–—")
            raw_page = m.group(2).strip()
            if not raw_title or _PURE_NUM_PUNCT_RE.match(raw_title):
                continue
            # Avoid matching plain years like "... 1985" inside prose sentences
            if len(raw_title) > 95:
                continue
            matches.append((ln["x0"], raw_title, raw_page))
        return has_hdr, matches

    collected_pages: list[int] = []
    for region in (front_indices, back_indices):
        idx_pos = 0
        while idx_pos < len(region):
            pidx = region[idx_pos]
            has_hdr, matches = _matched_toc_lines(pidx)
            if (has_hdr and len(matches) >= 2) or len(matches) >= 5:
                collected_pages.append(pidx)
                # Continue onto subsequent contiguous TOC pages
                nxt = idx_pos + 1
                while nxt < len(region):
                    npidx = region[nxt]
                    _, nmatches = _matched_toc_lines(npidx)
                    if len(nmatches) >= 3:
                        collected_pages.append(npidx)
                        nxt += 1
                    else:
                        break
                break
            idx_pos += 1
        if collected_pages:
            break

    if not collected_pages:
        return []

    raw_items: list[tuple[float, str, int, bool]] = []
    for pidx in collected_pages:
        _, matches = _matched_toc_lines(pidx)
        for x0, title, page_tok in matches:
            if page_tok.isdigit():
                p_num = int(page_tok)
                if 1 <= p_num <= total_pages + 50:
                    raw_items.append((x0, title, p_num, False))
            elif _ROMAN_RE.match(page_tok):
                r_num = _roman_to_int(page_tok)
                if r_num is not None and 1 <= r_num <= min(100, total_pages):
                    raw_items.append((x0, title, r_num, True))

    if len(raw_items) < 3:
        return []

    offset = _estimate_printed_offset(doc, raw_items, excluded_pidxs=set(collected_pages))
    min_x0 = min(item[0] for item in raw_items)

    entries: list[list[Any]] = []
    for x0, title, p_num, is_roman in raw_items:
        dx = x0 - min_x0
        if dx < 10.0:
            lvl = 1
        elif dx < 26.0:
            lvl = 2
        else:
            lvl = 3
        pdf_page = p_num if is_roman else (p_num + offset)
        pdf_page = max(1, min(total_pages, pdf_page))
        entries.append([lvl, title, pdf_page])

    entries = normalize_toc_hierarchy(entries)
    return entries if len(entries) >= 3 else []


def _sample_indices(total_pages: int, max_samples: int) -> list[int]:
    """Return evenly spaced page indices across [0, total_pages)."""
    if total_pages <= max_samples:
        return list(range(total_pages))
    step = total_pages / max_samples
    seen: set[int] = set()
    out: list[int] = []
    for k in range(max_samples):
        idx = min(total_pages - 1, int(k * step))
        if idx not in seen:
            seen.add(idx)
            out.append(idx)
    return out


def _detect_typographic_headings(doc: pymupdf.Document) -> tuple[list[list[Any]], str]:
    """Strategy 3: Detect heading hierarchy via font sizes and bold structural patterns."""
    total_pages = len(doc)
    if total_pages == 0:
        return [], "none"

    text_check_indices = _sample_indices(total_pages, 20)
    word_count = sum(len(doc[i].get_text("words")) for i in text_check_indices)
    if word_count < 20:
        return [], "no_text_layer"

    # Measure median body font size
    body_sample_indices = _sample_indices(total_pages, 120)
    body_sizes: list[float] = []
    edge_counts: dict[str, int] = {}
    line_cache: dict[int, list[dict[str, Any]]] = {}

    def _get_lines(pidx: int) -> list[dict[str, Any]]:
        if pidx not in line_cache:
            line_cache[pidx] = _extract_visual_lines(doc[pidx])
        return line_cache[pidx]

    for pidx in body_sample_indices:
        page = doc[pidx]
        h = float(page.rect.height)
        vlines = _get_lines(pidx)
        seen_edge_on_page: set[str] = set()
        for ln in vlines:
            txt = ln["text"].strip()
            if ln["char_count"] >= 25 and not _PURE_NUM_PUNCT_RE.match(txt):
                body_sizes.append(ln["avg_size"])
            if ln["y0"] < 60.0 or ln["y1"] > h - 55.0:
                norm_edge = re.sub(r"\d+", "", txt).strip().lower()
                if norm_edge and norm_edge not in seen_edge_on_page:
                    seen_edge_on_page.add(norm_edge)
                    edge_counts[norm_edge] = edge_counts.get(norm_edge, 0) + 1

    if not body_sizes:
        return [], "none"

    body_size = statistics.median(body_sizes)
    repeated_edges = {k for k, v in edge_counts.items() if v >= 3}

    scan_indices = _sample_indices(total_pages, 300)
    candidates: list[tuple[int, str, float, bool]] = []  # (page_1b, title, size, size_based)

    for pidx in scan_indices:
        page = doc[pidx]
        h = float(page.rect.height)
        vlines = _get_lines(pidx)
        last_title_on_page: str | None = None
        for ln in vlines:
            if ln["y0"] < 48.0 or ln["y1"] > h - 42.0:
                continue
            txt = re.sub(r"\s+", " ", ln["text"]).strip()
            if len(txt) < 3 or len(txt) > 110:
                continue
            if _PURE_NUM_PUNCT_RE.match(txt) or txt.endswith((",", ";")):
                continue
            norm_edge = re.sub(r"\d+", "", txt).strip().lower()
            if norm_edge in repeated_edges:
                continue

            is_big = ln["max_size"] >= body_size * 1.18
            is_bold_struct = (
                ln["is_bold"]
                and len(txt) <= 75
                and bool(_STRUCTURAL_HEADING_RE.match(txt))
            )
            if not (is_big or is_bold_struct):
                continue
            if txt == last_title_on_page:
                continue
            last_title_on_page = txt
            candidates.append((pidx + 1, txt, ln["max_size"], is_big))

    if len(candidates) < 2:
        return [], "none"

    # Cluster distinct font sizes among size-based candidates (rounded to 0.5pt, within 0.8pt)
    distinct_sizes = sorted({round(c[2] * 2.0) / 2.0 for c in candidates if c[3]}, reverse=True)
    size_groups: list[float] = []
    for sz in distinct_sizes:
        if not size_groups or (size_groups[-1] - sz) > 0.8:
            size_groups.append(sz)

    def _size_to_level(sz: float, is_size_based: bool) -> int:
        if not is_size_based:
            return min(3, len(size_groups) + 1) if size_groups else 2
        best_idx = 0
        best_diff = 10**9
        for gi, gsz in enumerate(size_groups[:3]):
            diff = abs(gsz - sz)
            if diff < best_diff:
                best_diff = diff
                best_idx = gi
        return min(3, best_idx + 1)

    raw_entries: list[list[Any]] = []
    for p_1b, title, sz, is_big in candidates:
        raw_entries.append([_size_to_level(sz, is_big), title, p_1b])

    entries = normalize_toc_hierarchy(raw_entries)[:250]
    if len(entries) >= 2:
        return entries, "headings"
    return [], "none"


def detect_pdf_toc_structure(doc: pymupdf.Document) -> tuple[list[list[Any]], str]:
    """Detect hierarchical PDF structure via outlines, printed TOC pages, or headings.

    Returns `(entries, source)` where `entries` is `[[level, title, page_num], ...]`
    and `source` is one of `"existing_bookmarks"`, `"printed_toc"`, `"headings"`,
    `"no_text_layer"`, or `"none"`.
    """
    raw_toc = doc.get_toc() or []
    if raw_toc:
        cleaned = [
            [int(item[0]), str(item[1]).strip(), int(item[2])]
            for item in raw_toc
            if len(item) >= 3 and str(item[1]).strip()
        ]
        norm = normalize_toc_hierarchy(cleaned)
        if norm:
            return norm, "existing_bookmarks"

    printed = _detect_printed_toc(doc)
    if printed:
        return printed, "printed_toc"

    headings, h_source = _detect_typographic_headings(doc)
    if headings:
        return headings, h_source

    return [], h_source
