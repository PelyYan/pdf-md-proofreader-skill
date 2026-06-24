# Final Independent Audit

## Table Of Contents

- [Purpose](#purpose)
- [What It Checks](#what-it-checks)
- [How To Use It](#how-to-use-it)
- [Repair Rules](#repair-rules)
- [Hard Gates](#hard-gates)
- [Gate Mapping](#gate-mapping)

## Purpose

Use the final independent audit as a last PDF-grounded check that does not trust ledger pass/fail claims or scorecard self-reporting. It exists to catch obvious final-output defects that can survive a green ledger, such as conversion residue, missing figure labels, broken references, and duplicated formula fragments.

## What It Checks

The script `scripts/final_independent_audit.py` reads the source PDF text, the final corrected Markdown, and the workdir. It writes `final_independent_audit_report.json`.

It blocks delivery when it finds:

- HTML comments or agent/editorial scaffolding left in the deliverable, such as `<!-- ... -->`, `PDF text-layer artifact`, `glued footnote`, `agent note`, `TODO`, or `FIXME`.
- LaTeX or marker artifacts in final Markdown, including `\begin{tabular}`, `\end{tabular}`, `\multicolumn`, `\multirow`, math-wrapped reference text, and truncated OCR/list tails.
- Repeated equation labels within a small local formula window, which usually means a half-converted formula was left beside the corrected formula.
- Missing quantitative body claims: percentage, percentage-point, or currency claims present in PDF text but absent from the corrected Markdown, after skipping URL/DOI-like lines.
- Regression formulas whose numeric `\beta` subscripts skip an internal coefficient number, which may indicate a dropped term.
- High-risk formula subscript tokens that appear in Markdown but not in extracted PDF text, especially repeated self-subscripts such as `\alpha_{ii}`.
- Figure labels present in the PDF text but missing from final Markdown.
- Figure labels kept without nearby title/caption text.
- Long footnote/endnote text duplicated in both the article body and final Footnotes/Notes section.
- Footnote definitions in the final Footnotes/Notes section that have no matching body marker.
- Body footnote markers that have no matching final Footnotes/Notes definition.
- Numeric footnote sequence gaps, such as a final document containing footnotes 1-6 and 11-30 but no 7-10.
- Footnote-definition text left as a body paragraph or list item instead of being moved into the final Footnotes/Notes section.
- Footnote body markers whose local anchor words do not match the ledger-recorded PDF page for that footnote. This is reported as a warning because it depends on ledger page evidence.
- Page furniture left in body/front matter, such as download/source footers, journal page footers, copyright/permissions lines, and publication metadata.
- Reference entries containing math-style wrappers, split DOI/URL strings, duplicate orphan fragments, or continuation lines that look like detached entries.

These checks are heuristic but intentionally conservative: a hard blocker means the main agent must reopen the PDF evidence and either repair the final Markdown or document why the PDF truly contains the suspicious text.

## How To Use It

Run it directly when debugging:

```powershell
python scripts/final_independent_audit.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

For ordinary delivery, do not run it as a substitute for final readiness. Run:

```powershell
python scripts/final_readiness_check.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

`final_readiness_check.py` runs the independent audit and refuses `READY` unless the audit report says `PASS`.

## Repair Rules

- Treat `FAIL` as a repair list, not a tool crash.
- Do not change `scorecard.json` gates to true while `final_independent_audit_report.json` has blockers.
- For every blocker, inspect the PDF page image or PDF reference page before editing.
- After fixing the Markdown, rerun `scripts/reconcile_review_ledgers.py` if line ranges changed, then rerun `scripts/run_validation_round.py` or `scripts/final_readiness_check.py`.
- If the PDF itself contains an odd string that triggers the audit, preserve it only after visual verification and record it in `source_anomaly_ledger`.

## Hard Gates

Before delivery, the scorecard must include and pass:

- `latex_artifact_gate`
- `figure_caption_sequence_gate`
- `formula_residual_gate`
- `reference_entry_gate`
- `independent_audit_gate`

Set these gates true only after `final_independent_audit_report.json` says `PASS` and any warnings have been reviewed.

## Gate Mapping

Use this mapping when repairing `final_independent_audit_report.json` blockers:

- `latex_artifact_gate`: pass only when there are no `latex_or_ocr_artifact` blockers.
- `independent_audit_gate`: pass only when there are no `editorial_residue` blockers.
- `independent_audit_gate`: pass only when there are no `body_claim_coverage` blockers.
- `figure_caption_sequence_gate`: pass only when there are no `figure_caption_sequence` blockers.
- `footnote_endnote_gate` and `linear_assembly_gate`: pass only when there are no `footnote_duplicate_body_text`, `footnote_orphan_definition`, `footnote_missing_definition`, `footnote_sequence_gap`, `footnote_body_definition_residue`, `footnote_definition_order`, or `front_matter_footer_residue` blockers.
- `footnote_endnote_gate`: review all `footnote_anchor_mismatch` warnings before passing.
- `formula_residual_gate`: pass only when there are no `formula_residual`, `formula_subscript_not_pdf_backed`, or `formula_coefficient_gap` blockers.
- `reference_entry_gate`: pass only when there are no `reference_entry_audit`, `reference_doi_artifact`, or `reference_duplicate_fragment` blockers.
- `independent_audit_gate`: pass only when the report-level `verdict` is `PASS`.
