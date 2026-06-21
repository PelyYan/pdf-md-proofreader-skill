# Two-Column PDF Workflow

## Table of Contents

- [Core Rule](#core-rule)
- [Safe Strategy](#safe-strategy)
- [Running The Candidate Extractor](#running-the-candidate-extractor)
- [How Candidate Ordering Works](#how-candidate-ordering-works)
- [Visual Verification Checklist](#visual-verification-checklist)
- [Rebuilding Versus Repairing](#rebuilding-versus-repairing)
- [Footnote Trap](#footnote-trap)
- [Source PDF Anomalies](#source-pdf-anomalies)
- [Prohibited Shortcuts](#prohibited-shortcuts)

Use this reference for English journal articles or any PDF with two-column body text, mixed single-column/two-column pages, cross-column figures/tables, footnotes, or references. These layouts often break marker/OCR Markdown reading order.

For single-column pages where page-bottom footnotes, formulas, tables, or figures interrupt body text, use `footnote-and-linear-assembly.md` as the primary reference. The same visual-order principle applies even when the page is not two-column.

## Core Rule

Do not fix severe two-column reading-order problems with broad regex replacements or hand-written paragraph merge rules. Those rules can create fluent text that no longer matches the PDF. Use the PDF page image as authority and rebuild affected pages/sections from verified reading order.

## Safe Strategy

1. Render the PDF pages.
2. Generate candidate reading order with `scripts/extract_reading_order.py`.
3. For each page, visually inspect the rendered page and decide whether the candidate order is correct.
4. Rebuild only the affected page/section in the canonical corrected Markdown.
5. Copy verified page status into `review_ledgers.json` under `reading_order_ledger`.
6. Keep formulas, tables, figures, footnotes, references, and captions in their own ledgers and verify them separately.

The candidate reading-order text is evidence, not final output.

## Running The Candidate Extractor

```powershell
python scripts/extract_reading_order.py --pdf "<source.pdf>" --out "<workdir>/reading-order"
```

If rendered pages are not in `<workdir>/pages`, add `--pages-dir "<rendered-pages-dir>"` so the generated ledger points to the correct images.

Outputs:

- `reading_order_manifest.json`: per-page layout classification, risks, block coordinates, and output text paths.
- `page_0001_reading_order.txt`: candidate text in page reading order.
- `reading_order_ledger_template.json`: page-level entries to merge into `review_ledgers.json` after visual verification, including the expected `rendered_page_image` path.

Optional:

```powershell
python scripts/extract_reading_order.py --pdf "<source.pdf>" --out "<workdir>/reading-order" --pages-dir "<workdir>/pages" --pages 1-5,9 --header-margin 50 --footer-margin 50
```

## How Candidate Ordering Works

The script uses PyMuPDF text blocks and coordinates:

- Remove likely header/footer blocks using configurable top/bottom margins.
- Detect likely two-column pages by block x-positions.
- Put top cross-column blocks before columns.
- Sort left column top-to-bottom, then right column top-to-bottom.
- Put bottom cross-column blocks after columns.
- Mark footnote-like and cross-column risks for visual review.

This heuristic is intentionally conservative. It is allowed to be incomplete. It is not allowed to silently become the final corrected Markdown.

## Visual Verification Checklist

For every two-column page used to rebuild text:

- Confirm page starts after header/running title noise.
- Confirm left column is read top-to-bottom before right column, unless the PDF layout clearly says otherwise.
- Confirm cross-column title, abstract, figure, or table is placed before/after the correct surrounding text.
- Confirm footnotes remain footnotes and are not inserted into body paragraphs.
- Confirm figure and table captions stay with the correct figure/table.
- Confirm formulas remain in the correct paragraph position.
- Confirm references are kept as complete entries, especially when entries cross columns or pages.

Record the page as verified in `reading_order_ledger` before using it as source for the corrected Markdown. For each verified two-column page, set:

- `requires_visual_verification: true`
- `rendered_page_image`: the rendered PDF page image that the main agent opened
- `used_for_final_assembly: true` when the final MD used the candidate order or a rebuilt page
- `visual_checked_by_main_agent: true`
- `footnotes_checked: true`
- `cross_column_objects_checked: true`
- `headers_footers_removed: true`
- `verification_status: "verified"`
- `final_md_line_range`: the final MD line range if known

If the page had no relevant content after inspection, set `verification_status: "not_applicable"` and explain why.

## Rebuilding Versus Repairing

Rebuild a page/section when:

- Whole paragraphs are out of order.
- Left and right columns are interleaved.
- Footnotes or captions are inserted into body text.
- Reference entries are split or reordered.
- A page has multiple cross-column objects.

Repair locally when:

- Only a small line-break hyphenation issue exists.
- One footnote marker or one caption is misplaced.
- The paragraph order is already correct and only formatting is noisy.

## Footnote Trap

Two-column pages often put footnotes below the left or right column, while the body sentence continues at the top of the next column or next page. Treat this as a high-risk case:

- Keep the body marker at the exact PDF location, for example `other firms.<sup>39</sup>`.
- Keep the footnote text as a separate note, not as body text.
- Add or update the matching `footnote_ledger` entry.
- If a footnote marker is missing from final MD, score is capped below delivery quality.

## Source PDF Anomalies

Some publisher PDFs visibly omit a figure/table number, for example `Figure )`, `Figure and`, or `Appendix Tables -`. Do not guess the missing number from surrounding context unless the PDF image clearly provides it elsewhere. If the final Markdown preserves the odd PDF wording, add a `source_anomaly_ledger` entry with specific PDF page, rendered page image, final MD line/excerpt, and `visual_checked_by_main_agent: true`.

## Prohibited Shortcuts

- Do not use whole-page `get_text("text")` output as final text on a two-column page without visual review.
- Do not run a broad script that "fixes all paragraph order issues" and then deliver.
- Do not let a subagent rewrite a full two-column section directly into the final Markdown.
- Do not use candidate reading order to override a formula/table ledger.
- Do not mark a two-column page verified unless the main agent opened the rendered page image.
- Do not leave footnote text inside the body paragraph because text extraction placed it there.
