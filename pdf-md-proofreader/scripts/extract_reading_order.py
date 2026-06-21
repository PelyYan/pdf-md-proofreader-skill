from __future__ import annotations

import argparse
import re
from pathlib import Path
from statistics import median
from typing import Any

from _atomic_io import atomic_write_json, atomic_write_text


def require_module(name: str):
    try:
        return __import__(name)
    except ImportError as exc:
        raise SystemExit(f"Missing installed package: {name}. Do not install automatically; ask the user first.") from exc


def join_linebreak_hyphen(match: re.Match[str]) -> str:
    left, right = match.group(1), match.group(2)
    if left.isupper() or right.isupper():
        return f"{left}-{right}"
    if left[-1].islower() and right[0].isupper():
        right = right[0].lower() + right[1:]
    return left + right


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
            pages.add(int(part))
    bad = [p for p in pages if p < 1 or p > page_count]
    if bad:
        raise SystemExit(f"Page numbers out of range 1..{page_count}: {bad}")
    return sorted(pages)


def clean_text(text: str) -> str:
    text = text.replace("\u00ad", "")
    text = re.sub(r"([A-Za-z]{2,})-\s+([A-Za-z]{2,})", join_linebreak_hyphen, text)
    return " ".join(text.split())


def page_blocks(page: Any, header_margin: float, footer_margin: float) -> list[dict[str, Any]]:
    page_rect = page.rect
    blocks = []
    for idx, item in enumerate(page.get_text("blocks")):
        x0, y0, x1, y1, text = item[:5]
        text = clean_text(str(text))
        if not text:
            continue
        region = "body"
        if y1 <= header_margin:
            region = "header"
        elif y0 >= page_rect.height - footer_margin:
            region = "footer"
        blocks.append(
            {
                "id": idx,
                "x0": round(float(x0), 2),
                "y0": round(float(y0), 2),
                "x1": round(float(x1), 2),
                "y1": round(float(y1), 2),
                "width": round(float(x1 - x0), 2),
                "height": round(float(y1 - y0), 2),
                "region": region,
                "text": text,
            }
        )
    return blocks


def detect_layout(blocks: list[dict[str, Any]], page_width: float) -> dict[str, Any]:
    body = [b for b in blocks if b["region"] == "body"]
    if len(body) < 4:
        return {"layout": "single-or-sparse", "gutter_x": page_width / 2, "confidence": "low"}

    centers = sorted((b["x0"] + b["x1"]) / 2 for b in body)
    cluster_gap = max(page_width * 0.08, 28.0)
    clusters: list[list[float]] = []
    for center in centers:
        if not clusters or center - clusters[-1][-1] > cluster_gap:
            clusters.append([center])
        else:
            clusters[-1].append(center)
    substantive_clusters = [cluster for cluster in clusters if len(cluster) >= 2]
    if len(substantive_clusters) >= 3:
        return {"layout": "multi-column-candidate", "gutter_x": page_width / 2, "confidence": "medium"}

    mid = page_width / 2
    left = [c for c in centers if c < mid]
    right = [c for c in centers if c >= mid]
    if len(left) >= 2 and len(right) >= 2:
        left_med = median(left)
        right_med = median(right)
        separation = right_med - left_med
        if separation > page_width * 0.20:
            return {"layout": "two-column-candidate", "gutter_x": mid, "confidence": "medium"}
    return {"layout": "single-column-candidate", "gutter_x": mid, "confidence": "medium"}


def order_blocks(blocks: list[dict[str, Any]], page_width: float, gutter_x: float) -> tuple[list[dict[str, Any]], list[str]]:
    body = [b for b in blocks if b["region"] == "body"]
    risks: list[str] = []
    if not body:
        return [], ["no body text blocks detected"]

    cross_width = page_width * 0.62
    top_threshold = min(b["y0"] for b in body) + 120
    bottom_threshold = max(b["y1"] for b in body) - 120

    top_cross = []
    bottom_cross = []
    left = []
    right = []
    middle_cross = []
    for block in body:
        is_cross = block["width"] >= cross_width or (block["x0"] < gutter_x < block["x1"])
        if is_cross and block["y0"] <= top_threshold:
            top_cross.append(block)
        elif is_cross and block["y1"] >= bottom_threshold:
            bottom_cross.append(block)
        elif is_cross:
            middle_cross.append(block)
        elif (block["x0"] + block["x1"]) / 2 < gutter_x:
            left.append(block)
        else:
            right.append(block)

    if middle_cross:
        risks.append("middle cross-column blocks detected; visually inspect figures/tables/formulas")
    if bottom_cross:
        risks.append("bottom cross-column blocks detected; visually inspect footnotes/captions")

    key = lambda b: (b["y0"], b["x0"])
    ordered = (
        sorted(top_cross, key=key)
        + sorted(left, key=key)
        + sorted(middle_cross, key=key)
        + sorted(right, key=key)
        + sorted(bottom_cross, key=key)
    )
    return ordered, risks


def classify_block_risks(block: dict[str, Any]) -> list[str]:
    text = block["text"]
    lowered = text.lower()
    risks = []
    if len(text) < 8:
        risks.append("very short block")
    if any(token in lowered for token in ["fig.", "figure", "table ", "note:", "notes:"]):
        risks.append("caption/table-like block")
    if re.match(r"^([0-9]{1,3}|[*])\s+", text):
        risks.append("footnote/reference-like block")
    if any(token in text for token in ["$", "\\sum", "\\frac", "="]):
        risks.append("math-like block")
    return risks


def write_page_text(out_txt: Path, page_no: int, layout: dict[str, Any], risks: list[str], ordered: list[dict[str, Any]]) -> None:
    text_lines = [
        f"[page {page_no}]",
        f"[layout] {layout['layout']} confidence={layout['confidence']}",
        f"[risks] {'; '.join(risks) if risks else 'none'}",
        "",
    ]
    for block in ordered:
        risk_text = f" [risk: {', '.join(block['risks'])}]" if block["risks"] else ""
        text_lines.append(
            f"[block {block['id']} x={block['x0']}-{block['x1']} y={block['y0']}-{block['y1']}]{risk_text}"
        )
        text_lines.append(block["text"])
        text_lines.append("")
    atomic_write_text(out_txt, "\n".join(text_lines))


def ledger_template_entry(
    page_no: int, layout: dict[str, Any], risks: list[str], out_txt: Path, pages_dir: Path
) -> dict[str, Any]:
    layout_name = str(layout.get("layout", ""))
    requires = any(token in layout_name for token in ["two-column", "multi-column", "mixed"]) or bool(risks)
    expected_rendered_page = pages_dir / f"page_{page_no:04d}.png"
    return {
        "page": page_no,
        "layout_classification": layout.get("layout"),
        "candidate_text_file": str(out_txt),
        "rendered_page_image": str(expected_rendered_page),
        "requires_visual_verification": requires,
        "used_for_final_assembly": False,
        "final_md_line_range": "",
        "visual_checked_by_main_agent": False,
        "footnotes_checked": False,
        "cross_column_objects_checked": False,
        "headers_footers_removed": False,
        "verification_status": "unverified" if requires else "not_applicable",
        "notes": "Candidate extraction only. Mark verified after opening the rendered page image and checking reading order.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate candidate reading order for visually verified PDF proofreading.")
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--pages", default="all", help="Examples: all, 1, 1-3, 1,4,7-9")
    parser.add_argument(
        "--pages-dir",
        type=Path,
        help="Directory containing rendered page_0001.png images. Defaults to <out>/../pages.",
    )
    parser.add_argument("--header-margin", type=float, default=45.0)
    parser.add_argument("--footer-margin", type=float, default=45.0)
    args = parser.parse_args()

    fitz = require_module("fitz")
    args.out.mkdir(parents=True, exist_ok=True)
    pages_dir = args.pages_dir if args.pages_dir is not None else args.out.parent / "pages"
    manifest = {
        "pdf": str(args.pdf),
        "warning": "Candidate reading order only. Visually verify each page before rebuilding Markdown.",
        "pages": [],
    }
    reading_order_ledger = []

    with fitz.open(args.pdf) as doc:
        for page_no in parse_pages(args.pages, doc.page_count):
            page = doc[page_no - 1]
            blocks = page_blocks(page, args.header_margin, args.footer_margin)
            layout = detect_layout(blocks, page.rect.width)
            ordered, risks = order_blocks(blocks, page.rect.width, layout["gutter_x"])
            for block in ordered:
                block["risks"] = classify_block_risks(block)
            if layout["layout"] == "two-column-candidate":
                risks.append("two-column candidate; visual reading-order verification required")
            elif layout["layout"] == "multi-column-candidate":
                risks.append("multi-column candidate; visual reading-order verification required")

            out_txt = args.out / f"page_{page_no:04d}_reading_order.txt"
            write_page_text(out_txt, page_no, layout, risks, ordered)
            reading_order_ledger.append(ledger_template_entry(page_no, layout, risks, out_txt, pages_dir))

            manifest["pages"].append(
                {
                    "page": page_no,
                    "page_width": round(float(page.rect.width), 2),
                    "page_height": round(float(page.rect.height), 2),
                    "layout": layout,
                    "risks": risks,
                    "requires_visual_verification": bool(reading_order_ledger[-1]["requires_visual_verification"]),
                    "body_block_count": len([b for b in blocks if b["region"] == "body"]),
                    "header_footer_block_count": len([b for b in blocks if b["region"] != "body"]),
                    "reading_order_text": str(out_txt),
                    "blocks": ordered,
                }
            )

    manifest_path = args.out / "reading_order_manifest.json"
    atomic_write_json(manifest_path, manifest)
    ledger_path = args.out / "reading_order_ledger_template.json"
    atomic_write_json(ledger_path, reading_order_ledger)
    print(f"Wrote {manifest_path}")
    print(f"Wrote {ledger_path}")
    print("Merge verified page entries into review_ledgers.json/reading_order_ledger before final validation.")


if __name__ == "__main__":
    main()
