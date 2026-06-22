from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _atomic_io import atomic_write_json, atomic_write_text


def optional_module(name: str):
    try:
        return __import__(name)
    except Exception:
        return None


fitz = optional_module("fitz")
pdfplumber = optional_module("pdfplumber")


def iter_pipe_tables(text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    cur: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            cur.append(line)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    return blocks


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


def pipe_separator_count(line: str) -> int:
    return max(0, re.sub(r"\\\|", "", line).count("|") - 1)


def is_separator(line: str) -> bool:
    return bool(re.fullmatch(r"\s*\|[\s:\-|]+\|\s*", line))


def table_warnings(block: list[str]) -> list[str]:
    warnings: list[str] = []
    widths = [pipe_separator_count(line) for line in block]
    if len(set(widths)) > 1:
        warnings.append(f"inconsistent column counts: {widths}")
    if len(block) < 2:
        warnings.append("table block has fewer than two rows")
    elif not is_separator(block[1]):
        warnings.append("separator row is not the second row; convert complex table to HTML")
    if any(is_separator(line) for line in block[2:]):
        warnings.append("separator row appears after header area")
    non_sep_rows = [line for line in block if not is_separator(line)]
    if len(non_sep_rows) <= 1:
        warnings.append("empty or separator-only table block")
    if widths and max(widths) - min(widths) >= 2:
        warnings.append("large column-count drift; possible shifted table")
    return warnings


def audit_markdown(md_path: Path) -> dict[str, Any]:
    raw = md_path.read_bytes()
    encoding_error = ""
    try:
        text = raw.decode("utf-8-sig")
        encoding = "utf-8-sig"
    except UnicodeDecodeError as exc:
        text = ""
        encoding = "invalid-utf-8"
        encoding_error = str(exc)

    formulas = re.findall(r"\$\$(.*?)\$\$", text, flags=re.S)
    text_for_structure = strip_fenced_code_blocks(text)
    tables = iter_pipe_tables(text_for_structure)
    table_info = []
    for idx, block in enumerate(tables, 1):
        table_info.append(
            {
                "index": idx,
                "rows": len(block),
                "approx_columns": max((pipe_separator_count(line) for line in block), default=0),
                "warnings": table_warnings(block),
                "preview": block[:5],
            }
        )

    suspicious_patterns = {
        "replacement_char": text.count("\ufffd"),
        "mojibake_common": len(
            re.findall(
                r"\u951f\u65a4\u62f7|(?:\u951b|\u6d93|\u93c2|\u7f01|\u9428|\u953b|\u95ab|\u9358|\u9518|\u93c8|\u95c6){2,}",
                text,
            )
        ),
        "invalid_utf8": int(bool(encoding_error)),
        "placeholder_markers": len(
            re.findall(r"\b(TODO|FIXME|UNCLEAR|GUESS|NEEDS[-_ ]?VERIFICATION)\b|\u5f85\u6838|\u4e0d\u786e\u5b9a(?!\u6027)|\u65e0\u6cd5\u786e\u8ba4", text)
        ),
        "image_links": len(re.findall(r"!\[[^\]]*\]\([^)]+\)", text)),
        "html_tables": len(re.findall(r"<table\b", text, re.I)),
    }

    return {
        "path": str(md_path),
        "bytes": len(raw),
        "encoding": encoding,
        "encoding_error": encoding_error,
        "metrics_suppressed_due_to_encoding_error": bool(encoding_error),
        "characters": len(text),
        "lines": text.count("\n") + 1,
        "headings": len(re.findall(r"^#{1,6}\s+", text, re.M)),
        "display_formula_count": len(formulas),
        "display_formula_previews": [" ".join(f.strip().split())[:200] for f in formulas],
        "unbalanced_display_math_fences": text.count("$$") % 2 != 0,
        "pipe_table_count": len(tables),
        "pipe_tables": table_info,
        "suspicious": suspicious_patterns,
    }


def audit_pdf(pdf_path: Path) -> dict[str, Any]:
    if fitz is None:
        return {
            "path": str(pdf_path),
            "page_count": None,
            "pages": [],
            "pdfplumber_table_pages": [],
            "warnings": ["PyMuPDF/fitz is unavailable; PDF page/text audit skipped."],
        }

    pages = []
    with fitz.open(pdf_path) as doc:
        page_count = doc.page_count
        for idx, page in enumerate(doc, 1):
            text = page.get_text("text")
            pages.append(
                {
                    "page": idx,
                    "text_characters": len(text),
                    "has_text_layer": bool(text.strip()),
                    "line_count": len(text.splitlines()),
                    "first_text": " ".join(text.split())[:220],
                }
            )

    table_pages = []
    warnings = []
    if pdfplumber is None:
        warnings.append("pdfplumber is unavailable; table extraction hints skipped.")
    else:
        with pdfplumber.open(pdf_path) as pdf:
            for idx, page in enumerate(pdf.pages, 1):
                try:
                    tables = page.extract_tables()
                except Exception as exc:
                    table_pages.append({"page": idx, "error": str(exc)})
                    continue
                if tables:
                    table_pages.append(
                        {
                            "page": idx,
                            "table_count": len(tables),
                            "sizes": [
                                [len(table), max((len(row) for row in table), default=0)]
                                for table in tables
                            ],
                        }
                    )

    return {
        "path": str(pdf_path),
        "page_count": page_count,
        "pages": pages,
        "pdfplumber_table_pages": table_pages,
        "warnings": warnings,
    }


def write_markdown_report(data: dict[str, Any], out_path: Path) -> None:
    md = data["markdown"]
    pdf = data["pdf"]
    lines = [
        "# PDF-MD Audit",
        "",
        f"- PDF: `{pdf['path']}`",
        f"- Markdown: `{md['path']}`",
        f"- MD encoding: {md['encoding']}",
        f"- PDF pages: {pdf['page_count']}",
        f"- MD characters: {md['characters']}",
        f"- MD display formulas: {md['display_formula_count']}",
        f"- MD pipe tables: {md['pipe_table_count']}",
        f"- MD image links: {md['suspicious']['image_links']}",
        f"- Unbalanced display math fences: {md['unbalanced_display_math_fences']}",
        "",
    ]
    if md.get("encoding_error"):
        lines.extend(["", "## Markdown Encoding Error", "", f"- {md['encoding_error']}", ""])
    if pdf.get("warnings"):
        lines.extend(["## PDF Audit Warnings", ""])
        for warning in pdf["warnings"]:
            lines.append(f"- {warning}")
        lines.append("")

    lines.extend(["## Suspicious Markdown Signals", ""])
    for key, value in md["suspicious"].items():
        lines.append(f"- {key}: {value}")

    lines.extend(["", "## Pipe Table Warnings", ""])
    for table in md["pipe_tables"]:
        if table["warnings"]:
            lines.append(
                f"- Table block {table['index']} rows={table['rows']} cols~={table['approx_columns']}: "
                + "; ".join(table["warnings"])
            )

    lines.extend(["", "## PDF Pages With Possible Tables", ""])
    for item in pdf["pdfplumber_table_pages"]:
        lines.append(f"- Page {item.get('page')}: {item}")

    lines.extend(["", "## Display Formula Previews", ""])
    for idx, formula in enumerate(md["display_formula_previews"], 1):
        lines.append(f"{idx}. `{formula}`")

    atomic_write_text(out_path, "\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit a draft Markdown against a source PDF.")
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--md", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    data = {"pdf": audit_pdf(args.pdf), "markdown": audit_markdown(args.md)}
    json_path = args.out / "audit_pdf_md.json"
    report_path = args.out / "audit_pdf_md.md"
    atomic_write_json(json_path, data)
    write_markdown_report(data, report_path)
    print(f"Wrote {json_path}")
    print(f"Wrote {report_path}")


if __name__ == "__main__":
    main()
