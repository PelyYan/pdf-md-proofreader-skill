# PDF-Grounded Markdown Proofreading Checklist

## Table of Contents

- [Evidence Hierarchy](#evidence-hierarchy)
- [Body Text](#body-text)
- [Formulas](#formulas)
- [Tables](#tables)
- [Figures](#figures)
- [Footnotes And Endnotes](#footnotes-and-endnotes)
- [References](#references)
- [English Abstract Or Summary](#english-abstract-or-summary)
- [Stop Conditions](#stop-conditions)
- [Multi-Agent Review Checklist](#multi-agent-review-checklist)

Use this checklist when the task requires high-accuracy correction of a Markdown paper against its source PDF.

## Evidence Hierarchy

1. Source PDF page image is authoritative.
2. PDF text extraction is a convenience layer for body text, not a final authority for formulas or complex tables.
3. The marker-generated Markdown is a draft.
4. Language-model inference is never authority for a number, formula, citation, or quote.
5. Subagent reports are leads, not final truth; the main agent must verify them against the PDF before editing.

## Body Text

- Title, subtitle, authors, affiliations, acknowledgments, funding notes, abstract, keywords, JEL codes, classification codes, DOI, and article metadata are present when in the PDF.
- Section headings match the PDF hierarchy in reading order.
- Paragraph text matches the PDF content. Remove line-break artifacts and page header/footer noise.
- Citation years, author names, quoted policy text, dates, sample ranges, variable names, and dataset names are exact.
- Chinese papers: check OCR confusions among `一/二/三`, `年/月`, punctuation near citations, names, and full-width symbols.
- English papers: repair hyphenated line breaks, ligature artifacts, apostrophes, accents, author initials, and high-risk OCR confusions such as independent `AI` becoming `Al` or `A1`.
- Two-column papers: verify each affected page with `reading_order_ledger`; never rely on whole-page extraction alone.
- Single-column papers still need a linear assembly check when page-bottom footnotes, formulas, tables, or figures interrupt body text.
- If the PDF image itself has odd missing references such as `Figure )`, `Table.`, or `Appendix Tables -`, preserve only after recording a verified `source_anomaly_ledger` entry.

## Formulas

- Every displayed formula in the PDF appears in the corrected MD.
- Equation numbers from the PDF are preserved.
- Formula references in text match the equation numbers.
- Fractions, roots, integrals, sums, products, limits, cases, vectors, matrices, and braces match the PDF.
- Subscripts/superscripts are checked recursively, including nested terms.
- Greek letters and operators are correct: `\sigma`, `\theta`, `\varphi`, `\eta`, `\xi`, `\Delta`, `\operatorname{ln}`, `\max`, `\min`, `\Pr`, `\mathbb{E}`.
- Formula explanation paragraphs match the symbols in the formula. Check fixed effects and OCR confusions such as `\nu_i` becoming `$V_i$`.
- `formula_ledger` records explanation evidence with `explanation_verified`, `explanation_md_line_range`, `explanation_pdf_page`, and `explanation_visual_checked_by_main_agent`, or `explanation_not_applicable: true` with a reason.
- Do not replace a complex PDF equation with a simplified equivalent unless the PDF itself uses that simplification.

## Tables

For every table, verify:

- Table number and caption.
- Column count, row count, and reading order.
- Header rows, spanner headers, panel labels, dependent-variable labels, and units.
- Row labels, variable names, interactions, lag/lead indicators, group labels, and mathematical notation.
- Every numeric value, sign, decimal place, parenthesized standard error, bracketed statistic, significance star, percentage sign, and blank cell.
- Notes below the table, including clustering, fixed effects, sample restrictions, significance definitions, data sources, and abbreviations.
- If the PDF table has a note/source line, the table ledger has `pdf_note_present`, `pdf_note_snippet`, `md_note_line_range`, and `notes_verified` evidence.
- Significance-star definitions match the PDF exactly; flag malformed sequences such as a missing `***` entry.
- Continuation tables are merged or labeled in a way that preserves the PDF's structure.
- Each table ledger entry binds the same table number/title to its final Markdown line range and its cited PDF page image.

Preferred table representations:

- Pipe table: simple rectangular tables.
- Pipe table: only when the separator row is the second row.
- HTML table: tables requiring multiple header rows, `rowspan`, `colspan`, panel sections, or faithful spanner headers.
- Fenced plain text: last resort for visually exact alignment, only when formulas in the table do not need rendering.

Never deliver a pipe table where the separator row appears after multiple header rows. Convert complex regression tables to HTML. See `table-format-standards.md`.

## Figures

- Delete Markdown image links.
- Preserve figure number, title, caption, notes, source, and body references.
- Do not fabricate a figure replacement.
- After deleting image links, inspect figure captions and notes for repeated list tails, duplicated numbering fragments, and truncated OCR text.
- Every figure caption or note issue must be recorded in `figure_ledger` or `issue_ledger` before delivery.

## Footnotes And Endnotes

- Footnote markers occur at the correct text location.
- Footnote text is complete and associated with the right marker.
- Every final Footnotes/Notes definition has a body marker, every body marker has a final definition, and numeric footnote sequences have no unexplained gaps.
- Default body footnotes to a `## Footnotes` or `## Notes` section before References.
- Preserve author contact, funding, and acknowledgments.
- Do not merge page-bottom footnote text into the body paragraph.
- Do not drop body markers when moving note text.
- Do not leave a body marker as a standalone line, and do not repeat the same body marker unless the PDF does and `footnote_ledger` documents `allow_multiple_body_markers: true`.
- Do not let footnote markers attach to variables or formulas, for example `$^nX_{ij}$`.
- For two-column pages, check whether a footnote belongs to the left column, right column, or a sentence that continues on the next page.
- Every substantive footnote must have `marker_verified`, `text_verified`, `visual_checked_by_main_agent`, and `verification_status: "verified"` in `footnote_ledger`.
- Every substantive footnote must also have a specific `pdf_page` and an existing rendered page image path; `null`, blank, `various`, and `unknown` are not valid evidence.

## References

- Include all reference entries from the PDF.
- Verify author order, year, title, journal/book, volume, issue, pages, publisher, DOI/URL.
- For Chinese references, preserve Chinese names and journal titles accurately.
- For English references, check capitalization, accents, initials, hyphenated names, and page ranges.

## English Abstract Or Summary

- Verify every sentence against the PDF.
- Repair line-wrap hyphenation without changing wording.
- Reject any English word split by a figure, table, caption, note, or page break; the final Markdown must not leave fragments such as `word-` and a later lowercase continuation.
- Preserve technical terms, abbreviations, and keywords.
- Check all numbers, years, and named theories/datasets.

## Stop Conditions

Stop and inspect the rendered PDF page when:

- A table cell differs between extraction methods.
- A formula has nested superscripts/subscripts.
- A value is missing or shifted in a row.
- A word affects the claim, mechanism, result, or conclusion.
- The PDF has no text layer.
- The Markdown contains mojibake, replacement characters, unknown placeholders, or broken math.

If inspection still cannot resolve the issue, report the exact page and item to the user.

## Multi-Agent Review Checklist

- Subagents have non-overlapping scopes.
- Subagents report issues only and do not edit the final Markdown.
- Every subagent issue is copied into `issue_ledger.json`.
- Every P0/P1 issue is rechecked by the main agent against the rendered PDF.
- Every formula/table/footnote/reading-order issue is rechecked by the main agent regardless of severity.
- Accepted issues are applied once in the canonical corrected Markdown.
- Rejected issues include a reason in the issue ledger.
- `review_ledgers.json` has verified formula, table, footnote, and required reading-order entries.
- Formula ledgers include explicit formula-explanation evidence, and body footnote ledgers have no undocumented duplicate markers or stale line-number evidence.
- `source_anomaly_ledger` documents any suspicious source-PDF wording preserved in the final MD.
- `scorecard.json` records category scores and hard gates; category awarded points must sum to the score.
- `encoding_guard.py` has no file-level blockers; terminal display mojibake alone is not a blocker, but real U+FFFD, unparseable JSON, or mojibake inside files must be fixed.
- If validation failed in repair rounds, `validation_round_report.json` was used as the repair list and `status_report.md` was generated before continuing after two no-progress rounds.
- Final score is at least 98/100 with all required hard gates passed: `formula_gate`, `formula_explanation_gate`, `table_gate`, `table_evidence_gate`, `footnote_gate`, `footnote_endnote_gate`, `reading_order_gate` or documented not-applicable status, `linear_assembly_gate`, `latex_artifact_gate`, `figure_caption_sequence_gate`, `formula_residual_gate`, `reference_entry_gate`, `independent_audit_gate`, `issue_gate`, and `validator_gate`.
- `final_readiness_check.py` has printed `READY`, and `final_readiness_report.json` records `verdict: "READY"`.
- `final_independent_audit_report.json` records `verdict: "PASS"`.
- The paper-directory `<paper-stem>.corrected.md` exists and matches the Markdown validated by `final_readiness_check.py`.
