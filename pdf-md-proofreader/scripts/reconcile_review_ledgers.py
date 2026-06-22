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

import check_run_state
from _atomic_io import atomic_write_json, atomic_write_text


REPORT_VERSION = "1.0"
ENDNOTE_HEADING_RE = re.compile(r"^#{1,6}\s*(footnotes?|endnotes?|notes?|\u811a\u6ce8|\u6ce8\u91ca)\b", re.I)
REFERENCE_HEADING_RE = re.compile(r"^#{1,6}\s*(references|bibliography|\u53c2\u8003\u6587\u732e)\b", re.I)
FOOTNOTE_MARKER_CHARS = r"0-9A-Za-z*\u2460-\u24FF\uFF10-\uFF19"
FOOTNOTE_MARKER_PATTERN = rf"[{FOOTNOTE_MARKER_CHARS}]+"
ENCLOSED_FOOTNOTE_MARKER_PATTERN = r"[\u2460-\u24FF]"
NOTE_LINE_RE = re.compile(r"^\s*(?:notes?|source|sources|\u6ce8|\u8d44\u6599\u6765\u6e90)\s*[:\uff1a]", re.I)
TABLE_CAPTION_RE = re.compile(r"^\s*(?:\*\*)?\s*(?:table|appendix\s+table|\u8868|\u9644\u8868)\s*[\wA-Za-z0-9.\-]*", re.I)
FIGURE_CAPTION_RE = re.compile(r"^\s*(?:\*\*)?\s*(?:fig(?:ure)?\.?|figure|\u56fe|\u9644\u56fe)\s*[\wA-Za-z0-9.\-]*", re.I)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def line_number_for_offset(text: str, offset: int) -> int:
    return text[:offset].count("\n") + 1


def normalize(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"\s+", " ", value)
    return value.strip().lower()


def parse_range(value: Any) -> list[int]:
    if isinstance(value, int):
        return [value]
    if isinstance(value, list):
        out: list[int] = []
        for item in value:
            if isinstance(item, int):
                out.append(item)
        return out
    text = str(value or "").strip()
    if not text:
        return []
    nums = [int(match.group(0)) for match in re.finditer(r"\d+", text)]
    return nums


def page_image(workdir: Path, page_no: int | None) -> str:
    if not page_no:
        return ""
    candidate = workdir / "pages" / f"page_{page_no:04d}.png"
    return str(candidate) if candidate.exists() else ""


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
    if stripped.startswith("#") or stripped.startswith("|") or stripped.startswith("$$"):
        return True
    if stripped.lower().startswith(("<table", "</table", "<tr", "</tr", "<thead", "<tbody")):
        return True
    if TABLE_CAPTION_RE.match(stripped) or FIGURE_CAPTION_RE.match(stripped) or REFERENCE_HEADING_RE.match(stripped):
        return True
    return False


def explanation_candidate(lines: list[str], formula_end_line: int) -> tuple[str, str]:
    start: int | None = None
    for idx in range(formula_end_line, min(len(lines), formula_end_line + 14)):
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


def iter_pipe_tables(lines: list[str]) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    idx = 0
    while idx < len(lines):
        stripped = lines[idx].strip()
        if not (stripped.startswith("|") and stripped.endswith("|")):
            idx += 1
            continue
        start = idx + 1
        block: list[str] = []
        while idx < len(lines) and lines[idx].strip().startswith("|") and lines[idx].strip().endswith("|"):
            block.append(lines[idx])
            idx += 1
        tables.append({"start_line": start, "end_line": idx, "block": "\n".join(block), "source_format": "pipe"})
    return tables


def iter_html_tables(md: str) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    for match in re.finditer(r"<table\b.*?</table\s*>", md, re.I | re.S):
        tables.append(
            {
                "start_line": line_number_for_offset(md, match.start()),
                "end_line": line_number_for_offset(md, match.end()),
                "block": match.group(0),
                "source_format": "html",
            }
        )
    return tables


def caption_before(lines: list[str], start_line: int) -> tuple[str, int | None]:
    for line_no in range(start_line - 1, max(0, start_line - 8), -1):
        clean = lines[line_no - 1].strip()
        if not clean:
            continue
        if TABLE_CAPTION_RE.match(clean):
            return clean.strip("* "), line_no
    return "", None


def caption_from_html(block: str) -> str:
    match = re.search(r"<caption\b[^>]*>(.*?)</caption\s*>", block, re.I | re.S)
    if not match:
        return ""
    return " ".join(re.sub(r"<[^>]+>", " ", match.group(1)).split())


def note_after(lines: list[str], end_line: int, max_after: int = 16) -> tuple[str, str]:
    start: int | None = None
    end: int | None = None
    for line_no in range(end_line + 1, min(len(lines), end_line + max_after) + 1):
        line = lines[line_no - 1]
        if not line.strip():
            if start is not None:
                break
            continue
        if start is None and NOTE_LINE_RE.match(line.strip()):
            start = line_no
            end = line_no
            continue
        if start is not None:
            if line.startswith("#") or TABLE_CAPTION_RE.match(line.strip()) or "<table" in line.lower():
                break
            end = line_no
    if start is None or end is None:
        return "", ""
    preview = " ".join(line.strip() for line in lines[start - 1 : end] if line.strip())
    return f"{start}-{end}", preview[:800]


def table_blocks(md: str, lines: list[str]) -> list[dict[str, Any]]:
    blocks = [*iter_pipe_tables(lines), *iter_html_tables(md)]
    blocks = sorted(blocks, key=lambda item: item["start_line"])
    for block in blocks:
        if block["source_format"] == "html":
            caption = caption_from_html(block["block"])
            caption_line = block["start_line"] if caption else None
            if not caption:
                caption, caption_line = caption_before(lines, block["start_line"])
        else:
            caption, caption_line = caption_before(lines, block["start_line"])
        note_range, note_preview = note_after(lines, block["end_line"])
        block["caption"] = caption
        block["caption_line"] = caption_line
        block["note_range"] = note_range
        block["note_preview"] = note_preview
    return blocks


def endnote_section(lines: list[str]) -> tuple[int | None, int | None]:
    start: int | None = None
    end: int | None = None
    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        if start is None and ENDNOTE_HEADING_RE.match(stripped):
            start = line_no
            end = len(lines)
            continue
        if start is not None and line_no > start and REFERENCE_HEADING_RE.match(stripped):
            end = line_no - 1
            break
    return start, end


def line_in_tables(line_no: int, tables: list[dict[str, Any]]) -> bool:
    for table in tables:
        if int(table["start_line"]) <= line_no <= int(table["end_line"]):
            return True
    return False


def body_footnote_locations(lines: list[str], table_blocks_: list[dict[str, Any]]) -> dict[str, list[int]]:
    start, end = endnote_section(lines)
    locations: dict[str, list[int]] = {}
    for line_no, line in enumerate(lines, 1):
        if start and end and start <= line_no <= end:
            continue
        if line_in_tables(line_no, table_blocks_):
            continue
        if REFERENCE_HEADING_RE.match(line.strip()):
            break
        for match in re.finditer(rf"<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>|\[\^([^\]]+)\]", line):
            marker = (match.group(1) or match.group(2) or "").strip()
            if marker:
                locations.setdefault(marker, []).append(line_no)
    return {marker: sorted(set(values)) for marker, values in locations.items()}


def final_note_locations(lines: list[str]) -> dict[str, int]:
    start, end = endnote_section(lines)
    if not start or not end:
        return {}
    locations: dict[str, int] = {}
    for line_no in range(start + 1, end + 1):
        line = lines[line_no - 1].strip()
        line = re.sub(r"^\s*(?:[-*]\s*)?(?:<(?:p|div|li)[^>]*>\s*)?", "", line, flags=re.I)
        match = re.match(
            rf"^(?:\[({FOOTNOTE_MARKER_PATTERN})\]|\[\^([^\]]+)\]:?"
            rf"|({FOOTNOTE_MARKER_PATTERN})[.)\u3001\uff0e:：]"
            rf"|<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>"
            rf"|({ENCLOSED_FOOTNOTE_MARKER_PATTERN}{{1,4}}))\s+",
            line,
        )
        if match:
            marker = next(group for group in match.groups() if group)
            locations.setdefault(marker, line_no)
    return locations


def footnote_entry_is_table_note(entry: dict[str, Any]) -> bool:
    return str(entry.get("pdf_footnote_location") or entry.get("final_note_section") or "").strip().lower() == "table_note"


def merge_line_lists(primary: dict[str, Any], duplicate: dict[str, Any]) -> None:
    lines: list[int] = []
    for entry in [primary, duplicate]:
        values = entry.get("body_marker_md_lines")
        if isinstance(values, list):
            for value in values:
                try:
                    lines.append(int(value))
                except Exception:
                    continue
        for field in ["body_marker_md_line", "draft_md_line"]:
            try:
                value = int(entry.get(field))
            except Exception:
                continue
            if value > 0:
                lines.append(value)
    merged = sorted(set(lines))
    if merged:
        primary["body_marker_md_lines"] = merged
        primary["body_marker_md_line"] = merged[0]
        primary["draft_md_line"] = primary.get("draft_md_line") or merged[0]


def merge_duplicate_footnote_entries(entries: list[Any], warnings: list[str]) -> list[str]:
    primary_by_marker: dict[str, dict[str, Any]] = {}
    merged_ids: list[str] = []
    kept: list[Any] = []
    for entry in entries:
        if not isinstance(entry, dict):
            kept.append(entry)
            continue
        marker = str(entry.get("marker") or "").strip()
        if not marker or footnote_entry_is_table_note(entry):
            kept.append(entry)
            continue
        primary = primary_by_marker.get(marker)
        if primary is None:
            primary_by_marker[marker] = entry
            kept.append(entry)
            continue
        source_id = str(entry.get("id") or "<unknown>")
        target_id = str(primary.get("id") or "<unknown>")
        merge_line_lists(primary, entry)
        for field in [
            "marker_style",
            "pdf_page",
            "pdf_footnote_page",
            "pdf_footnote_location",
            "pdf_page_image",
            "final_marker_text",
            "footnote_text_location",
            "final_note_section",
            "final_note_md_line",
        ]:
            if not primary.get(field) and entry.get(field):
                primary[field] = entry[field]
        for field in ["moved_to_endnotes", "marker_verified", "text_verified", "visual_checked_by_main_agent"]:
            if entry.get(field) and not primary.get(field):
                primary[field] = entry[field]
        if primary.get("verification_status") != "verified" and entry.get("verification_status") == "verified":
            primary["verification_status"] = "verified"
        existing_notes = str(primary.get("notes") or "").strip()
        duplicate_notes = str(entry.get("notes") or "").strip()
        merge_note = f"Merged duplicate footnote ledger entry {source_id} by reconcile_review_ledgers.py."
        primary["notes"] = " ".join(part for part in [existing_notes, duplicate_notes, merge_note] if part)
        warnings.append(f"{source_id}: merged duplicate footnote marker {marker!r} into {target_id}.")
        merged_ids.append(target_id)
    if len(kept) != len(entries):
        entries[:] = kept
    return merged_ids


def reconcile_formulas(ledger: dict[str, Any], md: str, lines: list[str], warnings: list[str]) -> list[str]:
    blocks = display_formula_blocks(md)
    entries = ledger.setdefault("formula_ledger", [])
    changed: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=True, sort_keys=True)
        block = blocks[idx] if idx < len(blocks) else None
        if block:
            entry["md_line"] = block["start_line"]
            entry["md_line_range"] = f"{block['start_line']}-{block['end_line']}"
            if not str(entry.get("corrected_formula") or "").strip():
                entry["corrected_formula"] = block["formula"]
            if block["equation_number"] and not str(entry.get("pdf_equation_number") or "").strip():
                entry["pdf_equation_number"] = block["equation_number"]
            candidate_range, preview = explanation_candidate(lines, block["end_line"])
            if candidate_range and not str(entry.get("explanation_md_line_range") or "").strip():
                entry["explanation_candidate_md_line_range"] = candidate_range
                entry["explanation_candidate_preview"] = preview
        else:
            warnings.append(f"{entry.get('id', f'F{idx+1:03d}')}: no matching display formula by order.")
        if json.dumps(entry, ensure_ascii=True, sort_keys=True) != before:
            changed.append(str(entry.get("id", f"F{idx + 1:03d}")))
    if len(entries) < len(blocks):
        for idx in range(len(entries), len(blocks)):
            block = blocks[idx]
            entry = {
                "id": f"F{idx + 1:03d}",
                "md_line": block["start_line"],
                "md_line_range": f"{block['start_line']}-{block['end_line']}",
                "pdf_page": None,
                "pdf_page_image": "",
                "pdf_equation_number": block["equation_number"],
                "formula_number_verified": False if block["equation_number"] else None,
                "corrected_formula": block["formula"],
                "explanation_md_line_range": "",
                "explanation_candidate_md_line_range": explanation_candidate(lines, block["end_line"])[0],
                "explanation_verified": False,
                "explanation_visual_checked_by_main_agent": False,
                "verification_status": "unverified",
                "visual_checked_by_main_agent": False,
                "notes": "Added by reconcile_review_ledgers.py; requires PDF visual verification.",
            }
            entries.append(entry)
            changed.append(entry["id"])
    return changed


def reconcile_tables(
    ledger: dict[str, Any],
    md: str,
    lines: list[str],
    workdir: Path,
    warnings: list[str],
    *,
    prune_stale: bool = False,
) -> list[str]:
    blocks = table_blocks(md, lines)
    entries = ledger.setdefault("table_ledger", [])
    changed: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=True, sort_keys=True)
        block = blocks[idx] if idx < len(blocks) else None
        if block:
            entry["md_start_line"] = block["start_line"]
            entry["md_end_line"] = block["end_line"]
            entry["source_format"] = block["source_format"]
            entry["representation"] = "html-required" if block["source_format"] == "html" else entry.get("representation", "pipe")
            if block["caption"]:
                entry["caption"] = block["caption"]
                entry["caption_status"] = "identified"
                entry["md_caption_line"] = block["caption_line"]
            if block["note_range"]:
                entry["md_note_line_range"] = block["note_range"]
                entry["md_note_text_preview"] = block["note_preview"]
            pages = parse_range(entry.get("pdf_page") or entry.get("pdf_page_range"))
            if pages and not entry.get("pdf_page_image"):
                image = page_image(workdir, pages[0])
                if image:
                    entry["pdf_page_image"] = image
            if pages and not entry.get("pdf_page_images"):
                images = [page_image(workdir, page) for page in pages]
                entry["pdf_page_images"] = [image for image in images if image]
        else:
            warnings.append(f"{entry.get('id', f'T{idx+1:03d}')}: no matching final table by order.")
        if json.dumps(entry, ensure_ascii=True, sort_keys=True) != before:
            changed.append(str(entry.get("id", f"T{idx + 1:03d}")))
    if prune_stale and len(entries) > len(blocks):
        for stale in entries[len(blocks) :]:
            if isinstance(stale, dict):
                warnings.append(f"{stale.get('id', '<unknown>')}: pruned stale table ledger entry with no final table block.")
        del entries[len(blocks) :]
    if len(entries) < len(blocks):
        for idx in range(len(entries), len(blocks)):
            block = blocks[idx]
            entry = {
                "id": f"T{idx + 1:03d}",
                "md_start_line": block["start_line"],
                "md_end_line": block["end_line"],
                "md_caption_line": block["caption_line"],
                "md_note_line_range": block["note_range"],
                "md_note_text_preview": block["note_preview"],
                "source_format": block["source_format"],
                "caption": block["caption"],
                "caption_status": "identified" if block["caption"] else "missing",
                "representation": "html-required" if block["source_format"] == "html" else "pipe",
                "pdf_page_range": "",
                "pdf_page_image": "",
                "pdf_page_images": [],
                "header_verified": False,
                "body_verified": False,
                "notes_verified": False,
                "format_verified": False,
                "visual_checked_by_main_agent": False,
                "notes": "Added by reconcile_review_ledgers.py; requires PDF visual verification.",
            }
            entries.append(entry)
            changed.append(entry["id"])
    return changed


def reconcile_footnotes(ledger: dict[str, Any], lines: list[str], tables: list[dict[str, Any]], warnings: list[str]) -> list[str]:
    body_locations = body_footnote_locations(lines, tables)
    note_locations = final_note_locations(lines)
    entries = ledger.setdefault("footnote_ledger", [])
    changed: list[str] = []
    changed.extend(merge_duplicate_footnote_entries(entries, warnings))
    by_marker: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        if isinstance(entry, dict) and not footnote_entry_is_table_note(entry):
            by_marker.setdefault(str(entry.get("marker") or "").strip(), []).append(entry)
    for marker, locs in body_locations.items():
        if marker not in by_marker:
            entry = {
                "id": f"FN{len(entries) + 1:03d}",
                "marker": marker,
                "marker_style": "reconciled",
                "body_marker_md_line": locs[0],
                "body_marker_md_lines": locs,
                "allow_multiple_body_markers": False,
                "pdf_page": None,
                "pdf_footnote_location": "unknown",
                "pdf_page_image": "",
                "final_marker_text": f"<sup>{marker}</sup>",
                "footnote_text_location": str(note_locations.get(marker, "")),
                "final_note_md_line": note_locations.get(marker),
                "moved_to_endnotes": bool(note_locations.get(marker)),
                "marker_verified": False,
                "text_verified": False,
                "visual_checked_by_main_agent": False,
                "verification_status": "unverified",
                "notes": "Added by reconcile_review_ledgers.py; requires PDF visual verification.",
            }
            entries.append(entry)
            by_marker.setdefault(marker, []).append(entry)
            changed.append(entry["id"])
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=True, sort_keys=True)
        marker = str(entry.get("marker") or "").strip()
        locs = body_locations.get(marker, [])
        if locs:
            entry["body_marker_md_line"] = locs[0]
            entry["body_marker_md_lines"] = locs
        if marker in note_locations:
            entry["final_note_md_line"] = note_locations[marker]
            entry["footnote_text_location"] = str(note_locations[marker])
            entry["moved_to_endnotes"] = True
        if len(locs) > 1 and entry.get("allow_multiple_body_markers") is not True:
            warnings.append(f"{entry.get('id', f'FN{idx+1:03d}')}: marker {marker!r} appears on multiple body lines {locs}.")
        if marker and marker not in body_locations and not entry.get("not_applicable") and str(entry.get("pdf_footnote_location") or "").lower() != "table_note":
            warnings.append(f"{entry.get('id', f'FN{idx+1:03d}')}: marker {marker!r} not found in body text.")
        if json.dumps(entry, ensure_ascii=True, sort_keys=True) != before:
            changed.append(str(entry.get("id", f"FN{idx + 1:03d}")))
    return sorted(set(changed))


def reconcile_figures(
    ledger: dict[str, Any],
    md: str,
    lines: list[str],
    warnings: list[str],
    *,
    prune_stale: bool = False,
) -> list[str]:
    entries = ledger.setdefault("figure_ledger", [])
    image_links = set(re.findall(r"!\[[^\]]*\]\([^)]+\)", md))
    normalized_md = normalize(md)
    figure_caption_lines: list[tuple[int, str]] = []
    for line_no, line in enumerate(lines, 1):
        clean = " ".join(re.sub(r"<[^>]+>", " ", line).split())
        if FIGURE_CAPTION_RE.match(clean):
            figure_caption_lines.append((line_no, clean))
    changed: list[str] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=True, sort_keys=True)
        link = str(entry.get("image_link") or "").strip()
        if link:
            entry["removed_from_final"] = link not in image_links
        caption = str(entry.get("caption") or "").strip()
        if caption:
            entry["caption_preserved"] = normalize(caption) in normalized_md
        elif idx < len(figure_caption_lines):
            entry["caption_md_line"] = figure_caption_lines[idx][0]
            entry["caption"] = figure_caption_lines[idx][1]
            entry["caption_preserved"] = True
        if json.dumps(entry, ensure_ascii=True, sort_keys=True) != before:
            changed.append(str(entry.get("id", f"FIG{idx + 1:03d}")))
    if prune_stale and len(entries) > len(figure_caption_lines):
        kept: list[Any] = []
        for idx, entry in enumerate(entries):
            if idx < len(figure_caption_lines) or not isinstance(entry, dict):
                kept.append(entry)
                continue
            link = str(entry.get("image_link") or "").strip()
            caption = str(entry.get("caption") or "").strip()
            caption_line = entry.get("caption_md_line")
            if link:
                kept.append(entry)
                warnings.append(
                    f"{entry.get('id', '<unknown>')}: kept image-link figure ledger entry during prune; verify removed_from_final/caption evidence manually."
                )
            elif caption or caption_line:
                kept.append(entry)
                warnings.append(
                    f"{entry.get('id', '<unknown>')}: kept figure ledger entry with existing caption evidence during prune."
                )
            else:
                warnings.append(f"{entry.get('id', '<unknown>')}: pruned stale empty figure ledger entry with no final caption candidate.")
        entries[:] = kept
    return changed


def reconcile_reading_order(ledger: dict[str, Any], workdir: Path) -> list[str]:
    entries = ledger.setdefault("reading_order_ledger", [])
    changed: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        before = json.dumps(entry, ensure_ascii=True, sort_keys=True)
        page_no = entry.get("page") or entry.get("pdf_page")
        if isinstance(page_no, int):
            image = page_image(workdir, page_no)
            if image and not entry.get("rendered_page_image"):
                entry["rendered_page_image"] = image
        if json.dumps(entry, ensure_ascii=True, sort_keys=True) != before:
            changed.append(str(page_no))
    return changed


def update_run_state(workdir: Path, report: dict[str, Any]) -> None:
    run_state_path = workdir / "run_state.json"
    if not run_state_path.exists():
        return
    try:
        run_state = read_json(run_state_path)
    except Exception:
        return
    run_state["delivery_status"] = "not_ready"
    run_state["current_phase"] = "ledger_reconciliation" if report["warnings"] else run_state.get("current_phase", "ledger_reconciliation")
    check_run_state.refresh_run_state_metadata(run_state, str(run_state.get("current_phase") or "ledger_reconciliation"))
    run_state["next_action"] = (
        "Resolve warnings in ledger_reconcile_report.json, then visually verify affected ledger entries."
        if report["warnings"]
        else "Visually verify reconciled ledger entries, update progress units, then run validation."
    )
    run_state["next_command"] = check_run_state.script_command(
        "ledger_reconciliation",
        "scripts/reconcile_review_ledgers.py",
        workdir,
        md=report.get("md") or "",
    )
    run_state["last_checkpoint_at"] = utc_now()
    atomic_write_json(run_state_path, run_state)
    check_run_state.refresh_resume_note_if_possible(workdir)


def write_summary(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# Ledger Reconciliation Summary",
        "",
        f"- Workdir: `{report['workdir']}`",
        f"- Markdown: `{report['md']}`",
        f"- Dry run: `{report['dry_run']}`",
        f"- Warnings: `{len(report['warnings'])}`",
        "",
        "## Changed Entries",
        "",
    ]
    for key in ["formulas_changed", "tables_changed", "footnotes_changed", "figures_changed", "reading_order_changed"]:
        lines.append(f"- {key}: `{report[key]}`")
    lines.append("")
    if report["warnings"]:
        lines.extend(["## Warnings", ""])
        for warning in report["warnings"][:100]:
            lines.append(f"- {warning}")
        lines.append("")
    lines.extend(
        [
            "## Rule",
            "",
            "This script rebinds Markdown locations and evidence-path candidates only. It does not replace visual verification against rendered PDF pages.",
        ]
    )
    atomic_write_text(path, "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Rebind review_ledgers.json to the current corrected Markdown line ranges.")
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--md", required=True, type=Path)
    parser.add_argument("--ledger", type=Path, help="Defaults to <workdir>/review_ledgers.json.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--strict-exit", action="store_true")
    parser.add_argument("--prune-stale", action="store_true", help="Remove table/figure ledger entries that no longer have a matching final block.")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    md_path = args.md.resolve()
    ledger_path = args.ledger or (workdir / "review_ledgers.json")
    md = md_path.read_text(encoding="utf-8-sig")
    lines = md.splitlines()
    ledger = read_json(ledger_path)
    warnings: list[str] = []
    tables = table_blocks(md, lines)
    formulas_changed = reconcile_formulas(ledger, md, lines, warnings)
    tables_changed = reconcile_tables(ledger, md, lines, workdir, warnings, prune_stale=args.prune_stale)
    footnotes_changed = reconcile_footnotes(ledger, lines, tables, warnings)
    figures_changed = reconcile_figures(ledger, md, lines, warnings, prune_stale=args.prune_stale)
    reading_order_changed = reconcile_reading_order(ledger, workdir)
    ledger["ledger_schema_version"] = "review-ledger-1.3"
    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "workdir": str(workdir),
        "md": str(md_path),
        "ledger": str(ledger_path),
        "dry_run": args.dry_run,
        "formulas_changed": formulas_changed,
        "tables_changed": tables_changed,
        "footnotes_changed": footnotes_changed,
        "figures_changed": figures_changed,
        "reading_order_changed": reading_order_changed,
        "warnings": warnings,
    }
    if not args.dry_run:
        atomic_write_json(ledger_path, ledger)
        atomic_write_json(workdir / "ledger_reconcile_report.json", report)
        update_run_state(workdir, report)
    else:
        atomic_write_json(workdir / "ledger_reconcile_report.dry_run.json", report)
    write_summary(workdir / "ledger_reconcile_summary.md", report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if warnings and args.strict_exit else 0


if __name__ == "__main__":
    raise SystemExit(main())
