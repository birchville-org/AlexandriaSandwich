"""Reference-PDF-guided helpers for per-page 2-column detection and table reconstruction."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

_HDR_CELL_RE = re.compile(r"^(?:Sing\.|Dual|Plur\.)$")
_ROW_START_RE = re.compile(
    r"^(?:[123]\.\s+|(?:N|A|I|D|Ab|G|L|V|N\.A\.V|N\.A|Ab\.G|G\.L|I\.D\.Ab)\.\s+)"
)
_SECTION_STOP_RE = re.compile(r"^(?:\d{2,3}\.\s+|§\s*\d+)")
_TABLE_SUBHDR_RE = re.compile(
    r"^(?:Präsens|Optativ|Imperativ|Imperfekt|Perfekt|Aorist|Futur|Konditional|Prekativ|Passiv|Kausativ|Desiderativ|Intensiv|Parasmaipada|Ātmanepada)\b"
)


def _norm_tok(s: str) -> str:
    return re.sub(r"[^\w\u0900-\u097F]+", "", s.lower())


def detect_ref_two_col_page(ref_page: Any) -> Optional[Dict[str, Any]]:
    """Detect whether a single reference PDF page uses a two-column layout (vs prose or multi-col table)."""
    h = float(ref_page.rect.height)
    all_words = ref_page.get_text("words")
    words = [wd for wd in all_words if 55 < wd[1] < h - 55]
    if len(words) < 25:
        return None
    min_x = min(wd[0] for wd in words)
    max_x = max(wd[2] for wd in words)
    span = max_x - min_x
    if span < 200:
        return None

    best_x: Optional[int] = None
    best_cross = 10**9
    for x in range(int(min_x + 0.38 * span), int(min_x + 0.62 * span), 2):
        cross = sum(1 for wd in words if wd[0] < x - 2 and wd[2] > x + 2)
        if cross < best_cross:
            best_cross = cross
            best_x = x

    if best_x is None or best_cross > 2:
        return None

    left_w = [wd for wd in words if wd[2] <= best_x]
    right_w = [wd for wd in words if wd[0] >= best_x]
    l_ys = set(int(wd[1] // 12) for wd in left_w)
    r_ys = set(int(wd[1] // 12) for wd in right_w)
    if len(left_w) < 15 or len(right_w) < 15 or len(l_ys & r_ys) < 8:
        return None

    # Reject multi-column grammar tables where left-half lines start at 3+ distinct x positions
    l_rows: Dict[int, float] = {}
    for wd in left_w:
        k = int(wd[1] // 6)
        l_rows[k] = min(l_rows.get(k, 1e9), wd[0])
    l_starts = list(l_rows.values())
    l_base = min(l_starts)
    near_left = sum(1 for sx in l_starts if sx - l_base <= 25)
    if near_left / max(1, len(l_starts)) < 0.70:
        return None

    right_sorted = sorted(right_w, key=lambda wd: (round(wd[1] / 6), wd[0]))
    top_hdrs = [wd[4] for wd in all_words if wd[1] < 55]
    return {
        "gutter_x": best_x,
        "right_words": [wd[4] for wd in right_sorted[:16]],
        "top_header_words": top_hdrs,
    }


def split_blocks_two_col_from_ref(
    body_blocks: List[Dict[str, Any]],
    ref_info: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Split bbox-less body_blocks into (span_blocks, col1_blocks, col2_blocks) using ref_info."""
    span_blocks: List[Dict[str, Any]] = []
    work = list(body_blocks)

    while work and work[0].get("type") in ("h1", "h2"):
        span_blocks.append(work.pop(0))

    if not work:
        return span_blocks, [], []

    split_idx: Optional[int] = None
    if ref_info and ref_info.get("right_words"):
        rw_norm = [_norm_tok(t) for t in ref_info["right_words"] if _norm_tok(t)]
        lo = max(1, int(len(work) * 0.20))
        hi = min(len(work) - 1, int(len(work) * 0.85))
        if rw_norm:
            target0 = rw_norm[0]
            target1 = rw_norm[1] if len(rw_norm) > 1 else ""
            for idx_b in range(lo, hi + 1):
                btoks = [_norm_tok(t) for t in work[idx_b].get("text", "").split() if _norm_tok(t)]
                if not btoks:
                    continue
                if btoks[0] == target0 and (not target1 or len(btoks) == 1 or btoks[1] == target1):
                    split_idx = idx_b
                    break
            if split_idx is None:
                for idx_b in range(lo, hi + 1):
                    btoks = [_norm_tok(t) for t in work[idx_b].get("text", "").split() if _norm_tok(t)]
                    if btoks and btoks[0] == target0:
                        split_idx = idx_b
                        break

    if split_idx is None:
        weights = [len(b.get("text", "")) + 50 * max(1, len(b.get("text", "").splitlines())) for b in work]
        half_w = sum(weights) / 2.0
        acc_w = 0
        split_idx = len(work) // 2
        for idx_b, w_b in enumerate(weights):
            acc_w += w_b
            if acc_w >= half_w:
                split_idx = idx_b + 1
                break
        if 1 < split_idx < len(work):
            last_txt = work[split_idx - 1].get("text", "").strip()
            if len(last_txt) < 40 and work[split_idx - 1].get("type", "p") in ("h1", "h2", "h3", "p"):
                split_idx -= 1

    return span_blocks, work[:split_idx], work[split_idx:]


_CASE_PREFIX_RE = re.compile(
    r"^((?:N|A|I|D|Ab|G|L|V)(?:\s*\.\s*(?:A|V|D|Ab|G|L))*\.?)\s+(.+)$"
)
_COL_NUM_HDR_RE = re.compile(r"^(?:Sing\.|Dual\.?|Plur\.)$")
_MULTI_NUM_HDR_RE = re.compile(r"^(?:Sing\.|Dual\.?|Plur\.)(?:\s+(?:Sing\.|Dual\.?|Plur\.))+$")


def _collapse_vertical_declension(blocks: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Collapse column-major OCR blocks (Sing. ... Dual ... Plur. ...) into horizontal table_rows."""
    out: List[Dict[str, Any]] = []
    i = 0
    n = len(blocks)
    added = 0

    def _is_decl_row(s: str) -> bool:
        if not s or "\n" in s or len(s) > 48:
            return False
        if _SECTION_STOP_RE.match(s) or _COL_NUM_HDR_RE.match(s) or _TABLE_SUBHDR_RE.match(s):
            return False
        if _CASE_PREFIX_RE.match(s):
            return True
        # Bare Devanagari forms in subsequent columns (e.g. 'आत्मानौ ब्रह्मणी')
        if re.match(r"^[\u0900-\u097F\(]", s) and len(s.split()) <= 4:
            return True
        return False

    while i < n:
        t0 = blocks[i].get("text", "").strip()
        if re.match(r"^Sing\.?$", t0):
            s_rows: List[str] = []
            j = i + 1
            while j < n and _is_decl_row(blocks[j].get("text", "").strip()):
                s_rows.append(blocks[j].get("text", "").strip())
                j += 1
            if s_rows and j < n and re.match(r"^Dual\.?$", blocks[j].get("text", "").strip()):
                d_rows: List[str] = []
                k = j + 1
                while k < n and _is_decl_row(blocks[k].get("text", "").strip()):
                    d_rows.append(blocks[k].get("text", "").strip())
                    k += 1
                if d_rows and k < n and re.match(r"^Plur\.?$", blocks[k].get("text", "").strip()):
                    p_rows: List[str] = []
                    m = k + 1
                    while m < n and _is_decl_row(blocks[m].get("text", "").strip()):
                        p_rows.append(blocks[m].get("text", "").strip())
                        m += 1
                    if p_rows and max(len(s_rows), len(d_rows), len(p_rows)) <= 10:
                        out.append({"type": "table_row", "text": "| Sing. | Dual | Plur. |"})
                        max_r = max(len(s_rows), len(d_rows), len(p_rows))
                        for r_i in range(max_r):
                            c1 = s_rows[r_i].replace("|", "/") if r_i < len(s_rows) else ""
                            c2 = d_rows[r_i].replace("|", "/") if r_i < len(d_rows) else ""
                            c3 = p_rows[r_i].replace("|", "/") if r_i < len(p_rows) else ""
                            out.append({"type": "table_row", "text": f"| {c1} | {c2} | {c3} |"})
                        added += max_r + 1
                        i = m
                        continue
        out.append(blocks[i])
        i += 1
    return out, added


def _split_fused_decl_row(txt: str) -> Optional[List[str]]:
    """Split a fused horizontal declension row like 'N. कविः कवयः पशुः पशवः' into cells."""
    if not txt or "\n" in txt or len(txt) > 75:
        return None
    if _MULTI_NUM_HDR_RE.match(txt):
        parts = txt.split()
        return [""] + parts if len(parts) >= 2 else None
    m = _CASE_PREFIX_RE.match(txt)
    if not m:
        return None
    label = m.group(1).strip()
    # Must end with '.' or be multi-part case label like 'N. A. V.' to avoid matching numbered prose
    if "." not in label:
        return None
    rest = m.group(2).strip()
    tokens = rest.split()
    if len(tokens) in (2, 3, 4) and not any(t in ("und", "oder", "wie", "mit", "von", "zu") for t in tokens):
        return [label] + tokens
    return None


def reconstruct_table_rows_from_ref(
    body_blocks: List[Dict[str, Any]],
    ref_page: Any,
) -> Optional[List[Dict[str, Any]]]:
    """Reconstruct multi-column grammar tables from flat OCR cell blocks using structural row markers."""
    if len(body_blocks) < 8 or any(b.get("type") == "table_row" for b in body_blocks):
        return None

    h = float(ref_page.rect.height)
    words = sorted(
        [wd for wd in ref_page.get_text("words") if 55 < wd[1] < h - 55],
        key=lambda x: (x[1], x[0]),
    )
    if len(words) < 20:
        return None

    rows: List[List[Any]] = []
    for wd in words:
        if not rows or abs(wd[1] - rows[-1][0][1]) > 5.0:
            rows.append([wd])
        else:
            rows[-1].append(wd)

    wide_rows = sum(
        1 for r in rows if len(r) >= 3 and (max(w[2] for w in r) - min(w[0] for w in r)) > 180
    )
    if wide_rows < 4:
        return None

    # Pre-pass: collapse column-major vertical Sing./Dual/Plur. declension blocks
    work_blocks, collapsed_rows = _collapse_vertical_declension(body_blocks)

    out: List[Dict[str, Any]] = []
    i = 0
    n = len(work_blocks)
    in_table = False
    reconstructed_rows = collapsed_rows

    while i < n:
        if work_blocks[i].get("type") == "table_row":
            out.append(work_blocks[i])
            i += 1
            continue
        txt = work_blocks[i].get("text", "").strip()
        if _MULTI_NUM_HDR_RE.match(txt):
            cells = _split_fused_decl_row(txt)
            if cells:
                out.append({"type": "table_row", "text": "| " + " | ".join(cells) + " |"})
                reconstructed_rows += 1
                i += 1
                continue
        fused = _split_fused_decl_row(txt)
        if fused and len(fused) >= 3:
            # Verify at least one adjacent block is also a declension row/header
            prev_t = work_blocks[i - 1].get("text", "").strip() if i > 0 else ""
            next_t = work_blocks[i + 1].get("text", "").strip() if i + 1 < n else ""
            if (
                _split_fused_decl_row(prev_t)
                or _split_fused_decl_row(next_t)
                or _COL_NUM_HDR_RE.match(prev_t)
                or _MULTI_NUM_HDR_RE.match(prev_t)
            ):
                out.append({"type": "table_row", "text": "| " + " | ".join(fused) + " |"})
                reconstructed_rows += 1
                i += 1
                continue
        if _HDR_CELL_RE.match(txt):
            hdr_cells: List[str] = []
            j = i
            while j < n and _HDR_CELL_RE.match(work_blocks[j].get("text", "").strip()):
                hdr_cells.append(work_blocks[j].get("text", "").strip())
                j += 1
            if len(hdr_cells) >= 2:
                out.append({"type": "table_row", "text": "| " + " | ".join(hdr_cells) + " |"})
                in_table = True
                reconstructed_rows += 1
                i = j
                continue

        if _TABLE_SUBHDR_RE.match(txt):
            in_table = True
            out.append(work_blocks[i])
            i += 1
            continue

        if in_table:
            if len(txt) > 55 or _SECTION_STOP_RE.match(txt):
                in_table = False
                out.append(work_blocks[i])
                i += 1
                continue
            if _ROW_START_RE.match(txt):
                row_cells = [txt.replace("|", "/")]
                j = i + 1
                while j < n:
                    ntxt = work_blocks[j].get("text", "").strip()
                    if (
                        len(ntxt) > 45
                        or "\n" in ntxt
                        or _HDR_CELL_RE.match(ntxt)
                        or _ROW_START_RE.match(ntxt)
                        or _SECTION_STOP_RE.match(ntxt)
                        or _TABLE_SUBHDR_RE.match(ntxt)
                        or (ntxt.startswith("(") and ntxt.endswith(")"))
                    ):
                        break
                    row_cells.append(ntxt.replace("|", "/"))
                    j += 1
                if len(row_cells) >= 2:
                    out.append({"type": "table_row", "text": "| " + " | ".join(row_cells) + " |"})
                    reconstructed_rows += 1
                    i = j
                    continue
            elif txt.startswith("(") and txt.endswith(")"):
                paren_cells = [txt.replace("|", "/")]
                j = i + 1
                while j < n:
                    ntxt = work_blocks[j].get("text", "").strip()
                    if not (ntxt.startswith("(") and ntxt.endswith(")")):
                        break
                    paren_cells.append(ntxt.replace("|", "/"))
                    j += 1
                if len(paren_cells) >= 2:
                    prev_is_6col = bool(out and out[-1].get("type") == "table_row" and out[-1].get("text", "").count("|") == 7)
                    if prev_is_6col and len(paren_cells) == 4:
                        aligned_p = ["", paren_cells[0], paren_cells[1], "", paren_cells[2], paren_cells[3]]
                        out.append({"type": "table_row", "text": "| " + " | ".join(aligned_p) + " |"})
                    elif prev_is_6col and len(paren_cells) == 2:
                        aligned_p = ["", paren_cells[0], paren_cells[1], "", "", ""]
                        out.append({"type": "table_row", "text": "| " + " | ".join(aligned_p) + " |"})
                    else:
                        out.append({"type": "table_row", "text": "| " + " | ".join(paren_cells) + " |"})
                    reconstructed_rows += 1
                    i = j
                    continue

        out.append(work_blocks[i])
        i += 1

    return out if reconstructed_rows >= 4 else None


def get_ref_page_top_offset(ref_page: Any, top_safe: float) -> float:
    """Measure extra top whitespace before the first body line on title/chapter pages."""
    if ref_page is None:
        return 0.0
    words = [w for w in ref_page.get_text("words") if w[1] >= 52.0]
    if not words:
        return 0.0
    first_y = min(float(w[1]) for w in words)
    delta = first_y - float(top_safe)
    if 16.0 <= delta <= 140.0:
        return round(delta, 1)
    return 0.0


def _get_ref_visual_lines(ref_page: Any, min_words: int = 3) -> List[List[Any]]:
    """Extract sorted visual lines from the body area of ref_page."""
    if ref_page is None:
        return []
    h = float(ref_page.rect.height)
    words = sorted(
        [w for w in ref_page.get_text("words") if 52.0 <= w[1] < h - 42.0],
        key=lambda x: (x[1], x[0]),
    )
    if len(words) < min_words:
        return []
    vlines: List[List[Any]] = []
    for w in words:
        if not vlines or abs(w[1] - vlines[-1][0][1]) > 5.0:
            vlines.append([w])
        else:
            vlines[-1].append(w)
    return vlines


def _match_ref_line(
    block_text: str,
    vlines: List[List[Any]],
    *,
    concat_len: int = 14,
    limit: Optional[int] = None,
) -> Optional[Tuple[int, List[Any], str]]:
    """Find the first visual line matching block_text's opening tokens."""
    if not block_text or not vlines:
        return None
    clean = re.sub(r"\s+", " ", block_text).strip()
    toks = [_norm_tok(t) for t in clean.split() if _norm_tok(t)]
    if not toks:
        return None
    t0 = toks[0]
    t1 = toks[1] if len(toks) > 1 else ""
    t_concat = "".join(toks[:3])[:concat_len]
    search_lines = vlines[:limit] if limit is not None else vlines
    for idx_ln, ln in enumerate(search_lines):
        ln_toks = [_norm_tok(w[4]) for w in ln if _norm_tok(w[4])]
        if not ln_toks:
            continue
        if (
            (ln_toks[0] == t0 and (not t1 or len(ln_toks) == 1 or ln_toks[1] == t1))
            or (len(t_concat) >= 4 and "".join(ln_toks).startswith(t_concat))
        ):
            return idx_ln, ln, clean
    return None


def get_ref_block_alignment(block_text: str, ref_page: Any) -> Optional[str]:
    """Infer 'center', 'flush', or 'indent' for a bbox-less block from ref_page line geometry."""
    vlines = _get_ref_visual_lines(ref_page, min_words=3)
    if not vlines:
        return None

    line_x0s = [min(w[0] for w in ln) for ln in vlines]
    line_x1s = [max(w[2] for w in ln) for ln in vlines]
    body_left = min(line_x0s)
    body_right = max(line_x1s)
    body_center = (body_left + body_right) / 2.0

    match = _match_ref_line(block_text, vlines, concat_len=16)
    if match is None:
        return None
    _, matched_ln, clean = match

    lx0 = min(w[0] for w in matched_ln)
    lx1 = max(w[2] for w in matched_ln)
    l_center = (lx0 + lx1) / 2.0
    if (
        "\n" not in block_text
        and len(clean) <= 65
        and abs(l_center - body_center) <= 22.0
        and lx0 >= body_left + 20.0
        and lx1 <= body_right - 15.0
    ):
        return "center"
    if lx0 <= body_left + 7.0:
        return "flush"
    if lx0 >= body_left + 10.0:
        return "indent"
    return None


def get_ref_block_left_indent_pt(block_text: str, ref_page: Any) -> float:
    """Measure exact left indent (x0 - body_left) in points for a block/table row from ref_page."""
    vlines = _get_ref_visual_lines(ref_page, min_words=3)
    if not vlines:
        return 0.0
    body_left = min(min(w[0] for w in ln) for ln in vlines)
    match = _match_ref_line(block_text, vlines, concat_len=14)
    if match is None:
        return 0.0
    _, ln, _ = match
    return round(max(0.0, min(w[0] for w in ln) - body_left), 1)


def get_ref_heading_below_gap_pt(heading_text: str, ref_page: Any) -> float:
    """Measure extra vertical whitespace below a heading before the next body line in ref_page."""
    vlines = _get_ref_visual_lines(ref_page, min_words=4)
    if len(vlines) < 2:
        return 0.0
    match = _match_ref_line(heading_text, vlines, concat_len=14, limit=len(vlines) - 1)
    if match is None:
        return 0.0
    idx_ln, ln, _ = match
    h_y1 = max(float(w[3]) for w in ln)
    nxt_y0 = min(float(w[1]) for w in vlines[idx_ln + 1])
    gap = nxt_y0 - h_y1
    if 12.0 <= gap <= 60.0:
        return round(gap, 1)
    return 0.0
