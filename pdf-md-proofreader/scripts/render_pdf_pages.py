from __future__ import annotations

import argparse
import re
from pathlib import Path


def require_module(name: str):
    try:
        return __import__(name)
    except ImportError as exc:
        raise SystemExit(
            f"Missing installed package: {name}. Do not install automatically; ask the user first."
        ) from exc


def parse_pages(spec: str, page_count: int) -> list[int]:
    if spec.lower() in {"all", "*"}:
        return list(range(1, page_count + 1))
    pages: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        range_match = re.fullmatch(r"(\d+)\s*[-\u2013\u2014\u2212~\uff5e]\s*(\d+)", part)
        if range_match:
            start_s, end_s = range_match.groups()
            start, end = int(start_s), int(end_s)
            if start > end:
                raise SystemExit(f"Invalid page range {part!r}: start is greater than end.")
            pages.update(range(start, end + 1))
        else:
            try:
                pages.add(int(part))
            except ValueError as exc:
                raise SystemExit(
                    f"Invalid --pages item {part!r}. Use examples like 'all', '1', '1-3', or '1,4,7-9'."
                ) from exc
    bad = [p for p in pages if p < 1 or p > page_count]
    if bad:
        raise SystemExit(f"Page numbers out of range 1..{page_count}: {bad}")
    return sorted(pages)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render PDF pages to PNG for visual proofreading.")
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--pages", default="all", help="Examples: all, 1, 1-3, 1,4,7-9")
    parser.add_argument("--dpi", default=220, type=int)
    args = parser.parse_args()

    fitz = require_module("fitz")
    args.out.mkdir(parents=True, exist_ok=True)
    zoom = args.dpi / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    rendered = []
    with fitz.open(args.pdf) as doc:
        for page_no in parse_pages(args.pages, doc.page_count):
            page = doc[page_no - 1]
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            out_path = args.out / f"page_{page_no:04d}.png"
            pix.save(out_path)
            rendered.append(out_path)
    for path in rendered:
        print(path)


if __name__ == "__main__":
    main()
