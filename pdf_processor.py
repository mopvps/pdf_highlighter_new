"""
Core PDF processing: font extraction + style-driven highlighting.
Bold/Italic are decided by a user-editable font->style map (not regex on
the font name), which lets fonts with no "Bold"/"Italic" in their name
still get flagged correctly. Underline / superscript / subscript /
HTML-entity / cross-reference detection stays automatic, same as before.
"""
import os
import re
import json
import fitz  # PyMuPDF

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Heuristic used only to pre-check boxes with a sensible default the
# first time a font is seen. The user can override every checkbox.
BOLD_RE = re.compile(
    r'(bold|bol(?!e)|[-_]bd|heavy|black(?!board)|'
    r'extrabld|ultrabold|demibold|demi(?!c)|semibold|semibld|'
    r'extrabol|ultrabol|thick|cmbx)', re.IGNORECASE)
ITALIC_RE = re.compile(
    r'(italic|ita(?=[^l]|$)|(?<=[Bb]ol)ita|(?<=[Rr]eg)ita|'
    r'oblique|obl(?=[^i]|$)|[-_]it(?=[a-zA-Z_\-]|$)|boldit|'
    r'slanted|inclined|cmti|cmmi)', re.IGNORECASE)

REFERENCE_RE = re.compile(
    r'(?<![A-Za-z])('
    r'Figure|Fig\.|Illustration|Illus\.|Ill\.|Chapter|Ch\.|Section|Sect\.|Sec\.'
    r'|Appendix|App\.|Algorithm|Algo\.|Exercise|Equation|Eq\.|Footnote|Theorem|Thm\.'
    r'|Listing|List\.|Problem|Prob\.|Example|Ex\.|Article|Art\.|Exhibit|Formula|Diagram'
    r'|Sidebar|Annex|Amendment|Schedule|Clause|Specimen|Solution|Sample|Stanza|Scene|Verse'
    r'|Volume|Vol\.|Plate|Pl\.|Table|Tab\.|Graph|Chart|Image|Scheme|Lemma|Proof|Answer'
    r'|Panel'
    r')(?![A-Za-z])[\s\-\.]*(\d[\d\.]*[A-Za-z]?)', re.IGNORECASE)

HL_COLORS = {
    "bold":      (1.00, 0.92, 0.23),
    "italic":    (0.49, 0.91, 0.49),
    "sup":       (0.40, 0.75, 1.00),
    "sub":       (1.00, 0.60, 0.20),
    "underline": (0.85, 0.50, 1.00),
    "entity":    (1.00, 0.41, 0.71),
    "reference": (0.80, 0.52, 0.25),
}

# All 5 server-side-togglable categories; bold/italic are always on
# (they're driven by the per-font checkboxes, not a global toggle).
TOGGLE_KEYS = ("entity", "underline", "sup", "sub", "reference")
DEFAULT_TOGGLES = {k: True for k in TOGGLE_KEYS}


def _add_hl(page, bbox, color, opacity=None):
    """Safely add a highlight; skip empty/invalid rects instead of crashing."""
    try:
        r = fitz.Rect(bbox)
        r.normalize()
        if r.is_empty or r.is_infinite or r.width < 0.5 or r.height < 0.5:
            return None
        a = page.add_highlight_annot(r)
        a.set_colors(stroke=color)
        if opacity is not None:
            a.update(opacity=opacity)
        else:
            a.update()
        return a
    except Exception:
        return None


def load_entities():
    json_path = os.path.join(BASE_DIR, "entities.json")
    if not os.path.exists(json_path):
        return {}
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        entity_map = {}
        for item in data:
            char = item.get("Entity Name", "")
            if not char or char == " ":
                continue
            entity_map[char] = {
                "name": item.get("Character", ""),
                "decimal": item.get("Decimal", ""),
                "hex": item.get("Hexadecimal", ""),
            }
        return entity_map
    except Exception:
        return {}


def extract_fonts(doc):
    """
    Returns a dict: { font_name: {"bold": bool, "italic": bool, "count": int} }
    'count' is how many spans use that font, "bold"/"italic" are just
    sensible defaults guessed from the font name, ready to be overridden.
    """
    fonts = {}
    for page in doc:
        d = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
        for block in d.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    if not span.get("text", "").strip():
                        continue
                    font = span.get("font", "Unknown")
                    if font not in fonts:
                        fonts[font] = {
                            "bold": bool(BOLD_RE.search(font)),
                            "italic": bool(ITALIC_RE.search(font)),
                            "count": 0,
                        }
                    fonts[font]["count"] += 1
    return fonts


def get_underline_rects(page):
    """Horizontal-rule style drawings used as underlines: thin stroked
    rects, thin filled rects, and horizontal 'l' (line) items."""
    result = []
    pw = page.rect.width

    def _consider(r, color):
        if r is None:
            return
        h = abs(r.y1 - r.y0)
        w = abs(r.x1 - r.x0)
        if h < 2 and w > 10:
            if r.x0 < 0 or r.x1 > pw:
                return
            c = color or (1, 1, 1)
            try:
                if sum(c) / len(c) < 0.8:
                    result.append(r)
            except Exception:
                pass

    for d in page.get_drawings():
        dtype = d.get("type")
        if dtype == "s":
            _consider(d.get("rect"), d.get("color"))
        elif dtype in ("f", "fs"):
            _consider(d.get("rect"), d.get("fill"))

        for item in d.get("items", []):
            if item and item[0] == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.y - p2.y) < 2 and abs(p1.x - p2.x) > 10:
                    r = fitz.Rect(min(p1.x, p2.x), min(p1.y, p2.y) - 1,
                                  max(p1.x, p2.x), max(p1.y, p2.y) + 1)
                    color = d.get("color") if dtype == "s" else d.get("fill")
                    _consider(r, color)
    return result


def span_has_underline(bbox, ul_rects, tol=4):
    sx0, sy0, sx1, sy1 = bbox
    for ur in ul_rects:
        if abs(ur.y0 - sy1) < tol and ur.x0 < sx1 and ur.x1 > sx0:
            return True
    return False


def _page_rawdict(page):
    try:
        return page.get_text("rawdict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
    except Exception:
        return {"blocks": []}


def _median_char_size(raw):
    """Median per-char bbox height, used to sanity-check entity/
    reference boxes against obviously-wrong (line/block-sized) bboxes."""
    heights = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    b = ch.get("bbox")
                    if not b:
                        continue
                    w = b[2] - b[0]
                    h = b[3] - b[1]
                    if w > 0 and h > 0:
                        heights.append(h)
    if not heights:
        return 12.0
    heights.sort()
    return heights[len(heights) // 2]


def _bbox_is_char_sized(bbox, median_char_h, factor=3.0):
    """Reject a bbox whose width/height is far larger than a single
    character — a sign it's actually a line/block bbox, not one char."""
    if median_char_h <= 0:
        return True
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    return w <= median_char_h * factor and h <= median_char_h * factor


def _bbox_height_is_sane(bbox, median_char_h, factor=3.0):
    """Like _bbox_is_char_sized but only checks height — for boxes
    (e.g. multi-char reference matches) that may legitimately be wide."""
    if median_char_h <= 0:
        return True
    h = bbox[3] - bbox[1]
    return h <= median_char_h * factor


def get_entity_char_bboxes_raw(raw, entity_map):
    """entity_map lookup over an already-fetched rawdict."""
    if not entity_map:
        return []
    results = []
    median_char_h = _median_char_size(raw)
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                for ch in span.get("chars", []):
                    c = ch.get("c", "")
                    if c not in entity_map:
                        continue
                    raw_bbox = ch.get("bbox", [0, 0, 0, 0])
                    if not _bbox_is_char_sized(raw_bbox, median_char_h):
                        continue
                    bbox = fitz.Rect(raw_bbox)
                    if bbox.is_empty or bbox.is_infinite:
                        continue
                    results.append((bbox, c, entity_map[c]))
    return results


def _line_chars(line):
    """Flatten a rawdict line's chars (across spans) into (char, bbox) tuples,
    preserving reading order, for whole-line reference matching."""
    out = []
    for span in line.get("spans", []):
        for ch in span.get("chars", []):
            out.append((ch.get("c", ""), ch.get("bbox", [0, 0, 0, 0])))
    return out


def _line_reference_bboxes(line, median_size):
    """Find REFERENCE_RE matches across the whole line's text (so refs split
    across spans are still caught), return list of char-union bboxes, with a
    trailing '.' on the number part stripped."""
    chars = _line_chars(line)
    if not chars:
        return []
    text = "".join(c for c, _ in chars)
    out = []
    for match in REFERENCE_RE.finditer(text):
        start, end = match.start(), match.end()
        # strip a trailing '.' from the matched span (e.g. "Figure 1." -> "Figure 1")
        while end > start and text[end - 1] == '.':
            end -= 1
        if end <= start:
            continue
        boxes = [chars[i][1] for i in range(start, end) if chars[i][0].strip()]
        if not boxes:
            continue
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[2] for b in boxes)
        y1 = max(b[3] for b in boxes)
        bbox = [x0, y0, x1, y1]
        if _bbox_height_is_sane(bbox, median_size):
            out.append(bbox)
    return out


def merge_adjacent_spans(spans_on_line):
    """
    Merge consecutive spans on one line into runs when same font and
    horizontally adjacent (gap < ~1.5x avg char width). Keeps normal
    word-spacing merged, splits real gaps/new columns. Spans flagged
    sup/sub are never merged with their neighbours, so their bold/italic
    highlight stays separate from the rest of the run.
    """
    if not spans_on_line:
        return []
    merged = []
    cur = dict(spans_on_line[0])
    cur["_orig"] = [spans_on_line[0]]
    for span in spans_on_line[1:]:
        cur_bbox = cur["bbox"]
        bbox = span["bbox"]
        text = cur.get("text", "")
        avg_char_w = (cur_bbox[2] - cur_bbox[0]) / max(len(text), 1)
        gap = bbox[0] - cur_bbox[2]
        mergeable = (span.get("font") == cur.get("font")
                     and gap < max(avg_char_w * 1.5, 2.0)
                     and not span.get("_supsub") and not cur.get("_supsub"))
        if mergeable:
            cur["bbox"] = [
                min(cur_bbox[0], bbox[0]),
                min(cur_bbox[1], bbox[1]),
                max(cur_bbox[2], bbox[2]),
                max(cur_bbox[3], bbox[3]),
            ]
            cur["text"] = cur.get("text", "") + span.get("text", "")
            cur["_orig"].append(span)
        else:
            merged.append(cur)
            cur = dict(span)
            cur["_orig"] = [span]
    merged.append(cur)
    return merged


def _compute_sup_sub(block, median_size):
    """
    Flag sup/sub per span in a block. Primary rule: small vs. page median
    AND off-center vs. its own line. Secondary rule: small vs. page median
    AND off-center vs. the baseline of normal-size spans in the same block
    (catches cases where a whole short line is offset). Whole lines of
    small text (footnotes etc.) are never flagged: a line only qualifies if
    the block has at least one normal-size span.
    """
    lines = block.get("lines", [])
    block_normal_mids = []
    for line in lines:
        for span in line.get("spans", []):
            if not span.get("text", "").strip():
                continue
            if span.get("size", 12) >= median_size * 0.80:
                bbox = span.get("bbox", [0, 0, 0, 0])
                block_normal_mids.append((bbox[1] + bbox[3]) / 2)
    has_normal = len(block_normal_mids) > 0
    block_mid = sum(block_normal_mids) / len(block_normal_mids) if block_normal_mids else None

    flags = {}  # id(span) -> (is_sup, is_sub)
    for line in lines:
        line_bbox = line.get("bbox", [0, 0, 0, 0])
        line_h = line_bbox[3] - line_bbox[1]
        line_mid = (line_bbox[1] + line_bbox[3]) / 2
        line_spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
        line_has_normal = any(s.get("size", 12) >= median_size * 0.80 for s in line_spans)

        for span in line_spans:
            size = span.get("size", 12)
            bbox = span.get("bbox", [0, 0, 0, 0])
            span_mid = (bbox[1] + bbox[3]) / 2
            is_small = size < median_size * 0.80
            is_sup = is_sub = False

            if is_small and line_h > 2 and line_has_normal:
                is_sup = span_mid < line_mid - line_h * 0.1
                is_sub = span_mid > line_mid + line_h * 0.1

            if not (is_sup or is_sub) and is_small and has_normal:
                # fallback vs. block-level normal baseline
                if span_mid < block_mid - median_size * 0.15:
                    is_sup = True
                elif span_mid > block_mid + median_size * 0.15:
                    is_sub = True

            flags[id(span)] = (is_sup, is_sub)
    return flags


def build_page_data(doc, entity_map=None, toggles=None):
    """
    Client-side-overlay data: no PDF is modified. Returns one dict per
    page with the page size (in PDF points) and every span's bbox +
    font + the styles that are NOT user-togglable (underline/sup/sub).
    Bold/Italic are decided in the browser from the font-checkbox state.
    """
    if entity_map is None:
        entity_map = {}
    if toggles is None:
        toggles = DEFAULT_TOGGLES
    pages = []
    for page in doc:
        page_dict = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
        blocks = page_dict.get("blocks", [])
        ul_rects = get_underline_rects(page)
        raw = _page_rawdict(page)
        median_char_h = _median_char_size(raw)

        all_sizes = []
        for b in blocks:
            if b.get("type") != 0:
                continue
            for line in b.get("lines", []):
                for span in line.get("spans", []):
                    if span.get("text", "").strip():
                        all_sizes.append(span.get("size", 12))
        median_size = sorted(all_sizes)[len(all_sizes) // 2] if all_sizes else 12

        spans_out = []
        refs_out = []
        raw_blocks = raw.get("blocks", [])

        for bi, b in enumerate(blocks):
            if b.get("type") != 0:
                continue
            sup_sub_flags = _compute_sup_sub(b, median_size)
            raw_block = raw_blocks[bi] if bi < len(raw_blocks) and raw_blocks[bi].get("type") == 0 else None
            raw_lines = raw_block.get("lines", []) if raw_block else []

            for li, line in enumerate(b.get("lines", [])):
                for span in line.get("spans", []):
                    text = span.get("text", "").strip()
                    if not text:
                        continue
                    font = span.get("font", "Unknown")
                    bbox = span.get("bbox", [0, 0, 0, 0])
                    is_underline = toggles.get("underline", True) and span_has_underline(bbox, ul_rects)
                    is_sup, is_sub = sup_sub_flags.get(id(span), (False, False))
                    is_sup = is_sup and toggles.get("sup", True)
                    is_sub = is_sub and toggles.get("sub", True)
                    is_underline = is_underline and not (is_sup or is_sub)

                    spans_out.append({
                        "font": font,
                        "bbox": [bbox[0], bbox[1], bbox[2], bbox[3]],
                        "underline": is_underline,
                        "sup": is_sup,
                        "sub": is_sub,
                    })

                if toggles.get("reference", True) and li < len(raw_lines):
                    refs_out.extend(_line_reference_bboxes(raw_lines[li], median_size))

        entities_out = []
        if toggles.get("entity", True) and entity_map:
            entity_results = get_entity_char_bboxes_raw(raw, entity_map)
            entities_out = [[b.x0, b.y0, b.x1, b.y1] for (b, c, info) in entity_results]

        pages.append({
            "width": page.rect.width,
            "height": page.rect.height,
            "spans": spans_out,
            "references": refs_out,
            "entities": entities_out,
        })
    return pages


def render_page_png(doc, index, out_path, scale=2.0):
    page = doc[index]
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
    pix.save(out_path)


def highlight_pdf(input_path, output_path, font_styles, entity_map=None, toggles=None):
    """
    font_styles: { font_name: {"bold": bool, "italic": bool} }
    Styles for a font not present in the dict default to False/False.
    toggles: { "entity"/"underline"/"sup"/"sub"/"reference": bool }, all
    True by default; a False category is skipped entirely in the output.
    """
    if entity_map is None:
        entity_map = {}
    if toggles is None:
        toggles = DEFAULT_TOGGLES
    doc = fitz.open(input_path)
    stats = {k: 0 for k in HL_COLORS}

    for page in doc:
        page_dict = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
        blocks = page_dict.get("blocks", [])
        ul_rects = get_underline_rects(page)
        raw = _page_rawdict(page)

        all_sizes = []
        for b in blocks:
            if b.get("type") != 0:
                continue
            for line in b.get("lines", []):
                for span in line.get("spans", []):
                    if span.get("text", "").strip():
                        all_sizes.append(span.get("size", 12))
        if not all_sizes:
            if toggles.get("entity", True) and entity_map:
                entity_results = get_entity_char_bboxes_raw(raw, entity_map)
                _highlight_entities(page, entity_results, stats)
            continue
        median_size = sorted(all_sizes)[len(all_sizes) // 2]
        raw_blocks = raw.get("blocks", [])

        for bi, b in enumerate(blocks):
            if b.get("type") != 0:
                continue
            sup_sub_flags = _compute_sup_sub(b, median_size)
            raw_block = raw_blocks[bi] if bi < len(raw_blocks) and raw_blocks[bi].get("type") == 0 else None
            raw_lines = raw_block.get("lines", []) if raw_block else []

            for li, line in enumerate(b.get("lines", [])):
                sup_sub_applied = {}

                for span in line.get("spans", []):
                    text = span.get("text", "").strip()
                    if not text:
                        continue
                    bbox = span.get("bbox", [0, 0, 0, 0])
                    rect = fitz.Rect(bbox)

                    is_sup, is_sub = sup_sub_flags.get(id(span), (False, False))
                    is_underline = span_has_underline(bbox, ul_rects) and not (is_sup or is_sub)
                    span["_supsub"] = is_sup or is_sub

                    applied = False
                    if is_sup and toggles.get("sup", True):
                        a = _add_hl(page, rect, HL_COLORS["sup"])
                        if a:
                            stats["sup"] += 1
                        applied = is_sup
                    elif is_sub and toggles.get("sub", True):
                        a = _add_hl(page, rect, HL_COLORS["sub"])
                        if a:
                            stats["sub"] += 1
                        applied = is_sub
                    elif is_sup or is_sub:
                        applied = True  # category toggled off, but still "consumed"
                    if is_underline and not applied and toggles.get("underline", True):
                        a = _add_hl(page, rect, HL_COLORS["underline"])
                        if a:
                            stats["underline"] += 1
                    sup_sub_applied[id(span)] = is_sup or is_sub

                if toggles.get("reference", True) and li < len(raw_lines):
                    for ref_bbox in _line_reference_bboxes(raw_lines[li], median_size):
                        a = _add_hl(page, ref_bbox, HL_COLORS["reference"], 0.5)
                        if a:
                            stats["reference"] += 1

                raw_spans = [s for s in line.get("spans", []) if s.get("text", "").strip()]
                for run in merge_adjacent_spans(raw_spans):
                    font = run.get("font", "Unknown")
                    bbox = run.get("bbox", [0, 0, 0, 0])
                    rect = fitz.Rect(bbox)
                    style = font_styles.get(font, {})
                    is_bold = bool(style.get("bold", False))
                    is_italic = bool(style.get("italic", False))
                    run_has_sup_sub = any(sup_sub_applied.get(id(s)) for s in run.get("_orig", []))
                    if run_has_sup_sub:
                        continue
                    if is_bold:
                        a = _add_hl(page, rect, HL_COLORS["bold"])
                        if a:
                            stats["bold"] += 1
                    if is_italic:
                        a = _add_hl(page, rect, HL_COLORS["italic"])
                        if a:
                            stats["italic"] += 1

        if toggles.get("entity", True) and entity_map:
            entity_results = get_entity_char_bboxes_raw(raw, entity_map)
            _highlight_entities(page, entity_results, stats)

    doc.save(output_path, garbage=4, deflate=True)
    doc.close()
    return stats


def _highlight_entities(page, entity_results, stats):
    for (bbox, c, info) in entity_results:
        a = _add_hl(page, bbox, HL_COLORS["entity"], 0.6)
        if a:
            popup_text = f"Entity  : {c}\nName    : {info['name']}\nDec     : {info['decimal']}\nHex     : {info['hex']}"
            a.set_info(title="HTML Entity", content=popup_text)
            a.update(opacity=0.6)
            stats["entity"] += 1
