from __future__ import annotations

import argparse
import json
import re
import subprocess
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
FOOTNOTE_MARKER_CHARS = r"0-9A-Za-z*\u2460-\u24FF\uFF10-\uFF19"
FOOTNOTE_MARKER_PATTERN = rf"[{FOOTNOTE_MARKER_CHARS}]+"
ENCLOSED_MARKER_PATTERN = r"[\u2460-\u24FF]"
FOOTNOTE_MARKER_RE = re.compile(rf"<sup>\s*\^?\{{?({FOOTNOTE_MARKER_PATTERN})\}}?\s*</sup>|\[\^([^\]]+)\]")
ENDNOTE_HEADING_RE = re.compile(r"^#{1,6}\s*(footnotes?|endnotes?|notes?|\u811a\u6ce8|\u6ce8\u91ca)\b", re.I)
REFERENCE_HEADING_RE = re.compile(r"^#{1,6}\s*(references|bibliography|\u53c2\u8003\u6587\u732e)\b", re.I)
ENDNOTE_ENCLOSED_LINE_RE = re.compile(
    rf"^\s*(?:[-*]\s*)?(?:<(?:p|div|li)[^>]*>\s*)?({ENCLOSED_MARKER_PATTERN})(?:[.)\u3001\uff0e:：]|\s+)"
)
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


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"_read_error": str(exc), "_path": str(path)}


def resolve_md(workdir: Path, run_state: dict[str, Any], explicit: Path | None) -> Path | None:
    if explicit:
        return explicit if explicit.exists() else None
    candidate = str(run_state.get("corrected_md") or "").strip()
    if candidate and Path(candidate).exists():
        return Path(candidate)
    matches = sorted(workdir.glob("*.corrected.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def resolve_pdf(run_state: dict[str, Any], explicit: Path | None) -> Path | None:
    if explicit:
        return explicit if explicit.exists() else None
    candidate = str(run_state.get("pdf") or "").strip()
    if candidate and Path(candidate).exists():
        return Path(candidate)
    return None


def run_encoding_guard(workdir: Path) -> dict[str, Any]:
    cmd = [
        check_run_state.PYTHON_EXECUTABLE,
        str(SCRIPT_DIR / "encoding_guard.py"),
        "--workdir",
        str(workdir),
        "--no-state-update",
    ]
    proc = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True)
    report = read_json_if_exists(workdir / "encoding_guard_report.json")
    return {
        "exit_code": proc.returncode,
        "stdout": proc.stdout.splitlines(),
        "stderr": proc.stderr.splitlines(),
        "report": report,
    }


def markers_in_text(text: str) -> list[str]:
    return [(match.group(1) or match.group(2) or "").strip() for match in FOOTNOTE_MARKER_RE.finditer(text)]


def enclosed_note_definition_markers(text: str) -> list[str]:
    markers: list[str] = []
    in_endnotes = False
    for line in text.splitlines():
        stripped = line.strip()
        if ENDNOTE_HEADING_RE.match(stripped):
            in_endnotes = True
            continue
        if in_endnotes and REFERENCE_HEADING_RE.match(stripped):
            break
        if not in_endnotes:
            continue
        match = ENDNOTE_ENCLOSED_LINE_RE.match(line)
        if match:
            markers.append(match.group(1))
    return markers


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


def endnote_line_range(text: str) -> tuple[int | None, int | None]:
    start = None
    lines = text.splitlines()
    for idx, line in enumerate(lines, 1):
        if ENDNOTE_HEADING_RE.match(line.strip()):
            start = idx + 1
            break
    if start is None:
        return None, None
    end = len(lines)
    for idx in range(start, len(lines) + 1):
        if REFERENCE_HEADING_RE.match(lines[idx - 1].strip()):
            end = idx - 1
            break
    return start, end


def duplicate_footnote_body_lines(text: str) -> list[int]:
    start, end = endnote_line_range(text)
    if start is None or end is None:
        return []
    lines = text.splitlines()
    note_needles: list[str] = []
    for line_no in range(start, end + 1):
        stripped = lines[line_no - 1].strip()
        note_text = strip_final_note_marker(stripped)
        if note_text == stripped:
            continue
        normalized = normalize_note_compare_text(note_text)
        if len(normalized) >= 50:
            note_needles.append(normalized[: min(140, len(normalized))])
    duplicates: list[int] = []
    for line_no, line in enumerate(lines, 1):
        if start <= line_no <= end:
            continue
        if REFERENCE_HEADING_RE.match(line.strip()):
            break
        normalized = normalize_note_compare_text(line)
        if any(len(needle) >= 50 and needle[:50] in normalized for needle in note_needles):
            duplicates.append(line_no)
    return duplicates


def publication_footer_residue_lines(text: str) -> list[tuple[int, str]]:
    start, end = endnote_line_range(text)
    residue: list[tuple[int, str]] = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if start is not None and end is not None and start <= line_no <= end:
            continue
        stripped = re.sub(r"<[^>]+>", " ", line)
        stripped = " ".join(stripped.split())
        if not stripped:
            continue
        if REFERENCE_HEADING_RE.match(stripped):
            break
        for pattern, label in PUBLICATION_FOOTER_PATTERNS:
            if pattern.search(stripped):
                residue.append((line_no, label))
                break
    return residue


def table_count(text: str) -> int:
    pipe_blocks = 0
    in_pipe = False
    for line in text.splitlines():
        is_pipe = line.strip().startswith("|") and line.strip().endswith("|")
        if is_pipe and not in_pipe:
            pipe_blocks += 1
        in_pipe = is_pipe
    return pipe_blocks + len(re.findall(r"<table\b.*?</table\s*>", text, re.I | re.S))


def formula_count(text: str) -> int:
    return len(re.findall(r"\$\$(.*?)\$\$", text, re.S))


def diagnose(
    workdir: Path,
    run_state: dict[str, Any],
    progress: dict[str, Any],
    issue_ledger: dict[str, Any],
    scorecard: dict[str, Any],
    ledger: dict[str, Any] | None,
    md_path: Path | None,
    pdf_path: Path | None,
    encoding_result: dict[str, Any],
) -> dict[str, Any]:
    blockers: list[str] = []
    warnings: list[str] = []
    phase = "clean_continue"
    next_action = "Follow run_state.json next_action."
    next_command: dict[str, Any] = check_run_state.script_command("check_run_state", "scripts/check_run_state.py", workdir)

    if pdf_path is None:
        blockers.append("source PDF is missing or not resolvable")
    if md_path is None:
        blockers.append("corrected Markdown is missing or not resolvable")
    if ledger is None:
        blockers.append("review_ledgers.json is missing or unreadable")

    encoding_report = encoding_result.get("report")
    if isinstance(encoding_report, dict) and encoding_report.get("blockers"):
        phase = "encoding_recovery"
        blockers.extend(str(item) for item in encoding_report.get("blockers", []))
        next_action = "Fix encoding_guard.py blockers before editing Markdown, ledgers, or scorecard."
        next_command = check_run_state.script_command("encoding_recovery", "scripts/encoding_guard.py", workdir)
        if md_path is not None:
            next_command["file"] = str(md_path)
            next_command["args"].extend(["--file", str(md_path)])
        return {
            "phase": phase,
            "blockers": blockers,
            "warnings": warnings,
            "next_action": next_action,
            "next_command": next_command,
        }

    text = ""
    if md_path is not None:
        try:
            text = md_path.read_text(encoding="utf-8-sig")
        except Exception as exc:
            blockers.append(f"corrected Markdown cannot be read as UTF-8: {exc}")
            phase = "encoding_recovery"

    if text and ledger is not None:
        markers = markers_in_text(text)
        footnotes = ledger.get("footnote_ledger") or []
        enclosed_note_defs = enclosed_note_definition_markers(text)
        if markers and not footnotes:
            phase = "footnote_recovery"
            blockers.append("footnote markers exist in corrected Markdown, but footnote_ledger is empty")
        if enclosed_note_defs and not footnotes:
            phase = "footnote_recovery"
            blockers.append("enclosed-number footnote definitions exist, but footnote_ledger is empty")
        if phase == "footnote_recovery":
            next_action = "Run a footnote transaction: scan markers, build a plan, rebuild Footnotes section and footnote_ledger together."
            next_command = check_run_state.script_command("footnote_recovery", "scripts/reconcile_review_ledgers.py", workdir, md=md_path)
            return {
                "phase": phase,
                "blockers": blockers,
                "warnings": warnings,
                "next_action": next_action,
                "next_command": next_command,
            }

        duplicate_lines = duplicate_footnote_body_lines(text)
        if duplicate_lines:
            phase = "footnote_recovery"
            blockers.append(
                "footnote text is duplicated in the article body and final Footnotes/Notes section "
                f"near line(s) {', '.join(str(line) for line in duplicate_lines[:8])}"
            )
            next_action = "Remove duplicated footnote text from the article body, keep body markers, then reconcile ledgers and rerun validation."
            next_command = {
                "kind": "manual_footnote_repair",
                "workdir": str(workdir),
                "file": str(md_path) if md_path else "",
                "lines": duplicate_lines[:20],
            }
            return {
                "phase": phase,
                "blockers": blockers,
                "warnings": warnings,
                "next_action": next_action,
                "next_command": next_command,
            }

        footer_lines = publication_footer_residue_lines(text)
        if footer_lines:
            phase = "front_matter_repair"
            blockers.append(
                "possible PDF page furniture remains in article body/front matter: "
                + "; ".join(f"line {line} ({label})" for line, label in footer_lines[:8])
            )
            next_action = "Remove PDF page headers, footers, copyright, download, and publication metadata unless visually verified as article content."
            next_command = {
                "kind": "manual_front_matter_repair",
                "workdir": str(workdir),
                "file": str(md_path) if md_path else "",
                "lines": [line for line, _label in footer_lines[:20]],
            }
            return {
                "phase": phase,
                "blockers": blockers,
                "warnings": warnings,
                "next_action": next_action,
                "next_command": next_command,
            }

        tables = ledger.get("table_ledger") or []
        formulas = ledger.get("formula_ledger") or []
        figures = ledger.get("figure_ledger") or []
        reading = ledger.get("reading_order_ledger") or []
        table_total = table_count(text)
        formula_total = formula_count(text)
        needs_reconcile = False
        if table_total and len(tables) < table_total:
            warnings.append(f"table_ledger has {len(tables)} entries but Markdown has {table_total} table blocks")
            needs_reconcile = True
        if formula_total and len(formulas) < formula_total:
            warnings.append(f"formula_ledger has {len(formulas)} entries but Markdown has {formula_total} display formulas")
            needs_reconcile = True
        for entry in tables:
            if not isinstance(entry, dict):
                continue
            if not entry.get("md_start_line") or not entry.get("md_end_line"):
                warnings.append(f"{entry.get('id', '<table>')}: missing table Markdown line range")
                needs_reconcile = True
        for entry in formulas:
            if not isinstance(entry, dict):
                continue
            if entry.get("explanation_verified") is True and not str(entry.get("explanation_md_line_range") or "").strip():
                warnings.append(f"{entry.get('id', '<formula>')}: explanation verified but explanation_md_line_range is blank")
                needs_reconcile = True
        for entry in figures:
            if not isinstance(entry, dict):
                continue
            if entry.get("image_link") and entry.get("removed_from_final") is not True and entry.get("image_link") not in text:
                warnings.append(f"{entry.get('id', '<figure>')}: image link removed from Markdown but ledger removed_from_final is not true")
                needs_reconcile = True
        for entry in reading:
            if not isinstance(entry, dict):
                continue
            if entry.get("requires_visual_verification") and not entry.get("rendered_page_image"):
                warnings.append(f"reading-order page {entry.get('page')}: requires verification but lacks rendered_page_image")
                needs_reconcile = True
        if needs_reconcile:
            phase = "ledger_reconciliation"
            next_action = "Run reconcile_review_ledgers.py to rebind final Markdown line ranges, then visually verify affected entries."
            next_command = check_run_state.script_command("ledger_reconciliation", "scripts/reconcile_review_ledgers.py", workdir, md=md_path)
            return {
                "phase": phase,
                "blockers": blockers,
                "warnings": warnings,
                "next_action": next_action,
                "next_command": next_command,
            }

    final_readiness = read_json_if_exists(workdir / "final_readiness_report.json")
    units = progress.get("units", [])
    summary = check_run_state.unit_status_summary(units if isinstance(units, list) else [])
    state_ready, ready_reasons = check_run_state.can_mark_ready(run_state, summary, issue_ledger, scorecard)
    if (
        isinstance(final_readiness, dict)
        and final_readiness.get("verdict") == "READY"
        and run_state.get("delivery_status") == "ready"
        and state_ready
    ):
        phase = "ready"
        next_action = "Report that final_readiness_check.py is READY and deliver the corrected Markdown."
        next_command = {"kind": "deliver", "workdir": str(workdir), "report": str(workdir / "final_readiness_report.json")}
    else:
        if isinstance(final_readiness, dict) and final_readiness.get("verdict") == "READY":
            warnings.append("Ignoring stale READY final_readiness_report.json because current run_state/progress/scorecard is not delivery-ready.")
            warnings.extend(f"ready blocker: {reason}" for reason in ready_reasons)
        if summary["blocked_units"]:
            phase = "blocked"
            next_action = f"Resolve blocked unit {check_run_state.unit_label(summary['blocked_units'][0])} or report it to the user."
            next_command = {"kind": "blocked_unit_review", "workdir": str(workdir), "unit_id": summary["blocked_units"][0].get("unit_id")}
        elif summary["open_units"]:
            next_unit = check_run_state.choose_next_unit(summary["open_units"])
            phase = f"{next_unit.get('type', 'unit')}_verification" if next_unit else "clean_continue"
            next_action = f"Continue atomic unit {check_run_state.unit_label(next_unit)}."
            next_command = {"kind": "verify_unit", "workdir": str(workdir), "unit_id": next_unit.get("unit_id") if next_unit else None}
        elif check_run_state.unresolved_p0_p1(issue_ledger):
            issue = check_run_state.unresolved_p0_p1(issue_ledger)[0]
            phase = "issue_resolution"
            next_action = f"Resolve unresolved {issue.get('severity')} issue {issue.get('id', '<unknown>')}."
            next_command = {"kind": "resolve_issue", "workdir": str(workdir), "issue_id": issue.get("id")}
        elif not check_run_state.scorecard_passes(scorecard):
            phase = "scoring"
            next_action = "Complete scorecard hard gates and category awards."
            next_command = {"kind": "scorecard_repair", "workdir": str(workdir), "file": str(workdir / "scorecard.json")}
        else:
            phase = "validation_repair"
            next_action = "Run final_readiness_check.py; if it fails, use run_validation_round.py and repair blockers."
            next_command = check_run_state.script_command("validation", "scripts/final_readiness_check.py", workdir, pdf=pdf_path, md=md_path)

    return {
        "phase": phase,
        "blockers": blockers,
        "warnings": warnings,
        "next_action": next_action,
        "next_command": next_command,
    }


def required_references_for_phase(phase: str) -> list[str]:
    return check_run_state.required_references_for_phase(phase)


def update_run_state(workdir: Path, run_state: dict[str, Any], diagnosis: dict[str, Any], pdf: Path | None, md: Path | None) -> dict[str, Any]:
    phase = diagnosis["phase"]
    check_run_state.refresh_run_state_metadata(run_state, phase)
    run_state["current_phase"] = phase
    run_state["delivery_status"] = "ready" if phase == "ready" else "not_ready"
    run_state["next_action"] = diagnosis["next_action"]
    run_state["next_command"] = diagnosis["next_command"]
    run_state["doctor_blockers"] = diagnosis["blockers"]
    run_state["doctor_warnings"] = diagnosis["warnings"]
    if pdf is not None:
        run_state["pdf"] = str(pdf)
    if md is not None:
        run_state["corrected_md"] = str(md)
    run_state["last_checkpoint_at"] = utc_now()
    atomic_write_json(workdir / "run_state.json", run_state)
    return run_state


def write_summary(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# Task Doctor Summary",
        "",
        "STOP. This is a cold-start resume checkpoint for pdf-md-proofreader.",
        "",
        "- Re-read SKILL.md before editing any file.",
        "- Re-read the required references listed below.",
        "- Follow next_command only; do not infer progress from chat history.",
        "",
        f"- Verdict phase: `{report['phase']}`",
        f"- Workdir: `{report['workdir']}`",
        f"- PDF: `{report.get('pdf') or ''}`",
        f"- Markdown: `{report.get('md') or ''}`",
        f"- Blockers: `{len(report['blockers'])}`",
        f"- Warnings: `{len(report['warnings'])}`",
        "",
        "## Required References",
        "",
    ]
    for ref in report["required_references"]:
        lines.append(f"- `{ref}`")
    lines.extend(["", "## Next Action", "", report["next_action"], ""])
    lines.extend(["## Next Command", "", f"```json\n{json.dumps(report['next_command'], ensure_ascii=False, indent=2)}\n```", ""])
    if report["blockers"]:
        lines.extend(["## Blockers", ""])
        for blocker in report["blockers"]:
            lines.append(f"- {blocker}")
        lines.append("")
    if report["warnings"]:
        lines.extend(["## Warnings", ""])
        for warning in report["warnings"][:100]:
            lines.append(f"- {warning}")
        lines.append("")
    atomic_write_text(path, "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Diagnose a resumable PDF-MD proofreading run and produce the next safe action.")
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--md", type=Path)
    parser.add_argument("--strict-exit", action="store_true")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    run_state, progress, issue_ledger, scorecard = check_run_state.load_state(workdir)
    pdf_path = resolve_pdf(run_state, args.pdf)
    md_path = resolve_md(workdir, run_state, args.md)
    ledger = read_json_if_exists(workdir / "review_ledgers.json")
    if ledger is not None and "_read_error" in ledger:
        ledger = None
    encoding_result = run_encoding_guard(workdir)
    diagnosis = diagnose(
        workdir,
        run_state,
        progress,
        issue_ledger,
        scorecard,
        ledger,
        md_path,
        pdf_path,
        encoding_result,
    )
    run_state = update_run_state(workdir, run_state, diagnosis, pdf_path, md_path)
    required_refs = required_references_for_phase(diagnosis["phase"])
    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "workdir": str(workdir),
        "pdf": str(pdf_path) if pdf_path else "",
        "md": str(md_path) if md_path else "",
        "phase": diagnosis["phase"],
        "delivery_status": run_state.get("delivery_status"),
        "blockers": diagnosis["blockers"],
        "warnings": diagnosis["warnings"],
        "next_action": diagnosis["next_action"],
        "next_command": diagnosis["next_command"],
        "required_skill_reload": True,
        "required_references": required_refs,
        "encoding_guard": encoding_result,
    }
    atomic_write_json(workdir / "task_doctor_report.json", report)
    write_summary(workdir / "task_doctor_summary.md", report)
    check_run_state.write_resume_note(
        workdir,
        run_state,
        check_run_state.unit_status_summary(progress.get("units", []) if isinstance(progress.get("units"), list) else []),
        issue_ledger,
        scorecard,
    )
    print(f"Phase: {report['phase']}")
    print(f"Next action: {report['next_action']}")
    print(f"Summary: {workdir / 'task_doctor_summary.md'}")
    if report["blockers"]:
        print("Blockers:")
        for blocker in report["blockers"]:
            print(f"- {blocker}")
    return 1 if report["blockers"] and args.strict_exit else 0


if __name__ == "__main__":
    raise SystemExit(main())
