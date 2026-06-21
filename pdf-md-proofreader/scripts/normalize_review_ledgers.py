from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from _atomic_io import atomic_write_json


NORMALIZER_VERSION = "1.0"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def line_number_for_offset(text: str, offset: int) -> int:
    return text[:offset].count("\n") + 1


def find_corrected_md(workdir: Path, run_state: dict[str, Any] | None, explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    if run_state:
        candidate = str(run_state.get("corrected_md") or "").strip()
        if candidate:
            path = Path(candidate)
            if path.exists():
                return path
    matches = sorted(workdir.glob("*.corrected.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    if matches:
        return matches[0]
    raise SystemExit("Could not find corrected Markdown. Pass --md explicitly.")


def display_formula_blocks(md: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for idx, match in enumerate(re.finditer(r"\$\$(.*?)\$\$", md, re.S), 1):
        formula = " ".join(match.group(1).strip().split())
        tag_match = re.search(r"\\tag\{([^}]+)\}", formula)
        blocks.append(
            {
                "index": idx,
                "start_line": line_number_for_offset(md, match.start()),
                "end_line": line_number_for_offset(md, match.end()),
                "formula": formula,
                "equation_number": tag_match.group(1).strip() if tag_match else "",
            }
        )
    return blocks


def explanation_boundary(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if stripped.startswith("#") or stripped.startswith("|"):
        return True
    if stripped.startswith("$$") or stripped.lower().startswith(("<table", "</table", "<tr", "</tr")):
        return True
    if re.match(r"^(?:\*\*)?\s*(?:table|fig(?:ure)?\.?|appendix|references)\b", stripped, re.I):
        return True
    return False


def explanation_candidate(lines: list[str], formula_end_line: int) -> tuple[str, str]:
    start: int | None = None
    search_stop = min(len(lines), formula_end_line + 14)
    for idx in range(formula_end_line, search_stop):
        stripped = lines[idx].strip()
        if not stripped:
            continue
        if explanation_boundary(lines[idx]):
            continue
        start = idx + 1
        break
    if start is None:
        return "", ""

    end = start
    for idx in range(start - 1, min(len(lines), start + 8)):
        if idx > start - 1 and explanation_boundary(lines[idx]):
            break
        end = idx + 1
    preview = " ".join(line.strip() for line in lines[start - 1 : end] if line.strip())
    return f"{start}-{end}", preview[:800]


def append_note(existing: Any, note: str) -> str:
    base = str(existing or "").strip()
    if not base:
        return note
    if note in base:
        return base
    return f"{base} {note}"


def markdown_table_lines(lines: list[str]) -> set[int]:
    table_lines: set[int] = set()
    in_html_table = False
    for line_no, line in enumerate(lines, 1):
        lower = line.lower()
        if "<table" in lower:
            in_html_table = True
        if in_html_table:
            table_lines.add(line_no)
        if "</table" in lower:
            in_html_table = False
        stripped = line.strip()
        if stripped.startswith("|") and stripped.endswith("|"):
            table_lines.add(line_no)
    return table_lines


def endnote_and_reference_lines(lines: list[str]) -> set[int]:
    skipped: set[int] = set()
    in_endnotes = False
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if re.match(r"^#{1,6}\s*(footnotes?|endnotes?|notes?|\u811a\u6ce8|\u6ce8\u91ca)\b", stripped, re.I):
            in_endnotes = True
        elif in_endnotes and re.match(r"^#{1,6}\s*(references|bibliography|\u53c2\u8003\u6587\u732e)\b", stripped, re.I):
            in_endnotes = False
        if in_endnotes:
            skipped.add(line_no)
    return skipped


def footnote_marker_locations(md_text: str) -> dict[str, list[int]]:
    locations: dict[str, list[int]] = {}
    lines = md_text.splitlines()
    skipped_lines = markdown_table_lines(lines) | endnote_and_reference_lines(lines)
    for line_no, line in enumerate(lines, 1):
        if line_no in skipped_lines:
            continue
        for match in re.finditer(r"<sup>\s*([0-9A-Za-z*]+)\s*</sup>|\[\^([^\]]+)\]", line):
            marker = (match.group(1) or match.group(2) or "").strip()
            if marker.isdigit():
                locations.setdefault(marker, []).append(line_no)
    return {marker: sorted(set(lines)) for marker, lines in locations.items()}


def normalize_formula_ledger(ledger: dict[str, Any], md_text: str) -> dict[str, Any]:
    lines = md_text.splitlines()
    blocks = display_formula_blocks(md_text)
    entries = ledger.get("formula_ledger")
    if not isinstance(entries, list):
        entries = []
        ledger["formula_ledger"] = entries

    changed_entries: list[str] = []
    warnings: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        block = blocks[idx] if idx < len(blocks) else None

        entry.setdefault("id", f"F{idx + 1:03d}")
        if block:
            entry.setdefault("md_line", block["start_line"])
            if not str(entry.get("corrected_formula") or "").strip():
                entry["corrected_formula"] = block["formula"]
            if not str(entry.get("pdf_equation_number") or "").strip() and block["equation_number"]:
                entry["pdf_equation_number"] = block["equation_number"]
            candidate_range, candidate_preview = explanation_candidate(lines, int(block["end_line"]))
            if candidate_range:
                entry.setdefault("explanation_candidate_md_line_range", candidate_range)
                entry.setdefault("explanation_candidate_preview", candidate_preview)

        status_verified = entry.get("verification_status") == "verified"
        visual_verified = entry.get("visual_checked_by_main_agent") is True
        entry.setdefault("formula_verified", bool(status_verified and visual_verified))

        equation_number = str(entry.get("pdf_equation_number") or "").strip()
        if equation_number:
            if entry.get("formula_number_verified") is None:
                entry["formula_number_verified"] = False
        else:
            entry.setdefault("formula_number_verified", None)

        entry.setdefault("explanation_pdf_page", entry.get("pdf_page"))
        entry.setdefault(
            "explanation_pdf_page_image",
            entry.get("pdf_page_image") or entry.get("rendered_page_image") or "",
        )
        entry.setdefault("explanation_visual_checked_by_main_agent", False)
        entry.setdefault("explanation_not_applicable", False)
        entry.setdefault("explanation_not_applicable_reason", "")
        entry.setdefault("symbol_explanation_verified", entry.get("explanation_verified") is True)

        if entry.get("explanation_verified") is True and not str(entry.get("explanation_md_line_range") or "").strip():
            warnings.append(f"{entry.get('id')}: explanation_verified=true but explanation_md_line_range is blank.")
            entry["notes"] = append_note(
                entry.get("notes"),
                "Normalizer warning: explanation_verified=true needs explicit explanation_md_line_range and visual evidence.",
            )
        if entry.get("explanation_verified") is True and entry.get("explanation_visual_checked_by_main_agent") is not True:
            warnings.append(f"{entry.get('id')}: explanation_verified=true but explanation_visual_checked_by_main_agent is not true.")

        after = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        if after != before:
            changed_entries.append(str(entry.get("id", f"F{idx + 1:03d}")))

    ledger["ledger_schema_version"] = "review-ledger-1.3"
    return {
        "changed_formula_entries": changed_entries,
        "warnings": warnings,
        "display_formula_count": len(blocks),
        "formula_ledger_count": len(entries),
    }


def normalize_table_ledger(ledger: dict[str, Any]) -> dict[str, Any]:
    entries = ledger.get("table_ledger")
    if not isinstance(entries, list):
        entries = []
        ledger["table_ledger"] = entries
    changed_entries: list[str] = []
    warnings: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        entry.setdefault("id", f"T{idx + 1:03d}")
        entry.setdefault("caption_status", "")
        entry.setdefault("pdf_note_present", bool(str(entry.get("pdf_note_snippet") or "").strip()))
        entry.setdefault("pdf_note_snippet", "")
        entry.setdefault("md_note_line_range", "")
        entry.setdefault("md_note_text_preview", "")
        entry.setdefault("significance_note_style_verified", False)
        entry.setdefault("header_verified", False)
        entry.setdefault("body_verified", False)
        entry.setdefault("notes_verified", False)
        entry.setdefault("format_verified", False)
        entry.setdefault("visual_checked_by_main_agent", False)
        if entry.get("notes_verified") is True and entry.get("pdf_note_present") and not str(entry.get("md_note_line_range") or "").strip():
            warnings.append(f"{entry.get('id')}: notes_verified=true but md_note_line_range is blank.")
        after = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        if after != before:
            changed_entries.append(str(entry.get("id", f"T{idx + 1:03d}")))
    return {"changed_table_entries": changed_entries, "warnings": warnings, "table_ledger_count": len(entries)}


def normalize_figure_ledger(ledger: dict[str, Any]) -> dict[str, Any]:
    entries = ledger.get("figure_ledger")
    if not isinstance(entries, list):
        entries = []
        ledger["figure_ledger"] = entries
    changed_entries: list[str] = []
    warnings: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        entry.setdefault("id", f"FIG{idx + 1:03d}")
        entry.setdefault("image_link", "")
        entry.setdefault("removed_from_final", False)
        entry.setdefault("caption", "")
        entry.setdefault("caption_md_line", entry.get("md_line"))
        entry.setdefault("caption_preserved", False)
        entry.setdefault("notes_expected", bool(str(entry.get("notes_md_line_range") or "").strip()))
        entry.setdefault("notes_md_line_range", "")
        entry.setdefault("notes_text_preview", "")
        entry.setdefault("notes_preserved", False)
        if entry.get("removed_from_final") is True and entry.get("caption_preserved") is not True:
            warnings.append(f"{entry.get('id')}: image removed but caption_preserved is not true.")
        after = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        if after != before:
            changed_entries.append(str(entry.get("id", f"FIG{idx + 1:03d}")))
    return {"changed_figure_entries": changed_entries, "warnings": warnings, "figure_ledger_count": len(entries)}


def normalize_footnote_ledger(ledger: dict[str, Any], md_text: str) -> dict[str, Any]:
    entries = ledger.get("footnote_ledger")
    if not isinstance(entries, list):
        entries = []
        ledger["footnote_ledger"] = entries
    locations = footnote_marker_locations(md_text)
    changed_entries: list[str] = []
    warnings: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        entry.setdefault("id", f"FN{idx + 1:03d}")
        marker = str(entry.get("marker") or "").strip()
        line = entry.get("body_marker_md_line") or entry.get("draft_md_line")
        entry.setdefault("body_marker_md_line", line)
        body_lines = locations.get(marker) or ([line] if isinstance(line, int) else [])
        entry.setdefault("body_marker_md_lines", body_lines)
        entry.setdefault("allow_multiple_body_markers", False)
        entry.setdefault("pdf_footnote_location", "unknown")
        entry.setdefault("final_note_section", "Footnotes")
        entry.setdefault("moved_to_endnotes", False)
        entry.setdefault("marker_verified", False)
        entry.setdefault("text_verified", False)
        entry.setdefault("visual_checked_by_main_agent", False)
        if len(body_lines) > 1 and entry.get("allow_multiple_body_markers") is not True:
            warnings.append(f"{entry.get('id')}: marker {marker!r} appears at multiple body lines {body_lines}; verify before allowing.")
            entry["notes"] = append_note(
                entry.get("notes"),
                "Normalizer warning: repeated body marker needs PDF evidence before allow_multiple_body_markers=true.",
            )
        after = json.dumps(entry, ensure_ascii=False, sort_keys=True)
        if after != before:
            changed_entries.append(str(entry.get("id", f"FN{idx + 1:03d}")))
    return {"changed_footnote_entries": changed_entries, "warnings": warnings, "footnote_ledger_count": len(entries)}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Normalize review_ledgers.json after skill schema updates and add formula explanation candidates."
    )
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--ledger", type=Path, help="Defaults to <workdir>/review_ledgers.json.")
    parser.add_argument("--md", type=Path, help="Corrected Markdown. Defaults to run_state corrected_md or newest *.corrected.md.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    ledger_path = args.ledger or (workdir / "review_ledgers.json")
    if not ledger_path.exists():
        raise SystemExit(f"Missing review ledger: {ledger_path}")

    run_state_path = workdir / "run_state.json"
    run_state = read_json(run_state_path) if run_state_path.exists() else None
    md_path = find_corrected_md(workdir, run_state, args.md)
    md_text = md_path.read_text(encoding="utf-8-sig")
    ledger = read_json(ledger_path)

    formula_report = normalize_formula_ledger(ledger, md_text)
    table_report = normalize_table_ledger(ledger)
    figure_report = normalize_figure_ledger(ledger)
    footnote_report = normalize_footnote_ledger(ledger, md_text)
    warnings = [
        *formula_report.get("warnings", []),
        *table_report.get("warnings", []),
        *figure_report.get("warnings", []),
        *footnote_report.get("warnings", []),
    ]
    report = {
        **formula_report,
        **table_report,
        **figure_report,
        **footnote_report,
        "warnings": warnings,
    }
    report.update(
        {
            "version": NORMALIZER_VERSION,
            "generated_at": utc_now(),
            "workdir": str(workdir),
            "ledger": str(ledger_path),
            "md": str(md_path),
            "dry_run": args.dry_run,
        }
    )

    if not args.dry_run:
        atomic_write_json(ledger_path, ledger)
        atomic_write_json(workdir / "ledger_normalization_report.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
