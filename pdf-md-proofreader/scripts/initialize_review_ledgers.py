from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import check_run_state
from _atomic_io import atomic_write_json, atomic_write_text


STATE_VERSION = "1.0"
REFERENCE_HEADING_EXACT = {"references", "bibliography", "\u53c2\u8003\u6587\u732e"}
REFERENCE_HEADING_RE = re.compile(r"^#{1,6}\s*(references|bibliography|\u53c2\u8003\u6587\u732e)\b", re.I)
ENDNOTE_HEADING_RE = re.compile(r"^#{1,6}\s*(footnotes?|endnotes?|notes?|\u811a\u6ce8|\u6ce8\u91ca)\b", re.I)
FOOTNOTE_MARKER_CHARS = r"0-9A-Za-z*\u2460-\u24FF\uFF10-\uFF19"
FOOTNOTE_MARKER_PATTERN = rf"[{FOOTNOTE_MARKER_CHARS}]+"
ENCLOSED_FOOTNOTE_MARKER_PATTERN = r"[\u2460-\u24FF]"
REFERENCE_ENTRY_START_RE = re.compile(r"^(?:[-*]\s+|\[\d+\]\s*|\d{1,4}[\.)]\s+)")
ENDNOTE_LINE_MARKER_RE = re.compile(
    r"^\s*(?:[-*]\s*)?"
    rf"(?:<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>"
    r"|\[\^([^\]]+)\]\s*:?"
    rf"|\[({FOOTNOTE_MARKER_PATTERN})\]\s*"
    rf"|({FOOTNOTE_MARKER_PATTERN})[\.)\u3001\uff0e:：]"
    rf"|({ENCLOSED_FOOTNOTE_MARKER_PATTERN}{{1,4}}))\s+",
    re.I,
)
TABLE_NOTE_RE = re.compile(
    r"^(?:notes?|note|source|sources|\u6ce8|\u8868\u6ce8|\u8bf4\u660e)\s*[:\uff1a]",
    re.I,
)
FIGURE_LABEL_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*)?\s*(?:fig(?:ure)?\.?|fig|figure|\u56fe)\s*"
    r"[A-Za-z]?\d+(?:\.\d+)?(?:\s*[\-\u2013\u2014]\s*[A-Za-z]?\d+(?:\.\d+)?)?"
    r"(?:\s*[\.:]\s*|\s+|$)",
    re.I,
)
FIGURE_BODY_REFERENCE_RE = re.compile(
    r"^\s*(?:fig(?:ure)?\.?|figure)\s+[A-Za-z]?\d+(?:\.\d+)?\s+"
    r"(?:shows?|reports?|presents?|illustrates?|depicts?|plots?|displays?|indicates?|"
    r"suggests?|provides?|describes?|compares?|summarizes?)\b",
    re.I,
)


def optional_fitz():
    try:
        import fitz  # type: ignore

        return fitz
    except Exception:
        return None


def optional_pypdf():
    try:
        import pypdf  # type: ignore

        return pypdf
    except Exception:
        return None


def optional_pdfplumber():
    try:
        import pdfplumber  # type: ignore

        return pdfplumber
    except Exception:
        return None


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def iter_pipe_tables(text: str) -> list[tuple[int, int, list[str]]]:
    tables: list[tuple[int, int, list[str]]] = []
    cur: list[str] = []
    start_line = 0
    for line_no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            if not cur:
                start_line = line_no
            cur.append(line)
        elif cur:
            tables.append((start_line, line_no - 1, cur))
            cur = []
    if cur:
        tables.append((start_line, start_line + len(cur) - 1, cur))
    return tables


def iter_html_tables(text: str) -> list[tuple[int, int, str]]:
    tables: list[tuple[int, int, str]] = []
    for match in re.finditer(r"<table\b.*?</table>", text, re.I | re.S):
        start = line_number_for_offset(text, match.start())
        end = line_number_for_offset(text, match.end())
        tables.append((start, end, match.group(0)))
    return tables


def table_line_ranges(text: str) -> list[tuple[int, int]]:
    ranges = [(start, end) for start, end, _block in iter_pipe_tables(text)]
    ranges.extend((start, end) for start, end, _block in iter_html_tables(text))
    return sorted(ranges)


def line_in_ranges(line_no: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= line_no <= end for start, end in ranges)


def endnote_section(lines: list[str]) -> tuple[int | None, int | None]:
    start: int | None = None
    end: int | None = None
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        lowered = stripped.lower()
        if start is None and ENDNOTE_HEADING_RE.match(stripped):
            start = line_no
            end = len(lines)
            continue
        if start is not None and line_no > start:
            if REFERENCE_HEADING_RE.match(stripped) or lowered in REFERENCE_HEADING_EXACT:
                end = line_no - 1
                break
    return start, end


def line_after_table(line_no: int, ranges: list[tuple[int, int]], max_after: int = 12) -> bool:
    return any(end < line_no <= end + max_after for _start, end in ranges)


def line_looks_like_table_note(line: str) -> bool:
    clean = re.sub(r"<[^>]+>", " ", line)
    clean = re.sub(r"[*_`]+", " ", clean)
    clean = " ".join(clean.split())
    return bool(TABLE_NOTE_RE.match(clean))


def footnote_location_for_line(line_no: int, line: str, table_ranges: list[tuple[int, int]]) -> str:
    if line_in_ranges(line_no, table_ranges) or line_looks_like_table_note(line):
        return "table_note"
    if line_after_table(line_no, table_ranges) and re.match(
        rf"\s*(?:<p[^>]*>\s*)?(?:<sup>\s*{FOOTNOTE_MARKER_PATTERN}\s*</sup>|\[\^[^\]]+\])\s*:?\s+",
        line,
        re.I,
    ):
        return "table_note"
    return "unknown"


TABLE_LABEL_RE = re.compile(
    r"\b(?:Appendix\s+)?(?:Table|Tab\.)\s*[A-Za-z]?\.?\d+(?:\.\d+)?[A-Za-z]?(?![A-Za-z0-9])"
    r"|(?:\u9644)?\u8868\s*[A-Za-z]?\d+[A-Za-z]?(?![A-Za-z0-9])",
    re.I,
)


def table_caption_before_with_line(lines: list[str], start_line: int) -> tuple[str, int | None]:
    def is_caption_boundary(raw: str, clean: str) -> bool:
        if not clean:
            return True
        if raw.startswith("|"):
            return True
        if re.search(r"<table\b|</table>", raw, re.I):
            return True
        if raw.startswith(("#", "$$", "```", "~~~")):
            return True
        if re.match(r"^\s*(?:[-*_]\s*){3,}$", raw):
            return True
        if re.match(r"^\s*(?:[-*+]\s+|\d{1,3}[\.)]\s+)", raw):
            return True
        if TABLE_LABEL_RE.search(clean) or FIGURE_LABEL_RE.match(clean):
            return True
        if line_looks_like_table_note(clean):
            return True
        if clean.startswith("("):
            return True
        if re.search(r"\\tag\{|\$\$|\\begin\{|\\end\{|\\frac|\\sum|\\prod|\\int", clean):
            return True
        return False

    for idx in range(start_line - 2, max(-1, start_line - 46), -1):
        if idx < len(lines):
            line = lines[idx].strip()
            clean = " ".join(re.sub(r"<[^>]+>", " ", line).split())
            if TABLE_LABEL_RE.search(clean):
                parts = [clean]
                for follow_idx in range(idx + 1, max(idx + 1, start_line - 1)):
                    follow = lines[follow_idx].strip()
                    follow_clean = " ".join(re.sub(r"<[^>]+>", " ", follow).split())
                    if is_caption_boundary(follow, follow_clean):
                        break
                    if len(parts) < 3:
                        parts.append(follow_clean)
                return " ".join(parts), idx + 1
    return "", None


def table_caption_before(lines: list[str], start_line: int) -> str:
    caption, _line = table_caption_before_with_line(lines, start_line)
    return caption


def normalize_search_text(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]+", "", value).lower()


def strip_inline_markup(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"[*_`]+", " ", value)
    return " ".join(value.split())


def table_label_variants(caption: str) -> list[str]:
    clean = strip_inline_markup(caption)
    variants: list[str] = []
    english_matches = list(re.finditer(
        r"\b((?:Appendix\s+)?(?:Table|Tab\.)\s*[A-Za-z]?\.?\d+(?:\.\d+)?[A-Za-z]?)(?![A-Za-z0-9])",
        clean,
        re.I,
    ))
    for match in english_matches[:1]:
        label = " ".join(match.group(1).split())
        label = re.sub(r"(?i)\b(Table|Tab\.)(?=[A-Za-z]\.?\d|\d)", r"\1 ", label)
        variants.append(label)
        canonical = re.sub(r"(?i)\bTab\.", "Table", label)
        if canonical != label:
            variants.append(canonical)
        no_dot = re.sub(r"(?i)\b(Table\s+[A-Za-z])\.(?=\d)", r"\1", canonical)
        if no_dot != canonical:
            variants.append(no_dot)
        with_dot = re.sub(r"(?i)\b(Table\s+[A-Za-z])(?=\d)", r"\1.", canonical)
        if with_dot != canonical:
            variants.append(with_dot)
        base = re.sub(r"^Appendix\s+", "", label, flags=re.I)
        if base != label:
            variants.append(base)
        canonical_base = re.sub(r"^Appendix\s+", "", canonical, flags=re.I)
        if canonical_base != canonical:
            variants.append(canonical_base)
    chinese_matches = [] if english_matches else list(
        re.finditer(r"((?:\u9644)?\u8868\s*[A-Za-z]?\d+[A-Za-z]?)(?![A-Za-z0-9])", clean)
    )
    for match in chinese_matches[:1]:
        label = re.sub(r"\s+", "", match.group(1))
        variants.append(label)
        if label.startswith("\u9644\u8868"):
            variants.append(label[1:])
    deduped: list[str] = []
    seen: set[str] = set()
    for variant in variants:
        key = normalize_search_text(variant)
        if key and key not in seen:
            seen.add(key)
            deduped.append(variant)
    return deduped


def page_has_caption_like_label(page_text: str, labels: list[str]) -> bool:
    normalized_labels = [normalize_search_text(label) for label in labels]
    for raw_line in page_text.splitlines():
        stripped = raw_line.strip()
        if not re.match(r"^(?:Appendix\s+)?(?:Table|Tab\.)\b|^(?:\u9644)?\u8868", stripped, re.I):
            continue
        if re.search(r"\b(?:Appendix\s+)?(?:Table|Tab\.)\s*[A-Za-z]?\.?\d+\s*[\-\u2013\u2014]\s*[A-Za-z]?\.?\d+", raw_line, re.I):
            continue
        line_norm = normalize_search_text(raw_line)
        if any(
            label
            and (
                line_norm.startswith(label)
                or line_norm.startswith(f"appendix{label}")
                or line_norm.startswith(f"\u9644{label}")
            )
            and not line_norm[len(label) :].startswith(("of", "in", "from", "reported", "reports"))
            for label in normalized_labels
        ):
            return True
    return False


def find_pdf_page_for_table_caption(page_texts: list[str], caption: str) -> int | None:
    labels = table_label_variants(caption)
    if not labels:
        return None
    if re.search(r"continued|\u7eed\u8868", caption, re.I):
        normalized_labels = [normalize_search_text(label) for label in labels]
        for page_no, text in enumerate(page_texts, 1):
            for raw_line in text.splitlines():
                line_norm = normalize_search_text(raw_line)
                if "continued" in raw_line.lower() or "\u7eed\u8868" in raw_line:
                    if any(label and line_norm.startswith(label) for label in normalized_labels):
                        return page_no
    for page_no, text in enumerate(page_texts, 1):
        if page_has_caption_like_label(text, labels):
            return page_no
    return None


def note_line_range_after(lines: list[str], end_line: int, max_after: int = 14) -> tuple[list[int], str]:
    if end_line < 1:
        return [], ""
    search_end = min(len(lines), end_line + max_after)
    for idx in range(end_line + 1, search_end + 1):
        line = lines[idx - 1].strip()
        if not line:
            continue
        if not line_looks_like_table_note(line):
            continue
        note_lines = [line]
        last = idx
        for follow_idx in range(idx + 1, min(len(lines), idx + max_after) + 1):
            follow = lines[follow_idx - 1].strip()
            if not follow:
                break
            if (
                re.match(r"^#{1,6}\s+", follow)
                or TABLE_LABEL_RE.search(strip_inline_markup(follow))
                or FIGURE_LABEL_RE.match(strip_inline_markup(follow))
                or follow.startswith("|")
                or re.search(r"<table\b|</table>", follow, re.I)
            ):
                break
            note_lines.append(follow)
            last = follow_idx
        return [idx, last], " ".join(note_lines)
    return [], ""


def pdf_note_snippet_for_table(page_text: str, caption: str) -> str:
    labels = table_label_variants(caption)
    if not page_text or not labels:
        return ""
    normalized_labels = [normalize_search_text(label) for label in labels]
    raw_lines = page_text.splitlines()
    label_line = None
    for idx, raw_line in enumerate(raw_lines):
        line_norm = normalize_search_text(raw_line)
        if any(label and (line_norm.startswith(label) or line_norm.startswith(f"appendix{label}")) for label in normalized_labels):
            label_line = idx
            break
    if label_line is None:
        return ""
    for idx in range(label_line + 1, min(len(raw_lines), label_line + 180)):
        line = raw_lines[idx].strip()
        if idx > label_line + 1 and table_label_variants(line):
            break
        if TABLE_NOTE_RE.match(line):
            snippet = [line]
            for follow in raw_lines[idx + 1 : min(len(raw_lines), idx + 6)]:
                follow = follow.strip()
                if not follow:
                    break
                if table_label_variants(follow) or FIGURE_LABEL_RE.match(follow):
                    break
                snippet.append(follow)
            return " ".join(snippet)
    return ""


def continuation_hint(lines: list[str], start_line: int, caption_line: int | None, caption: str) -> str:
    if re.search(r"continued|\u7eed\u8868", caption, re.I):
        return "continued"
    if caption_line is None:
        return ""
    between = " ".join(line.strip() for line in lines[caption_line:start_line - 1] if line.strip())
    if re.search(r"\bpanel\s+[A-Z]\b|continued|\u7eed\u8868", between, re.I):
        return "panel_or_continuation"
    return ""


def find_pdf_page_for_tag(page_texts: list[str], tag: str) -> int | None:
    if not tag:
        return None
    patterns = [f"({tag})", f"（{tag}）", tag]
    for page_no, text in enumerate(page_texts, 1):
        if any(p in text for p in patterns):
            return page_no
    return None


def pdf_page_texts(pdf_path: Path) -> tuple[int | None, list[str]]:
    fitz = optional_fitz()
    if fitz is not None:
        with fitz.open(pdf_path) as doc:
            return doc.page_count, [page.get_text("text") for page in doc]

    pypdf = optional_pypdf()
    if pypdf is not None:
        reader = pypdf.PdfReader(str(pdf_path))
        return len(reader.pages), [(page.extract_text() or "") for page in reader.pages]

    pdfplumber = optional_pdfplumber()
    if pdfplumber is not None:
        with pdfplumber.open(str(pdf_path)) as pdf:
            return len(pdf.pages), [(page.extract_text() or "") for page in pdf.pages]

    return None, []


def line_number_for_offset(text: str, offset: int) -> int:
    return text[:offset].count("\n") + 1


def build_formula_ledger(md: str, page_texts: list[str]) -> list[dict[str, Any]]:
    entries = []
    for idx, match in enumerate(re.finditer(r"\$\$(.*?)\$\$", md, re.S), 1):
        formula = " ".join(match.group(1).strip().split())
        line_no = line_number_for_offset(md, match.start())
        tag_match = re.search(r"\\tag\{([^}]+)\}", formula)
        tag = tag_match.group(1).strip() if tag_match else ""
        pdf_page = find_pdf_page_for_tag(page_texts, tag)
        entries.append(
            {
                "id": f"F{idx:03d}",
                "md_line": line_no,
                "pdf_page": pdf_page,
                "pdf_page_image": "",
                "pdf_equation_number": tag,
                "formula_verified": False,
                "formula_number_verified": False if tag else None,
                "draft_md_formula": formula,
                "corrected_formula": formula,
                "explanation_md_line_range": "",
                "explanation_pdf_page": pdf_page,
                "explanation_pdf_page_image": "",
                "explanation_verified": False,
                "explanation_visual_checked_by_main_agent": False,
                "explanation_not_applicable": False,
                "explanation_not_applicable_reason": "",
                "verification_status": "unverified",
                "visual_checked_by_main_agent": False,
                "notes": "Set verified only after inspecting the rendered PDF page, formula number, and the following variable explanation paragraph. Keep corrected_formula synchronized with final MD. If no explanation exists, set explanation_not_applicable=true and explain why.",
            }
        )
    return entries


def html_caption(block: str, lines: list[str], start_line: int) -> str:
    caption_match = re.search(r"<caption\b[^>]*>(.*?)</caption>", block, re.I | re.S)
    if caption_match:
        caption = re.sub(r"<[^>]+>", " ", caption_match.group(1))
        return " ".join(caption.split())
    return table_caption_before(lines, start_line)


def build_table_ledger(md: str, lines: list[str], page_texts: list[str]) -> list[dict[str, Any]]:
    entries = []
    for start, end, block in iter_pipe_tables(md):
        widths = [line.count("|") - 1 for line in block]
        separator_lines = [
            start + offset
            for offset, line in enumerate(block)
            if re.fullmatch(r"\s*\|[\s:\-|]+\|\s*", line)
        ]
        caption, caption_line = table_caption_before_with_line(lines, start)
        block_text = "\n".join(block)
        likely_complex = (
            bool(
                re.search(
                    r"\b(OLS|Poisson|R-squared|Observations|Fixed Effects|FE|Dependent variable|standard error)\b",
                    block_text,
                    re.I,
                )
            )
            or bool(separator_lines and separator_lines[0] != start + 1)
        )
        pdf_page = find_pdf_page_for_table_caption(page_texts, caption)
        md_note_line_range, md_note_preview = note_line_range_after(lines, end)
        pdf_note_snippet = (
            pdf_note_snippet_for_table(page_texts[pdf_page - 1], caption)
            if pdf_page and 1 <= pdf_page <= len(page_texts)
            else ""
        )
        entries.append(
            {
                "id": f"T{len(entries) + 1:03d}",
                "md_start_line": start,
                "md_end_line": end,
                "md_caption_line": caption_line,
                "md_note_line_range": md_note_line_range,
                "md_note_text_preview": md_note_preview[:500],
                "source_format": "pipe",
                "pdf_page_range": str(pdf_page) if pdf_page else "",
                "pdf_page_image": "",
                "pdf_page_images": [],
                "pdf_note_present": bool(pdf_note_snippet),
                "pdf_note_snippet": pdf_note_snippet[:500],
                "caption": caption,
                "caption_status": "identified" if caption else "missing",
                "continuation_of_table": continuation_hint(lines, start, caption_line, caption),
                "table_label_variants": table_label_variants(caption),
                "representation": "html-required" if likely_complex else "pipe",
                "pipe_separator_line": separator_lines[0] if separator_lines else None,
                "pipe_separator_is_second_line": bool(separator_lines and separator_lines[0] == start + 1),
                "approx_columns": max(widths, default=0),
                "header_verified": False,
                "body_verified": False,
                "notes_verified": False,
                "format_verified": False,
                "visual_checked_by_main_agent": False,
                "notes": "Complex or invalid pipe tables must be converted to HTML and verified against rendered PDF pages.",
            }
        )
    for start, end, block in iter_html_tables(md):
        caption_match = re.search(r"<caption\b[^>]*>(.*?)</caption>", block, re.I | re.S)
        caption_line = None
        if caption_match:
            caption = re.sub(r"<[^>]+>", " ", caption_match.group(1))
            caption = " ".join(caption.split())
            caption_line = start + block[: caption_match.start()].count("\n")
        else:
            caption, caption_line = table_caption_before_with_line(lines, start)
        pdf_page = find_pdf_page_for_table_caption(page_texts, caption)
        md_note_line_range, md_note_preview = note_line_range_after(lines, end)
        pdf_note_snippet = (
            pdf_note_snippet_for_table(page_texts[pdf_page - 1], caption)
            if pdf_page and 1 <= pdf_page <= len(page_texts)
            else ""
        )
        entries.append(
            {
                "id": f"T{len(entries) + 1:03d}",
                "md_start_line": start,
                "md_end_line": end,
                "md_caption_line": caption_line,
                "md_note_line_range": md_note_line_range,
                "md_note_text_preview": md_note_preview[:500],
                "source_format": "html",
                "pdf_page_range": str(pdf_page) if pdf_page else "",
                "pdf_page_image": "",
                "pdf_page_images": [],
                "pdf_note_present": bool(pdf_note_snippet),
                "pdf_note_snippet": pdf_note_snippet[:500],
                "caption": caption,
                "caption_status": "identified" if caption else "missing",
                "continuation_of_table": continuation_hint(lines, start, caption_line, caption),
                "table_label_variants": table_label_variants(caption),
                "representation": "html-required",
                "pipe_separator_line": None,
                "pipe_separator_is_second_line": None,
                "approx_columns": len(re.findall(r"<t[dh]\b", block, re.I)),
                "header_verified": False,
                "body_verified": False,
                "notes_verified": False,
                "format_verified": False,
                "visual_checked_by_main_agent": False,
                "notes": "HTML table detected. Verify rowspans, colspans, headers, notes, and all data against rendered PDF pages.",
            }
        )
    return entries


def build_figure_ledger(md: str) -> list[dict[str, Any]]:
    entries = []
    lines = md.splitlines()
    for idx, match in enumerate(re.finditer(r"!\[[^\]]*\]\([^)]+\)", md), 1):
        line_no = line_number_for_offset(md, match.start())
        entries.append(
            {
                "id": f"IMG{idx:03d}",
                "md_line": line_no,
                "image_link": match.group(0),
                "removed_from_final": False,
                "caption": "",
                "caption_md_line": None,
                "caption_preserved": False,
                "notes_expected": False,
                "notes_md_line_range": [],
                "notes_text_preview": "",
                "notes_preserved": False,
            }
        )
    seen_caption_lines: set[int] = set()
    for line_no, line in enumerate(lines, 1):
        clean = " ".join(re.sub(r"<[^>]+>", " ", line).split())
        if not FIGURE_LABEL_RE.match(clean):
            continue
        if FIGURE_BODY_REFERENCE_RE.match(clean):
            continue
        if line_no in seen_caption_lines:
            continue
        seen_caption_lines.add(line_no)
        note_range, note_preview = note_line_range_after(lines, line_no, max_after=10)
        entries.append(
            {
                "id": f"FIG{len(entries) + 1:03d}",
                "md_line": line_no,
                "image_link": "",
                "removed_from_final": True,
                "caption": clean,
                "caption_md_line": line_no,
                "caption_preserved": False,
                "notes_expected": bool(note_range),
                "notes_md_line_range": note_range,
                "notes_text_preview": note_preview[:500],
                "notes_preserved": False,
            }
        )
    return entries


def build_footnote_ledger(md: str) -> list[dict[str, Any]]:
    lines = md.splitlines()
    table_ranges = table_line_ranges(md)
    end_start, end_end = endnote_section(lines)
    regular_entries: dict[str, dict[str, Any]] = {}
    regular_order: list[str] = []
    table_entries: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int, str]] = set()
    patterns = [
        (rf"<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>", "html_sup"),
        (r"\[\^([^\]]+)\]", "markdown_footnote"),
    ]

    def in_endnotes(line_no: int) -> bool:
        return bool(end_start and end_end and end_start < line_no <= end_end)

    def new_entry(
        marker: str,
        marker_style: str,
        line_no: int | None,
        marker_text: str,
        footnote_location: str,
    ) -> dict[str, Any]:
        is_table_note = footnote_location == "table_note"
        return {
            "id": "",
            "marker": marker,
            "marker_style": marker_style,
            "draft_md_line": line_no,
            "body_marker_md_line": line_no if line_no and not is_table_note else None,
            "body_marker_md_lines": [line_no] if line_no and not is_table_note else [],
            "allow_multiple_body_markers": False,
            "pdf_page": None,
            "pdf_footnote_page": None,
            "pdf_footnote_location": footnote_location,
            "pdf_page_image": "",
            "final_marker_text": marker_text,
            "footnote_text_location": "",
            "final_note_section": "table_note" if is_table_note else "Footnotes",
            "final_note_md_line": None,
            "moved_to_endnotes": False,
            "marker_verified": False,
            "text_verified": False,
            "visual_checked_by_main_agent": False,
            "verification_status": "unverified",
            "notes": (
                "Table-note marker candidate. Verify it against the rendered PDF page and keep the note with the table."
                if is_table_note
                else "Verify the body marker against the rendered PDF page. Move body footnote text to a Footnotes/Notes section before References unless the user explicitly requests page-local notes."
            ),
        }

    def regular_entry(
        marker: str,
        marker_style: str,
        line_no: int,
        marker_text: str,
        *,
        is_endnote_line: bool,
    ) -> dict[str, Any]:
        if marker not in regular_entries:
            regular_entries[marker] = new_entry(
                marker,
                marker_style,
                None if is_endnote_line else line_no,
                marker_text,
                "unknown",
            )
            regular_order.append(marker)
        entry = regular_entries[marker]
        if not entry.get("final_marker_text"):
            entry["final_marker_text"] = marker_text
        if not entry.get("marker_style"):
            entry["marker_style"] = marker_style
        return entry

    def record_marker(marker: str, marker_style: str, line_no: int, marker_text: str, offset: int, *, source: str) -> None:
        if not marker:
            return
        key = (marker, line_no, offset, source)
        if key in seen:
            return
        seen.add(key)
        line_text = lines[line_no - 1] if 1 <= line_no <= len(lines) else ""
        is_endnote_line = in_endnotes(line_no)
        footnote_location = "unknown" if is_endnote_line else footnote_location_for_line(line_no, line_text, table_ranges)
        if not is_endnote_line and footnote_location == "table_note":
            table_entries.append(new_entry(marker, marker_style, line_no, marker_text, "table_note"))
            return
        entry = regular_entry(marker, marker_style, line_no, marker_text, is_endnote_line=is_endnote_line)
        if is_endnote_line:
            entry["final_note_md_line"] = line_no
            entry["footnote_text_location"] = str(line_no)
            entry["moved_to_endnotes"] = True
            if source == "endnote_line":
                entry["final_marker_text"] = marker_text
        else:
            body_lines = [int(item) for item in entry.get("body_marker_md_lines", []) if item]
            body_lines.append(line_no)
            body_lines = sorted(set(body_lines))
            entry["body_marker_md_lines"] = body_lines
            entry["body_marker_md_line"] = body_lines[0]
            entry["draft_md_line"] = entry.get("draft_md_line") or line_no

    for pattern, marker_style in patterns:
        for match in re.finditer(pattern, md):
            marker = match.group(1).strip()
            line_no = line_number_for_offset(md, match.start())
            record_marker(marker, marker_style, line_no, match.group(0), match.start(), source=marker_style)

    if end_start and end_end:
        for line_no in range(end_start + 1, end_end + 1):
            line = lines[line_no - 1] if 1 <= line_no <= len(lines) else ""
            match = ENDNOTE_LINE_MARKER_RE.match(line)
            if not match:
                continue
            marker = next((group for group in match.groups() if group), "").strip()
            record_marker(marker, "endnote_line", line_no, match.group(0).strip(), 0, source="endnote_line")

    entries = [regular_entries[marker] for marker in regular_order] + table_entries
    for idx, entry in enumerate(entries, 1):
        entry["id"] = f"FN{idx:03d}"

    marker_lines: dict[str, list[int]] = {}
    for entry in entries:
        marker = str(entry.get("marker") or "").strip()
        if marker and str(entry.get("pdf_footnote_location") or "").strip().lower() != "table_note":
            for line in entry.get("body_marker_md_lines") or []:
                try:
                    marker_lines.setdefault(marker, []).append(int(line))
                except Exception:
                    continue
    for entry in entries:
        marker = str(entry.get("marker") or "").strip()
        lines_for_marker = sorted({line for line in marker_lines.get(marker, []) if line > 0})
        if len(lines_for_marker) > 1:
            entry["body_marker_md_lines"] = lines_for_marker
            entry["allow_multiple_body_markers"] = False
            entry["notes"] = (
                str(entry.get("notes") or "").strip()
                + " Duplicate body marker candidate: verify against the PDF before setting allow_multiple_body_markers=true."
            ).strip()
        else:
            clean_lines: list[int] = []
            for item in entry.get("body_marker_md_lines") or []:
                try:
                    value = int(item)
                except Exception:
                    continue
                if value > 0:
                    clean_lines.append(value)
            if not clean_lines and entry.get("body_marker_md_line"):
                try:
                    value = int(entry.get("body_marker_md_line"))
                    if value > 0:
                        clean_lines.append(value)
                except Exception:
                    pass
            clean_lines = sorted(set(clean_lines))
            entry["body_marker_md_lines"] = clean_lines
            entry["body_marker_md_line"] = clean_lines[0] if clean_lines else None
            entry.setdefault("allow_multiple_body_markers", False)
    return entries


def build_reading_order_ledger(page_count: int | None) -> list[dict[str, Any]]:
    if not page_count:
        return []
    return [
        {
            "page": page_no,
            "layout_classification": "unknown",
            "candidate_text_file": "",
            "rendered_page_image": "",
            "requires_visual_verification": False,
            "used_for_final_assembly": False,
            "final_md_line_range": "",
            "visual_checked_by_main_agent": False,
            "footnotes_checked": False,
            "cross_column_objects_checked": False,
            "headers_footers_removed": False,
            "verification_status": "not_applicable",
            "notes": "For two-column or mixed-layout pages, update this entry after generating candidate reading order and visual verification.",
        }
        for page_no in range(1, page_count + 1)
    ]


def build_ledgers(pdf_path: Path, md_path: Path) -> dict[str, Any]:
    md = read_text(md_path)
    lines = md.splitlines()
    page_count, page_texts = pdf_page_texts(pdf_path)

    return {
        "source_pdf": str(pdf_path),
        "draft_md": str(md_path),
        "pdf_page_count": page_count,
        "formula_ledger": build_formula_ledger(md, page_texts),
        "table_ledger": build_table_ledger(md, lines, page_texts),
        "figure_ledger": build_figure_ledger(md),
        "footnote_ledger": build_footnote_ledger(md),
        "reading_order_ledger": build_reading_order_ledger(page_count),
        "source_anomaly_ledger": [],
        "review_notes": [
            "Do not deliver until every formula entry is verified and synchronized with the final MD.",
            "Do not deliver until every substantive table has header/body/notes/format verified.",
            "Do not deliver until PDF table notes are preserved with md_note_line_range and pdf_note_snippet evidence.",
            "Do not deliver until figure captions and figure notes are preserved without duplicated or truncated OCR fragments.",
            "Do not deliver until footnote markers and footnote text are verified against PDF page images.",
            "For two-column pages, do not deliver until reading_order_ledger records visual verification.",
            "Record source-PDF anomalies, such as visibly missing figure/table numbers, in source_anomaly_ledger.",
            "Do not deliver until issue_ledger.json has no unresolved P0/P1 issues.",
        ],
    }


def initial_issue_ledger() -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "issues": [],
        "instructions": (
            "Subagents report issues here; main agent must set main_agent_decision, "
            "verification_evidence, edit_applied, recheck_status, and final_text_must_contain when useful."
        ),
    }


def initial_scorecard() -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "score": 0,
        "threshold": 98,
        "categories": {
            "formulas": {"points": 25, "awarded": 0, "notes": ""},
            "tables": {"points": 35, "awarded": 0, "notes": ""},
            "body_text_and_key_claims": {"points": 20, "awarded": 0, "notes": ""},
            "references_footnotes_english": {"points": 10, "awarded": 0, "notes": ""},
            "structure_figures_images": {"points": 5, "awarded": 0, "notes": ""},
            "mechanical_validation": {"points": 5, "awarded": 0, "notes": ""},
        },
        "hard_gates": {
            "formula_gate": False,
            "formula_explanation_gate": False,
            "table_gate": False,
            "table_evidence_gate": False,
            "footnote_gate": False,
            "footnote_endnote_gate": False,
            "reading_order_gate": False,
            "linear_assembly_gate": False,
            "latex_artifact_gate": False,
            "figure_caption_sequence_gate": False,
            "formula_residual_gate": False,
            "reference_entry_gate": False,
            "independent_audit_gate": False,
            "issue_gate": False,
            "validator_gate": False,
        },
        "reading_order_not_applicable_reason": "",
    }


def progress_unit(
    unit_id: str,
    unit_type: str,
    *,
    pdf_pages: list[int] | None = None,
    md_range: list[int] | None = None,
    md_anchor: str = "",
    evidence: list[str] | None = None,
    status: str = "pending",
    notes: str = "",
) -> dict[str, Any]:
    now = utc_now()
    return {
        "unit_id": unit_id,
        "type": unit_type,
        "pdf_pages": pdf_pages or [],
        "md_range": md_range or [],
        "md_anchor": md_anchor,
        "status": status,
        "evidence": evidence or [],
        "changed_final_md": False,
        "blocked_reason": "",
        "reported_to_user": False,
        "updated_at": now,
        "notes": notes,
    }


def find_reference_section(lines: list[str]) -> tuple[int, int] | None:
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if REFERENCE_HEADING_RE.match(stripped) or stripped.lower() in REFERENCE_HEADING_EXACT:
            end_idx = len(lines)
            for end in range(idx + 1, len(lines)):
                if re.match(r"^#{1,3}\s+\S", lines[end].strip()):
                    end_idx = end
                    break
            return idx + 1, end_idx

    fallback_start: int | None = None
    for idx in range(len(lines)):
        window = [
            (line_no, line.strip())
            for line_no, line in enumerate(lines[idx : min(len(lines), idx + 25)], idx)
            if line.strip()
        ]
        entry_lines = [line_no for line_no, line in window if REFERENCE_ENTRY_START_RE.match(line)]
        if len(entry_lines) >= 3:
            fallback_start = entry_lines[0]
            break
    if fallback_start is not None:
        return fallback_start, len(lines)
    return None


def reference_entries(md_text: str) -> list[dict[str, Any]]:
    lines = md_text.splitlines()
    section = find_reference_section(lines)
    if section is None:
        return []
    start_idx, end_idx = section
    section_lines = [
        (line_no, line.strip())
        for line_no, line in enumerate(lines[start_idx:end_idx], start_idx + 1)
        if line.strip()
    ]
    if not section_lines:
        return []

    has_markers = any(REFERENCE_ENTRY_START_RE.match(text) for _, text in section_lines)
    if not has_markers:
        return [{"start": line_no, "end": line_no, "text": text} for line_no, text in section_lines]

    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line_no, text in section_lines:
        if REFERENCE_ENTRY_START_RE.match(text):
            if current is not None:
                entries.append(current)
            current = {"start": line_no, "end": line_no, "text": text}
        elif current is None:
            current = {"start": line_no, "end": line_no, "text": text}
        else:
            current["end"] = line_no
            current["text"] = f"{current['text']} {text}"
    if current is not None:
        entries.append(current)
    return entries


def reference_batches(md_text: str, batch_size: int = 10) -> list[dict[str, Any]]:
    entries = reference_entries(md_text)
    if not entries:
        return []
    batches: list[dict[str, Any]] = []
    for offset in range(0, len(entries), batch_size):
        chunk = entries[offset : offset + batch_size]
        batches.append(
            {
                "start": int(chunk[0]["start"]),
                "end": int(chunk[-1]["end"]),
                "count": len(chunk),
                "anchor": str(chunk[0].get("text", ""))[:120],
            }
        )
    return batches


def build_progress_ledger(ledgers: dict[str, Any], md_path: Path) -> dict[str, Any]:
    units: list[dict[str, Any]] = []
    page_count = ledgers.get("pdf_page_count") or 0
    for page_no in range(1, int(page_count) + 1):
        units.append(progress_unit(f"body_page_{page_no:04d}", "body_page", pdf_pages=[page_no]))

    for idx, entry in enumerate(ledgers.get("reading_order_ledger") or [], 1):
        page_no = entry.get("page")
        try:
            page_int = int(page_no)
        except (TypeError, ValueError):
            page_int = None
        status = str(entry.get("verification_status") or "").strip().lower()
        requires_visual = entry.get("requires_visual_verification") is True
        if not requires_visual and status in {"not_applicable", "not applicable", "n/a", "na"}:
            continue
        units.append(
            progress_unit(
                f"reading_order_page_{page_int:04d}" if page_int else f"reading_order_page_unknown_{idx:03d}",
                "reading_order",
                pdf_pages=[page_int] if page_int else [],
                status="verified" if status == "verified" else "pending",
                notes="Mark not_applicable only after checking layout; mark verified if used for final assembly.",
            )
        )

    for entry in ledgers.get("formula_ledger") or []:
        line = entry.get("md_line")
        units.append(
            progress_unit(
                f"formula_{entry.get('id', 'unknown')}",
                "formula",
                pdf_pages=list(parse_pages_for_progress(entry.get("pdf_page"))),
                md_range=[line, line] if isinstance(line, int) else [],
                evidence=[entry.get("pdf_page_image")] if entry.get("pdf_page_image") else [],
            )
        )

    for entry in ledgers.get("table_ledger") or []:
        start = entry.get("md_start_line")
        end = entry.get("md_end_line")
        units.append(
            progress_unit(
                f"table_{entry.get('id', 'unknown')}",
                "table",
                pdf_pages=list(parse_pages_for_progress(entry.get("pdf_page_range"))),
                md_range=[start, end] if isinstance(start, int) and isinstance(end, int) else [],
                md_anchor=str(entry.get("caption") or ""),
                evidence=[item for item in entry.get("pdf_page_images", []) if item],
            )
        )

    for entry in ledgers.get("figure_ledger") or []:
        line = entry.get("md_line")
        units.append(
            progress_unit(
                f"figure_{entry.get('id', 'unknown')}",
                "figure",
                md_range=[line, line] if isinstance(line, int) else [],
                md_anchor=str(entry.get("caption") or entry.get("image_link") or ""),
            )
        )

    for entry in ledgers.get("footnote_ledger") or []:
        line = entry.get("draft_md_line")
        units.append(
            progress_unit(
                f"footnote_{entry.get('id', 'unknown')}",
                "footnote",
                pdf_pages=list(parse_pages_for_progress(entry.get("pdf_page"))),
                md_range=[line, line] if isinstance(line, int) else [],
                md_anchor=str(entry.get("final_marker_text") or entry.get("marker") or ""),
                evidence=[entry.get("pdf_page_image")] if entry.get("pdf_page_image") else [],
            )
        )

    md_text = read_text(md_path)
    lower = md_text.lower()
    if "abstract" in lower:
        units.append(progress_unit("abstract", "abstract", notes="Verify title-page abstract against PDF."))
    batches = reference_batches(md_text)
    if batches:
        for idx, batch in enumerate(batches, 1):
            units.append(
                progress_unit(
                    f"references_batch_{idx:03d}",
                    "references",
                    md_range=[batch["start"], batch["end"]],
                    md_anchor=str(batch.get("anchor") or ""),
                    notes=f"Verify reference batch of about {batch.get('count', 0)} entries against PDF.",
                )
            )
    elif "references" in lower or "bibliography" in lower or "\u53c2\u8003\u6587\u732e" in md_text:
        units.append(
            progress_unit(
                "references_all",
                "references",
                notes="Reference section detected, but entries were not safely split. Verify as one scope or split manually.",
            )
        )

    return {
        "version": STATE_VERSION,
        "units": units,
        "status_values": ["pending", "in_progress", "verified", "not_applicable", "blocked"],
        "instructions": (
            "This is the durable progress source. Update one atomic unit at a time. "
            "Treat verified and not_applicable as completed; blocked requires blocked_reason and reported_to_user."
        ),
    }


def parse_pages_for_progress(value: Any) -> set[int]:
    if value is None:
        return set()
    if isinstance(value, int):
        return {value}
    raw = str(value).strip()
    if not raw:
        return set()
    pages: set[int] = set()
    for start, end in re.findall(r"(\d+)\s*(?:-|\u2013|\u2014|~)\s*(\d+)", raw):
        a, b = sorted((int(start), int(end)))
        pages.update(range(a, b + 1))
    if pages:
        return pages
    return {int(item) for item in re.findall(r"\b\d+\b", raw)}


def initial_run_state(
    pdf_path: Path,
    md_path: Path,
    out_dir: Path,
    corrected_md: Path,
    final_delivery_path: Path,
) -> dict[str, Any]:
    now = utc_now()
    run_state = {
        "version": STATE_VERSION,
        "pdf": str(pdf_path),
        "draft_md": str(md_path),
        "workdir": str(out_dir),
        "corrected_md": str(corrected_md),
        "final_delivery_path": str(final_delivery_path),
        "current_phase": "initialized",
        "next_action": "Run check_run_state.py, render PDF pages, then verify the first pending high-risk unit.",
        "delivery_status": "not_ready",
        "all_units_verified": False,
        "validator_passed": False,
        "score": 0,
        "created_at": now,
        "last_checkpoint_at": now,
        "state_files": {
            "run_state": str(out_dir / "run_state.json"),
            "progress_ledger": str(out_dir / "progress_ledger.json"),
            "review_ledgers": str(out_dir / "review_ledgers.json"),
            "issue_ledger": str(out_dir / "issue_ledger.json"),
            "scorecard": str(out_dir / "scorecard.json"),
            "resume_note": str(out_dir / "resume_note.md"),
        },
    }
    check_run_state.refresh_run_state_metadata(run_state, "initialized")
    run_state["next_command"] = check_run_state.script_command(
        "check_run_state",
        "scripts/check_run_state.py",
        out_dir,
    )
    return run_state


GENERIC_STEMS = {
    "source",
    "paper",
    "input",
    "document",
    "main",
    "file",
    "tmp",
    "temp",
    "draft",
    "proofread",
    ".proofread",
    "work",
}


def clean_stem(name: str) -> str:
    return re.sub(r"\.(?:corrected|draft|final)$", "", name, flags=re.I)


def usable_delivery_stem(stem: str) -> bool:
    cleaned = clean_stem(stem).strip()
    return bool(cleaned) and cleaned.lower() not in GENERIC_STEMS and not cleaned.startswith(".")


def delivery_stem(pdf_path: Path, md_path: Path | None, out_dir: Path) -> str:
    candidates = [
        pdf_path.stem,
        clean_stem(md_path.stem) if md_path else "",
        out_dir.name,
        out_dir.parent.name if out_dir.parent != out_dir else "",
    ]
    for candidate in candidates:
        candidate = clean_stem(candidate).strip()
        if usable_delivery_stem(candidate):
            return candidate
    return clean_stem(out_dir.name).strip() or "paper"


def corrected_md_path(pdf_path: Path, md_path: Path, out_dir: Path) -> Path:
    return out_dir / f"{delivery_stem(pdf_path, md_path, out_dir)}.corrected.md"


def initialize_corrected_md(draft_md: Path, corrected_md: Path) -> str:
    if corrected_md.exists():
        return "preserved_existing"
    atomic_write_text(corrected_md, read_text(draft_md))
    return "created_from_draft"


def write_last_run_pointer(pointer_dir: Path, pdf_path: Path, md_path: Path, out_dir: Path) -> None:
    pointer = {
        "version": STATE_VERSION,
        "pdf": str(pdf_path),
        "draft_md": str(md_path),
        "workdir": str(out_dir),
        "run_state": str(out_dir / "run_state.json"),
        "progress_ledger": str(out_dir / "progress_ledger.json"),
        "updated_at": utc_now(),
    }
    atomic_write_json(pointer_dir / ".pdf-md-proofreader-last-run.json", pointer)


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize mandatory review ledgers for PDF-grounded MD proofreading.")
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--md", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument(
        "--paper-dir",
        type=Path,
        help="Directory where .pdf-md-proofreader-last-run.json should be written. Defaults to the workdir.",
    )
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    ledgers = build_ledgers(args.pdf, args.md)
    corrected_md = corrected_md_path(args.pdf, args.md, args.out)
    corrected_status = initialize_corrected_md(args.md, corrected_md)
    progress = build_progress_ledger(ledgers, args.md)
    paper_dir = args.paper_dir or args.out
    paper_dir.mkdir(parents=True, exist_ok=True)
    final_delivery_path = paper_dir / f"{delivery_stem(args.pdf, args.md, args.out)}.corrected.md"
    run_state = initial_run_state(args.pdf, args.md, args.out, corrected_md, final_delivery_path)
    atomic_write_json(args.out / "review_ledgers.json", ledgers)
    atomic_write_json(args.out / "issue_ledger.json", initial_issue_ledger())
    atomic_write_json(args.out / "scorecard.json", initial_scorecard())
    atomic_write_json(args.out / "progress_ledger.json", progress)
    atomic_write_json(args.out / "run_state.json", run_state)
    pointer_dir = paper_dir
    try:
        write_last_run_pointer(pointer_dir, args.pdf, args.md, args.out)
    except Exception as exc:
        print(f"WARNING: could not write last-run pointer in {pointer_dir}: {exc}")
    print(f"Wrote {args.out / 'review_ledgers.json'}")
    print(f"Wrote {args.out / 'issue_ledger.json'}")
    print(f"Wrote {args.out / 'scorecard.json'}")
    print(f"Wrote {args.out / 'progress_ledger.json'}")
    print(f"Wrote {args.out / 'run_state.json'}")
    print(f"Corrected Markdown: {corrected_md} ({corrected_status})")
    print(f"Final delivery path: {final_delivery_path}")
    print(
        "Ledger sections: formula_ledger, table_ledger, figure_ledger, footnote_ledger, "
        "reading_order_ledger, source_anomaly_ledger."
    )


if __name__ == "__main__":
    main()
