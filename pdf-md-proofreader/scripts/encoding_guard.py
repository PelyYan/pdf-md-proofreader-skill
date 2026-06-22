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
MOJIBAKE_PATTERNS = [
    r"\ufffd",
    r"\u951f\u65a4\u62f7",  # classic replacement mojibake
    r"(?:\u951b|\u6d93|\u93c2|\u7f01|\u9428|\u953b|\u95ab|\u9358|\u9518|\u93c8|\u95c6){2,}",
    r"(?:\u6fb6\u682d\u5134|\u95c7\u20ac\u59f9|\u6d7c\u4f77\u7b1f|\u9354\u3125\u59cf|\u752f\u509a\u6e80|\u7487\u4f79\u5d41|\u9365\u6212\u7b02|\u6d93\u6c2c|\u942e\u65c2\u2512)",
]
STATE_JSON_NAMES = {
    "run_state.json",
    "progress_ledger.json",
    "review_ledgers.json",
    "issue_ledger.json",
    "scorecard.json",
    "final_readiness_report.json",
    "ledger_normalization_report.json",
    "task_doctor_report.json",
    "validation_round_report.json",
}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_utf8(path: Path) -> tuple[str | None, str | None]:
    try:
        return path.read_text(encoding="utf-8-sig"), None
    except UnicodeDecodeError as exc:
        return None, f"cannot decode as UTF-8: {exc}"
    except OSError as exc:
        return None, f"cannot read file: {exc}"


def mojibake_hits(text: str) -> list[str]:
    hits: list[str] = []
    for pattern in MOJIBAKE_PATTERNS:
        if re.search(pattern, text):
            hits.append(pattern)
    return hits


def scan_file(path: Path, *, parse_json: bool) -> dict[str, Any]:
    text, error = read_utf8(path)
    result: dict[str, Any] = {
        "path": str(path),
        "utf8_ok": error is None,
        "json_ok": None,
        "contains_replacement_char": False,
        "mojibake_patterns": [],
        "error": error or "",
    }
    if text is None:
        return result
    result["contains_replacement_char"] = "\ufffd" in text
    result["mojibake_patterns"] = mojibake_hits(text)
    if parse_json:
        try:
            json.loads(text)
            result["json_ok"] = True
        except json.JSONDecodeError as exc:
            result["json_ok"] = False
            result["error"] = f"invalid JSON: {exc}"
    return result


def collect_files(workdir: Path, extra_files: list[Path]) -> list[tuple[Path, bool]]:
    files: list[tuple[Path, bool]] = []
    for name in sorted(STATE_JSON_NAMES):
        path = workdir / name
        if path.exists():
            files.append((path, True))
    for pattern in ["*.corrected.md", "source.corrected.md", "resume_note.md", "status_report.md"]:
        for path in sorted(workdir.glob(pattern)):
            if path.is_file():
                files.append((path, False))
    for path in extra_files:
        if path.exists():
            files.append((path, path.suffix.lower() == ".json"))
    parent = workdir.resolve()
    for _depth in range(5):
        pointer = parent / ".pdf-md-proofreader-last-run.json"
        if pointer.exists():
            files.append((pointer, True))
        if parent.parent == parent:
            break
        parent = parent.parent
    unique: dict[str, tuple[Path, bool]] = {}
    for path, parse_json in files:
        unique[str(path.resolve())] = (path, parse_json)
    return list(unique.values())


def update_run_state_for_failure(workdir: Path, blockers: list[str], extra_files: list[Path]) -> None:
    run_state_path = workdir / "run_state.json"
    if not run_state_path.exists():
        return
    text, error = read_utf8(run_state_path)
    if text is None or error:
        return
    try:
        run_state = json.loads(text)
    except json.JSONDecodeError:
        return
    run_state["delivery_status"] = "not_ready"
    run_state["current_phase"] = "encoding_recovery"
    check_run_state.refresh_run_state_metadata(run_state, "encoding_recovery")
    run_state["next_action"] = "Resolve encoding_guard.py blockers before editing or validating the Markdown."
    next_command = check_run_state.script_command("encoding_recovery", "scripts/encoding_guard.py", workdir)
    for path in extra_files:
        next_command.setdefault("files", []).append(str(path))
        next_command["args"].extend(["--file", str(path)])
    run_state["next_command"] = next_command
    run_state["encoding_blockers"] = blockers
    run_state["last_checkpoint_at"] = utc_now()
    atomic_write_json(run_state_path, run_state)
    check_run_state.refresh_resume_note_if_possible(workdir)


def write_summary(path: Path, report: dict[str, Any]) -> None:
    lines = [
        "# Encoding Guard Summary",
        "",
        f"- Verdict: `{report['verdict']}`",
        f"- Workdir: `{report['workdir']}`",
        f"- Files checked: `{len(report['files'])}`",
        f"- Blockers: `{len(report['blockers'])}`",
        "",
    ]
    if report["blockers"]:
        lines.extend(["## Blockers", ""])
        for blocker in report["blockers"]:
            lines.append(f"- {blocker}")
        lines.append("")
    lines.extend(
        [
            "## Rule",
            "",
            "Terminal mojibake alone is not a blocker. A file that cannot be read as UTF-8, contains replacement characters, or contains typical mojibake patterns is a blocker.",
        ]
    )
    atomic_write_text(path, "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check workdir state files for UTF-8 and mojibake damage.")
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--file", action="append", type=Path, default=[], help="Extra file to check. May be repeated.")
    parser.add_argument("--no-state-update", action="store_true")
    parser.add_argument("--strict-exit", action="store_true")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    files = collect_files(workdir, args.file)
    results = [scan_file(path, parse_json=parse_json) for path, parse_json in files]
    blockers: list[str] = []
    for result in results:
        path = result["path"]
        if not result["utf8_ok"]:
            blockers.append(f"{path}: {result['error']}")
        if result["json_ok"] is False:
            blockers.append(f"{path}: {result['error']}")
        if result["contains_replacement_char"]:
            blockers.append(f"{path}: contains Unicode replacement character U+FFFD.")
        patterns = result["mojibake_patterns"]
        if patterns:
            blockers.append(f"{path}: matches mojibake pattern(s) {patterns}.")

    report = {
        "version": REPORT_VERSION,
        "generated_at": utc_now(),
        "workdir": str(workdir),
        "verdict": "PASS" if not blockers else "FAIL",
        "blockers": blockers,
        "files": results,
    }
    atomic_write_json(workdir / "encoding_guard_report.json", report)
    write_summary(workdir / "encoding_guard_summary.md", report)
    if blockers and not args.no_state_update:
        update_run_state_for_failure(workdir, blockers, args.file)

    print(report["verdict"])
    if blockers:
        print("Blockers:")
        for blocker in blockers:
            print(f"- {blocker}")
    print(f"Report: {workdir / 'encoding_guard_report.json'}")
    return 1 if blockers and args.strict_exit else 0


if __name__ == "__main__":
    raise SystemExit(main())
