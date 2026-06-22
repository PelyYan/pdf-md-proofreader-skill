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


def scan_figure_labels(pdf_text: str, md_text: str, lines: list[str]) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    pdf_labels = sorted(set(extract_figure_labels_from_text(pdf_text)))
    md_labels = sorted(set(extract_figure_labels_from_text(md_text)))
    if pdf_labels:
        missing = [label for label in pdf_labels if label not in md_labels]
        for label in missing:
            add_issue(
                issues,
                "figure_caption_sequence",
                f"PDF contains FIGURE {label}, but the final Markdown does not preserve that figure label.",
                severity="warning",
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
        *scan_marker_artifacts(md_text, lines, ledger),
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
