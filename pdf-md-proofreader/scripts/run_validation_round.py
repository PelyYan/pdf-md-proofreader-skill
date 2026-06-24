from __future__ import annotations

import argparse
import json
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


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def resolve_path(value: Path | str | None, label: str) -> Path:
    if value is None or not str(value).strip():
        raise SystemExit(f"Missing {label}.")
    path = Path(str(value))
    if not path.exists():
        raise SystemExit(f"{label} does not exist: {path}")
    return path


def newest_corrected_md(workdir: Path) -> Path | None:
    matches = sorted(workdir.glob("*.corrected.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def run_validator(workdir: Path, pdf: Path, md: Path) -> dict[str, Any]:
    cmd = [
        check_run_state.PYTHON_EXECUTABLE,
        str(SCRIPT_DIR / "validate_corrected_md.py"),
        "--pdf",
        str(pdf),
        "--md",
        str(md),
        "--ledger",
        str(workdir / "review_ledgers.json"),
        "--issues",
        str(workdir / "issue_ledger.json"),
        "--scorecard",
        str(workdir / "scorecard.json"),
    ]
    proc = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True)
    return {
        "command": cmd,
        "exit_code": proc.returncode,
        "stdout": proc.stdout.splitlines(),
        "stderr": proc.stderr.splitlines(),
        "passed": proc.returncode == 0,
    }


def run_independent_audit(workdir: Path, pdf: Path, md: Path) -> dict[str, Any]:
    cmd = [
        check_run_state.PYTHON_EXECUTABLE,
        str(SCRIPT_DIR / "final_independent_audit.py"),
        "--workdir",
        str(workdir),
        "--pdf",
        str(pdf),
        "--md",
        str(md),
        "--ledger",
        str(workdir / "review_ledgers.json"),
    ]
    proc = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True)
    report_path = workdir / "final_independent_audit_report.json"
    blockers: list[str] = []
    passed = False
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8-sig"))
            passed = bool(report.get("passed")) and report.get("verdict") == "PASS"
            blockers = [
                f"{item.get('category', 'audit')}: {item.get('message', '')}".strip()
                for item in report.get("blockers", [])
                if isinstance(item, dict)
            ]
        except Exception as exc:
            blockers = [f"Could not parse final_independent_audit_report.json: {exc}"]
    else:
        blockers = ["final_independent_audit.py did not write final_independent_audit_report.json"]
    return {
        "command": cmd,
        "exit_code": proc.returncode,
        "stdout": proc.stdout.splitlines(),
        "stderr": proc.stderr.splitlines(),
        "passed": passed,
        "blockers": blockers,
    }


def blocker_lines(validator: dict[str, Any]) -> list[str]:
    lines = []
    for line in [*validator.get("stdout", []), *validator.get("stderr", [])]:
        stripped = str(line).strip()
        if stripped.startswith("- "):
            lines.append(stripped[2:])
            continue
        if stripped.startswith(("FAIL:", "ERROR:")):
            lines.append(stripped)
    return lines


def warning_lines(validator: dict[str, Any]) -> list[str]:
    lines = []
    for line in [*validator.get("stdout", []), *validator.get("stderr", [])]:
        stripped = str(line).strip()
        if stripped.startswith("WARN:"):
            lines.append(stripped)
    return lines


def progress_state_blockers(workdir: Path) -> list[str]:
    try:
        _run_state, progress, _issue_ledger, _scorecard = check_run_state.load_state(workdir)
    except Exception as exc:
        return [f"Could not load progress state: {exc}"]
    units = progress.get("units", [])
    summary = check_run_state.unit_status_summary(units if isinstance(units, list) else [])
    blockers: list[str] = []
    if not summary["all_units_verified"]:
        blockers.append(
            f"Validator and independent audit may pass, but {len(summary['open_units'])} progress unit(s) remain open; "
            "generate status_report.md and verify the next unit before delivery."
        )
    if summary["blocked_units"]:
        blockers.append(f"{len(summary['blocked_units'])} progress unit(s) are blocked.")
    return blockers


def previous_no_progress_count(workdir: Path, blockers: list[str]) -> int:
    previous_path = workdir / "validation_round_report.json"
    if not previous_path.exists():
        return 0
    try:
        previous = json.loads(previous_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return 0
    previous_blockers = previous.get("blockers") or []
    if sorted(previous_blockers) == sorted(blockers) and blockers:
        return int(previous.get("no_progress_rounds", 0)) + 1
    return 0


def update_run_state(
    workdir: Path,
    validator: dict[str, Any],
    independent_audit: dict[str, Any],
    blockers: list[str],
    no_progress_rounds: int,
    pdf: Path,
    md: Path,
) -> None:
    run_state, progress, issue_ledger, scorecard = check_run_state.load_state(workdir)
    units = progress.get("units", [])
    progress_summary = check_run_state.unit_status_summary(units if isinstance(units, list) else [])
    run_state["validator_passed"] = bool(validator.get("passed"))
    run_state["last_validation_at"] = utc_now()
    if validator.get("passed") and independent_audit.get("passed") and not blockers:
        run_state = check_run_state.update_run_state(workdir, run_state, progress_summary, issue_ledger, scorecard)
    else:
        run_state["delivery_status"] = "not_ready"
        run_state["current_phase"] = "validation_repair"
        if validator.get("passed") and independent_audit.get("passed") and blockers:
            run_state["current_phase"] = "needs_user_visible_status"
            run_state["next_action"] = (
                "Validator and independent audit passed, but progress units or state gates remain open. "
                "Generate status_report.md, report remaining units, then continue with the next open unit."
            )
            run_state["next_command"] = check_run_state.script_command("generate_status_report", "scripts/generate_status_report.py", workdir)
        elif no_progress_rounds >= 2:
            run_state["current_phase"] = "needs_user_visible_status"
            run_state["next_action"] = "Validation blockers did not improve for two rounds. Generate status_report.md and report blockers before continuing."
            run_state["next_command"] = check_run_state.script_command("generate_status_report", "scripts/generate_status_report.py", workdir)
        else:
            run_state["next_action"] = "Fix validation or independent-audit blockers listed in validation_round_report.json, then rerun run_validation_round.py."
            run_state["next_command"] = check_run_state.script_command("validation_repair", "scripts/run_validation_round.py", workdir, pdf=pdf, md=md)
        check_run_state.refresh_run_state_metadata(run_state, str(run_state.get("current_phase") or "validation_repair"))
        run_state["validation_blockers"] = blockers
        run_state["no_progress_rounds"] = no_progress_rounds
        atomic_write_json(workdir / "run_state.json", run_state)
        if run_state.get("current_phase") == "needs_user_visible_status":
            subprocess.run(
                [
                    check_run_state.PYTHON_EXECUTABLE,
                    str(SCRIPT_DIR / "generate_status_report.py"),
                    "--workdir",
                    str(workdir),
                ],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
            )
    check_run_state.write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)


def write_summary(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# Validation Round Summary",
        "",
        f"- Verdict: `{'PASS' if report['passed'] else 'FAIL'}`",
        f"- Workdir: `{report['workdir']}`",
        f"- PDF: `{report['pdf']}`",
        f"- Markdown: `{report['md']}`",
        f"- Blockers: `{len(report['blockers'])}`",
        f"- Warnings: `{len(report.get('warnings') or [])}`",
        f"- No-progress rounds: `{report['no_progress_rounds']}`",
        "",
    ]
    if report["blockers"]:
        lines.extend(["## Blockers", ""])
        for blocker in report["blockers"][:50]:
            lines.append(f"- {blocker}")
        lines.append("")
    if report.get("warnings"):
        lines.extend(["## Warnings", ""])
        for warning in report["warnings"][:50]:
            lines.append(f"- {warning}")
        lines.append("")
    lines.extend(
        [
            "## Rule",
            "",
            "Validator failure is a repair list, not a tool crash. If blockers do not decrease for two rounds, generate a user-visible status report before continuing.",
        ]
    )
    atomic_write_text(path, "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one validator round and capture failures without treating NOT READY as a crash.")
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--md", type=Path)
    parser.add_argument("--strict-exit", action="store_true")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    run_state, _progress, _issue, _scorecard = check_run_state.load_state(workdir)
    pdf = resolve_path(args.pdf or run_state.get("pdf"), "source PDF")
    md_candidate = args.md or (Path(str(run_state.get("corrected_md"))) if run_state.get("corrected_md") else None)
    if md_candidate is None or not md_candidate.exists():
        md_candidate = newest_corrected_md(workdir)
    md = resolve_path(md_candidate, "corrected Markdown")

    validator = run_validator(workdir, pdf, md)
    independent_audit = run_independent_audit(workdir, pdf, md)
    blockers = blocker_lines(validator)
    warnings = warning_lines(validator)
    if not independent_audit.get("passed"):
        blockers.extend(independent_audit.get("blockers") or ["final_independent_audit.py failed"])
    elif validator.get("passed"):
        blockers.extend(progress_state_blockers(workdir))
    blockers = list(dict.fromkeys(blockers))
    no_progress = previous_no_progress_count(workdir, blockers)
    passed = bool(validator.get("passed")) and bool(independent_audit.get("passed")) and not blockers
    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "workdir": str(workdir),
        "pdf": str(pdf),
        "md": str(md),
        "passed": passed,
        "validator": validator,
        "independent_audit": independent_audit,
        "blockers": blockers,
        "warnings": warnings,
        "no_progress_rounds": no_progress,
    }
    atomic_write_json(workdir / "validation_round_report.json", report)
    write_summary(workdir / "validation_round_summary.md", report)
    update_run_state(workdir, validator, independent_audit, blockers, no_progress, pdf, md)

    print("PASS" if passed else "FAIL")
    if blockers:
        print("Blockers:")
        for blocker in blockers[:50]:
            print(f"- {blocker}")
    if warnings:
        print("Warnings:")
        for warning in warnings[:50]:
            print(f"- {warning}")
    print(f"Report: {workdir / 'validation_round_report.json'}")
    if no_progress >= 2:
        print("No-progress limit reached. Generate status_report.md and report to the user before continuing.")
    return 1 if args.strict_exit and not passed else 0


if __name__ == "__main__":
    raise SystemExit(main())
