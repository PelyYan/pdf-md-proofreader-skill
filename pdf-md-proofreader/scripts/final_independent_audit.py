from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _atomic_io import atomic_write_json


REPORT_VERSION = "1.0"
ROMAN_OR_NUMERIC = r"(?:[IVXLCM]+|\d+[A-Za-z]?)"
FIGURE_LABEL_RE = re.compile(
    rf"^\s*(?:#{{1,6}}\s*)?(?:\*\*)?\s*(?:fig(?:ure)?\.?|figure|fig|图|附图)\s*"
    rf"(?P<label>[A-Za-z]?\d+(?:\.\d+)?|[IVXLCDM]+)"
    rf"(?:\s*[-\u2013\u2014]\s*(?:[A-Za-z]?\d+(?:\.\d+)?|[IVXLCDM]+))?"
    rf"(?:\*\*)?(?P<after>\s*[\.:：]\s*|\s+|$)(?P<rest>.*)$",
    re.I,
)
MD_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*$")
REF_HEADING_RE = re.compile(r"^#{1,6}\s*(references|bibliography|参考文献)\b", re.I)
NEXT_MAJOR_HEADING_RE = re.compile(r"^#{1,6}\s+(appendix|supplement|附录)\b", re.I)
ENDNOTE_HEADING_RE = re.compile(r"^#{1,6}\s*(footnotes?|endnotes?|notes?|\u811a\u6ce8|\u6ce8\u91ca)\b", re.I)
DOI_URL_RE = re.compile(r"(?:https?://)?(?:dx\.)?doi\.org/[^\s)\]]+", re.I)
LATEX_ARTIFACT_PATTERNS = [
    (re.compile(r"\\begin\{tabular\}|\\end\{tabular\}", re.I), "LaTeX tabular environment remains in final Markdown."),
    (re.compile(r"\\begin\{equation\*?\}|\\end\{equation\*?\}|\\begin\{eqnarray\*?\}|\\end\{eqnarray\*?\}", re.I), "LaTeX equation environment remains in final Markdown."),
    (re.compile(r"\\multicolumn|\\multirow", re.I), "LaTeX table command remains in final Markdown."),
    (re.compile(r"\\hline\b", re.I), "LaTeX table rule command remains in final Markdown."),
    (re.compile(r"\\(?:textbf|textit|emph)\s*\{", re.I), "LaTeX text-formatting command remains in final Markdown."),
    (re.compile(r"\\(?:cite|ref|label)\s*\{", re.I), "LaTeX citation/reference command remains in final Markdown."),
    (re.compile(r"\(\d+\)\.0\),"), "Truncated OCR/list tail remains in final Markdown."),
]
PUBLICATION_FOOTER_PATTERNS = [
    (re.compile(r"\bDownloaded\s+from\b|\bacademic\.oup\.com\b", re.I), "download/source footer text"),
    (
        re.compile(r"^\s*The\s+[A-Z][A-Za-z& ]+\s+\d{1,3}\s*\(\d{4}\)\s*\d+\s*[-\u2013]\s*\d+\s*$", re.I),
        "journal page footer",
    ),
    (
        re.compile(r"(?:\u00a9|\(c\)|copyright).{0,80}\b(?:author|authors|publisher|press|society)\b", re.I),
        "copyright footer",
    ),
    (
        re.compile(
            r"^\s*(?:published\s+by|for\s+permissions|all\s+rights\s+reserved|advance\s+access\s+publication)\b"
            r"|\b(?:journals\.permissions|permissions@)\b",
            re.I,
        ),
        "publication metadata footer",
    ),
]
FOOTNOTE_MARKER_CHARS = r"0-9A-Za-z*\u2460-\u24FF\uFF10-\uFF19"
FOOTNOTE_MARKER_PATTERN = rf"[{FOOTNOTE_MARKER_CHARS}]+"
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
EDITORIAL_PHRASE_RE = re.compile(
    r"(?:PDF\s+text-layer\s+artifact|glued\s+footnote|agent\s+note|"
    r"\bplaceholder\b|\bTODO\b|\bFIXME\b|\bXXX\b|"
    r"\u5360\u4f4d|\u5f85\u8865|\u811a\u624b\u67b6)",
    re.I,
)
NUMERIC_CLAIM_RE = re.compile(
    r"(?<![\w/%])(?P<percent_value>\d{1,3}(?:\.\d+)?)\s*(?P<percent_unit>%|percent\b|percentage points?\b)"
    r"|(?P<currency>[€£$￥¥])\s?(?P<currency_value>\d{1,3}(?:[.,]\d+)?)\s*(?P<currency_unit>billion|million|bn|m\b)?",
    re.I,
)
URLISH_RE = re.compile(r"https?://|doi\.|%2[fF]|/article/|\.com/|onlinelibrary|academic\.oup\.com", re.I)
BETA_SUB_RE = re.compile(r"\\beta_\{?(\d{1,2})\}?")
REFERENCE_MATH_WRAPPER_RE = re.compile(r"\$\s*\{?\s*\\(?:it|bf|rm)\b[^$]{12,}\}?\s*\$", re.I)
EQUATION_LABEL_RE = re.compile(r"^\s*\(?(\d+[A-Za-z]?)\)?\s*(?:$|[A-Za-z\\$])")
GREEK_SUBSCRIPT_RE = re.compile(
    r"\\(?P<symbol>alpha|beta|gamma|delta|theta|lambda|ell|nu|mu|rho|sigma|phi|varphi|pi|omega|epsilon|varepsilon)"
    r"(?:_\{(?P<braced>[A-Za-z]{1,4})\}|_(?P<plain>[A-Za-z]{1,4}))"
)
GREEK_TEXT_MAP = {
    "α": "alpha",
    "β": "beta",
    "γ": "gamma",
    "δ": "delta",
    "θ": "theta",
    "λ": "lambda",
    "ℓ": "ell",
    "ν": "nu",
    "μ": "mu",
    "ρ": "rho",
    "σ": "sigma",
    "φ": "phi",
    "π": "pi",
    "ω": "omega",
    "ϵ": "epsilon",
    "ε": "epsilon",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def optional_module(name: str) -> Any | None:
    try:
        return __import__(name)
    except Exception:
        return None


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def read_json_if_exists(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def line_number_for_offset(text: str, offset: int) -> int:
    return text[:offset].count("\n") + 1


def line_excerpt(lines: list[str], line_no: int, radius: int = 1) -> str:
    start = max(1, line_no - radius)
    end = min(len(lines), line_no + radius)
    return " ".join(lines[idx - 1].strip() for idx in range(start, end + 1) if lines[idx - 1].strip())[:500]


def add_issue(
    items: list[dict[str, Any]],
    category: str,
    message: str,
    *,
    severity: str = "blocker",
    line: int | None = None,
    evidence: str = "",
    suggestion: str = "",
) -> None:
    issue: dict[str, Any] = {
        "severity": severity,
        "category": category,
        "message": message,
    }
    if line is not None:
        issue["md_line"] = line
    if evidence:
        issue["evidence"] = evidence
    if suggestion:
        issue["suggestion"] = suggestion
    items.append(issue)


def scan_editorial_residue(md_text: str, lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    comment_lines: set[int] = set()
    for match in HTML_COMMENT_RE.finditer(md_text):
        line_no = line_number_for_offset(md_text, match.start())
        comment_lines.add(line_no)
        add_issue(
            issues,
            "editorial_residue",
            "HTML comment or agent annotation remains in the delivered Markdown.",
            line=line_no,
            evidence=match.group(0).replace("\n", " ")[:180],
            suggestion="Remove agent scaffolding and keep only article content.",
        )
    comment_free = strip_html_comments(md_text).splitlines()
    for line_no, line in enumerate(comment_free, 1):
        if line_no in comment_lines:
            continue
        if EDITORIAL_PHRASE_RE.search(line):
            add_issue(
                issues,
                "editorial_residue",
                "Editorial or meta-annotation phrase remains in the delivered Markdown.",
                line=line_no,
                evidence=line.strip()[:180],
                suggestion="Remove the annotation; final Markdown must be clean article text.",
            )
    return issues


def extract_pdf_texts(pdf_path: Path) -> tuple[list[str], list[str]]:
    warnings: list[str] = []
    fitz = optional_module("fitz")
    if fitz is not None:
        try:
            with fitz.open(pdf_path) as doc:
                return [page.get_text("text") for page in doc], warnings
        except Exception as exc:
            warnings.append(f"PyMuPDF text extraction failed: {exc}")
    pypdf = optional_module("pypdf")
    if pypdf is not None:
        try:
            reader = pypdf.PdfReader(str(pdf_path))
            texts = [(page.extract_text() or "") for page in reader.pages]
            return texts, warnings
        except Exception as exc:
            warnings.append(f"pypdf text extraction failed: {exc}")
    warnings.append("No usable PDF text extractor is installed; visual audit checks that need PDF labels are limited.")
    return [], warnings


def normalize_token_text(text: str) -> str:
    for src, dst in GREEK_TEXT_MAP.items():
        text = text.replace(src, dst)
    text = text.replace("ﬁ", "fi").replace("ﬂ", "fl")
    return re.sub(r"[^A-Za-z0-9]+", "", text).lower()


def reference_section_range(lines: list[str]) -> tuple[int | None, int | None]:
    start: int | None = None
    for idx, line in enumerate(lines, 1):
        if REF_HEADING_RE.match(line.strip()):
            start = idx + 1
            break
    if start is None:
        return None, None
    end = len(lines)
    for idx in range(start, len(lines) + 1):
        if NEXT_MAJOR_HEADING_RE.match(lines[idx - 1].strip()):
            end = idx - 1
            break
    return start, end


def endnote_section_range(lines: list[str]) -> tuple[int | None, int | None]:
    start: int | None = None
    for idx, line in enumerate(lines, 1):
        if ENDNOTE_HEADING_RE.match(line.strip()):
            start = idx + 1
            break
    if start is None:
        return None, None
    end = len(lines)
    for idx in range(start, len(lines) + 1):
        if REF_HEADING_RE.match(lines[idx - 1].strip()):
            end = idx - 1
            break
    return start, end


def strip_html_comments(text: str) -> str:
    return HTML_COMMENT_RE.sub(" ", text)


def body_text_for_marker_checks(md_text: str, lines: list[str]) -> str:
    note_start, _note_end = endnote_section_range(lines)
    ref_start, _ref_end = reference_section_range(lines)
    cuts = [start for start in (note_start, ref_start) if start]
    body_lines = lines[: min(cuts) - 1] if cuts else lines
    return strip_html_comments("\n".join(body_lines))


def strip_final_note_marker(line: str) -> str:
    clean = re.sub(r"^\s*(?:[-*]\s*)?(?:<(?:p|div|li)[^>]*>\s*)?", "", line.strip(), flags=re.I)
    patterns = [
        rf"^<sup>\s*\^?\{{?{FOOTNOTE_MARKER_PATTERN}\}}?\s*</sup>\s*:?\s*",
        rf"^\[\^{FOOTNOTE_MARKER_PATTERN}\]:?\s*",
        rf"^\[{FOOTNOTE_MARKER_PATTERN}\]\s*:?\s*",
        rf"^{FOOTNOTE_MARKER_PATTERN}\s*(?:[.)\u3001\uff0e:：]|\s+)\s*",
        r"^[\u2460-\u24FF]{1,4}\s*",
    ]
    for pattern in patterns:
        updated = re.sub(pattern, "", clean, count=1, flags=re.I)
        if updated != clean:
            return updated.strip()
    return clean


def normalize_note_compare_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\[[^\]]+\]\([^)]+\)", " ", value)
    value = re.sub(r"[*_`]+", " ", value)
    value = re.sub(r"[^\w\u4e00-\u9fff@.]+", " ", value, flags=re.U)
    return " ".join(value.lower().split())


def line_is_reference_bullet(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    if stripped.startswith(("- ", "* ")):
        return True
    if re.match(r"^(?:\[\d+\]|［\d+］|【\d+】)\s*", stripped):
        return True
    if stripped.startswith("《") or stripped.startswith("【"):
        return True
    stripped = re.sub(r"^(?:\[\d+\]|［\d+］|【\d+】|\d+[\.)]\s*)", "", stripped)
    return bool(
        re.match(r"^(?:[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+|———|——),\s+", stripped)
        or re.match(r"^[\u4e00-\u9fff][\u4e00-\u9fffA-Za-z·\s]{0,24}[，,。\.]", stripped)
    )


def source_anomaly_documented(line_no: int, line: str, ledger: dict[str, Any]) -> bool:
    anomalies = ledger.get("source_anomaly_ledger") if isinstance(ledger, dict) else []
    if not isinstance(anomalies, list):
        return False
    for entry in anomalies:
        if not isinstance(entry, dict):
            continue
        if entry.get("visual_checked_by_main_agent") is not True or entry.get("keep_in_final") is not True:
            continue
        if str(entry.get("final_md_line") or "").strip() == str(line_no):
            return True
        excerpt = str(entry.get("final_md_excerpt") or entry.get("candidate_text") or "").strip()
        if excerpt and excerpt in line:
            return True
    return False


def scan_marker_artifacts(md_text: str, lines: list[str], ledger: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    ledger = ledger or {}
    issues: list[dict[str, Any]] = []
    for pattern, message in LATEX_ARTIFACT_PATTERNS:
        for match in pattern.finditer(md_text):
            line_no = line_number_for_offset(md_text, match.start())
            excerpt = line_excerpt(lines, line_no)
            if "Truncated OCR/list tail" in message and source_anomaly_documented(line_no, excerpt, ledger):
                continue
            add_issue(
                issues,
                "latex_or_ocr_artifact",
                message,
                line=line_no,
                evidence=excerpt,
                suggestion="Remove the conversion artifact or transcribe the PDF-backed content cleanly.",
            )
    return issues


def scan_duplicate_footnote_text(md_text: str, lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    note_start, note_end = endnote_section_range(lines)
    if note_start is None or note_end is None:
        return issues
    ref_start, _ref_end = reference_section_range(lines)
    note_entries: list[tuple[int, str]] = []
    for line_no in range(note_start, note_end + 1):
        if line_no < 1 or line_no > len(lines):
            continue
        stripped = lines[line_no - 1].strip()
        if not stripped or stripped.startswith("#"):
            continue
        note_text = strip_final_note_marker(stripped)
        if note_text == stripped:
            continue
        normalized = normalize_note_compare_text(note_text)
        if len(normalized) >= 50:
            note_entries.append((line_no, normalized))
    if not note_entries:
        return issues

    body_lines: dict[int, str] = {}
    for line_no, line in enumerate(lines, 1):
        in_notes = note_start <= line_no <= note_end
        in_refs = ref_start is not None and line_no >= ref_start
        if in_notes or in_refs:
            continue
        normalized = normalize_note_compare_text(line)
        if normalized:
            body_lines[line_no] = normalized
    body_blob = "\n".join(body_lines.values())
    for note_line, normalized_note in note_entries:
        needle = normalized_note[: min(140, len(normalized_note))]
        if len(needle) < 50 or needle not in body_blob:
            continue
        body_line = next((line_no for line_no, normalized in body_lines.items() if needle[:50] in normalized), None)
        add_issue(
            issues,
            "footnote_duplicate_body_text",
            f"Footnote text is duplicated in the body and final note line {note_line}.",
            line=body_line,
            evidence=line_excerpt(lines, body_line) if body_line else "",
            suggestion="Keep the footnote marker in the body, but move the note text only to the Footnotes/Notes section.",
        )
    return issues


def scan_publication_footer_residue(lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    note_start, note_end = endnote_section_range(lines)
    ref_start, _ref_end = reference_section_range(lines)
    for line_no, line in enumerate(lines, 1):
        in_notes = note_start is not None and note_start <= line_no <= (note_end or len(lines))
        in_refs = ref_start is not None and line_no >= ref_start
        if in_notes or in_refs:
            continue
        stripped = re.sub(r"<[^>]+>", " ", line)
        stripped = " ".join(stripped.split())
        if not stripped:
            continue
        for pattern, label in PUBLICATION_FOOTER_PATTERNS:
            if pattern.search(stripped):
                add_issue(
                    issues,
                    "front_matter_footer_residue",
                    f"Possible {label} remains in the article body/front matter.",
                    line=line_no,
                    evidence=line_excerpt(lines, line_no),
                    suggestion="Remove PDF page furniture unless the rendered PDF shows it is article content.",
                )
                break
    return issues


def normalized_space(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def scan_numeric_claim_coverage(pdf_text: str, md_text: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    md_norm = normalized_space(strip_html_comments(md_text))
    seen: set[tuple[str, str]] = set()
    for line in pdf_text.splitlines():
        if URLISH_RE.search(line):
            continue
        for match in NUMERIC_CLAIM_RE.finditer(line):
            percent_value = match.group("percent_value")
            currency_value = match.group("currency_value")
            if percent_value:
                value = percent_value.strip()
                unit = (match.group("percent_unit") or "").strip()
                key = ("percent", value)
                present = bool(re.search(rf"(?<![\w.]){re.escape(value)}\s*(?:%|percent\b|percentage points?\b)", md_norm, re.I))
            elif currency_value:
                value = currency_value.strip()
                unit = ((match.group("currency") or "") + (match.group("currency_unit") or "")).strip()
                key = ("currency", value)
                present = bool(re.search(rf"[€£$￥¥]\s?{re.escape(value)}", md_norm, re.I))
            else:
                continue
            if key in seen:
                continue
            seen.add(key)
            if present:
                continue
            add_issue(
                issues,
                "body_claim_coverage",
                f"PDF states a quantitative claim '{value}{unit}' that does not appear in the corrected Markdown; a sentence may have been dropped.",
                evidence=line.strip()[:180],
                suggestion="Restore the missing sentence/number from the PDF, or confirm it is page furniture.",
            )
    return issues


def footnote_pages_from_ledger(ledger: dict[str, Any] | None) -> dict[str, int]:
    pages: dict[str, int] = {}
    if not isinstance(ledger, dict):
        return pages
    entries = ledger.get("footnote_ledger") or []
    if not isinstance(entries, list):
        return pages
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        marker = str(entry.get("marker") or entry.get("body_marker") or "").strip()
        page = entry.get("pdf_footnote_page") or entry.get("pdf_page")
        if not marker or page in (None, ""):
            continue
        try:
            page_number = int(page)
        except (TypeError, ValueError):
            continue
        pages[marker] = page_number
    return pages


def footnote_page_evidence_problem(ledger: dict[str, Any] | None) -> str:
    if not isinstance(ledger, dict):
        return ""
    entries = ledger.get("footnote_ledger") or []
    if not isinstance(entries, list):
        return ""
    active_entries = [
        entry
        for entry in entries
        if isinstance(entry, dict) and not entry.get("not_applicable") and not entry.get("removed_from_final")
    ]
    if len(active_entries) < 6:
        return ""
    pages: list[int] = []
    missing = 0
    for entry in active_entries:
        page = entry.get("pdf_footnote_page") or entry.get("pdf_page")
        if page in (None, ""):
            missing += 1
            continue
        try:
            pages.append(int(page))
        except (TypeError, ValueError):
            missing += 1
    total = len(active_entries)
    if missing / total > 0.5:
        return f"{missing}/{total} footnote ledger entries lack usable PDF-page evidence"
    if pages:
        most_common_page = max(set(pages), key=pages.count)
        if most_common_page == 1 and pages.count(most_common_page) / total > 0.5:
            return f"{pages.count(most_common_page)}/{total} footnote ledger entries cite PDF page 1"
    return ""


def normalize_footnote_marker(marker: str) -> str:
    marker = marker.strip().strip("{}").lstrip("^")
    fullwidth_digits = str.maketrans("０１２３４５６７８９", "0123456789")
    marker = marker.translate(fullwidth_digits)
    circled: dict[str, str] = {
        "\u2460": "1",
        "\u2461": "2",
        "\u2462": "3",
        "\u2463": "4",
        "\u2464": "5",
        "\u2465": "6",
        "\u2466": "7",
        "\u2467": "8",
        "\u2468": "9",
        "\u2469": "10",
        "\u246a": "11",
        "\u246b": "12",
        "\u246c": "13",
        "\u246d": "14",
        "\u246e": "15",
        "\u246f": "16",
        "\u2470": "17",
        "\u2471": "18",
        "\u2472": "19",
        "\u2473": "20",
    }
    if marker in circled:
        return circled[marker]
    if marker and all(char in circled for char in marker):
        return "".join(circled[char] for char in marker)
    return marker.lower()


def footnote_marker_number(marker: str) -> int | None:
    normalized = normalize_footnote_marker(marker)
    return int(normalized) if re.fullmatch(r"\d{1,3}", normalized) else None


def line_footnote_definition_marker(line: str) -> str | None:
    clean = re.sub(r"^\s*(?:[-*]\s*)?(?:<(?:p|div|li)[^>]*>\s*)?", "", line.strip(), flags=re.I)
    patterns = [
        rf"^<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>\s*:?\s+\S",
        rf"^\[\^([^\]]+)\]:\s+\S",
        rf"^\[({FOOTNOTE_MARKER_PATTERN})\]\s*:?\s+\S",
        r"^(\d{1,3}|[\uFF10-\uFF19]{1,3}|[\u2460-\u2473])\s*(?:[.)\u3001\uff0e:\uff1a]|\s+)\s+\S",
    ]
    for pattern in patterns:
        match = re.match(pattern, clean, flags=re.I)
        if match:
            return normalize_footnote_marker(match.group(1))
    return None


def body_footnote_marker_lines(lines: list[str]) -> dict[str, list[int]]:
    note_start, note_end = endnote_section_range(lines)
    ref_start, _ref_end = reference_section_range(lines)
    markers: dict[str, list[int]] = {}
    for line_no, line in enumerate(lines, 1):
        in_notes = note_start is not None and note_start <= line_no <= (note_end or len(lines))
        in_refs = ref_start is not None and line_no >= ref_start
        if in_notes or in_refs:
            continue
        for match in re.finditer(rf"<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>|\[\^([^\]]+)\]", line):
            marker = normalize_footnote_marker((match.group(1) or match.group(2) or "").strip())
            if marker:
                markers.setdefault(marker, []).append(line_no)
    return markers


def final_note_definition_lines(lines: list[str]) -> dict[str, list[int]]:
    note_start, note_end = endnote_section_range(lines)
    definitions: dict[str, list[int]] = {}
    if note_start is None or note_end is None:
        return definitions
    for line_no in range(note_start, note_end + 1):
        if line_no < 1 or line_no > len(lines):
            continue
        marker = line_footnote_definition_marker(lines[line_no - 1])
        if marker:
            definitions.setdefault(marker, []).append(line_no)
    return definitions


def body_note_definition_residue_lines(lines: list[str]) -> dict[str, list[int]]:
    note_start, note_end = endnote_section_range(lines)
    ref_start, _ref_end = reference_section_range(lines)
    residues: dict[str, list[int]] = {}
    for line_no, line in enumerate(lines, 1):
        in_notes = note_start is not None and note_start <= line_no <= (note_end or len(lines))
        in_refs = ref_start is not None and line_no >= ref_start
        if in_notes or in_refs:
            continue
        marker = line_footnote_definition_marker(line)
        if not marker:
            continue
        number = footnote_marker_number(marker)
        if number is None:
            continue
        stripped = line.strip()
        if len(stripped) < 25:
            continue
        residues.setdefault(marker, []).append(line_no)
    return residues


def scan_footnote_completeness(md_text: str, lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    body_markers = body_footnote_marker_lines(lines)
    note_definitions = final_note_definition_lines(lines)
    body_residues = body_note_definition_residue_lines(lines)
    body_keys = set(body_markers)
    definition_keys = set(note_definitions)

    for marker in sorted(definition_keys - body_keys, key=lambda item: (footnote_marker_number(item) or 10_000, item)):
        definition_line = note_definitions[marker][0]
        add_issue(
            issues,
            "footnote_orphan_definition",
            f"Footnote definition {marker} exists in the final Footnotes/Notes section but no matching body marker was found.",
            line=definition_line,
            evidence=line_excerpt(lines, definition_line),
            suggestion="Restore the body marker at the PDF location or remove the definition only if the PDF confirms it is not an article footnote.",
        )

    for marker in sorted(body_keys - definition_keys, key=lambda item: (footnote_marker_number(item) or 10_000, item)):
        marker_line = body_markers[marker][0]
        add_issue(
            issues,
            "footnote_missing_definition",
            f"Body footnote marker {marker} has no matching final Footnotes/Notes definition.",
            line=marker_line,
            evidence=line_excerpt(lines, marker_line),
            suggestion="Move the PDF footnote text into the final Footnotes/Notes section and reconcile the footnote ledger.",
        )

    numeric_markers = sorted(
        number
        for number in {footnote_marker_number(marker) for marker in body_keys | definition_keys}
        if number is not None
    )
    if 1 in numeric_markers and numeric_markers:
        present = set(numeric_markers)
        missing = [number for number in range(1, max(present) + 1) if number not in present]
        if missing:
            add_issue(
                issues,
                "footnote_sequence_gap",
                f"Numeric footnotes skip {missing} between 1 and {max(present)}.",
                evidence=f"Present numeric footnotes: {numeric_markers[:80]}",
                suggestion="Check the PDF footnote sequence and restore missing body markers and final note definitions.",
            )

    residue_numbers = {footnote_marker_number(marker) for marker in body_residues}
    missing_numbers = set()
    if numeric_markers and 1 in numeric_markers:
        present = set(numeric_markers)
        missing_numbers = {number for number in range(1, max(present) + 1) if number not in present}
    for marker, residue_lines in sorted(body_residues.items(), key=lambda item: (footnote_marker_number(item[0]) or 10_000, item[0])):
        number = footnote_marker_number(marker)
        if number is not None and missing_numbers and number not in missing_numbers:
            continue
        residue_line = residue_lines[0]
        add_issue(
            issues,
            "footnote_body_definition_residue",
            f"Footnote-like definition {marker} appears in the article body instead of the final Footnotes/Notes section.",
            line=residue_line,
            evidence=line_excerpt(lines, residue_line),
            suggestion="Keep only the footnote marker in the body and move this note text into the final Footnotes/Notes section.",
        )

    definition_numbers = [
        footnote_marker_number(marker)
        for marker, line_list in sorted(note_definitions.items(), key=lambda item: min(item[1]))
    ]
    definition_numbers = [number for number in definition_numbers if number is not None]
    if len(definition_numbers) >= 3 and definition_numbers != sorted(definition_numbers):
        add_issue(
            issues,
            "footnote_definition_order",
            "Final Footnotes/Notes definitions are not in ascending numeric order.",
            evidence=f"Definition order: {definition_numbers[:80]}",
            suggestion="Rebuild the final Footnotes/Notes section in body-marker order after verifying each note against the PDF.",
        )
    return issues


def anchor_words_before_marker(line: str, marker_start: int) -> list[str]:
    anchor = re.sub(r"<[^>]+>", " ", line[:marker_start])
    return [word for word in re.findall(r"[A-Za-z]{4,}", anchor)][-6:]


def scan_footnote_anchor_consistency(
    pdf_texts: list[str],
    md_text: str,
    lines: list[str],
    ledger: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    note_start, note_end = endnote_section_range(lines)
    page_problem = footnote_page_evidence_problem(ledger)
    if page_problem:
        add_issue(
            issues,
            "footnote_anchor_evidence_unreliable",
            f"Skipped footnote anchor/page consistency warnings because ledger page evidence is unreliable: {page_problem}.",
            severity="warning",
            suggestion="Rebuild or visually verify footnote PDF-page evidence before using anchor/page mismatch warnings.",
        )
        return issues
    marker_pages = footnote_pages_from_ledger(ledger)
    if not marker_pages or not pdf_texts:
        return issues
    for line_no, line in enumerate(lines, 1):
        if note_start is not None and note_start <= line_no <= (note_end or len(lines)):
            continue
        for match in re.finditer(rf"<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>|\[\^([^\]]+)\]", line):
            marker = (match.group(1) or match.group(2) or "").strip()
            page = marker_pages.get(marker)
            if page is None or page < 1 or page > len(pdf_texts):
                continue
            words = anchor_words_before_marker(line, match.start())
            if not words:
                continue
            page_text = pdf_texts[page - 1].lower()
            hits = sum(1 for word in words if word.lower() in page_text)
            if hits <= max(1, len(words) // 3):
                add_issue(
                    issues,
                    "footnote_anchor_mismatch",
                    f"Footnote {marker}'s body marker is attached to text whose key words are absent from its PDF page {page}; the marker may be on the wrong sentence.",
                    severity="warning",
                    line=line_no,
                    evidence=line.strip()[:180],
                    suggestion="Re-anchor the footnote marker to the sentence where the PDF places it, then reconcile the footnote ledger.",
                )
    return issues


def display_formulas(md_text: str) -> list[str]:
    parts = md_text.split("$$")
    return [parts[idx] for idx in range(1, len(parts), 2)]


def scan_formula_coefficient_gap(md_text: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for formula in display_formulas(md_text):
        subscripts = sorted({int(match) for match in BETA_SUB_RE.findall(formula)})
        if len(subscripts) < 3:
            continue
        expected = set(range(subscripts[0], subscripts[-1] + 1))
        missing = sorted(expected.difference(subscripts))
        if not missing:
            continue
        add_issue(
            issues,
            "formula_coefficient_gap",
            f"Display formula uses beta coefficients {subscripts} but skips {missing}; a regression term may be dropped.",
            evidence=normalized_space(formula)[:180],
            suggestion="Compare the display equation with the PDF image and restore any missing coefficient term.",
        )
    return issues


def scan_formula_residuals(md_text: str, pdf_text: str, lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    label_lines: list[tuple[str, int, str]] = []
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "equation (" in stripped.lower():
            continue
        match = EQUATION_LABEL_RE.match(stripped)
        if match:
            label_lines.append((match.group(1).lower(), line_no, stripped))
    for idx, (label, line_no, text) in enumerate(label_lines):
        for other_label, other_line, other_text in label_lines[idx + 1 :]:
            if other_label != label:
                continue
            if 0 < other_line - line_no <= 8:
                add_issue(
                    issues,
                    "formula_residual",
                    f"Repeated equation label {label!r} appears within {other_line - line_no} lines, which often means a half-converted formula was left beside the corrected one.",
                    line=line_no,
                    evidence=f"{text} / {other_text}",
                    suggestion="Compare this formula block against the PDF image and keep only the PDF-backed formula and number.",
                )

    pdf_norm = normalize_token_text(pdf_text)
    for match in GREEK_SUBSCRIPT_RE.finditer(md_text):
        symbol = match.group("symbol")
        sub = match.group("braced") or match.group("plain") or ""
        if len(sub) < 2 or len(set(sub.lower())) != 1:
            continue
        token = normalize_token_text(f"{symbol}{sub}")
        if token and token not in pdf_norm:
            line_no = line_number_for_offset(md_text, match.start())
            add_issue(
                issues,
                "formula_subscript_not_pdf_backed",
                f"Greek subscript token {match.group(0)!r} appears in Markdown but not in the extracted PDF text.",
                line=line_no,
                evidence=line_excerpt(lines, line_no),
                suggestion="Visually verify the formula/explanation against the rendered PDF page; repeated self-subscripts are common OCR mistakes.",
            )
    return issues


def figure_label_parts_from_line(line: str) -> tuple[str, str] | None:
    normalized = " ".join(line.strip().split())
    match = FIGURE_LABEL_RE.match(normalized)
    if not match:
        return None
    rest = str(match.group("rest") or "").strip()
    body_reference_starts = (
        "shows",
        "show",
        "illustrates",
        "illustrate",
        "delivers",
        "plots",
        "presents",
        "reports",
        "demonstrates",
        "depicts",
        "provides",
        "reveals",
        "also",
    )
    if rest and re.match(rf"^(?:{'|'.join(body_reference_starts)})\b", rest, re.I):
        return None
    return str(match.group("label")).upper(), rest


def figure_label_from_line(line: str) -> str | None:
    parts = figure_label_parts_from_line(line)
    return parts[0] if parts else None


def substantive_inline_caption_text(rest: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", rest)
    clean = re.sub(r"[*_`]+", " ", clean)
    clean = re.sub(r"^[\s.。:：\-–—]+", "", clean)
    clean = " ".join(clean.split())
    if not clean or re.fullmatch(r"[\W_]+", clean):
        return ""
    return clean


def extract_figure_labels_from_text(text: str) -> list[str]:
    labels: list[str] = []
    for raw_line in text.splitlines():
        label = figure_label_from_line(raw_line)
        if label:
            labels.append(label)
    return labels


def figure_label_with_sup_exists(md_text: str, base_label: str, footnote_marker: str) -> bool:
    base = re.escape(base_label)
    marker = re.escape(footnote_marker)
    prefix = rf"(?:\b(?:fig(?:ure)?\.?|figure|fig)\s*{base}\s*[\.:：]?\s*|(?:\u56fe|\u9644\u56fe)\s*{base}\s*[\.:：]?\s*)"
    return bool(
        re.search(prefix + rf"<sup>\s*\^?\{{?{marker}\}}?\s*</sup>", md_text, re.I)
        or re.search(prefix + rf"\[\^{marker}\]", md_text, re.I)
    )


def pdf_figure_label_is_footnote_glue(label: str, md_text: str, md_labels: set[str]) -> bool:
    parts = figure_footnote_glue_parts(label, md_labels, footnote_markers_in_md(md_text))
    if not parts:
        return False
    base_label, footnote_marker = parts
    return figure_label_with_sup_exists(md_text, base_label, footnote_marker)


def footnote_markers_in_md(md_text: str) -> set[str]:
    markers: set[str] = set()
    for match in re.finditer(rf"<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>|\[\^([^\]]+)\]", md_text):
        marker = (match.group(1) or match.group(2) or "").strip()
        if marker:
            markers.add(marker)
    return markers


def figure_footnote_glue_parts(label: str, md_labels: set[str], footnote_markers: set[str]) -> tuple[str, str] | None:
    match = re.match(r"^([A-Za-z]?\d+)\.(\d{1,2})$", label)
    if not match:
        return None
    base_label, footnote_marker = match.groups()
    if base_label.upper() not in md_labels:
        return None
    if footnote_marker in footnote_markers:
        return base_label, footnote_marker
    try:
        marker_number = int(footnote_marker)
    except ValueError:
        return None
    numeric_markers = [int(marker) for marker in footnote_markers if marker.isdigit()]
    if marker_number <= 20 and (not numeric_markers or marker_number <= max(numeric_markers) + 1):
        return base_label, footnote_marker
    return None


def simple_numeric_label(label: str) -> int | None:
    return int(label) if re.fullmatch(r"\d+", label) else None


def missing_figure_label_is_sequence_gap(label: str, pdf_labels: set[str], md_labels: set[str]) -> bool:
    number = simple_numeric_label(label)
    if number is None:
        return False
    pdf_numbers = sorted({value for value in (simple_numeric_label(item) for item in pdf_labels) if value is not None})
    md_numbers = sorted({value for value in (simple_numeric_label(item) for item in md_labels) if value is not None})
    if len(pdf_numbers) < 2 or not md_numbers:
        return False
    return number < max(pdf_numbers) and any(value > number for value in md_numbers)


def scan_figure_labels(pdf_text: str, md_text: str, lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    pdf_label_set = set(extract_figure_labels_from_text(pdf_text))
    pdf_labels = sorted(pdf_label_set)
    md_labels = set(extract_figure_labels_from_text(md_text))
    body_text = body_text_for_marker_checks(md_text, lines)
    footnote_markers = footnote_markers_in_md(body_text)
    if pdf_labels:
        for label in pdf_labels:
            if label in md_labels:
                continue
            glue_parts = figure_footnote_glue_parts(label, md_labels, footnote_markers)
            if glue_parts:
                base_label, footnote_marker = glue_parts
                if figure_label_with_sup_exists(body_text, base_label, footnote_marker):
                    continue
                add_issue(
                    issues,
                    "figure_caption_sequence",
                    f"PDF text suggests FIGURE {label}, but this is likely FIGURE {base_label} with footnote marker {footnote_marker} glued into the figure reference.",
                    suggestion=(
                        f"Restore the reference as Figure {base_label} with footnote marker {footnote_marker} "
                        "at that location, then verify the matching footnote ledger entry."
                    ),
                )
                continue
            severity = "blocker" if missing_figure_label_is_sequence_gap(label, pdf_label_set, md_labels) else "warning"
            add_issue(
                issues,
                "figure_caption_sequence",
                f"PDF contains FIGURE {label}, but the final Markdown does not preserve that figure label.",
                severity=severity,
                suggestion="Restore the figure number/title/caption text while keeping image links removed.",
            )
    for idx, line in enumerate(lines, 1):
        parts = figure_label_parts_from_line(line)
        if not parts:
            continue
        label, rest = parts
        if substantive_inline_caption_text(rest):
            continue
        next_nonempty = ""
        for next_line in lines[idx : min(len(lines), idx + 6)]:
            if next_line.strip():
                next_nonempty = next_line.strip()
                break
        if not next_nonempty or MD_HEADING_RE.match(next_nonempty) or FIGURE_LABEL_RE.match(next_nonempty):
            add_issue(
                issues,
                "figure_caption_sequence",
                f"Figure label FIGURE {label} has no nearby title/caption text.",
                line=idx,
                evidence=line_excerpt(lines, idx),
                suggestion="Preserve the figure title/caption from the PDF after deleting the image link.",
            )
    return issues


def scan_references(md_text: str, lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    start, end = reference_section_range(lines)
    if start is None or end is None:
        add_issue(
            issues,
            "reference_entry_audit",
            "No References/Bibliography section heading was found.",
            suggestion="Verify whether the source PDF has references and preserve them before delivery.",
        )
        return issues

    ref_lines = lines[start - 1 : end]
    ref_text = "\n".join(ref_lines)
    for match in REFERENCE_MATH_WRAPPER_RE.finditer(ref_text):
        line_no = start + ref_text[: match.start()].count("\n")
        add_issue(
            issues,
            "reference_entry_audit",
            "Reference entry contains math-style formatting wrapper such as ${\\it ...}$.",
            line=line_no,
            evidence=line_excerpt(lines, line_no),
            suggestion="Rewrite the reference as plain Markdown text matching the PDF entry.",
        )

    for match in re.finditer(r"doi\.or\s+g/", ref_text, re.I):
        line_no = start + ref_text[: match.start()].count("\n")
        add_issue(
            issues,
            "reference_doi_artifact",
            "DOI domain is split by whitespace.",
            line=line_no,
            evidence=line_excerpt(lines, line_no),
            suggestion="Join the DOI URL exactly as a continuous URL.",
        )
    for line_no in range(start, end + 1):
        line = lines[line_no - 1]
        if re.search(r"10\.\d{1,9}\s+\d", line):
            add_issue(
                issues,
                "reference_doi_artifact",
                "DOI prefix/path contains an internal whitespace split.",
                line=line_no,
                evidence=line.strip()[:500],
                suggestion="Join the DOI path exactly as shown by the PDF URL.",
            )
        if re.search(r"doi\.or\s+g/", line, re.I):
            continue
        if "doi.org" in line.lower():
            if re.search(r"doi\.org/\S+\s+[0-9A-Za-z][0-9A-Za-z./_-]*", line, re.I):
                add_issue(
                    issues,
                    "reference_doi_artifact",
                    "DOI URL appears to contain an internal whitespace split.",
                    line=line_no,
                    evidence=line.strip()[:500],
                    suggestion="Compare the DOI with the PDF and remove OCR-inserted spaces inside the URL.",
                )

    for line_no in range(start, end + 1):
        line = lines[line_no - 1]
        stripped = line.strip()
        if not stripped:
            continue
        if line_is_reference_bullet(line):
            continue
        if line.startswith((" ", "\t")) and re.match(r"^[A-Z][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+,", stripped):
            following = ""
            for idx in range(line_no + 1, min(end, line_no + 4) + 1):
                if lines[idx - 1].strip():
                    following = lines[idx - 1].strip()
                    break
            if following.startswith("- ") and following[2:50] == stripped[:48]:
                add_issue(
                    issues,
                    "reference_duplicate_fragment",
                    "Indented reference fragment duplicates the following reference entry.",
                    line=line_no,
                    evidence=line_excerpt(lines, line_no, radius=2),
                    suggestion="Delete the orphan fragment and keep one complete PDF-backed reference entry.",
                )
            else:
                add_issue(
                    issues,
                    "reference_entry_audit",
                    "Indented reference-looking line is not attached to a clear reference entry.",
                    severity="warning",
                    line=line_no,
                    evidence=line.strip()[:500],
                    suggestion="Check whether this is an intentional continuation or an orphan OCR fragment.",
                )

    return issues


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run a PDF-grounded independent final audit that does not trust ledger pass/fail claims."
    )
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--md", required=True, type=Path)
    parser.add_argument("--ledger", type=Path, help="Optional review_ledgers.json path for report provenance.")
    parser.add_argument("--strict-exit", action="store_true", help="Return exit code 1 when audit verdict is FAIL.")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    pdf = args.pdf.resolve()
    md = args.md.resolve()
    if not pdf.exists():
        raise SystemExit(f"Missing source PDF: {pdf}")
    if not md.exists():
        raise SystemExit(f"Missing corrected Markdown: {md}")

    md_text = read_text(md)
    lines = md_text.splitlines()
    pdf_texts, extractor_warnings = extract_pdf_texts(pdf)
    pdf_text = "\n".join(pdf_texts)
    ledger = read_json_if_exists(args.ledger or (workdir / "review_ledgers.json"))

    blockers: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for issue in [
        *scan_editorial_residue(md_text, lines),
        *scan_marker_artifacts(md_text, lines, ledger),
        *scan_duplicate_footnote_text(md_text, lines),
        *scan_footnote_completeness(md_text, lines),
        *scan_publication_footer_residue(lines),
        *scan_numeric_claim_coverage(pdf_text, md_text),
        *scan_footnote_anchor_consistency(pdf_texts, md_text, lines, ledger),
        *scan_formula_coefficient_gap(md_text),
        *scan_formula_residuals(md_text, pdf_text, lines),
        *scan_figure_labels(pdf_text, md_text, lines),
        *scan_references(md_text, lines),
    ]:
        if issue.get("severity") == "warning":
            warnings.append(issue)
        else:
            blockers.append(issue)
    for warning in extractor_warnings:
        add_issue(warnings, "pdf_text_extraction", warning, severity="warning")

    verdict = "PASS" if not blockers else "FAIL"
    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "verdict": verdict,
        "passed": verdict == "PASS",
        "workdir": str(workdir),
        "pdf": str(pdf),
        "md": str(md),
        "ledger": str(args.ledger.resolve()) if args.ledger else str(workdir / "review_ledgers.json"),
        "summary": {
            "blocker_count": len(blockers),
            "warning_count": len(warnings),
            "pdf_pages_with_text": sum(1 for text in pdf_texts if text.strip()),
            "md_lines": len(lines),
        },
        "blockers": blockers,
        "warnings": warnings,
    }
    atomic_write_json(workdir / "final_independent_audit_report.json", report)

    print(verdict)
    if blockers:
        print("Blockers:")
        for issue in blockers[:80]:
            line = f" line {issue.get('md_line')}" if issue.get("md_line") else ""
            print(f"- [{issue.get('category')}{line}] {issue.get('message')}")
    if warnings:
        print("Warnings:")
        for issue in warnings[:30]:
            line = f" line {issue.get('md_line')}" if issue.get("md_line") else ""
            print(f"- [{issue.get('category')}{line}] {issue.get('message')}")
    print(f"Report: {workdir / 'final_independent_audit_report.json'}")
    return 1 if args.strict_exit and blockers else 0


if __name__ == "__main__":
    raise SystemExit(main())
