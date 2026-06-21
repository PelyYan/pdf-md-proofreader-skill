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
        sys.executable,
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


def blocker_lines(validator: dict[str, Any]) -> list[str]:
    lines = []
    for line in [*validator.get("stdout", []), *validator.get("stderr", [])]:
        stripped = str(line).strip()
        if stripped.startswith("- "):
            lines.append(stripped[2:])
            continue
        if stripped.startswith(("FAIL:", "WARN:", "ERROR:")):
            lines.append(stripped)
    return lines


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


def update_run_state(workdir: Path, validator: dict[str, Any], blockers: list[str], no_progress_rounds: int) -> None:
    run_state, progress, issue_ledger, scorecard = check_run_state.load_state(workdir)
    units = progress.get("units", [])
    progress_summary = check_run_state.unit_status_summary(units if isinstance(units, list) else [])
    run_state["validator_passed"] = bool(validator.get("passed"))
    run_state["last_validation_at"] = utc_now()
    if validator.get("passed"):
        run_state = check_run_state.update_run_state(workdir, run_state, progress_summary, issue_ledger, scorecard)
    else:
        run_state["delivery_status"] = "not_ready"
        run_state["current_phase"] = "validation_repair"
        if no_progress_rounds >= 2:
            run_state["current_phase"] = "needs_user_visible_status"
            run_state["next_action"] = "Validation blockers did not improve for two rounds. Generate status_report.md and report blockers before continuing."
            run_state["next_command"] = {"kind": "generate_status_report", "script": "scripts/generate_status_report.py"}
        else:
            run_state["next_action"] = "Fix validation blockers listed in validation_round_report.json, then rerun run_validation_round.py."
            run_state["next_command"] = {"kind": "validation_repair", "script": "scripts/run_validation_round.py"}
        run_state["validation_blockers"] = blockers
        run_state["no_progress_rounds"] = no_progress_rounds
        atomic_write_json(workdir / "run_state.json", run_state)
    check_run_state.write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)


def write_summary(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# Validation Round Summary",
        "",
        f"- Verdict: `{'PASS' if report['validator']['passed'] else 'FAIL'}`",
        f"- Workdir: `{report['workdir']}`",
        f"- PDF: `{report['pdf']}`",
        f"- Markdown: `{report['md']}`",
        f"- Blockers: `{len(report['blockers'])}`",
        f"- No-progress rounds: `{report['no_progress_rounds']}`",
        "",
    ]
    if report["blockers"]:
        lines.extend(["## Blockers", ""])
        for blocker in report["blockers"][:50]:
            lines.append(f"- {blocker}")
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
    blockers = blocker_lines(validator)
    no_progress = previous_no_progress_count(workdir, blockers)
    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "workdir": str(workdir),
        "pdf": str(pdf),
        "md": str(md),
        "validator": validator,
        "blockers": blockers,
        "no_progress_rounds": no_progress,
    }
    atomic_write_json(workdir / "validation_round_report.json", report)
    write_summary(workdir / "validation_round_summary.md", report)
    update_run_state(workdir, validator, blockers, no_progress)

    print("PASS" if validator["passed"] else "FAIL")
    if blockers:
        print("Blockers:")
        for blocker in blockers[:50]:
            print(f"- {blocker}")
    print(f"Report: {workdir / 'validation_round_report.json'}")
    if no_progress >= 2:
        print("No-progress limit reached. Generate status_report.md and report to the user before continuing.")
    return 1 if args.strict_exit and not validator["passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
