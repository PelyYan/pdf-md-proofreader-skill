# Footnotes And Linear Assembly

Use this reference for any paper with page-bottom footnotes, title-page author notes, table notes, formulas near footnotes, or body text interrupted by figures/tables. This applies to single-column papers as well as two-column papers.

## Table of Contents

- [Default Footnote Policy](#default-footnote-policy)
- [Footnote Ledger Requirements](#footnote-ledger-requirements)
- [Linear Assembly Check](#linear-assembly-check)
- [Linear Assembly Gate](#linear-assembly-gate)
- [Formula Explanation Check](#formula-explanation-check)
- [Failure Patterns](#failure-patterns)

## Default Footnote Policy

Default to endnotes for body footnotes:

- Keep the body marker at the PDF location, using `<sup>n</sup>` or `[^n]`.
- Move the footnote text to a `## Footnotes`, `## Notes`, or equivalent section immediately before References.
- Order notes by first appearance in the body, not by PDF page.
- Ensure every final note definition has a matching body marker and every body marker has a final note definition. Numeric body footnotes should not skip numbers unless a PDF-backed exception is recorded.
- Keep table notes under their tables; they are not body footnotes.
- Keep title-page author affiliations, corresponding-author notes, article history, DOI, and email notes near the front matter when that is clearer. Do not mix them with numbered body footnotes unless the PDF does.
- When a title-page or page-bottom note is moved to Footnotes/Notes, remove the full note text from the body/front matter and leave only the appropriate marker or concise front-matter metadata. The same long note text must not appear twice.

Do not leave page-bottom footnote text inside body paragraphs, between formulas, or between a paragraph and the table/figure it introduces.

## Footnote Ledger Requirements

For every body footnote entry, record:

- `marker` and `body_marker_md_line`.
- `pdf_page` for the body marker.
- `pdf_footnote_page` and `pdf_footnote_location` such as `footer`, `title_page`, `table_note`, or `unknown`.
- `pdf_page_image`.
- `final_marker_text`.
- `final_note_section` and `final_note_md_line` or a precise `footnote_text_location`.
- `moved_to_endnotes: true` unless the note is a title-page note or table note.
- `allow_multiple_body_markers: true` and `body_marker_md_lines` only when the PDF visibly cites the same body note marker multiple times.
- `marker_verified`, `text_verified`, `visual_checked_by_main_agent`, and `verification_status: "verified"`.

If the final note location is blank, the footnote hard gate fails.

Line evidence must be self-consistent: every cited body marker line must contain the same marker, and `final_note_md_line` must be inside the final Footnotes/Notes section before References and start with the same marker. Do not mark a footnote verified when the line number still points to an old body paragraph or a reference entry.

The ledger must cover the final Markdown, not only the entries that survived earlier processing. If the final Markdown has more note definitions or body markers than `footnote_ledger` covers, if the Footnotes/Notes section has orphan definitions, if body markers lack definitions, or if a numeric sequence has unexplained gaps, the footnote hard gate fails.

## Linear Assembly Check

Perform a linear assembly check whenever a page contains any of these:

- Page-bottom footnotes or title-page notes.
- A formula followed by explanatory text.
- A table or figure inserted between body paragraphs.
- A table continuing across pages.
- Two-column or mixed-column text.

For each such page, verify:

- Body text follows the visual PDF order.
- Formulas stay at the correct paragraph location.
- Tables and captions stay with the correct surrounding text.
- Footnote markers remain in the body and footnote text moves to the final Footnotes/Notes section.
- No body footnote marker is left as a standalone line. Attach it to the sentence where the PDF marker appears or remove it if it is a duplicate.
- No line-break hyphenated English word is split across an inserted figure, table, caption, note, or page break; merge the word and place the intervening object at the visually correct PDF location.
- Page headers, running titles, page numbers, and journal furniture are removed unless they are article content.
- Title-page notes, acknowledgments, correspondence/email notes, publication footers, copyright/permissions lines, and download/source lines are either placed in the correct note/front-matter location or removed as page furniture; they must not interrupt the first body paragraphs.

Do not use a whole-page text extraction as final text when it places footnotes before the paragraph continues or inserts table text in the wrong place.

## Linear Assembly Gate

Set `linear_assembly_gate: true` only after every page that meets the linear-assembly trigger above has been visually checked against rendered PDF images.

The evidence should be recorded in `reading_order_ledger`, `source_anomaly_ledger`, issue entries, or progress units and must state:

- The affected PDF page or page range.
- The rendered page image used.
- What was checked: footnotes, formulas, tables, figures, title-page notes, page breaks, or body paragraph order.
- Whether the final Markdown body order was changed or confirmed.

If no page needs this check, record the reason in review notes before setting the gate.

## Formula Explanation Check

For each displayed formula, especially regression or variable-definition formulas:

- Verify the formula itself against the PDF page image.
- Verify the following explanation paragraph against the PDF page image.
- Check that every dependent variable, treatment variable, control vector, fixed effect, and error term mentioned in the formula is explained.
- Check that symbols match the PDF exactly enough for meaning.

Common OCR substitutions to reject:

- Greek nu `\nu_i`, `\nu_c`, `\nu_t` converted to Latin-looking placeholders such as `$V_i$` or `$V_t$`.
- Greek mu `\mu` converted to `u`.
- Greek lambda `\lambda` converted to `l`.
- Greek gamma `\gamma` converted to `y`.
- Footnote marker converted into a superscript on a variable, such as `$^nX_{ij}$`.

For fixed-effect formulas, the explanation paragraph must cover each fixed-effect dimension. For example, a formula with `\nu_i + \nu_c + \nu_t` must clearly explain the relevant entity, group, and time fixed effects.

Set formula explanation evidence explicitly in `formula_ledger`: `explanation_verified`, `explanation_md_line_range`, `explanation_pdf_page`, and `explanation_visual_checked_by_main_agent`. If the PDF has no explanation paragraph for a displayed formula, set `explanation_not_applicable: true` and give a short reason.

## Failure Patterns

Treat these as P0/P1 issues:

- `<sup>n</sup> Footnote text...` appears in the middle of a body section instead of the Footnotes/Notes section.
- The same long footnote text appears once in the body/front matter and again in the final Footnotes/Notes section.
- Journal page footers, copyright/permissions lines, download/source lines, or publication metadata remain as ordinary article text.
- A line contains only `<sup>n</sup>` or `[^n]` in the body.
- The same numbered body footnote marker appears twice without `allow_multiple_body_markers: true` evidence.
- A paragraph ends with `Secondly,` and the next block is footnote text or a footnote formula.
- A variable appears as `$^nX_{ij}$`, `^nGDP`, or a similar footnote-number-plus-variable artifact.
- A table ledger entry for `Table N` points to a PDF page that does not contain Table N.
- A table ledger entry cites a Markdown line range near a different table while its caption says Table N.
- A formula contains multiple fixed-effect terms such as `\nu_i + \eta_g + \lambda_t`, but the following explanation omits a fixed-effect dimension or uses visually similar Latin letters instead of the original Greek notation.
