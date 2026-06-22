from __future__ import annotations

import argparse
import json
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


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"_read_error": str(exc), "_path": str(path)}


def first_items(items: list[Any], limit: int = 10) -> list[Any]:
    return items[:limit] if isinstance(items, list) else []


def generate_report(workdir: Path) -> dict[str, Any]:
    run_state, progress, issue_ledger, scorecard = check_run_state.load_state(workdir)
    units = progress.get("units", [])
    if not isinstance(units, list):
        units = []
    summary = check_run_state.unit_status_summary(units)
    next_unit = check_run_state.choose_next_unit(summary["open_units"])
    unresolved = check_run_state.unresolved_p0_p1(issue_ledger)
    final_readiness = read_json_if_exists(workdir / "final_readiness_report.json")
    task_doctor = read_json_if_exists(workdir / "task_doctor_report.json")
    validation_round = read_json_if_exists(workdir / "validation_round_report.json")
    encoding_guard = read_json_if_exists(workdir / "encoding_guard_report.json")
    independent_audit = read_json_if_exists(workdir / "final_independent_audit_report.json")
    ready_blockers = run_state.get("ready_blockers")
    if not isinstance(ready_blockers, list):
        ready_blockers = []
    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "workdir": str(workdir),
        "current_phase": run_state.get("current_phase"),
        "delivery_status": run_state.get("delivery_status"),
        "score": scorecard.get("score"),
        "threshold": scorecard.get("threshold", 98),
        "validator_passed": run_state.get("validator_passed", False),
        "next_action": run_state.get("next_action"),
        "next_command": run_state.get("next_command"),
        "unit_counts": summary["counts"],
        "open_units": len(summary["open_units"]),
        "blocked_units": len(summary["blocked_units"]),
        "pending_units": len(summary["pending_units"]),
        "in_progress_units": len(summary["in_progress_units"]),
        "next_unit": next_unit,
        "blocked_unit_examples": first_items(summary["blocked_units"]),
        "open_unit_examples": first_items(summary["open_units"]),
        "unresolved_p0_p1": len(unresolved),
        "unresolved_p0_p1_examples": first_items(unresolved),
        "ready_blockers": ready_blockers,
        "final_readiness": final_readiness,
        "task_doctor": task_doctor,
        "validation_round": validation_round,
        "encoding_guard": encoding_guard,
        "independent_audit": independent_audit,
        "json_read_errors": [
            item
            for item in [final_readiness, task_doctor, validation_round, encoding_guard, independent_audit]
            if isinstance(item, dict) and item.get("_read_error")
        ],
    }
    return report


def write_markdown(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# PDF-MD Proofreader Status Report",
        "",
        f"- Workdir: `{report['workdir']}`",
        f"- Current phase: `{report.get('current_phase')}`",
        f"- Delivery status: `{report.get('delivery_status')}`",
        f"- Score: `{report.get('score')}` / threshold `{report.get('threshold')}`",
        f"- Validator passed: `{report.get('validator_passed')}`",
        f"- Unit counts: `{report.get('unit_counts')}`",
        f"- Open units: `{report.get('open_units')}`",
        f"- Blocked units: `{report.get('blocked_units')}`",
        f"- Unresolved P0/P1 issues: `{report.get('unresolved_p0_p1')}`",
        "",
        "## Next Action",
        "",
        str(report.get("next_action") or ""),
        "",
    ]
    if report.get("next_command"):
        lines.extend(["## Next Command", "", f"```json\n{json.dumps(report['next_command'], ensure_ascii=False, indent=2)}\n```", ""])
    if report.get("ready_blockers"):
        lines.extend(["## Ready Blockers", ""])
        for blocker in report["ready_blockers"][:20]:
            lines.append(f"- {blocker}")
        lines.append("")
    if report.get("json_read_errors"):
        lines.extend(["## JSON Read Errors", ""])
        for item in report["json_read_errors"][:10]:
            lines.append(f"- `{item.get('_path')}`: {item.get('_read_error')}")
        lines.append("")
    if report.get("next_unit"):
        lines.extend(["## Next Unit", "", f"- {check_run_state.unit_label(report['next_unit'])}", ""])
    if report.get("blocked_unit_examples"):
        lines.extend(["## Blocked Unit Examples", ""])
        for unit in report["blocked_unit_examples"][:10]:
            lines.append(f"- {check_run_state.unit_label(unit)}; reason={unit.get('blocked_reason', '')}")
        lines.append("")
    if report.get("unresolved_p0_p1_examples"):
        lines.extend(["## Unresolved P0/P1 Examples", ""])
        for issue in report["unresolved_p0_p1_examples"][:10]:
            lines.append(f"- {issue.get('id', '<unknown>')}: {issue.get('severity')} {issue.get('reported_problem', '')}")
        lines.append("")
    final_readiness = report.get("final_readiness")
    if isinstance(final_readiness, dict):
        lines.extend(["## Last Final Readiness", ""])
        lines.append(f"- Verdict: `{final_readiness.get('verdict')}`")
        blockers = final_readiness.get("blockers") or []
        if blockers:
            lines.append(f"- Blockers: `{len(blockers)}`")
        lines.append("")
    independent_audit = report.get("independent_audit")
    if isinstance(independent_audit, dict):
        lines.extend(["## Last Independent Audit", ""])
        lines.append(f"- Verdict: `{independent_audit.get('verdict')}`")
        audit_blockers = independent_audit.get("blockers") or []
        if audit_blockers:
            lines.append(f"- Blockers: `{len(audit_blockers)}`")
            for blocker in audit_blockers[:10]:
                if isinstance(blocker, dict):
                    line = f" line {blocker.get('md_line')}" if blocker.get("md_line") else ""
                    lines.append(f"- {blocker.get('category', 'audit')}{line}: {blocker.get('message', '')}")
        lines.append("")
    lines.extend(
        [
            "## Resume Rules",
            "",
            "- Re-read SKILL.md and required references before editing after a compact or interruption.",
            "- Run task_doctor.py before broad discovery when the next step is unclear.",
            "- Report this status to the user before starting another long repair loop.",
            "- Do not deliver unless final_readiness_check.py prints READY.",
        ]
    )
    atomic_write_text(path, "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a user-visible Markdown status report from run state files.")
    parser.add_argument("--workdir", required=True, type=Path)
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    report = generate_report(workdir)
    atomic_write_json(workdir / "status_report.json", report)
    write_markdown(workdir / "status_report.md", report)
    print(f"Status report: {workdir / 'status_report.md'}")
    print(f"Current phase: {report.get('current_phase')}")
    print(f"Delivery status: {report.get('delivery_status')}")
    print(f"Next action: {report.get('next_action')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
