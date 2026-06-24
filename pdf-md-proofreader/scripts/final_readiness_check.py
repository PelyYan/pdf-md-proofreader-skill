from __future__ import annotations

import argparse
import hashlib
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


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def resolve_path(value: Any, label: str) -> Path:
    if not value:
        raise SystemExit(f"Missing {label}; pass it explicitly.")
    path = Path(str(value))
    if not path.exists():
        raise SystemExit(f"{label} does not exist: {path}")
    return path


def newest_corrected_md(workdir: Path) -> Path | None:
    matches = sorted(workdir.glob("*.corrected.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


def run_validator(pdf: Path, md: Path, workdir: Path) -> dict[str, Any]:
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


def run_encoding_guard(workdir: Path, md: Path) -> dict[str, Any]:
    cmd = [
        check_run_state.PYTHON_EXECUTABLE,
        str(SCRIPT_DIR / "encoding_guard.py"),
        "--workdir",
        str(workdir),
        "--file",
        str(md),
        "--no-state-update",
    ]
    proc = subprocess.run(cmd, text=True, encoding="utf-8", errors="replace", capture_output=True)
    report_path = workdir / "encoding_guard_report.json"
    blockers: list[str] = []
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8-sig"))
            blockers = [str(item) for item in report.get("blockers", [])]
        except Exception as exc:
            blockers = [f"Could not parse encoding_guard_report.json: {exc}"]
    elif proc.returncode != 0:
        blockers = ["encoding_guard.py failed and did not write encoding_guard_report.json"]
    return {
        "command": cmd,
        "exit_code": proc.returncode,
        "stdout": proc.stdout.splitlines(),
        "stderr": proc.stderr.splitlines(),
        "passed": not blockers,
        "blockers": blockers,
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
    warnings: list[str] = []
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
            warnings = [
                f"{item.get('category', 'audit')}: {item.get('message', '')}".strip()
                for item in report.get("warnings", [])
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
        "warnings": warnings,
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def default_delivery_dir(workdir: Path) -> Path:
    current = workdir.resolve()
    workflow_dirs = {"pdf-md-proofread", "pdf-md-proofreader", "pdf-md-proofreading"}
    for candidate in [current, *current.parents]:
        name = candidate.name.lower()
        if name == "work" and candidate.parent != candidate:
            return candidate.parent
        if name in workflow_dirs and candidate.parent != candidate:
            if candidate.parent.name.lower() == "work" and candidate.parent.parent != candidate.parent:
                return candidate.parent.parent
            return candidate.parent
    return current


def path_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False
    except OSError:
        return False


GENERIC_STEMS = {
    "source",
    "paper",
    "input",
    "document",
    "main",
    "file",
    "tmp",
    "temp",
    "draft",
    "proofread",
    ".proofread",
    "work",
}


def clean_stem(name: str) -> str:
    return re.sub(r"\.(?:corrected|draft|final)$", "", name, flags=re.I)


def usable_delivery_stem(stem: str) -> bool:
    cleaned = clean_stem(stem).strip()
    return bool(cleaned) and cleaned.lower() not in GENERIC_STEMS and not cleaned.startswith(".")


def delivery_stem(pdf: Path, md: Path | None, workdir: Path) -> str:
    candidates = [
        pdf.stem,
        clean_stem(md.stem) if md else "",
        workdir.name,
        workdir.parent.name if workdir.parent != workdir else "",
    ]
    for candidate in candidates:
        candidate = clean_stem(candidate).strip()
        if usable_delivery_stem(candidate):
            return candidate
    return clean_stem(workdir.name).strip() or "paper"


def delivery_candidates(raw: str, pdf: Path, md: Path, workdir: Path) -> list[Path]:
    default_dir = default_delivery_dir(workdir)
    expected_name = f"{delivery_stem(pdf, md, workdir)}.corrected.md"
    candidates: list[Path] = []
    if raw:
        raw_path = Path(raw)
        if not usable_delivery_stem(raw_path.stem):
            candidates.extend([default_dir / expected_name, md.parent / expected_name])
        if raw_path.is_absolute():
            candidates.append(raw_path)
        else:
            candidates.extend([md.parent / raw_path, default_dir / raw_path, workdir / raw_path])
    else:
        candidates.append(default_dir / expected_name)
        candidates.append(md.parent / expected_name)
        if md.name == expected_name and not path_inside(md, workdir):
            candidates.append(md)
    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key not in seen:
            unique.append(candidate)
            seen.add(key)
    return unique


def delivery_path_blockers(run_state: dict[str, Any], pdf: Path, md: Path, workdir: Path) -> tuple[list[str], str]:
    raw = str(run_state.get("final_delivery_path") or "").strip()
    candidates = delivery_candidates(raw, pdf, md, workdir)
    expected = next((candidate for candidate in candidates if candidate.exists()), candidates[0])
    blockers: list[str] = []
    if not expected.exists():
        locations = "; ".join(str(candidate) for candidate in candidates)
        blockers.append(f"Final deliverable is missing. Checked: {locations}")
        return blockers, str(expected)
    if not usable_delivery_stem(expected.stem):
        blockers.append(
            f"Final deliverable name uses a generic stem: {expected.name}. "
            "Use a paper-identifying name such as <paper-stem>.corrected.md."
        )
    try:
        same_path = expected.resolve() == md.resolve()
    except OSError:
        same_path = False
    if not same_path and sha256_file(expected) != sha256_file(md):
        blockers.append(
            f"Final deliverable at {expected} does not match the validated Markdown {md}"
        )
    return blockers, str(expected)


def scorecard_self_claim_blockers(scorecard: dict[str, Any], validator_passed: bool, independent_audit_passed: bool) -> list[str]:
    blockers: list[str] = []
    gates = scorecard.get("hard_gates", {})
    threshold = check_run_state.numeric_value(scorecard.get("threshold", 98))
    score = check_run_state.numeric_value(scorecard.get("score"))
    if not validator_passed:
        if isinstance(gates, dict) and gates.get("validator_gate") is True:
            blockers.append("scorecard claims validator_gate=true while validator failed")
        if score is not None and threshold is not None and score >= threshold:
            blockers.append("scorecard claims passing score while validator failed")
    if not independent_audit_passed and isinstance(gates, dict) and gates.get("independent_audit_gate") is True:
        blockers.append("scorecard claims independent_audit_gate=true while final independent audit failed")
    return blockers


def write_final_user_report(workdir: Path, report: dict[str, Any]) -> None:
    lines = [
        "# Final Readiness User Report",
        "",
        f"- Verdict: `{report['verdict']}`",
        f"- Workdir: `{report['workdir']}`",
        f"- PDF: `{report['pdf']}`",
        f"- Markdown: `{report['md']}`",
        f"- Expected delivery: `{report.get('expected_delivery_path') or ''}`",
        f"- Delivery status: `{report.get('delivery_status')}`",
        f"- Score: `{report.get('score')}`",
        f"- Validator passed: `{report.get('validator_passed')}`",
        f"- Encoding guard passed: `{report.get('encoding_guard_passed')}`",
        f"- Independent audit passed: `{report.get('independent_audit_passed')}`",
        f"- Open units: `{report.get('open_units')}`",
        f"- Blocked units: `{report.get('blocked_units')}`",
        f"- Unresolved P0/P1 issues: `{report.get('unresolved_p0_p1')}`",
        "",
    ]
    blockers = report.get("blockers") or []
    if blockers:
        lines.extend(["## Blockers", ""])
        for blocker in blockers:
            lines.append(f"- {blocker}")
        lines.append("")
    lines.extend(["## Next Action", "", str(report.get("next_action") or ""), ""])
    atomic_write_text(workdir / "final_user_report.md", "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the final validator and state checks, then print a single READY or NOT READY verdict."
    )
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--md", type=Path)
    parser.add_argument("--no-state-update", action="store_true", help="Do not refresh run_state.json/resume_note.md.")
    parser.add_argument("--skip-delivery-path-check", action="store_true", help="Debug only: do not require the paper-dir final .corrected.md copy.")
    parser.add_argument("--strict-exit", action="store_true", help="Return exit code 1 for NOT READY. Default returns 0 and reports the verdict in stdout/report JSON.")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    run_state, progress, issue_ledger, scorecard = check_run_state.load_state(workdir)
    pdf = resolve_path(args.pdf or run_state.get("pdf"), "source PDF")
    md = args.md or (Path(str(run_state.get("corrected_md"))) if run_state.get("corrected_md") else None)
    if md is None or not md.exists():
        md = newest_corrected_md(workdir)
    md = resolve_path(md, "corrected Markdown")

    validator = run_validator(pdf, md, workdir)
    validator_passed = bool(validator["passed"])
    encoding_guard = run_encoding_guard(workdir, md)
    independent_audit = run_independent_audit(workdir, pdf, md)

    units = progress.get("units", [])
    if not isinstance(units, list):
        raise SystemExit("progress_ledger.json must contain a list at key 'units'.")
    progress_summary = check_run_state.unit_status_summary(units)

    if not args.no_state_update:
        run_state["validator_passed"] = validator_passed
        run_state = check_run_state.update_run_state(
            workdir,
            run_state,
            progress_summary,
            issue_ledger,
            scorecard,
            mark_validator_passed=validator_passed,
            mark_ready=True,
        )
        check_run_state.write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)

    ready, state_blockers = check_run_state.can_mark_ready(run_state, progress_summary, issue_ledger, scorecard)
    blockers = []
    if not validator_passed:
        blockers.append("validate_corrected_md.py failed")
    if not encoding_guard["passed"]:
        blockers.append("encoding_guard.py failed")
        blockers.extend(encoding_guard["blockers"])
    if not independent_audit["passed"]:
        blockers.append("final_independent_audit.py failed")
        blockers.extend(independent_audit["blockers"])
    expected_delivery_path = ""
    if not args.skip_delivery_path_check:
        delivery_blockers, expected_delivery_path = delivery_path_blockers(run_state, pdf, md, workdir)
        blockers.extend(delivery_blockers)
    blockers.extend(state_blockers)
    blockers.extend(scorecard_self_claim_blockers(scorecard, validator_passed, bool(independent_audit["passed"])))
    blockers = list(dict.fromkeys(blockers))

    verdict = (
        "READY"
        if validator_passed
        and encoding_guard["passed"]
        and independent_audit["passed"]
        and ready
        and run_state.get("delivery_status") == "ready"
        and not blockers
        else "NOT READY"
    )
    if verdict == "READY" and not args.no_state_update:
        run_state["doctor_blockers"] = []
        run_state["doctor_warnings"] = []
        run_state["doctor_snapshot_status"] = "cleared_after_ready"
        run_state["doctor_snapshot_cleared_at"] = utc_now()
        atomic_write_json(workdir / "run_state.json", run_state)
        check_run_state.write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)
    if verdict != "READY" and not args.no_state_update:
        previous_phase = str(run_state.get("current_phase") or "").strip()
        generic_phases = {"", "ready", "delivery_ready", "final_readiness", "final_readiness_repair", "validation"}
        repair_phase = "final_readiness_repair" if previous_phase in generic_phases else previous_phase
        run_state["delivery_status"] = "not_ready"
        run_state["current_phase"] = repair_phase
        check_run_state.refresh_run_state_metadata(run_state, repair_phase)
        run_state["next_action"] = "Resolve blockers in final_readiness_report.json, then rerun final_readiness_check.py."
        run_state["next_command"] = check_run_state.script_command(
            "final_readiness_repair",
            "scripts/final_readiness_check.py",
            workdir,
            pdf=pdf,
            md=md,
        )
        atomic_write_json(workdir / "run_state.json", run_state)
        check_run_state.write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)
    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "verdict": verdict,
        "workdir": str(workdir),
        "pdf": str(pdf),
        "md": str(md),
        "expected_delivery_path": expected_delivery_path,
        "validator": validator,
        "encoding_guard": encoding_guard,
        "independent_audit": independent_audit,
        "encoding_guard_passed": encoding_guard["passed"],
        "independent_audit_passed": independent_audit["passed"],
        "delivery_status": run_state.get("delivery_status"),
        "validator_passed": run_state.get("validator_passed"),
        "score": scorecard.get("score"),
        "unit_counts": progress_summary["counts"],
        "open_units": len(progress_summary["open_units"]),
        "blocked_units": len(progress_summary["blocked_units"]),
        "unresolved_p0_p1": len(check_run_state.unresolved_p0_p1(issue_ledger)),
        "blockers": blockers,
        "next_action": run_state.get("next_action"),
    }
    atomic_write_json(workdir / "final_readiness_report.json", report)
    write_final_user_report(workdir, report)

    print(verdict)
    if blockers:
        print("Blockers:")
        for blocker in blockers:
            print(f"- {blocker}")
    print(f"Report: {workdir / 'final_readiness_report.json'}")
    print(f"User report: {workdir / 'final_user_report.md'}")
    if verdict != "READY":
        print(f"Next action: {run_state.get('next_action')}")
        return 1 if args.strict_exit else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
