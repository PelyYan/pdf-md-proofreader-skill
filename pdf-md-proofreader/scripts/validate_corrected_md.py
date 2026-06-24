from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any


MOJIBAKE_MARKERS = [
    "\ufffd",
    "\u9225",  # common mojibake for curly quotes/dashes in English references
    "\u951f",  # common replacement-looking mojibake in Chinese text
    "\u95b3",
    "\u95b5",
    "\u95c1",
]
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
EDITORIAL_PHRASE_RE = re.compile(
    r"(?:PDF\s+text-layer\s+artifact|glued\s+footnote|agent\s+note|"
    r"\bplaceholder\b|\bTODO\b|\bFIXME\b|\bXXX\b|"
    r"\u5360\u4f4d|\u5f85\u8865|\u811a\u624b\u67b6)",
    re.I,
)

ARTIFICIAL_HYPHEN_WORDS = [
    "sub-sidies",
    "work-ing",
    "tar-iff",
    "tar-iffs",
    "coef-ficient",
    "coef-ficients",
    "signif-icant",
    "signifi-cant",
    "differ-ential",
    "ex-perience",
    "disproportion-ately",
    "contempo-rary",
]

CHINESE_PLACEHOLDER_PATTERNS = [
    re.compile(pattern)
    for pattern in [
        r"\u5f85\u6838(?:\u5bf9|\u5b9e|\u67e5|\u9a8c)?",  # pending check/verification
        r"\u5f85\u786e\u8ba4",  # pending confirmation
        r"\u9700(?:\u8981)?\u6838(?:\u5bf9|\u5b9e|\u67e5|\u9a8c)",  # needs check/verification
        r"\u65e0\u6cd5\u786e\u8ba4",  # cannot confirm
        r"\u65e0\u6cd5\u6838(?:\u5bf9|\u5b9e|\u67e5|\u9a8c)",  # cannot verify
        r"\u672a(?:\u80fd)?\u786e\u8ba4",  # unconfirmed
        r"\u672a\u6838(?:\u5bf9|\u5b9e|\u67e5|\u9a8c)",  # unverified
        r"(?:\[|\u3010|\(|\uff08)\s*\u4e0d\u786e\u5b9a(?!\u6027)\s*(?:\]|\u3011|\)|\uff09)",  # bracketed uncertainty
        r"\u4e0d\u786e\u5b9a(?!\u6027)\s*[:\uff1a]",  # uncertainty followed by colon
        r"\u4e0d\u786e\u5b9a(?!\u6027)\s*(?:\uff0c|,|\u3002|\uff1b|;)?\s*(?:\u8bf7|\u9700|\u9700\u8981|\u5f85|\u65e0\u6cd5|\u672a\u80fd|\u4e0d\u80fd|\u518d|\u4eba\u5de5|\u6838\u5bf9|\u6838\u5b9e|\u786e\u8ba4|\u68c0\u67e5|\u590d\u67e5)",
        r"(?:\u8fd9\u91cc|\u6b64\u5904|\u8be5\u5904|\u5185\u5bb9|\u6570\u636e|\u516c\u5f0f|\u8868\u683c).{0,8}\u4e0d\u786e\u5b9a(?!\u6027)",
    ]
]

SOURCE_ANOMALY_PATTERNS = [
    re.compile(r"\bFigure\s+\)", re.I),
    re.compile(r"\bFig\.\s+\)", re.I),
    re.compile(r"\bFigures?\s+and\s*$", re.I),
    re.compile(r"\bFigures\s+and\s+(?:focus|show|display|report)\b", re.I),
    re.compile(r"\b(?:in|from|provided in|shown in|reported in|Appendix)\s+Table\.", re.I),
    re.compile(r"\b(?:Appendix\s+)?Tables\s*[-\u2013\u2014]\s*", re.I),
]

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
OBJECT_OR_CAPTION_START_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:\*\*)?\s*(?:"
    r"(?:fig(?:ure)?\.?|fig|figure|table|tab\.?|appendix\s+(?:fig(?:ure)?\.?|table))\s+"
    r"(?:[A-Z]?\d+(?:\.\d+)?|[IVXLCDM]+)\b"
    r"|(?:notes?|note|source|sources)\s*[\.:]"
    r"|</?(?:table|thead|tbody|tfoot|tr|td|th|caption)\b"
    r"|\|"
    r")",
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


def iter_pipe_tables(text: str) -> list[tuple[int, int, list[str]]]:
    blocks: list[tuple[int, int, list[str]]] = []
    cur: list[str] = []
    start_line = 0
    for line_no, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            if not cur:
                start_line = line_no
            cur.append(line)
        elif cur:
            blocks.append((start_line, line_no - 1, cur))
            cur = []
    if cur:
        blocks.append((start_line, start_line + len(cur) - 1, cur))
    return blocks


def is_separator(line: str) -> bool:
    return bool(re.fullmatch(r"\s*\|[\s:\-|]+\|\s*", line))


def pipe_separator_count(line: str) -> int:
    return max(0, re.sub(r"\\\|", "", line).count("|") - 1)


def normalize_inline(value: str) -> str:
    value = value.replace("\u00ad", "")
    value = re.sub(r"\s+", "", value)
    return value.strip()


def line_number_for_offset(text: str, offset: int) -> int:
    return text[:offset].count("\n") + 1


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


def line_window(text: str, start_line: Any, end_line: Any, before: int = 8, after: int = 3) -> tuple[str, bool]:
    try:
        start = int(start_line)
        end = int(end_line)
    except Exception:
        return "", False
    lines = text.splitlines()
    if start < 1 or end < start or start > len(lines):
        return "", False
    left = max(1, start - before)
    right = min(len(lines), end + after)
    return "\n".join(lines[left - 1 : right]), True


def strip_markdown_for_rough_text(text: str) -> str:
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\$\$.*?\$\$", " ", text, flags=re.S)
    text = re.sub(r"(?<!\\)\$(?!\s|\d)(?:\\.|[^$\\\n]){1,200}?(?<!\\)\$", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", text)
    text = re.sub(r"\[[^\]]+\]\([^)]+\)", " ", text)
    text = re.sub(r"[#>*_`|\\-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def ocr_compare_tokens(value: str) -> list[str]:
    clean = strip_markdown_for_rough_text(value)
    clean = re.sub(r"<[^>]+>", " ", clean)
    return re.findall(r"[A-Za-z0-9]+", clean)


def numeric_value(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", stripped):
            return float(stripped)
    return None


def validate_pdf_backed_ocr_confusions(text: str, page_texts: list[str], failures: list[str]) -> None:
    if not page_texts:
        return
    pdf_compare = " ".join(token.lower() for token in ocr_compare_tokens(" ".join(page_texts)))

    bad_to_expected = {"Al": "AI", "A1": "AI"}
    pdf_has_expected_ai = bool(re.search(r"\bai\b", pdf_compare))
    pdf_has_suspicious_ai_tokens = any(re.search(rf"\b{re.escape(token.lower())}\b", pdf_compare) for token in bad_to_expected)
    if not pdf_has_expected_ai and not pdf_has_suspicious_ai_tokens:
        return

    whitelist_neighbors = {
        "algebra",
        "algorithm",
        "alignment",
        "aluminium",
        "aluminum",
        "alton",
        "alvarez",
        "et",
    }
    for line_no, line in enumerate(text.splitlines(), 1):
        high_risk_context = (
            line_no <= 80
            or re.search(
                r"\b(?:abstract|keyword|title|fig(?:ure)?|table|note|reference|appendix|where|denote|variable)\b",
                line,
                re.I,
            )
            or re.search(r"(?:摘要|关键词|标题|图|表|注|参考文献|变量|表示)", line)
        )
        if not high_risk_context:
            continue
        tokens = ocr_compare_tokens(line)
        for idx, token in enumerate(tokens):
            if token not in bad_to_expected:
                continue
            if token == "Al" and idx + 1 < len(tokens) and re.fullmatch(r"(?:19|20)\d{2}", tokens[idx + 1]):
                continue
            if token == "Al" and idx > 0 and tokens[idx - 1].lower() == "et":
                continue
            lowered_neighbors = {t.lower() for t in tokens[max(0, idx - 2) : min(len(tokens), idx + 3)]}
            if lowered_neighbors & whitelist_neighbors:
                continue
            corrected = list(tokens)
            corrected[idx] = bad_to_expected[token]
            start = max(0, idx - 4)
            end = min(len(corrected), idx + 8)
            phrase_tokens = corrected[start:end]
            if len(phrase_tokens) < 4:
                continue
            phrase = " ".join(t.lower() for t in phrase_tokens)
            original_phrase = " ".join(t.lower() for t in tokens[start:end])
            if pdf_has_expected_ai and phrase in pdf_compare and original_phrase not in pdf_compare:
                failures.append(
                    f"Likely OCR confusion at final MD line {line_no}: {token!r} should be checked against PDF token 'AI'."
                )
                break
            if not pdf_has_expected_ai and pdf_has_suspicious_ai_tokens and original_phrase in pdf_compare:
                failures.append(
                    f"Possible PDF-text-layer OCR confusion at final MD line {line_no}: {token!r} appears in a high-risk context; visually check whether the source PDF shows 'AI'."
                )
                break


def has_unresolved_chinese_placeholder(text: str) -> bool:
    return any(pattern.search(text) for pattern in CHINESE_PLACEHOLDER_PATTERNS)


def strip_fenced_code_blocks(text: str) -> str:
    lines: list[str] = []
    in_fence = False
    fence_marker = ""
    for line in text.splitlines():
        fence_match = re.match(r"\s*(```+|~~~+)", line)
        if fence_match:
            marker_type = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker_type
            elif marker_type == fence_marker:
                in_fence = False
                fence_marker = ""
            lines.append("")
            continue
        lines.append("" if in_fence else line)
    return "\n".join(lines)


def strip_inline_code_spans(text: str) -> str:
    return re.sub(r"`+[^`\n]*`+", lambda match: " " * len(match.group(0)), text)


def strip_markdown_code(text: str) -> str:
    return strip_inline_code_spans(strip_fenced_code_blocks(text))


def count_display_math_fences_outside_code(text: str) -> int:
    count = 0
    in_fence = False
    fence_marker = ""
    for line in text.splitlines():
        fence_match = re.match(r"\s*(```+|~~~+)", line)
        if fence_match:
            marker = fence_match.group(1)
            marker_type = marker[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker_type
            elif marker_type == fence_marker:
                in_fence = False
                fence_marker = ""
            continue
        if not in_fence:
            count += strip_inline_code_spans(line).count("$$")
    return count


def heading_line_numbers(text: str, pattern: re.Pattern[str]) -> list[int]:
    lines = text.splitlines()
    return [idx for idx, line in enumerate(lines, 1) if pattern.search(line.strip())]


ENDNOTE_HEADING_RE = re.compile(r"^#{1,6}\s*(footnotes?|endnotes?|notes?|\u811a\u6ce8|\u6ce8\u91ca)\b", re.I)
REFERENCE_HEADING_RE = re.compile(r"^#{1,6}\s*(references|bibliography|\u53c2\u8003\u6587\u732e)\b", re.I)
FRONT_MATTER_HEADING_RE = re.compile(
    r"^#{1,6}\s*(?:abstract|keywords?|key\s+words|jel|acknowledg(?:e)?ments?|funding|"
    r"author(?:s)?|affiliations?|appendix|\u6458\u8981|\u5173\u952e\u8bcd|\u57fa\u91d1|"
    r"\u81f4\u8c22|\u4f5c\u8005|\u9644\u5f55)\b",
    re.I,
)
NUMBERED_BODY_HEADING_RE = re.compile(
    r"^#{1,6}\s*(?:\d{1,2}(?:\.\d{1,2})*\.?|[IVX]+\s*\.|[\u4e00\u4e8c\u4e09\u56db\u4e94"
    r"\u516d\u4e03\u516b\u4e5d\u5341]+[、.．])\s*\S+",
    re.I,
)
BODY_START_HEADING_RE = re.compile(
    r"^#{1,6}\s*(?:"
    r"introduction|background|literature\s+review|related\s+literature|theoretical\s+framework|"
    r"model(?:\s+setup)?|data|empirical|results?|conclusions?|concluding\s+remarks|"
    r"methodology|methods|research\s+design|analysis|"
    r"\u5f15\u8a00|\u5bfc\u8bba|\u80cc\u666f|\u6587\u732e\u7efc\u8ff0|\u7406\u8bba|"
    r"\u6a21\u578b|\u673a\u5236|\u6570\u636e|\u5b9e\u8bc1|\u7ed3\u679c|\u7ed3\u8bba|\u7814\u7a76\u8bbe\u8ba1"
    r")\b",
    re.I,
)


def endnote_section_bounds(text: str) -> tuple[int | None, int | None]:
    lines = text.splitlines()
    start = None
    for idx, line in enumerate(lines, 1):
        if ENDNOTE_HEADING_RE.search(line.strip()):
            start = idx
            break
    if start is None:
        return None, None
    end = len(lines) + 1
    for idx in range(start + 1, len(lines) + 1):
        if REFERENCE_HEADING_RE.search(lines[idx - 1].strip()):
            end = idx
            break
    return start, end


def first_body_line(text: str) -> int:
    for idx, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped.startswith("#"):
            continue
        if (
            FRONT_MATTER_HEADING_RE.search(stripped)
            or REFERENCE_HEADING_RE.search(stripped)
            or ENDNOTE_HEADING_RE.search(stripped)
        ):
            continue
        if NUMBERED_BODY_HEADING_RE.search(stripped) or BODY_START_HEADING_RE.search(stripped):
            return idx
    return 1


def read_json(path: Path | None, label: str, failures: list[str]) -> dict[str, Any] | None:
    if path is None:
        failures.append(f"Missing required {label} path.")
        return None
    if not path.exists():
        failures.append(f"Missing required {label}: {path}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        failures.append(f"Cannot parse {label} JSON at {path}: {exc}")
        return None
    if not isinstance(data, dict):
        failures.append(f"{label} JSON at {path} must be an object, not {type(data).__name__}.")
        return None
    return data


BLANK_EVIDENCE_VALUES = {"", "none", "null", "n/a", "na", "unknown", "various", "tbd", "todo"}
RECHECK_STATUS_ACCEPT_VALUES = {"resolved", "verified", "closed"}
RECHECK_STATUS_REJECT_VALUES = {"verified", "closed"}
READING_ORDER_NA_VALUES = {"not_applicable", "not applicable", "n/a", "na"}


def is_blankish(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, (list, tuple, set)):
        return not any(not is_blankish(item) for item in value)
    if isinstance(value, dict):
        return not value
    return str(value).strip().lower() in BLANK_EVIDENCE_VALUES


def flatten_values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        flattened: list[Any] = []
        for item in value:
            flattened.extend(flatten_values(item))
        return flattened
    return [value]


def parse_page_numbers(value: Any) -> set[int]:
    if is_blankish(value) or isinstance(value, bool):
        return set()
    if isinstance(value, int):
        return {value}
    if isinstance(value, float) and value.is_integer():
        return {int(value)}
    if isinstance(value, (list, tuple, set)):
        pages: set[int] = set()
        for item in value:
            pages.update(parse_page_numbers(item))
        return pages

    raw = str(value).strip()
    pages: set[int] = set()
    parts = [part.strip() for part in re.split(r"[,，;；]", raw) if part.strip()]
    if not parts:
        parts = [raw]
    for part in parts:
        range_match = re.fullmatch(
            r"(?:p+\.?\s*)?(\d+)\s*[-\u2013\u2014\u2212~\uff5e]\s*(?:p+\.?\s*)?(\d+)",
            part,
            re.I,
        )
        if range_match:
            start, end = sorted((int(range_match.group(1)), int(range_match.group(2))))
            pages.update(range(start, end + 1))
            continue
        if re.fullmatch(r"(?:p+\.?\s*)?\d+", part, re.I):
            match = re.search(r"\d+", part)
            if match:
                pages.add(int(match.group(0)))
            continue
        for item in re.findall(r"\b\d+\b", part):
            pages.add(int(item))
    return pages


def page_numbers_from_path(path_value: str) -> set[int]:
    name = Path(path_value).name
    matches = re.findall(r"(?:^|[^A-Za-z])(?:page|p)[_-]?0*(\d{1,4})(?=[^0-9]|$)", name, re.I)
    return {int(match) for match in matches}


def resolve_evidence_path(value: Any, ledger_path: Path | None) -> Path | None:
    if is_blankish(value):
        return None
    raw = str(value).strip()
    path = Path(raw)
    if path.exists():
        return path
    if ledger_path is not None and not path.is_absolute():
        candidate = ledger_path.parent / path
        if candidate.exists():
            return candidate
    return None


def collect_page_fields(entry: dict[str, Any], fields: list[str]) -> tuple[set[int], list[str]]:
    pages: set[int] = set()
    invalid: list[str] = []
    for field in fields:
        value = entry.get(field)
        if is_blankish(value):
            continue
        parsed = parse_page_numbers(value)
        if parsed:
            pages.update(parsed)
        else:
            invalid.append(field)
    return pages, invalid


def collect_image_fields(
    entry: dict[str, Any], fields: list[str], ledger_path: Path | None
) -> tuple[list[Path], list[str], set[int]]:
    existing: list[Path] = []
    missing: list[str] = []
    image_pages: set[int] = set()
    for field in fields:
        for value in flatten_values(entry.get(field)):
            if is_blankish(value):
                continue
            raw = str(value).strip()
            image_pages.update(page_numbers_from_path(raw))
            resolved = resolve_evidence_path(raw, ledger_path)
            if resolved is not None:
                existing.append(resolved)
            else:
                missing.append(raw)
    return existing, missing, image_pages


def check_pages_in_range(label: str, pages: set[int], page_count: int | None, failures: list[str]) -> None:
    if page_count is None:
        return
    for page in sorted(pages):
        if page < 1 or page > page_count:
            failures.append(f"{label} cites PDF page {page}, outside valid range 1-{page_count}.")


def require_page_image_evidence(
    entry: dict[str, Any],
    label: str,
    page_count: int | None,
    ledger_path: Path | None,
    failures: list[str],
    *,
    page_fields: list[str],
    image_fields: list[str],
    require_page: bool = True,
    require_image: bool = True,
) -> None:
    pages, invalid_page_fields = collect_page_fields(entry, page_fields)
    images, missing_images, image_pages = collect_image_fields(entry, image_fields, ledger_path)

    for field in invalid_page_fields:
        failures.append(f"{label} has non-empty but unparsable page field: {field}.")
    if require_page and not pages:
        failures.append(f"{label} lacks a specific valid PDF page or page range.")
    if require_image and not images:
        if missing_images:
            failures.append(f"{label} cites rendered page image(s) that do not exist: {', '.join(missing_images[:3])}.")
        else:
            failures.append(f"{label} lacks an existing rendered PDF page image path.")

    check_pages_in_range(label, pages, page_count, failures)
    check_pages_in_range(label, image_pages, page_count, failures)

    if pages and image_pages and not (pages & image_pages):
        failures.append(
            f"{label} page evidence is inconsistent: page field(s) cite {sorted(pages)}, "
            f"but image filename(s) indicate {sorted(image_pages)}."
        )


def html_table_line_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for match in re.finditer(r"<table\b.*?</table>", text, re.I | re.S):
        ranges.append((line_number_for_offset(text, match.start()), line_number_for_offset(text, match.end())))
    return ranges


def table_line_ranges(text: str) -> list[tuple[int, int]]:
    ranges = [(start, end) for start, end, _block in iter_pipe_tables(text)]
    ranges.extend(html_table_line_ranges(text))
    return sorted(ranges)


def line_in_ranges(line_no: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= line_no <= end for start, end in ranges)


def line_after_table(line_no: int, ranges: list[tuple[int, int]], max_after: int = 12) -> bool:
    return any(end < line_no <= end + max_after for _start, end in ranges)


def line_looks_like_table_note(line: str) -> bool:
    clean = re.sub(r"<[^>]+>", " ", line)
    clean = re.sub(r"[*_`]+", " ", clean)
    clean = " ".join(clean.split())
    return bool(TABLE_NOTE_RE.match(clean))


def find_note_lines_after(lines: list[str], end_line: int, max_after: int = 14) -> tuple[int | None, int | None, str]:
    if end_line < 1:
        return None, None, ""
    search_end = min(len(lines), end_line + max_after)
    for idx in range(end_line + 1, search_end + 1):
        line = lines[idx - 1].strip()
        if not line:
            continue
        if line_looks_like_table_note(line):
            note_lines = [line]
            last = idx
            for follow_idx in range(idx + 1, min(len(lines), idx + max_after) + 1):
                follow = lines[follow_idx - 1].strip()
                if not follow:
                    break
                if re.match(r"^#{1,6}\s+", follow) or FIGURE_LABEL_RE.match(follow) or table_label_variants(follow):
                    break
                if follow.startswith("|") or re.search(r"<table\b|</table>", follow, re.I):
                    break
                note_lines.append(follow)
                last = follow_idx
            return idx, last, " ".join(note_lines)
    return None, None, ""


def pdf_note_snippet_for_table(page_text: str, labels: list[str]) -> str:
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


def significance_note_has_bad_stars(note_text: str) -> bool:
    clean = note_text.replace("\\*", "*")
    clean = re.sub(r"<sup>\s*(\*{1,3})\s*</sup>", r"\1", clean, flags=re.I)
    clean = re.sub(r"<[^>]+>", " ", clean)
    if re.search(r"(?:\u2020|\u2021|\\dagger|\\ddagger)", clean):
        return False
    if not re.search(r"significance|显著", clean, re.I):
        return False
    # Two-level or dagger significance schemes are legitimate in some journals.
    # Fail only obvious corruption, such as a duplicated single-star sequence
    # where the three-star marker has almost certainly been lost.
    if re.search(r"(?<!\*)\*\s*,\s*\*\*\s*,?\s*(?:and|&)?\s*\*(?!\*)", clean, re.I):
        return True
    if re.search(r"(?<!\*)\*\s*(?:p|<|at).{0,40}\*\*\s*(?:p|<|at).{0,40}\*(?!\*)", clean, re.I):
        return True
    return False


def validate_caption_note_artifacts(
    text: str,
    failures: list[str],
    warnings: list[str],
    documented_anomalies: list[dict[str, Any]] | None = None,
) -> None:
    documented_anomalies = documented_anomalies or []
    for line_no, line in enumerate(text.splitlines(), 1):
        clean = strip_inline_markup(line)
        if not clean:
            continue
        if re.search(r"\(\d+\)\.0\),", clean) and not anomaly_is_documented(line_no, clean, documented_anomalies):
            failures.append(
                f"Likely duplicated or truncated enumerated caption/note artifact at line {line_no}."
            )
        if (
            (FIGURE_LABEL_RE.match(clean) or line_looks_like_table_note(clean))
            and len(clean) > 250
            and re.search(r"\(\d+\)", clean)
            and re.search(r"[A-Za-z]{4,}$", clean)
            and clean[-1] not in ".。;；:)）]"
        ):
            warnings.append(
                f"Long figure/table note at line {line_no} may be truncated; verify against the PDF image."
            )
        if line_looks_like_table_note(clean) and significance_note_has_bad_stars(line):
            failures.append(
                f"Table note at line {line_no} has an inconsistent significance-star sequence."
            )


def uppercase_letter_ratio(text: str) -> float:
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for ch in letters if ch.isupper()) / len(letters)


def looks_like_interrupting_object_line(line: str, after_object: bool = False) -> bool:
    clean = strip_inline_markup(line).strip()
    if not clean:
        return True
    if OBJECT_OR_CAPTION_START_RE.match(clean):
        return True
    if line_looks_like_table_note(clean):
        return True
    if after_object and not re.match(r"^[a-z]", clean):
        return True
    if after_object and uppercase_letter_ratio(clean) >= 0.55:
        return True
    return False


def find_hyphenation_assembly_failures(text: str) -> list[str]:
    failures: list[str] = []
    lines = text.splitlines()
    seen: set[tuple[int, int]] = set()
    for idx, line in enumerate(lines):
        clean = strip_inline_markup(line).rstrip()
        match = re.search(r"\b([A-Za-z]{2,})-\s*$", clean)
        if not match:
            continue
        prefix = match.group(1)
        saw_object = False
        for next_idx in range(idx + 1, min(len(lines), idx + 20)):
            next_clean = strip_inline_markup(lines[next_idx]).strip()
            if looks_like_interrupting_object_line(next_clean, after_object=saw_object):
                if next_clean and OBJECT_OR_CAPTION_START_RE.match(next_clean):
                    saw_object = True
                continue
            continuation = re.match(r"^([a-z][A-Za-z]{1,})\b", next_clean)
            if continuation:
                pair = (idx + 1, next_idx + 1)
                if pair not in seen:
                    seen.add(pair)
                    failures.append(
                        "Likely broken line-break hyphenation or linear-assembly interruption "
                        f"from line {idx + 1} to line {next_idx + 1}: "
                        f"'{prefix}-' continues as '{continuation.group(1)}' "
                        "after intervening content. Merge or restore the word exactly as shown in the PDF "
                        "and verify nearby figure/table/caption placement."
                    )
                break
            break
    return failures


def should_skip_footnote_layout_line(line_no: int, line: str, table_ranges: list[tuple[int, int]]) -> bool:
    if line_in_ranges(line_no, table_ranges):
        return True
    if line_looks_like_table_note(line):
        return True
    if line_after_table(line_no, table_ranges) and re.match(
        rf"\s*(?:<p[^>]*>\s*)?(?:<sup>\s*{FOOTNOTE_MARKER_PATTERN}\s*</sup>|\[\^[^\]]+\])\s*:?\s+",
        line,
        re.I,
    ):
        return True
    return False


def body_footnote_marker_locations(text: str) -> dict[str, list[int]]:
    end_start, end_end = endnote_section_bounds(text)
    body_start = first_body_line(text)
    lines = text.splitlines()
    table_ranges = table_line_ranges(text)
    locations: dict[str, list[int]] = {}
    for line_no, line in enumerate(lines, 1):
        in_endnotes = end_start is not None and end_start < line_no < (end_end or len(lines) + 1)
        if (
            in_endnotes
            or line_no < body_start
            or should_skip_footnote_layout_line(line_no, line, table_ranges)
        ):
            continue
        for marker in footnote_markers_in_text(line):
            locations.setdefault(marker, []).append(line_no)
    return locations


FOOTNOTE_MARKER_CHARS = r"0-9A-Za-z*\u2460-\u24FF\uFF10-\uFF19"
FOOTNOTE_MARKER_PATTERN = rf"[{FOOTNOTE_MARKER_CHARS}]+"


def validate_footnote_layout_text(text: str, failures: list[str]) -> None:
    end_start, end_end = endnote_section_bounds(text)
    body_start = first_body_line(text)
    lines = text.splitlines()
    table_ranges = table_line_ranges(text)
    body_scan_lines: list[str] = []
    for line_no, line in enumerate(lines, 1):
        in_endnotes = end_start is not None and end_start < line_no < (end_end or len(lines) + 1)
        if (
            in_endnotes
            or line_no < body_start
            or should_skip_footnote_layout_line(line_no, line, table_ranges)
        ):
            continue
        body_scan_lines.append(line)

    body_markers = footnote_markers_in_text("\n".join(body_scan_lines))
    if body_markers and end_start is None:
        failures.append(
            "Body footnote markers exist but no Footnotes/Notes section was found before References."
        )

    for line_no, line in enumerate(lines, 1):
        in_endnotes = end_start is not None and end_start < line_no < (end_end or len(lines) + 1)
        if (
            in_endnotes
            or line_no < body_start
            or should_skip_footnote_layout_line(line_no, line, table_ranges)
        ):
            continue
        clean_body_line = re.sub(r"^\s*(?:<(?:p|div|li)[^>]*>\s*)?", "", line, flags=re.I)
        if re.fullmatch(
            rf"\s*\$?\s*(?:<sup>\s*\^?\{{?{FOOTNOTE_MARKER_PATTERN}\}}?\s*</sup>|\[\^{FOOTNOTE_MARKER_PATTERN}\])\s*\$?\s*(?:</(?:p|div|li)>\s*)?",
            clean_body_line,
            flags=re.I,
        ):
            failures.append(
                f"Isolated body footnote marker at line {line_no}; attach the marker to the PDF body sentence or remove the duplicate."
            )
        if re.match(rf"\s*\$?\s*<sup>\s*\^?\{{?{FOOTNOTE_MARKER_PATTERN}\}}?\s*</sup>\s*\$?\s+\S", clean_body_line):
            failures.append(
                f"Footnote text appears in the body at line {line_no}; move footnotes to a Footnotes/Notes section."
            )
        if re.match(rf"\s*\[\^{FOOTNOTE_MARKER_PATTERN}\]\s*:?\s+\S", clean_body_line) or re.match(
            rf"\s*\[\^{FOOTNOTE_MARKER_PATTERN}\]:\s*\S",
            clean_body_line,
        ):
            failures.append(
                f"Markdown footnote text appears in the body at line {line_no}; move footnotes to a Footnotes/Notes section."
            )
        if re.search(rf"\$\s*\^{FOOTNOTE_MARKER_PATTERN}\s*[A-Za-z\\]", line):
            failures.append(
                f"Possible footnote marker was absorbed into inline math at line {line_no}."
            )


PUBLICATION_FOOTER_PATTERNS = [
    (
        re.compile(r"\bDownloaded\s+from\b|\bacademic\.oup\.com\b", re.I),
        "download/source footer text",
    ),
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


def final_note_entries_for_duplicate_check(text: str) -> list[tuple[int, str, str]]:
    start, end = endnote_section_bounds(text)
    if start is None or end is None:
        return []
    entries: list[tuple[int, str, str]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if line_no <= start or line_no >= end:
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        note_text = strip_final_note_marker(stripped)
        if note_text == stripped:
            continue
        normalized = normalize_note_compare_text(note_text)
        if len(normalized) >= 50:
            entries.append((line_no, note_text, normalized))
    return entries


def body_text_outside_notes_and_references(text: str) -> tuple[str, dict[int, str]]:
    end_start, end_end = endnote_section_bounds(text)
    lines = text.splitlines()
    body_lines: list[str] = []
    line_map: dict[int, str] = {}
    in_references = False
    table_ranges = table_line_ranges(text)
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if REFERENCE_HEADING_RE.search(stripped):
            in_references = True
        in_endnotes = end_start is not None and end_start < line_no < (end_end or len(lines) + 1)
        if in_references or in_endnotes or line_in_ranges(line_no, table_ranges):
            continue
        normalized = normalize_note_compare_text(line)
        if normalized:
            body_lines.append(normalized)
            line_map[line_no] = normalized
    return "\n".join(body_lines), line_map


def validate_duplicate_footnote_text(text: str, failures: list[str]) -> None:
    entries = final_note_entries_for_duplicate_check(text)
    if not entries:
        return
    body_text, line_map = body_text_outside_notes_and_references(text)
    for note_line, _note_text, normalized_note in entries:
        needle = normalized_note[: min(140, len(normalized_note))]
        if len(needle) < 50 or needle not in body_text:
            continue
        body_line = next((line_no for line_no, normalized in line_map.items() if needle[:50] in normalized), None)
        location = f"line {body_line}" if body_line else "the body"
        failures.append(
            f"Footnote text duplicated in body at {location} and final note line {note_line}; "
            "move the note text only to the Footnotes/Notes section and keep only the body marker in the article text."
        )


def validate_publication_footer_residue(text: str, failures: list[str]) -> None:
    end_start, end_end = endnote_section_bounds(text)
    lines = text.splitlines()
    in_references = False
    for line_no, line in enumerate(lines, 1):
        stripped = strip_inline_markup(line).strip()
        if REFERENCE_HEADING_RE.search(stripped):
            in_references = True
        in_endnotes = end_start is not None and end_start < line_no < (end_end or len(lines) + 1)
        if in_references or in_endnotes or not stripped:
            continue
        for pattern, label in PUBLICATION_FOOTER_PATTERNS:
            if pattern.search(stripped):
                failures.append(
                    f"Possible {label} remains in article body/front matter at line {line_no}; remove PDF page furniture unless it is verified article content."
                )
                break


FIXED_EFFECT_DIMENSION_TERMS = {
    "i": ["firm", "entity", "individual", "unit", "company", "enterprise", "establishment", "plant"],
    "c": ["country", "group", "region", "province", "city", "industry", "sector", "market", "cohort"],
    "t": ["year", "time", "period", "date", "month", "quarter"],
}
FORMULA_EXPLANATION_INTRO_RE = re.compile(
    r"^\s*(?:where\b|in\s+which\b|with\b|here\b|let\b|denot\w+\b|"
    r"is\s+(?:defined|given|computed|measured|denoted)\s+(?:as|by)\b|"
    r"we\s+(?:define|let|denote|comput\w+|measure)\b|"
    r"represents?\b|captures?\b|measures?\b|refers?\s+to\b|equals?\b|"
    r"\u5176\u4e2d|\u5f0f\u4e2d|\u8fd9\u91cc|\u8868\u793a|\u5b9a\u4e49\u4e3a|\u53d8\u91cf|\u8bb0\u4e3a)",
    re.I,
)
FORMULA_EXPLANATION_ANYWHERE_RE = re.compile(
    r"\b(?:where|in\s+which|denot\w+|defined|given\s+by|computed\s+as|"
    r"measured\s+as|represents?|captures?|measures?|refers?\s+to)\b|"
    r"\u5176\u4e2d|\u5f0f\u4e2d|\u8868\u793a|\u5b9a\u4e49\u4e3a|\u8bb0\u4e3a",
    re.I,
)


def has_fixed_effect_phrase(text: str, terms: list[str]) -> bool:
    term_pattern = "|".join(re.escape(term) for term in terms)
    return bool(
        re.search(rf"\b(?:{term_pattern})\b.{{0,80}}\bfixed effects?\b", text, re.I | re.S)
        or re.search(rf"\bfixed effects?\b.{{0,80}}\b(?:{term_pattern})\b", text, re.I | re.S)
    )


def validate_formula_explanation_text(text: str, failures: list[str]) -> None:
    for match in re.finditer(r"\$\$(.*?)\$\$", text, re.S):
        formula = match.group(1)
        has_greek_confusion_candidate = re.search(r"(?:\\nu|ν|\\mu|μ|\\lambda|λ)_?\{?[A-Za-z0-9]*\}?", formula)
        if not has_greek_confusion_candidate and not re.search(r"\\gamma_?\{?[A-Za-z0-9]*\}?", formula):
            continue
        following = text[match.end() : match.end() + 1800]
        following_until_heading = re.split(r"\n#{1,6}\s+", following, maxsplit=1)[0]
        dims = set(re.findall(r"(?:\\nu|ν)_?\{?([ict])\}?", formula))
        v_dims = set(re.findall(r"\$[Vv]_\{?([ict])\}?\$", following_until_heading))
        if dims & v_dims:
            line_no = line_number_for_offset(text, match.end())
            failures.append(
                f"Possible Greek nu OCR confusion in formula explanation after display formula near line {line_no}."
            )
        mu_dims = set(re.findall(r"(?:\\mu|μ)_?\{?([A-Za-z0-9]+)\}?", formula))
        u_dims = set(re.findall(r"\$u_\{?([A-Za-z0-9]+)\}?\$", following_until_heading))
        if (mu_dims and mu_dims & u_dims) or (re.search(r"(?:\\mu|μ)(?!_)", formula) and re.search(r"\$u\$", following_until_heading)):
            line_no = line_number_for_offset(text, match.end())
            failures.append(
                f"Possible Greek mu OCR confusion in formula explanation after display formula near line {line_no}."
            )
        lambda_dims = set(re.findall(r"(?:\\lambda|λ)_?\{?([A-Za-z0-9]+)\}?", formula))
        l_dims = set(re.findall(r"\$l_\{?([A-Za-z0-9]+)\}?\$", following_until_heading))
        if (lambda_dims and lambda_dims & l_dims) or (
            re.search(r"(?:\\lambda|λ)(?!_)", formula) and re.search(r"\$l\$", following_until_heading)
        ):
            line_no = line_number_for_offset(text, match.end())
            failures.append(
                f"Possible Greek lambda OCR confusion in formula explanation after display formula near line {line_no}."
            )
        gamma_dims = set(re.findall(r"\\gamma_?\{?([A-Za-z0-9]+)\}?", formula))
        y_dims = set(re.findall(r"\$y_\{?([A-Za-z0-9]+)\}?\$", following_until_heading))
        if (gamma_dims and gamma_dims & y_dims) or (
            re.search(r"\\gamma(?!_)", formula) and re.search(r"\$y\$", following_until_heading)
        ):
            line_no = line_number_for_offset(text, match.end())
            failures.append(
                f"Possible Greek gamma OCR confusion in formula explanation after display formula near line {line_no}."
            )
        if len(dims) >= 2 and re.search(r"fixed effects?", following_until_heading, re.I):
            for dim, terms in FIXED_EFFECT_DIMENSION_TERMS.items():
                if dim in dims and not has_fixed_effect_phrase(following_until_heading, terms):
                    line_no = line_number_for_offset(text, match.end())
                    label = "/".join(terms[:3])
                    failures.append(
                        f"Formula explanation after display formula near line {line_no} does not clearly explain the {label} fixed-effect dimension."
                    )


def parse_line_range(value: Any) -> tuple[int, int] | None:
    if isinstance(value, int):
        return (value, value) if value > 0 else None
    if isinstance(value, list) and value:
        ints = [int(item) for item in value if isinstance(item, int) or str(item).strip().isdigit()]
        if ints:
            return min(ints), max(ints)
    text = str(value or "").strip()
    if not text:
        return None
    nums = [int(item) for item in re.findall(r"\d+", text)]
    if not nums:
        return None
    return min(nums), max(nums)


def formula_end_line_from_entry(entry: dict[str, Any], lines: list[str]) -> int | None:
    ranged = parse_line_range(entry.get("md_line_range") or entry.get("formula_md_line_range"))
    if ranged:
        return ranged[1]
    line_no = entry.get("md_line")
    try:
        start = int(line_no)
    except (TypeError, ValueError):
        return None
    if start < 1 or start > len(lines):
        return None
    if "$$" not in lines[start - 1]:
        return start
    fence_count = lines[start - 1].count("$$")
    end = start
    while fence_count % 2 and end < len(lines):
        end += 1
        fence_count += lines[end - 1].count("$$")
    return end


def formula_explanation_candidate(lines: list[str], formula_end_line: int | None) -> tuple[str, str]:
    if formula_end_line is None:
        return "", ""
    start: int | None = None
    end_limit = min(len(lines), formula_end_line + 14)
    for idx in range(formula_end_line, end_limit):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        if stripped.startswith("#") or stripped.startswith("$$") or stripped.startswith("|"):
            break
        if re.match(r"</?(?:table|tr|td|th|thead|tbody)\b", stripped, re.I):
            break
        start = idx + 1
        break
    if start is None:
        return "", ""
    end = start
    for idx in range(start - 1, min(len(lines), start + 8)):
        stripped = lines[idx].strip()
        if idx > start - 1 and (
            not stripped
            or stripped.startswith("#")
            or stripped.startswith("$$")
            or stripped.startswith("|")
            or re.match(r"</?(?:table|tr|td|th|thead|tbody)\b", stripped, re.I)
        ):
            break
        end = idx + 1
    preview = " ".join(line.strip() for line in lines[start - 1 : end] if line.strip())
    has_math_or_variable_trace = bool(
        "$" in preview
        or re.search(r"\\[A-Za-z]+", preview)
        or re.search(r"\b[A-Za-z]_\{?[A-Za-z0-9]+\}?\b", preview)
    )
    if has_math_or_variable_trace and (
        FORMULA_EXPLANATION_INTRO_RE.search(preview) or FORMULA_EXPLANATION_ANYWHERE_RE.search(preview[:260])
    ):
        return f"{start}-{end}", preview[:900]
    return "", preview[:900]


def validate_basic_text(
    text: str,
    failures: list[str],
    warnings: list[str],
    documented_anomalies: list[dict[str, Any]] | None = None,
) -> None:
    text_without_code = strip_markdown_code(text)
    if HTML_COMMENT_RE.search(text_without_code):
        failures.append("HTML comments or agent annotations remain in the delivered Markdown.")
    comment_free_text = HTML_COMMENT_RE.sub(" ", text_without_code)
    if EDITORIAL_PHRASE_RE.search(comment_free_text):
        failures.append("Editorial/meta annotation phrases remain in the delivered Markdown.")
    if re.search(r"!\[[^\]]*\]\([^)]+\)", text_without_code):
        failures.append("Markdown image links remain; delete image links but keep captions.")
    if any(marker in text for marker in MOJIBAKE_MARKERS):
        failures.append("Mojibake or Unicode replacement markers remain.")
    if count_display_math_fences_outside_code(text) % 2:
        failures.append("Unbalanced display math fences.")
    if re.search(r"\b(TODO|FIXME|UNCLEAR|GUESS|NEEDS[-_ ]?VERIFICATION)\b", text_without_code, re.I):
        failures.append("Unresolved English placeholder or uncertainty marker remains.")
    if has_unresolved_chinese_placeholder(text_without_code):
        failures.append("Unresolved Chinese placeholder or uncertainty marker remains.")
    lowered = text_without_code.lower()
    bad_hyphens = sorted({word for word in ARTIFICIAL_HYPHEN_WORDS if word in lowered})
    if bad_hyphens:
        failures.append(f"Likely line-break hyphenation artifacts remain: {', '.join(bad_hyphens)}.")
    hyphenation_assembly_failures = find_hyphenation_assembly_failures(text_without_code)
    failures.extend(hyphenation_assembly_failures)
    if not hyphenation_assembly_failures and re.search(r"[A-Za-z]{2,}-\s*\n\s*[a-z]{2,}", text_without_code):
        warnings.append("Line-ending English hyphenation candidates remain; visually confirm they are intentional.")
    validate_caption_note_artifacts(text_without_code, failures, warnings, documented_anomalies)
    validate_footnote_layout_text(text_without_code, failures)
    validate_duplicate_footnote_text(text_without_code, failures)
    validate_publication_footer_residue(text_without_code, failures)
    validate_formula_explanation_text(text_without_code, failures)


def validate_pipe_tables(text: str, failures: list[str]) -> int:
    table_count = 0
    for idx, (start, _end, block) in enumerate(iter_pipe_tables(text), 1):
        table_count += 1
        widths = [pipe_separator_count(line) for line in block]
        if len(block) < 2:
            failures.append(f"Pipe table block {idx} at line {start} has fewer than two rows.")
            continue
        if len(set(widths)) > 1:
            failures.append(f"Pipe table block {idx} at line {start} has inconsistent column counts: {widths}.")
        if not is_separator(block[1]):
            failures.append(
                f"Pipe table block {idx} at line {start} does not have a separator row as its second row. "
                "Complex multi-row headers must be converted to HTML tables."
            )
        if any(is_separator(line) for line in block[2:]):
            failures.append(
                f"Pipe table block {idx} at line {start} has a separator row after the header area. "
                "This is invalid Markdown table syntax."
            )
        content_rows = [line for line in block if not is_separator(line)]
        if len(content_rows) <= 1:
            failures.append(f"Pipe table block {idx} at line {start} appears empty or separator-only.")
    return table_count


def footnote_markers_in_text(text: str) -> list[str]:
    markers: list[str] = []
    for match in re.finditer(rf"<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>|\[\^([^\]]+)\]", text):
        markers.append((match.group(1) or match.group(2)).strip())
    return markers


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


def final_note_definition_marker(line: str) -> str | None:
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


def final_note_definition_locations(text: str) -> dict[str, list[int]]:
    start, end = endnote_section_bounds(text)
    locations: dict[str, list[int]] = {}
    if start is None or end is None:
        return locations
    lines = text.splitlines()
    for line_no in range(start + 1, end):
        if line_no < 1 or line_no > len(lines):
            continue
        marker = final_note_definition_marker(lines[line_no - 1])
        if marker:
            locations.setdefault(marker, []).append(line_no)
    return locations


def pre_endnote_footnote_marker_locations(text: str) -> dict[str, list[int]]:
    end_start, end_end = endnote_section_bounds(text)
    lines = text.splitlines()
    ref_start = None
    for idx, line in enumerate(lines, 1):
        if REFERENCE_HEADING_RE.search(line.strip()):
            ref_start = idx
            break
    locations: dict[str, list[int]] = {}
    for line_no, line in enumerate(lines, 1):
        in_endnotes = end_start is not None and end_start < line_no < (end_end or len(lines) + 1)
        in_references = ref_start is not None and line_no >= ref_start
        if in_endnotes or in_references:
            continue
        for marker in footnote_markers_in_text(line):
            normalized = normalize_footnote_marker(marker)
            if normalized:
                locations.setdefault(normalized, []).append(line_no)
    return locations


def line_contains_footnote_marker(line: str, marker: str) -> bool:
    escaped = re.escape(marker)
    return bool(
        re.search(rf"<sup>\s*\^?\{{?{escaped}\}}?\s*</sup>", line)
        or re.search(rf"\[\^{escaped}\]", line)
    )


def line_starts_with_final_note_marker(line: str, marker: str) -> bool:
    escaped = re.escape(marker)
    clean = re.sub(r"^\s*(?:[-*]\s*)?(?:<(?:p|div|li)[^>]*>\s*)?", "", line.strip(), flags=re.I)
    return bool(
        re.match(rf"<sup>\s*\^?\{{?{escaped}\}}?\s*</sup>\s+", clean)
        or re.match(rf"\[{escaped}\]\s+", clean)
        or re.match(rf"\[\^{escaped}\]:?\s+", clean)
        or re.match(rf"{escaped}\s*(?:[.)、．:：]|\s+)", clean)
    )


def nearby_line_with_footnote_marker(lines: list[str], line_no: int, marker: str, radius: int = 3) -> int | None:
    start = max(1, line_no - radius)
    end = min(len(lines), line_no + radius)
    for candidate in range(start, end + 1):
        if line_contains_footnote_marker(lines[candidate - 1], marker):
            return candidate
    return None


def validate_formula_ledger(
    formulas: list[dict[str, Any]],
    final_formulas: list[str],
    display_formula_count: int,
    text: str,
    page_count: int | None,
    ledger_path: Path | None,
    failures: list[str],
    warnings: list[str],
) -> None:
    if display_formula_count and not formulas:
        failures.append("Displayed formulas exist, but formula_ledger is empty.")
    if len(formulas) < display_formula_count:
        failures.append(f"Formula ledger has {len(formulas)} entries but Markdown has {display_formula_count} display formulas.")

    normalized_final = [normalize_inline(formula) for formula in final_formulas]
    lines = text.splitlines()
    not_applicable_reasons: list[str] = []
    for entry in formulas:
        fid = entry.get("id", "<unknown>")
        if entry.get("verification_status") != "verified":
            failures.append(f"Formula ledger entry {fid} is not verified.")
        if not entry.get("visual_checked_by_main_agent"):
            failures.append(f"Formula ledger entry {fid} lacks visual_checked_by_main_agent=true.")
        require_page_image_evidence(
            entry,
            f"Formula ledger entry {fid}",
            page_count,
            ledger_path,
            failures,
            page_fields=["pdf_page"],
            image_fields=["pdf_page_image", "rendered_page_image"],
        )
        if entry.get("pdf_equation_number") is None:
            warnings.append(f"Formula ledger entry {fid} has no equation-number field; confirm this formula is unnumbered.")
        equation_number = str(entry.get("pdf_equation_number") or "").strip()
        if equation_number and entry.get("formula_number_verified") is not True:
            failures.append(f"Formula ledger entry {fid} has an equation number but formula_number_verified is not true.")
        corrected = str(entry.get("corrected_formula") or "").strip()
        if corrected and normalize_inline(corrected) not in normalized_final:
            failures.append(
                f"Formula ledger entry {fid} corrected_formula is not synchronized with any final display formula."
            )
        explanation_verified = (
            entry.get("explanation_verified") is True
            or entry.get("formula_explanation_verified") is True
            or entry.get("symbol_explanation_verified") is True
        )
        explanation_not_applicable = (
            entry.get("explanation_not_applicable") is True
            or str(entry.get("explanation_status") or "").strip().lower() in {"not_applicable", "n/a", "na"}
        )
        if explanation_verified and explanation_not_applicable:
            failures.append(
                f"Formula ledger entry {fid} sets explanation_verified and explanation_not_applicable at the same time."
            )
        if explanation_not_applicable:
            reason = str(entry.get("explanation_not_applicable_reason") or entry.get("explanation_notes") or "").strip()
            if reason:
                not_applicable_reasons.append(normalize_inline(reason).lower())
            else:
                failures.append(f"Formula ledger entry {fid} marks explanation not applicable but gives no reason.")
            candidate_range, candidate_preview = formula_explanation_candidate(
                lines,
                formula_end_line_from_entry(entry, lines),
            )
            if candidate_range:
                failures.append(
                    f"Formula ledger entry {fid} marks explanation not applicable, but a likely explanation paragraph exists "
                    f"near final Markdown lines {candidate_range}: {candidate_preview[:180]!r}."
                )
        elif not explanation_verified:
            failures.append(
                f"Formula ledger entry {fid} lacks verified formula explanation evidence or explanation_not_applicable=true."
            )
        else:
            if not str(entry.get("explanation_md_line_range") or entry.get("formula_explanation_md_line_range") or "").strip():
                failures.append(f"Formula ledger entry {fid} lacks explanation Markdown line-range evidence.")
            if not (entry.get("explanation_visual_checked_by_main_agent") is True or entry.get("symbol_explanation_visual_checked_by_main_agent") is True):
                failures.append(f"Formula ledger entry {fid} lacks explanation_visual_checked_by_main_agent=true.")
            if not (entry.get("explanation_pdf_page") or entry.get("pdf_page")):
                failures.append(f"Formula ledger entry {fid} lacks PDF page evidence for the formula explanation.")
    if len(formulas) >= 4 and not_applicable_reasons:
        repeated, count = Counter(not_applicable_reasons).most_common(1)[0]
        if count > len(formulas) / 2:
            warnings.append(
                f"Formula ledger reuses the same explanation_not_applicable reason for {count}/{len(formulas)} formulas; "
                "visually confirm this is not a blanket bypass."
            )


def validate_table_ledger(
    tables: list[dict[str, Any]],
    pipe_table_count: int,
    html_table_count: int,
    page_count: int | None,
    page_texts: list[str],
    text: str,
    ledger_path: Path | None,
    failures: list[str],
    warnings: list[str],
) -> None:
    total_tables = pipe_table_count + html_table_count
    lines = text.splitlines()
    if total_tables and not tables:
        failures.append("Tables exist in the corrected Markdown, but table_ledger is empty.")
    if tables and len(tables) < total_tables:
        failures.append(f"Table ledger has {len(tables)} entries but corrected Markdown has {total_tables} tables.")
    for entry in tables:
        tid = entry.get("id", "<unknown>")
        representation = str(entry.get("representation", ""))
        caption = str(entry.get("caption") or "").strip()
        caption_status = str(entry.get("caption_status") or "").strip().lower()
        labels = table_label_variants(caption)
        unnumbered_source_table = caption_status in {"unnumbered_source_table", "source_unnumbered", "unnumbered"}
        if not labels and not unnumbered_source_table:
            failures.append(f"Table ledger entry {tid} lacks a table number/title in its caption field.")
        for field in ["header_verified", "body_verified", "notes_verified", "format_verified"]:
            if not entry.get(field):
                failures.append(f"Table ledger entry {tid} has {field}=false.")
        if not entry.get("visual_checked_by_main_agent"):
            failures.append(f"Table ledger entry {tid} lacks visual_checked_by_main_agent=true.")
        require_page_image_evidence(
            entry,
            f"Table ledger entry {tid}",
            page_count,
            ledger_path,
            failures,
            page_fields=["pdf_page", "pdf_page_range"],
            image_fields=["pdf_page_image", "pdf_page_images", "rendered_page_image", "rendered_page_images"],
        )
        pages, _invalid = collect_page_fields(entry, ["pdf_page", "pdf_page_range"])
        pdf_note_snippets: list[str] = []
        if labels and page_texts and pages:
            for page_no in sorted(pages):
                if 1 <= page_no <= len(page_texts):
                    snippet = pdf_note_snippet_for_table(page_texts[page_no - 1], labels)
                    if snippet:
                        pdf_note_snippets.append(snippet)
        pdf_note_required = bool(entry.get("pdf_note_present")) or bool(pdf_note_snippets)

        exact_range_window, exact_valid_range = line_window(text, entry.get("md_start_line"), entry.get("md_end_line"), before=0, after=0)
        window, valid_range = line_window(text, entry.get("md_start_line"), entry.get("md_end_line"), before=20, after=5)
        if not valid_range:
            failures.append(f"Table ledger entry {tid} has invalid md_start_line/md_end_line evidence.")
        elif representation == "html-required" and (not exact_valid_range or "<table" not in exact_range_window.lower()):
            failures.append(
                f"Table ledger entry {tid} requires HTML, but no HTML table is found near its cited Markdown line range."
            )
        elif labels:
            if not any(normalize_search_text(label) in normalize_search_text(window) for label in labels):
                failures.append(
                    f"Table ledger entry {tid} caption {labels[0]!r} is not found near its cited Markdown line range."
                )
        elif unnumbered_source_table:
            if "|" not in window and "<table" not in window.lower():
                failures.append(
                    f"Table ledger entry {tid} is marked as an unnumbered source table but no table block is found near its Markdown line range."
                )

        note_start = None
        note_text = ""
        try:
            note_start, _note_end, note_text = find_note_lines_after(lines, int(entry.get("md_end_line")), max_after=16)
        except Exception:
            note_start, note_text = None, ""
        if pdf_note_required:
            if not note_text:
                failures.append(
                    f"Table ledger entry {tid} cites a PDF table with notes, but no Notes/Source line is found after the final Markdown table."
                )
            if is_blankish(entry.get("md_note_line_range")):
                failures.append(f"Table ledger entry {tid} lacks md_note_line_range evidence for the table note.")
            if is_blankish(entry.get("pdf_note_snippet")):
                failures.append(f"Table ledger entry {tid} lacks pdf_note_snippet evidence for the table note.")
        if entry.get("notes_verified") and pdf_note_required and not note_text:
            failures.append(f"Table ledger entry {tid} has notes_verified=true but no final Markdown table note was found.")
        if note_text and significance_note_has_bad_stars(note_text) and entry.get("significance_note_style_verified") is not True:
            location = f"line {note_start}" if note_start else "near the table"
            failures.append(f"Table ledger entry {tid} has inconsistent significance-star notation in its note at {location}.")

        if labels:
            if page_texts and pages:
                matching_pages: list[int] = []
                for page_no in sorted(pages):
                    if 1 <= page_no <= len(page_texts):
                        if page_has_caption_like_label(page_texts[page_no - 1], labels):
                            matching_pages.append(page_no)
                if not matching_pages:
                    warnings.append(
                        f"Table ledger entry {tid} caption {labels[0]!r} is not found as a caption-like table label in its cited PDF text layer page range {sorted(pages)}; rely on visual page-image evidence."
                    )


def validate_footnote_ledger(
    footnotes: list[dict[str, Any]],
    final_markers: list[str],
    text: str,
    page_count: int | None,
    ledger_path: Path | None,
    failures: list[str],
    warnings: list[str],
) -> None:
    if final_markers and not footnotes:
        failures.append("Footnote markers exist in corrected Markdown, but footnote_ledger is empty.")
    lines = text.splitlines()
    marker_text = strip_markdown_code(text)
    end_start, end_end = endnote_section_bounds(text)
    marker_set = set(final_markers)
    normalized_marker_set = {normalize_footnote_marker(marker) for marker in final_markers}
    body_marker_locations = body_footnote_marker_locations(marker_text)
    pre_endnote_locations = pre_endnote_footnote_marker_locations(marker_text)
    final_note_locations = final_note_definition_locations(marker_text)
    document_marker_keys = set(pre_endnote_locations) | set(final_note_locations)
    active_ledger_marker_keys: set[str] = set()
    for entry in footnotes:
        if not isinstance(entry, dict) or entry.get("not_applicable") or entry.get("removed_from_final"):
            continue
        marker = normalize_footnote_marker(str(entry.get("marker") or "").strip())
        if marker:
            active_ledger_marker_keys.add(marker)
    if final_note_locations and not footnotes:
        failures.append("Footnote definitions exist in the final Footnotes/Notes section, but footnote_ledger is empty.")
    for marker in sorted(document_marker_keys - active_ledger_marker_keys, key=lambda item: (footnote_marker_number(item) or 10_000, item)):
        source = "final note definition" if marker in final_note_locations else "body marker"
        failures.append(
            f"Footnote ledger does not cover {source} marker {marker!r}; rebuild/reconcile footnote_ledger before delivery."
        )
    for marker in sorted(set(final_note_locations) - set(pre_endnote_locations), key=lambda item: (footnote_marker_number(item) or 10_000, item)):
        failures.append(
            f"Footnote definition marker {marker!r} exists in the final Footnotes/Notes section but no matching body marker was found."
        )
    for marker in sorted(set(pre_endnote_locations) - set(final_note_locations), key=lambda item: (footnote_marker_number(item) or 10_000, item)):
        failures.append(
            f"Body footnote marker {marker!r} exists but no matching final Footnotes/Notes definition was found."
        )
    numeric_markers = sorted(
        number
        for number in {footnote_marker_number(marker) for marker in document_marker_keys}
        if number is not None
    )
    if numeric_markers and 1 in numeric_markers:
        present = set(numeric_markers)
        missing = [number for number in range(1, max(present) + 1) if number not in present]
        if missing:
            failures.append(
                f"Numeric footnote sequence has gap(s) {missing} between 1 and {max(present)}; restore missing markers/definitions or document a PDF-backed exception."
            )
    multiple_allowed_markers: set[str] = set()
    for entry in footnotes:
        marker = str(entry.get("marker") or "").strip()
        if marker and entry.get("allow_multiple_body_markers") is True:
            multiple_allowed_markers.add(marker)
    for marker, locations in body_marker_locations.items():
        unique_locations = sorted(set(locations))
        if len(unique_locations) > 1 and marker not in multiple_allowed_markers:
            failures.append(
                f"Body footnote marker {marker!r} appears at multiple final MD lines {unique_locations}; "
                "remove duplicates or document allow_multiple_body_markers=true in footnote_ledger."
            )
    for entry in footnotes:
        fid = entry.get("id", "<unknown>")
        if entry.get("not_applicable") or entry.get("removed_from_final"):
            continue
        marker = str(entry.get("marker") or "").strip()
        if entry.get("verification_status") != "verified":
            failures.append(f"Footnote ledger entry {fid} is not verified.")
        for field in ["marker_verified", "text_verified", "visual_checked_by_main_agent"]:
            if not entry.get(field):
                failures.append(f"Footnote ledger entry {fid} has {field}=false.")
        require_page_image_evidence(
            entry,
            f"Footnote ledger entry {fid}",
            page_count,
            ledger_path,
            failures,
            page_fields=["pdf_page"],
            image_fields=["pdf_page_image", "rendered_page_image"],
        )
        if marker and marker not in marker_set and normalize_footnote_marker(marker) not in normalized_marker_set:
            failures.append(f"Footnote ledger entry {fid} marker {marker!r} is not present in the final Markdown.")
        final_marker_text = str(entry.get("final_marker_text") or "").strip()
        if final_marker_text and final_marker_text not in text:
            failures.append(f"Footnote ledger entry {fid} final_marker_text is not present in the final Markdown.")
        if marker:
            location_type = str(entry.get("pdf_footnote_location") or "").strip().lower()
            if location_type in {"table_note", "title_page", "front_matter", "author_note", "affiliation"}:
                continue
            line_list = entry.get("body_marker_md_lines")
            if entry.get("allow_multiple_body_markers") is True and not (isinstance(line_list, list) and len(line_list) > 1):
                failures.append(f"Footnote ledger entry {fid} allows multiple body markers but lacks body_marker_md_lines evidence.")
            declared_lines: list[int] = []
            if isinstance(line_list, list):
                for item in line_list:
                    try:
                        declared_lines.append(int(item))
                    except Exception:
                        failures.append(f"Footnote ledger entry {fid} has non-integer body_marker_md_lines item {item!r}.")
            elif entry.get("body_marker_md_line") is not None:
                try:
                    declared_lines.append(int(entry.get("body_marker_md_line")))
                except Exception:
                    failures.append(f"Footnote ledger entry {fid} has invalid body_marker_md_line evidence.")
            actual_lines = sorted(set(body_marker_locations.get(marker, [])))
            if not declared_lines:
                failures.append(f"Footnote ledger entry {fid} lacks body_marker_md_line/body_marker_md_lines evidence.")
            resolved_declared_lines: list[int] = []
            for body_line in sorted(set(declared_lines)):
                if body_line < 1 or body_line > len(lines):
                    failures.append(f"Footnote ledger entry {fid} cites body marker line {body_line}, outside the final Markdown.")
                elif not line_contains_footnote_marker(lines[body_line - 1], marker):
                    nearby_line = nearby_line_with_footnote_marker(lines, body_line, marker)
                    if nearby_line is None:
                        failures.append(
                            f"Footnote ledger entry {fid} cites body marker line {body_line}, but that line does not contain marker {marker!r}."
                        )
                    else:
                        resolved_declared_lines.append(nearby_line)
                        warnings.append(
                            f"Footnote ledger entry {fid} body marker line moved from {body_line} to nearby line {nearby_line}; run reconcile_review_ledgers.py before final visual verification."
                        )
                else:
                    resolved_declared_lines.append(body_line)
            declared_for_compare = sorted(set(resolved_declared_lines or declared_lines))
            if actual_lines and declared_for_compare != actual_lines:
                failures.append(
                    f"Footnote ledger entry {fid} body marker evidence {declared_for_compare} does not match final Markdown marker lines {actual_lines}."
                )
            note_location = (
                str(entry.get("footnote_text_location") or "").strip()
                or str(entry.get("final_note_md_line") or "").strip()
            )
            if not note_location:
                failures.append(f"Footnote ledger entry {fid} lacks final footnote text location evidence.")
            note_line: int | None = None
            for candidate in [entry.get("final_note_md_line"), entry.get("footnote_text_location")]:
                try:
                    note_line = int(str(candidate).strip())
                    break
                except Exception:
                    continue
            if note_line is None:
                failures.append(f"Footnote ledger entry {fid} lacks an integer final_note_md_line for the final note text.")
            elif note_line < 1 or note_line > len(lines):
                failures.append(f"Footnote ledger entry {fid} cites final_note_md_line {note_line}, outside the final Markdown.")
            else:
                if end_start is None or not (end_start < note_line < (end_end or len(lines) + 1)):
                    failures.append(
                        f"Footnote ledger entry {fid} final_note_md_line {note_line} is not inside the Footnotes/Notes section before References."
                    )
                if not line_starts_with_final_note_marker(lines[note_line - 1], marker):
                    failures.append(
                        f"Footnote ledger entry {fid} final_note_md_line {note_line} does not start with marker {marker!r}."
                    )


def validate_figure_ledger(figures: list[dict[str, Any]], text: str, failures: list[str]) -> None:
    normalized_text = normalize_search_text(text)
    for entry in figures:
        fid = entry.get("id", "<unknown>")
        if entry.get("not_applicable"):
            continue
        image_link = str(entry.get("image_link") or "").strip()
        if image_link and image_link in text:
            failures.append(f"Figure ledger entry {fid} image_link is still present in the final Markdown.")
        if entry.get("removed_from_final") is not True:
            failures.append(f"Figure ledger entry {fid} has removed_from_final!=true.")
        caption = str(entry.get("caption") or "").strip()
        if caption:
            if entry.get("caption_preserved") is not True:
                failures.append(f"Figure ledger entry {fid} has caption_preserved!=true.")
            if normalize_search_text(caption) not in normalized_text:
                failures.append(f"Figure ledger entry {fid} caption is not present in the final Markdown.")
        elif not image_link and entry.get("caption_preserved") is not True:
            failures.append(f"Figure ledger entry {fid} has no image_link/caption evidence and caption_preserved!=true.")
        if entry.get("notes_expected") and entry.get("notes_preserved") is not True:
            failures.append(f"Figure ledger entry {fid} has notes_expected=true but notes_preserved!=true.")
        if entry.get("notes_expected") and is_blankish(entry.get("notes_md_line_range")):
            failures.append(f"Figure ledger entry {fid} lacks notes_md_line_range evidence.")


def validate_reading_order_ledger(
    reading_entries: list[dict[str, Any]],
    ledger_path: Path | None,
    page_count: int | None,
    failures: list[str],
    warnings: list[str],
) -> None:
    required_pages: set[int] = set()

    if ledger_path is not None:
        workdir = ledger_path.parent
        for folder_name in ["reading-order", "reading_order"]:
            manifest_path = workdir / folder_name / "reading_order_manifest.json"
            if not manifest_path.exists():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            except Exception as exc:
                failures.append(f"Cannot parse reading-order manifest at {manifest_path}: {exc}")
                continue
            for page in manifest.get("pages", []):
                layout = page.get("layout", {})
                layout_name = str(layout.get("layout", page.get("layout_classification", "")))
                risks = page.get("risks") or []
                if "two-column" in layout_name or risks:
                    try:
                        required_pages.add(int(page.get("page")))
                    except Exception:
                        pass

    entry_by_page = {}
    for entry in reading_entries:
        try:
            entry_by_page[int(entry.get("page"))] = entry
        except Exception:
            continue
        layout = str(entry.get("layout_classification") or "")
        if (
            entry.get("requires_visual_verification")
            or entry.get("used_for_final_assembly")
            or "two-column" in layout
            or "mixed" in layout
        ):
            try:
                required_pages.add(int(entry.get("page")))
            except Exception:
                pass

    for page_no in sorted(required_pages):
        entry = entry_by_page.get(page_no)
        if not entry:
            failures.append(f"Reading-order page {page_no} requires verification but is missing from reading_order_ledger.")
            continue
        if entry.get("verification_status") != "verified":
            failures.append(f"Reading-order ledger page {page_no} is not verified.")
        for field in ["visual_checked_by_main_agent", "footnotes_checked", "cross_column_objects_checked", "headers_footers_removed"]:
            if not entry.get(field):
                failures.append(f"Reading-order ledger page {page_no} has {field}=false.")
        require_page_image_evidence(
            entry,
            f"Reading-order ledger page {page_no}",
            page_count,
            ledger_path,
            failures,
            page_fields=["page"],
            image_fields=["pdf_page_image", "rendered_page_image"],
        )

    if not required_pages and reading_entries:
        warnings.append("Reading-order ledger exists but no page is marked as requiring visual verification.")


def source_anomaly_lines(text: str) -> list[tuple[int, str]]:
    lines = text.splitlines()
    hits: list[tuple[int, str]] = []
    for line_no, line in enumerate(lines, 1):
        if any(pattern.search(line) for pattern in SOURCE_ANOMALY_PATTERNS):
            hits.append((line_no, line.strip()))
    return hits


def anomaly_is_documented(line_no: int, line: str, anomalies: list[dict[str, Any]]) -> bool:
    for entry in anomalies:
        if not entry.get("visual_checked_by_main_agent"):
            continue
        if entry.get("keep_in_final") is not True:
            continue
        entry_line = entry.get("final_md_line")
        if entry_line and str(entry_line) == str(line_no):
            return True
        excerpt = str(entry.get("final_md_excerpt") or entry.get("candidate_text") or "").strip()
        if excerpt and excerpt in line:
            return True
    return False


def validate_source_anomalies(
    ledger: dict[str, Any],
    text: str,
    page_count: int | None,
    ledger_path: Path | None,
    failures: list[str],
) -> None:
    anomalies = ledger.get("source_anomaly_ledger") or []
    for line_no, line in source_anomaly_lines(text):
        if not anomaly_is_documented(line_no, line, anomalies):
            failures.append(
                f"High-risk source anomaly candidate at final MD line {line_no} is not documented in source_anomaly_ledger."
            )
    for entry in anomalies:
        sid = entry.get("id", "<unknown>")
        if entry.get("keep_in_final") is True or entry.get("visual_checked_by_main_agent"):
            if not entry.get("visual_checked_by_main_agent"):
                failures.append(f"Source anomaly ledger entry {sid} lacks visual_checked_by_main_agent=true.")
            require_page_image_evidence(
                entry,
                f"Source anomaly ledger entry {sid}",
                page_count,
                ledger_path,
                failures,
                page_fields=["pdf_page"],
                image_fields=["pdf_page_image", "rendered_page_image"],
            )


def validate_ledgers(
    ledger: dict[str, Any] | None,
    ledger_path: Path | None,
    page_count: int | None,
    page_texts: list[str],
    final_formulas: list[str],
    pipe_table_count: int,
    html_table_count: int,
    final_markers: list[str],
    text: str,
    failures: list[str],
    warnings: list[str],
) -> None:
    if ledger is None:
        return

    validate_formula_ledger(
        ledger.get("formula_ledger") or [],
        final_formulas,
        len(final_formulas),
        text,
        page_count,
        ledger_path,
        failures,
        warnings,
    )
    validate_table_ledger(
        ledger.get("table_ledger") or [],
        pipe_table_count,
        html_table_count,
        page_count,
        page_texts,
        text,
        ledger_path,
        failures,
        warnings,
    )
    validate_footnote_ledger(ledger.get("footnote_ledger") or [], final_markers, text, page_count, ledger_path, failures, warnings)
    validate_figure_ledger(ledger.get("figure_ledger") or [], text, failures)
    validate_reading_order_ledger(ledger.get("reading_order_ledger") or [], ledger_path, page_count, failures, warnings)
    validate_source_anomalies(ledger, text, page_count, ledger_path, failures)


def validate_issues(issue_ledger: dict[str, Any] | None, text: str, failures: list[str]) -> None:
    if issue_ledger is None:
        return
    for issue in issue_ledger.get("issues", []):
        severity = str(issue.get("severity", "")).upper()
        decision = str(issue.get("main_agent_decision") or issue.get("decision") or "").lower()
        recheck = str(issue.get("recheck_status") or "").lower()
        edit_applied = issue.get("edit_applied")
        has_reject_reason = bool(issue.get("reject_reason") or issue.get("verification_evidence"))
        resolved = (
            (decision == "accept" and edit_applied is True and recheck in RECHECK_STATUS_ACCEPT_VALUES)
            or (decision == "reject" and has_reject_reason and recheck in RECHECK_STATUS_REJECT_VALUES)
        )
        if severity in {"P0", "P1"} and not resolved:
            failures.append(f"Unresolved {severity} issue remains: {issue.get('id', '<unknown>')}")
        expected = str(issue.get("final_text_must_contain") or "").strip()
        if decision == "accept" and expected and expected not in text:
            failures.append(f"Issue {issue.get('id', '<unknown>')} expected final text is not present.")


def validate_scorecard(scorecard: dict[str, Any] | None, failures: list[str]) -> None:
    if scorecard is None:
        return
    threshold_raw = scorecard.get("threshold", 98)
    threshold = numeric_value(threshold_raw)
    if threshold is None:
        failures.append(f"Scorecard threshold {threshold_raw!r} is not numeric.")
        threshold = 98.0
    score_raw = scorecard.get("score")
    score = numeric_value(score_raw)
    if score is None or score < threshold:
        failures.append(f"Scorecard score {score_raw!r} is below threshold {threshold:g}.")
    total_score = scorecard.get("total_score")
    total_score_value = numeric_value(total_score) if total_score is not None else None
    if total_score is not None and (total_score_value is None or score is None or abs(total_score_value - score) > 0.01):
        failures.append(f"Scorecard score {score_raw!r} does not match total_score {total_score!r}.")

    categories = scorecard.get("categories")
    if not isinstance(categories, dict) or not categories:
        failures.append("Scorecard categories are missing.")
    else:
        awarded_sum = 0.0
        points_sum = 0.0
        for name, category in categories.items():
            if not isinstance(category, dict):
                failures.append(f"Scorecard category {name!r} is not an object.")
                continue
            points_raw = category.get("points")
            awarded_raw = category.get("awarded")
            points = numeric_value(points_raw)
            awarded = numeric_value(awarded_raw)
            if points is None or points < 0:
                failures.append(f"Scorecard category {name!r} has invalid points {points_raw!r}.")
                continue
            if awarded is None:
                failures.append(f"Scorecard category {name!r} has invalid awarded value {awarded_raw!r}.")
                continue
            if awarded < 0 or awarded > points:
                failures.append(
                    f"Scorecard category {name!r} awarded value {awarded_raw!r} is outside 0-{points_raw!r}."
                )
            awarded_sum += float(awarded)
            points_sum += float(points)
        if points_sum and abs(points_sum - 100.0) > 0.01:
            failures.append(f"Scorecard category points sum to {points_sum:g}, not 100.")
        if score is not None and abs(awarded_sum - score) > 0.01:
            failures.append(
                f"Scorecard score {score_raw!r} does not equal summed category awarded points {awarded_sum:g}."
            )
    gates = scorecard.get("hard_gates", {})
    if not isinstance(gates, dict):
        failures.append("Scorecard hard_gates must be an object.")
        gates = {}
    for gate in [
        "formula_gate",
        "formula_explanation_gate",
        "table_gate",
        "table_evidence_gate",
        "footnote_gate",
        "footnote_endnote_gate",
        "linear_assembly_gate",
        "latex_artifact_gate",
        "figure_caption_sequence_gate",
        "formula_residual_gate",
        "reference_entry_gate",
        "independent_audit_gate",
        "issue_gate",
        "validator_gate",
    ]:
        if gate not in gates:
            failures.append(
                f"Scorecard is missing required hard gate: {gate}. Re-run ledger initialization or update scorecard.json."
            )
            continue
        if gates.get(gate) is not True:
            failures.append(f"Scorecard hard gate is not passed: {gate}.")
    reading_order_gate = gates.get("reading_order_gate")
    if reading_order_gate is not True:
        reading_order_value = str(reading_order_gate).strip().lower()
        if reading_order_value not in READING_ORDER_NA_VALUES:
            failures.append("Scorecard hard gate is not passed: reading_order_gate.")
        elif not str(scorecard.get("reading_order_not_applicable_reason") or "").strip():
            failures.append(
                "Scorecard reading_order_gate is marked not applicable but reading_order_not_applicable_reason is empty."
            )


def validate_pdf_text_length(pdf_path: Path, text: str, warnings: list[str]) -> tuple[int | None, list[str]]:
    fitz = optional_fitz()
    page_count: int | None = None
    page_texts: list[str] = []
    if fitz is not None:
        with fitz.open(pdf_path) as doc:
            page_count = doc.page_count
            page_texts = [page.get_text("text") for page in doc]
    else:
        pypdf = optional_pypdf()
        if pypdf is not None:
            reader = pypdf.PdfReader(str(pdf_path))
            page_count = len(reader.pages)
            page_texts = [(page.extract_text() or "") for page in reader.pages]
        else:
            warnings.append("PyMuPDF/fitz and pypdf are unavailable; skipped PDF text sanity checks.")
            return None, []
    pdf_text = " ".join(page_texts)
    pdf_text_rough = re.sub(r"\s+", "", pdf_text)
    md_text_rough = re.sub(r"\s+", "", strip_markdown_for_rough_text(text))
    if len(pdf_text_rough) > 1000 and len(md_text_rough) < len(pdf_text_rough) * 0.35:
        warnings.append("Corrected Markdown text is much shorter than the PDF text layer; confirm omissions are intentional.")
    return page_count, page_texts


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate a corrected Markdown before delivery.")
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--md", required=True, type=Path)
    parser.add_argument("--ledger", required=True, type=Path, help="Path to review_ledgers.json.")
    parser.add_argument("--issues", required=True, type=Path, help="Path to issue_ledger.json.")
    parser.add_argument("--scorecard", required=True, type=Path, help="Path to scorecard.json.")
    args = parser.parse_args()

    raw = args.md.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        print(f"FAIL: corrected Markdown is not valid UTF-8: {exc}")
        return 1

    failures: list[str] = []
    warnings: list[str] = []

    ledger = read_json(args.ledger, "review ledger", failures)
    issue_ledger = read_json(args.issues, "issue ledger", failures)
    scorecard = read_json(args.scorecard, "scorecard", failures)
    documented_anomalies = ledger.get("source_anomaly_ledger") if isinstance(ledger, dict) else []

    validate_basic_text(text, failures, warnings, documented_anomalies if isinstance(documented_anomalies, list) else [])
    text_without_code = strip_markdown_code(text)
    display_formulas = re.findall(r"\$\$(.*?)\$\$", text_without_code, flags=re.S)
    pipe_table_count = validate_pipe_tables(text_without_code, failures)
    html_table_count = len(html_table_line_ranges(text_without_code))
    html_table_open_count = len(re.findall(r"<table\b", text_without_code, re.I))
    html_table_close_count = len(re.findall(r"</table>", text_without_code, re.I))
    if html_table_open_count != html_table_close_count:
        failures.append(
            f"HTML table tags are unbalanced: {html_table_open_count} '<table' opener(s) but {html_table_close_count} '</table>' closer(s)."
        )
    final_markers = footnote_markers_in_text(text_without_code)

    page_count, page_texts = validate_pdf_text_length(args.pdf, text, warnings)
    validate_pdf_backed_ocr_confusions(text_without_code, page_texts, failures)

    validate_ledgers(
        ledger,
        args.ledger,
        page_count,
        page_texts,
        display_formulas,
        pipe_table_count,
        html_table_count,
        final_markers,
        text_without_code,
        failures,
        warnings,
    )
    validate_issues(issue_ledger, text, failures)
    validate_scorecard(scorecard, failures)

    if page_count is not None:
        print(f"PDF pages: {page_count}")
    print(f"Display formulas: {len(display_formulas)}")
    print(f"Pipe table blocks: {pipe_table_count}")
    print(f"HTML tables: {html_table_count}")
    print(f"Footnote markers: {len(final_markers)}")

    for item in warnings:
        print(f"WARN: {item}")
    for item in failures:
        print(f"FAIL: {item}")

    if failures:
        return 1
    print("Validation passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
