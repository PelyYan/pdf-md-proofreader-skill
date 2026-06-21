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
from _atomic_io import atomic_write_json


VALID_STATUSES = {"pending", "in_progress", "verified", "not_applicable", "blocked"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def parse_bool(value: str) -> bool:
    lowered = value.strip().lower()
    if lowered in {"1", "true", "yes", "y"}:
        return True
    if lowered in {"0", "false", "no", "n"}:
        return False
    raise argparse.ArgumentTypeError("Expected true/false.")


def merge_unique(existing: list[Any], new_items: list[Any]) -> list[Any]:
    result: list[Any] = []
    for item in [*existing, *new_items]:
        if item in ("", None):
            continue
        if item not in result:
            result.append(item)
    return result


def update_unit(args: argparse.Namespace) -> dict[str, Any]:
    progress_path = args.workdir / "progress_ledger.json"
    if not progress_path.exists():
        raise SystemExit(f"Missing progress ledger: {progress_path}")

    progress = read_json(progress_path)
    check_run_state.require_state_version(progress, "progress_ledger.json")
    units = progress.get("units")
    if not isinstance(units, list):
        raise SystemExit("progress_ledger.json must contain a list at key 'units'.")

    target = None
    for unit in units:
        if str(unit.get("unit_id")) == args.unit:
            target = unit
            break
    if target is None:
        raise SystemExit(f"Unit not found: {args.unit}")

    if args.status == "blocked":
        if not args.blocked_reason:
            raise SystemExit("--blocked-reason is required when --status blocked.")
        if not args.reported_to_user:
            raise SystemExit("--reported-to-user is required when --status blocked.")

    target["status"] = args.status
    target["updated_at"] = utc_now()

    if args.evidence:
        existing = target.get("evidence") if isinstance(target.get("evidence"), list) else []
        target["evidence"] = merge_unique([] if args.replace_evidence else existing, args.evidence)

    if args.pdf_page:
        existing_pages = target.get("pdf_pages") if isinstance(target.get("pdf_pages"), list) else []
        target["pdf_pages"] = merge_unique([] if args.replace_pdf_pages else existing_pages, args.pdf_page)

    if args.md_range:
        target["md_range"] = args.md_range

    if args.changed_final_md is not None:
        target["changed_final_md"] = args.changed_final_md

    if args.blocked_reason is not None:
        target["blocked_reason"] = args.blocked_reason
    elif args.status in {"verified", "not_applicable"}:
        target["blocked_reason"] = ""

    if args.reported_to_user:
        target["reported_to_user"] = True
    elif args.status in {"verified", "not_applicable"}:
        target["reported_to_user"] = False

    if args.notes is not None:
        target["notes"] = args.notes

    atomic_write_json(progress_path, progress)
    return target


def refresh_state(workdir: Path) -> None:
    run_state, progress, issue_ledger, scorecard = check_run_state.load_state(workdir)
    units = progress.get("units", [])
    if not isinstance(units, list):
        raise SystemExit("progress_ledger.json must contain a list at key 'units'.")
    progress_summary = check_run_state.unit_status_summary(units)
    run_state = check_run_state.update_run_state(workdir, run_state, progress_summary, issue_ledger, scorecard)
    check_run_state.write_resume_note(workdir, run_state, progress_summary, issue_ledger, scorecard)
    check_run_state.print_summary(workdir, run_state, progress_summary, issue_ledger, scorecard)


def main() -> int:
    parser = argparse.ArgumentParser(description="Update one atomic progress unit and refresh resumable run state.")
    parser.add_argument("--workdir", required=True, type=Path)
    parser.add_argument("--unit", required=True, help="Unit id from progress_ledger.json.")
    parser.add_argument("--status", required=True, choices=sorted(VALID_STATUSES))
    parser.add_argument("--evidence", action="append", default=[], help="Evidence path to append. May be repeated.")
    parser.add_argument("--replace-evidence", action="store_true")
    parser.add_argument("--pdf-page", action="append", type=int, default=[], help="PDF page number to append. May be repeated.")
    parser.add_argument("--replace-pdf-pages", action="store_true")
    parser.add_argument("--md-range", nargs=2, type=int, metavar=("START", "END"))
    parser.add_argument("--changed-final-md", type=parse_bool)
    parser.add_argument("--blocked-reason")
    parser.add_argument("--reported-to-user", action="store_true")
    parser.add_argument("--notes")
    args = parser.parse_args()

    args.workdir = args.workdir.resolve()
    unit = update_unit(args)
    print(f"Updated {unit.get('unit_id')} -> {unit.get('status')}")
    refresh_state(args.workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
