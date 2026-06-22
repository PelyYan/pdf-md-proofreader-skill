from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _atomic_io import atomic_write_json, atomic_write_text


def require_module(name: str):
    try:
        return __import__(name)
    except ImportError as exc:
        raise SystemExit(
            f"Missing installed package: {name}. Do not install automatically; ask the user first."
        ) from exc


def cell_text(value: object) -> str:
    if value is None:
        return ""
    return str(value).replace("\n", " ").strip()


def markdown_cell_text(value: object) -> str:
    return cell_text(value).replace("|", r"\|")


def markdown_table(rows: list[list[object]]) -> str:
    clean = [[markdown_cell_text(cell) for cell in row] for row in rows]
    width = max((len(row) for row in clean), default=0)
    clean = [row + [""] * (width - len(row)) for row in clean]
    if not clean or width == 0:
        return ""
    lines = []
    lines.append("| " + " | ".join(clean[0]) + " |")
    lines.append("| " + " | ".join(["---"] * width) + " |")
    for row in clean[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract PDF tables as helper evidence. Do not treat output as authoritative."
    )
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    pdfplumber = require_module("pdfplumber")
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = []
    with pdfplumber.open(args.pdf) as pdf:
        for page_no, page in enumerate(pdf.pages, 1):
            try:
                tables = page.extract_tables()
            except Exception as exc:
                manifest.append({"page": page_no, "error": str(exc)})
                continue
            for table_no, table in enumerate(tables, 1):
                stem = f"page_{page_no:04d}_table_{table_no:02d}"
                csv_path = args.out / f"{stem}.csv"
                md_path = args.out / f"{stem}.md"
                with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
                    writer = csv.writer(f)
                    for row in table:
                        writer.writerow([cell_text(cell) for cell in row])
                atomic_write_text(md_path, markdown_table(table) + "\n")
                manifest.append(
                    {
                        "page": page_no,
                        "table": table_no,
                        "rows": len(table),
                        "columns": max((len(row) for row in table), default=0),
                        "csv": str(csv_path),
                        "markdown": str(md_path),
                    }
                )

    manifest_path = args.out / "tables_manifest.json"
    atomic_write_json(manifest_path, manifest)
    print(f"Wrote {manifest_path}")


if __name__ == "__main__":
    main()
