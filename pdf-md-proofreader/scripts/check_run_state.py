from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _atomic_io import atomic_write_json, atomic_write_text


STATE_VERSION = "1.0"
PROTOCOL_VERSION = "2026-06-recovery"
DONE_STATUSES = {"verified", "not_applicable"}
ACTIVE_STATUSES = {"pending", "in_progress", "blocked"}
HIGH_RISK_TYPES = {"formula", "table", "footnote", "reading_order", "figure", "references"}
SKILL_DIR = SCRIPT_DIR.parent
PYTHON_EXECUTABLE = os.environ.get("PDF_MD_PROOFREADER_PYTHON") or sys.executable or "python"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def require_state_version(data: dict[str, Any], label: str) -> None:
    version = data.get("version")
    if version != STATE_VERSION:
        raise SystemExit(f"Unsupported {label} version {version!r}; expected {STATE_VERSION!r}.")


def find_workdir_from_discovery(discover_dir: Path) -> Path:
    pointer = discover_dir / ".pdf-md-proofreader-last-run.json"
    if pointer.exists():
        data = read_json(pointer)
        workdir = Path(str(data.get("workdir", "")))
        if workdir.exists():
            return workdir
        raise SystemExit(f"Last-run pointer exists but workdir is missing: {workdir}")

    candidates = sorted(
        (
            p
            for p in discover_dir.rglob("run_state.json")
            if len(p.relative_to(discover_dir).parts) <= 5
        ),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if candidates:
        return candidates[0].parent
    raise SystemExit(f"Could not discover a run_state.json under {discover_dir}")


def load_state(workdir: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    run_state_path = workdir / "run_state.json"
    progress_path = workdir / "progress_ledger.json"
    issue_path = workdir / "issue_ledger.json"
    scorecard_path = workdir / "scorecard.json"
    missing = [p.name for p in [run_state_path, progress_path, issue_path, scorecard_path] if not p.exists()]
    if missing:
        raise SystemExit(f"Missing required state file(s) in {workdir}: {', '.join(missing)}")
    run_state = read_json(run_state_path)
    progress = read_json(progress_path)
    require_state_version(run_state, "run_state.json")
    require_state_version(progress, "progress_ledger.json")
    return run_state, progress, read_json(issue_path), read_json(scorecard_path)


def unit_status_summary(units: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(str(unit.get("status", "pending")) for unit in units)
    open_units = [unit for unit in units if str(unit.get("status", "pending")) not in DONE_STATUSES]
    blocked = [unit for unit in units if str(unit.get("status")) == "blocked"]
    in_progress = [unit for unit in units if str(unit.get("status")) == "in_progress"]
    pending = [unit for unit in units if str(unit.get("status", "pending")) == "pending"]
    return {
        "counts": dict(sorted(counts.items())),
        "open_units": open_units,
        "blocked_units": blocked,
        "in_progress_units": in_progress,
        "pending_units": pending,
        "all_units_verified": not open_units and bool(units),
    }


def choose_next_unit(open_units: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not open_units:
        return None
    priority = {"blocked": 0, "in_progress": 1, "pending": 2}
    type_priority = {unit_type: idx for idx, unit_type in enumerate(["formula", "table", "footnote", "reading_order", "figure", "references", "abstract", "body_page"])}

    def sort_key(unit: dict[str, Any]) -> tuple[int, int, str]:
        status = str(unit.get("status", "pending"))
        unit_type = str(unit.get("type", ""))
        return (priority.get(status, 9), type_priority.get(unit_type, 99), str(unit.get("unit_id", "")))

    return sorted(open_units, key=sort_key)[0]


def unresolved_p0_p1(issue_ledger: dict[str, Any]) -> list[dict[str, Any]]:
    unresolved: list[dict[str, Any]] = []
    for issue in issue_ledger.get("issues", []):
        severity = str(issue.get("severity", "")).upper()
        if severity not in {"P0", "P1"}:
            continue
        decision = str(issue.get("main_agent_decision") or issue.get("decision") or "").lower()
        recheck = str(issue.get("recheck_status") or "").lower()
        edit_applied = issue.get("edit_applied")
        has_reject_reason = bool(issue.get("reject_reason") or issue.get("verification_evidence"))
        resolved = (
            decision == "accept"
            and edit_applied is True
            and recheck in {"resolved", "verified", "closed"}
        ) or (decision == "reject" and has_reject_reason and recheck in {"verified", "closed"})
        if not resolved:
            unresolved.append(issue)
    return unresolved


def scorecard_passes(scorecard: dict[str, Any]) -> bool:
    return not scorecard_blockers(scorecard)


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


def scorecard_blockers(scorecard: dict[str, Any]) -> list[str]:
    blockers: list[str] = []
    threshold = numeric_value(scorecard.get("threshold", 98))
    if threshold is None:
        threshold = 98.0
        blockers.append("scorecard threshold is not numeric")
    score = numeric_value(scorecard.get("score"))
    if score is None or score < threshold:
        blockers.append(f"score is below threshold {threshold:g}")
    categories = scorecard.get("categories", {})
    if not isinstance(categories, dict) or not categories:
        blockers.append("scorecard categories are missing")
    else:
        points_sum = 0.0
        awarded_sum = 0.0
        for name, item in categories.items():
            if not isinstance(item, dict):
                continue
            points = numeric_value(item.get("points", 0))
            awarded = numeric_value(item.get("awarded", 0))
            if points is None:
                blockers.append(f"scorecard category {name!r} points is not numeric")
            else:
                points_sum += points
            if awarded is None:
                blockers.append(f"scorecard category {name!r} awarded is not numeric")
            else:
                awarded_sum += awarded
        if abs(points_sum - 100.0) > 0.01:
            blockers.append("scorecard category points do not sum to 100")
        if score is not None and abs(awarded_sum - score) > 0.01:
            blockers.append("scorecard awarded values do not sum to score")
    gates = scorecard.get("hard_gates", {})
    if not isinstance(gates, dict):
        blockers.append("scorecard hard_gates is missing")
        return blockers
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
            blockers.append(f"{gate} is missing")
        elif gates.get(gate) is not True:
            blockers.append(f"{gate} is not true")
    if "reading_order_gate" not in gates:
        blockers.append("reading_order_gate is missing")
    else:
        reading_order_gate = gates.get("reading_order_gate")
        if reading_order_gate is True:
            pass
        elif str(reading_order_gate).strip().lower() in {"not_applicable", "not applicable", "n/a", "na"}:
            if not str(scorecard.get("reading_order_not_applicable_reason") or "").strip():
                blockers.append("reading_order_gate is not_applicable but reason is missing")
        else:
            blockers.append("reading_order_gate is neither true nor not_applicable")
    return blockers


def units_missing_pdf_pages(units: list[dict[str, Any]]) -> list[dict[str, Any]]:
    risky = {"formula", "table", "footnote", "reading_order", "body_page"}
    return [
        unit
        for unit in units
        if str(unit.get("type", "")) in risky
        and not unit.get("pdf_pages")
        and str(unit.get("status", "pending")) not in DONE_STATUSES
    ]


def unit_label(unit: dict[str, Any] | None) -> str:
    if not unit:
        return ""
    unit_id = str(unit.get("unit_id", ""))
    unit_type = str(unit.get("type", ""))
    pages = unit.get("pdf_pages") or []
    evidence = unit.get("evidence") or []
    parts = [unit_id]
    if unit_type:
        parts.append(f"type={unit_type}")
    if pages:
        parts.append(f"pdf_pages={pages}")
    if evidence:
        parts.append(f"evidence={evidence[:2]}")
    return "; ".join(parts)


def compute_next_action(
    run_state: dict[str, Any],
    progress_summary: dict[str, Any],
    issue_ledger: dict[str, Any],
    scorecard: dict[str, Any],
) -> tuple[str, str]:
    blocked = progress_summary["blocked_units"]
    if blocked:
        return "blocked_review", f"Resolve blocked unit {unit_label(blocked[0])}; record blocked_reason and report to user if needed."
    next_unit = choose_next_unit(progress_summary["open_units"])
    if next_unit:
        phase = f"{next_unit.get('type', 'unit')}_verification"
        return phase, f"Continue atomic unit {unit_label(next_unit)}."
    unresolved = unresolved_p0_p1(issue_ledger)
    if unresolved:
        return "issue_resolution", f"Resolve unresolved {unresolved[0].get('severity')} issue {unresolved[0].get('id', '<unknown>')}."
    if not scorecard_passes(scorecard):
        return "scoring", "Complete scorecard hard gates and category awards."
    if not run_state.get("validator_passed"):
        return "validation", "Run final_readiness_check.py --workdir \"<workdir>\" --pdf \"<source.pdf>\" --md \"<paper.corrected.md>\" and follow final_readiness_report.json."
    if run_state.get("delivery_status") != "ready":
        return "ready_check", "Run final_readiness_check.py --workdir \"<workdir>\" --pdf \"<source.pdf>\" --md \"<paper.corrected.md>\" and deliver only if it prints READY."
    return "delivery_ready", "Deliver the corrected Markdown and report unresolved ambiguities, if any."


def required_references_for_phase(phase: str) -> list[str]:
    refs = ["references/resumable-workflow.md"]
    if phase in {"encoding_recovery", "ledger_reconciliation", "footnote_recovery", "front_matter_repair", "needs_user_visible_status"}:
        refs.append("references/recovery-protocol.md")
    if "footnote" in phase or phase == "front_matter_repair":
        refs.append("references/footnote-and-linear-assembly.md")
    if "table" in phase or phase == "ledger_reconciliation":
        refs.append("references/table-format-standards.md")
    if "reading" in phase:
        refs.append("references/two-column-workflow.md")
    if phase in {"validation", "ready_check", "scoring", "final_readiness_repair", "validation_repair"}:
        refs.append("references/final-independent-audit.md")
    return refs


def refresh_run_state_metadata(run_state: dict[str, Any], phase: str | None = None) -> dict[str, Any]:
    run_state.setdefault("version", STATE_VERSION)
    run_state["skill_name"] = "pdf-md-proofreader"
    run_state["skill_protocol_version"] = PROTOCOL_VERSION
    run_state["required_skill_reload"] = True
    run_state["resume_entrypoint"] = "scripts/task_doctor.py"
    if phase is not None:
        run_state["required_references"] = required_references_for_phase(phase)
    return run_state


def script_command(
    kind: str,
    script: str,
    workdir: Path,
    *,
    pdf: Any = None,
    md: Any = None,
    **extra: Any,
) -> dict[str, Any]:
    script_path = Path(script)
    if not script_path.is_absolute():
        script_path = SKILL_DIR / script_path
    args = [PYTHON_EXECUTABLE, str(script_path), "--workdir", str(workdir)]
    command: dict[str, Any] = {
        "kind": kind,
        "executable": PYTHON_EXECUTABLE,
        "script": script,
        "script_path": str(script_path),
        "cwd": str(SKILL_DIR),
        "workdir": str(workdir),
        "args": args,
    }
    if pdf:
        command["pdf"] = str(pdf)
        command["args"].extend(["--pdf", str(pdf)])
    if md:
        command["md"] = str(md)
        command["args"].extend(["--md", str(md)])
    command.update(extra)
    return command


def next_command_for_phase(
    phase: str,
    next_action: str,
    progress_summary: dict[str, Any],
    workdir: Path,
    run_state: dict[str, Any],
) -> dict[str, Any]:
    pdf = run_state.get("pdf")
    md = run_state.get("corrected_md")
    if phase == "validation":
        return script_command("final_readiness", "scripts/final_readiness_check.py", workdir, pdf=pdf, md=md)
    if phase == "ready_check":
        return script_command("final_readiness", "scripts/final_readiness_check.py", workdir, pdf=pdf, md=md)
    if phase == "scoring":
        return {"kind": "scorecard_repair", "workdir": str(workdir), "file": str(workdir / "scorecard.json")}
    if phase == "issue_resolution":
        return {"kind": "issue_resolution", "workdir": str(workdir), "file": str(workdir / "issue_ledger.json")}
    if phase == "blocked_review":
        blocked = progress_summary.get("blocked_units") or []
        return {"kind": "blocked_unit_review", "workdir": str(workdir), "unit_id": blocked[0].get("unit_id") if blocked else None}
    if phase == "delivery_ready":
        return {"kind": "deliver", "workdir": str(workdir)}
    open_units = progress_summary.get("open_units") or []
    next_unit = choose_next_unit(open_units)
    if next_unit:
        return {"kind": "verify_unit", "workdir": str(workdir), "unit_id": next_unit.get("unit_id"), "unit_type": next_unit.get("type")}
    return {"kind": "follow_next_action", "workdir": str(workdir), "text": next_action}


def can_mark_ready(run_state: dict[str, Any], progress_summary: dict[str, Any], issue_ledger: dict[str, Any], scorecard: dict[str, Any]) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if not progress_summary["all_units_verified"]:
        reasons.append("not all progress units are verified or not_applicable")
    if progress_summary["blocked_units"]:
        reasons.append("blocked units remain")
    if unresolved_p0_p1(issue_ledger):
        reasons.append("unresolved P0/P1 issues remain")
    reasons.extend(scorecard_blockers(scorecard))
    if not run_state.get("validator_passed"):
        reasons.append("validator_passed is not true")
    return not reasons, reasons


def final_readiness_report_blockers(workdir: Path) -> list[str]:
    report_path = workdir / "final_readiness_report.json"
    if not report_path.exists():
        return ["final_readiness_report.json is missing; run scripts/final_readiness_check.py instead of --mark-ready."]
    try:
        report = read_json(report_path)
    except Exception as exc:
        return [f"Could not read final_readiness_report.json: {exc}"]
    blockers: list[str] = []
    if report.get("verdict") != "READY":
        blockers.append("final_readiness_report.json verdict is not READY.")
    for field in ["validator_passed", "encoding_guard_passed", "independent_audit_passed"]:
        if report.get(field) is not True:
            blockers.append(f"final_readiness_report.json has {field}!=true.")
    report_blockers = report.get("blockers")
    if isinstance(report_blockers, list) and report_blockers:
        blockers.append("final_readiness_report.json still lists blockers.")
    return blockers


def update_run_state(
    workdir: Path,
    run_state: dict[str, Any],
    progress_summary: dict[str, Any],
    issue_ledger: dict[str, Any],
    scorecard: dict[str, Any],
    *,
    mark_validator_passed: bool = False,
    mark_ready: bool = False,
    require_final_readiness_report: bool = False,
) -> dict[str, Any]:
    now = utc_now()
    if mark_validator_passed:
        run_state["validator_passed"] = True
    run_state["all_units_verified"] = progress_summary["all_units_verified"]
    run_state["score"] = scorecard.get("score", run_state.get("score", 0))
    run_state["last_checkpoint_at"] = now
    previous_ready = run_state.get("delivery_status") == "ready"
    run_state["delivery_status"] = "ready" if previous_ready else "not_ready"
    phase, next_action = compute_next_action(run_state, progress_summary, issue_ledger, scorecard)
    refresh_run_state_metadata(run_state, phase)
    run_state["current_phase"] = phase
    run_state["next_action"] = next_action
    run_state["next_command"] = next_command_for_phase(phase, next_action, progress_summary, workdir, run_state)
    if previous_ready and phase != "delivery_ready":
        run_state["delivery_status"] = "not_ready"
    if mark_ready:
        ready, reasons = can_mark_ready(run_state, progress_summary, issue_ledger, scorecard)
        if require_final_readiness_report:
            readiness_blockers = final_readiness_report_blockers(workdir)
            reasons.extend(readiness_blockers)
            ready = ready and not readiness_blockers
        if ready:
            refresh_run_state_metadata(run_state, "delivery_ready")
            run_state["delivery_status"] = "ready"
            run_state["current_phase"] = "delivery_ready"
            run_state["next_action"] = "Deliver corrected Markdown."
            run_state["next_command"] = {"kind": "deliver", "workdir": str(workdir)}
            run_state["doctor_blockers"] = []
            run_state["doctor_warnings"] = []
            run_state["doctor_snapshot_status"] = "cleared_after_ready"
            run_state["doctor_snapshot_cleared_at"] = now
        else:
            run_state["delivery_status"] = "not_ready"
            run_state["ready_blockers"] = reasons
    elif "ready_blockers" in run_state:
        run_state["ready_blockers"] = can_mark_ready(run_state, progress_summary, issue_ledger, scorecard)[1]
    atomic_write_json(workdir / "run_state.json", run_state)
    return run_state


def write_resume_note(workdir: Path, run_state: dict[str, Any], progress_summary: dict[str, Any], issue_ledger: dict[str, Any], scorecard: dict[str, Any]) -> None:
    open_units = progress_summary["open_units"]
    blocked = progress_summary["blocked_units"]
    next_unit = choose_next_unit(open_units)
    unresolved = unresolved_p0_p1(issue_ledger)
    missing_pages = units_missing_pdf_pages(open_units)
    lines = [
        "# Resume Note",
        "",
        "STOP. This is a resumed pdf-md-proofreader run.",
        "",
        "Before editing any file:",
        "",
        "1. Re-read SKILL.md.",
        "2. Re-read the required references listed below.",
        "3. Run scripts/task_doctor.py when the next step is unclear or after any compact/interruption.",
        "4. Follow next_command only; do not infer progress from chat history.",
        "",
        f"- PDF: `{run_state.get('pdf', '')}`",
        f"- Draft MD: `{run_state.get('draft_md', '')}`",
        f"- Corrected MD: `{run_state.get('corrected_md', '')}`",
        f"- Workdir: `{run_state.get('workdir', str(workdir))}`",
        f"- Current phase: `{run_state.get('current_phase', '')}`",
        f"- Delivery status: `{run_state.get('delivery_status', '')}`",
        f"- Score: `{scorecard.get('score', 0)}` / threshold `{scorecard.get('threshold', 98)}`",
        f"- Validator passed: `{run_state.get('validator_passed', False)}`",
        f"- All units verified: `{progress_summary['all_units_verified']}`",
        f"- Unit status counts: `{progress_summary['counts']}`",
        f"- Open units: `{len(open_units)}`",
        f"- Blocked units: `{len(blocked)}`",
        f"- Open high-risk units missing PDF pages: `{len(missing_pages)}`",
        f"- Unresolved P0/P1 issues: `{len(unresolved)}`",
        "",
        "## Required References",
        "",
    ]
    for ref in run_state.get("required_references") or ["references/resumable-workflow.md"]:
        lines.append(f"- `{ref}`")
    lines.extend(
        [
            "",
            "## Next Command",
            "",
            "```json",
            json.dumps(run_state.get("next_command") or {}, ensure_ascii=False, indent=2),
            "```",
            "",
        ]
    )
    lines.extend(
        [
        "## Next Action",
        "",
        run_state.get("next_action", ""),
        "",
        ]
    )
    if next_unit:
        lines.extend(["## Next Unit", "", f"- {unit_label(next_unit)}", ""])
    if blocked:
        lines.extend(["## Blocked Units", ""])
        for unit in blocked[:10]:
            lines.append(f"- {unit_label(unit)}; reason={unit.get('blocked_reason', '')}")
        lines.append("")
    if missing_pages:
        lines.extend(["## Units Missing PDF Pages", ""])
        for unit in missing_pages[:10]:
            lines.append(f"- {unit_label(unit)}")
        lines.append("")
    if unresolved:
        lines.extend(["## Unresolved P0/P1 Issues", ""])
        for issue in unresolved[:10]:
            lines.append(f"- {issue.get('id', '<unknown>')}: {issue.get('severity')} {issue.get('reported_problem', '')}")
        lines.append("")
    lines.extend(
        [
            "## Resume Rules",
            "",
            "- Do not rely on chat history for progress.",
            "- Continue only the next atomic unit unless the user redirects.",
            "- Do not deliver unless delivery_status is `ready`.",
        ]
    )
    atomic_write_text(workdir / "resume_note.md", "\n".join(lines) + "\n")


def refresh_resume_note_if_possible(workdir: Path) -> bool:
    try:
        run_state, progress, issue_ledger, scorecard = load_state(workdir)
        units = progress.get("units", [])
        progress_summary = unit_status_summary(units if isinstance(units, list) else [])
        write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)
        return True
    except Exception:
        return False


def print_summary(workdir: Path, run_state: dict[str, Any], progress_summary: dict[str, Any], issue_ledger: dict[str, Any], scorecard: dict[str, Any]) -> None:
    print(f"Workdir: {workdir}")
    print(f"Current phase: {run_state.get('current_phase')}")
    print(f"Delivery status: {run_state.get('delivery_status')}")
    print(f"Next action: {run_state.get('next_action')}")
    print(f"Unit counts: {progress_summary['counts']}")
    print(f"Open units: {len(progress_summary['open_units'])}")
    print(f"Blocked units: {len(progress_summary['blocked_units'])}")
    print(f"Open high-risk units missing PDF pages: {len(units_missing_pdf_pages(progress_summary['open_units']))}")
    print(f"Unresolved P0/P1 issues: {len(unresolved_p0_p1(issue_ledger))}")
    print(f"Score: {scorecard.get('score')} / threshold {scorecard.get('threshold', 98)}")
    print(f"Resume note: {workdir / 'resume_note.md'}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check and refresh resumable PDF-MD proofreading run state.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--workdir", type=Path, help="Existing proofread work directory.")
    group.add_argument("--discover", type=Path, help="Paper directory containing .pdf-md-proofreader-last-run.json or a run_state.json below it.")
    parser.add_argument("--mark-validator-passed", action="store_true", help="Legacy/debug helper. Prefer final_readiness_check.py for final delivery.")
    parser.add_argument("--mark-ready", action="store_true", help="Legacy/debug helper. Prefer final_readiness_check.py for final delivery.")
    args = parser.parse_args()

    workdir = args.workdir if args.workdir else find_workdir_from_discovery(args.discover)
    workdir = workdir.resolve()
    run_state, progress, issue_ledger, scorecard = load_state(workdir)
    units = progress.get("units", [])
    if not isinstance(units, list):
        raise SystemExit("progress_ledger.json must contain a list at key 'units'.")
    progress_summary = unit_status_summary(units)
    run_state = update_run_state(
        workdir,
        run_state,
        progress_summary,
        issue_ledger,
        scorecard,
        mark_validator_passed=args.mark_validator_passed,
        mark_ready=args.mark_ready,
        require_final_readiness_report=args.mark_ready,
    )
    write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)
    print_summary(workdir, run_state, progress_summary, issue_ledger, scorecard)
    if args.mark_ready and run_state.get("delivery_status") != "ready":
        print("Not ready:", "; ".join(run_state.get("ready_blockers", [])))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
