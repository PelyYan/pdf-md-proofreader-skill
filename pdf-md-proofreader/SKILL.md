---
name: pdf-md-proofreader
description: Correct marker-generated or OCR-generated Markdown against an authoritative source PDF. Use when Codex must verify and repair a .md paper converted from a .pdf, especially for Chinese or English academic papers, formulas, regression tables, table data, footnotes, references, abstracts, and key arguments. The goal is not PDF-to-Markdown conversion; it is PDF-grounded proofreading and correction, producing a final image-free corrected Markdown file that matches the PDF as closely as possible.
---

# PDF-MD Proofreader

## Purpose

Use the source PDF as the only authority. Treat the supplied Markdown as a draft that may contain marker/OCR errors. Produce one final file named like `paper.corrected.md`, with no image links, while preserving figure captions, table captions, formulas, table data, footnotes, references, English summaries, and the article's substantive wording.

Do not re-convert the PDF and call that the answer. Use conversion/extraction tools only as evidence to correct the existing Markdown.

## Required Inputs

- Source PDF.
- Draft Markdown converted from that PDF.
- Optional user preferences about table style or target Markdown renderer.

If the PDF or Markdown path contains Chinese or spaces on Windows, resolve paths with PowerShell first and pass them through environment variables or quoted command arguments. Avoid embedding Chinese paths directly inside piped Python scripts.

Run bundled script commands from the skill root directory, the folder containing `SKILL.md`. If the shell is elsewhere, first `cd` to the skill root or prefix `scripts/...` with the resolved skill root. Keep these commands relative so the skill remains portable across Codex, Kimi, and other managed skill locations.

## Installed-Only Dependency Policy

Bundled Python scripts require Python 3.10 or newer because they use modern type-hint syntax such as `str | None` and `list[...]`.

Use only packages already installed in the active Python unless the user explicitly approves installation. Probe before use:

```powershell
python -X utf8 -c "import importlib.util as u; mods=['fitz','pdfplumber','pypdf','PIL','pandas','numpy','cv2','regex','bs4','lxml','markdown','mistune','tabulate']; [print(m, bool(u.find_spec(m))) for m in mods]"
```

Preferred tools when available:

- `fitz` / PyMuPDF: page count, text extraction, high-quality page rendering.
- `pdfplumber`: table extraction hints, word coordinates, text extraction cross-checks.
- `pypdf`: basic PDF metadata and fallback text extraction.
- `Pillow` / `cv2`: image inspection and cropping support if needed.
- `pandas`, `tabulate`: internal table comparison and Markdown table drafting.
- `bs4`, `lxml`: inspect or repair HTML tables when complex table structure needs spans.

Do not assume `camelot`, `tabula`, `rapidfuzz`, or OCR packages exist. If the PDF is scanned and no OCR package is installed, report that visual/manual transcription is required instead of guessing.

If `python` is not on `PATH`, use the runtime-specific Python runner available in the host app. Do not skip validation because the convenient command name is missing. If no Python runtime can run the scripts, perform the same checks manually and state that automated validation could not be executed.

## High-Accuracy Six-Step Workflow

Use this six-step loop as the default for long or high-stakes academic papers. It is designed for accuracy, not speed.

1. **Global audit, segmentation, and durable state.** Audit the PDF/MD pair, render PDF evidence, identify formulas/tables/figures/references, initialize durable state files, and split the paper into non-overlapping sections or page ranges before any correction work.
2. **High-risk ledger pass.** Build and verify ledgers for formulas, tables, footnotes, and any two-column reading-order pages first. These items are hard gates: displayed formulas, formula numbers, table numbers, table data, standard errors, significance stars, sample sizes, table notes, footnote markers, footnote text, and page reading order must be verified against PDF page images.
3. **Issue-only subagent detection.** When subagent tools are available and the task is large enough, dispatch subagents only to find issues in assigned scopes. Subagents must not edit the final Markdown. They report PDF page, MD excerpt, problem, suggested correction, severity, and confidence.
4. **Main-agent adjudication and unified edits.** The main agent deduplicates all reported issues, rechecks each candidate issue against the PDF, accepts or rejects it, and edits one canonical corrected Markdown file. Only the main agent modifies the final file.
5. **Global scoring and validation.** Run the validation script, recheck all ledgers, run the independent final audit, and score the corrected Markdown. Formula, table, figure, reference, and artifact hard gates must be complete before the score can pass.
6. **Repeat until quality threshold.** Run another targeted review round for any failed gate, unresolved P0/P1 issue, or score below threshold. Deliver only after the validator passes, no P0/P1 issues remain, formulas and tables are fully verified, and the score is at least 98/100.

Read `references/subagent-workflow.md` before using subagents or scoring a paper.

For long papers, resumed runs, or any run likely to survive context compaction, read `references/resumable-workflow.md` and `references/recovery-protocol.md`. Run `scripts/task_doctor.py` first after compaction, repeated validation failures, mixed footnote marker systems, stale ledgers, or unclear `next_action`.

For papers with footnotes, page-bottom notes, or body text interrupted by notes/tables, also read `references/footnote-and-linear-assembly.md`. Default to moving body footnotes into a `## Footnotes` or `## Notes` section before references.

For two-column or mixed-layout English journal articles, also read `references/two-column-workflow.md`. Do not try to repair severe reading-order errors with ad hoc paragraph rules.

Before final delivery, read `references/final-independent-audit.md`. The independent audit is a hard delivery gate and does not trust ledger self-reports.

## Workflow

### 0. Resume Bootstrap For Existing Work

For resumed, compacted, interrupted, or long-running work, treat the run as a cold-start handoff. Re-read this `SKILL.md`, then read `references/resumable-workflow.md` and `references/recovery-protocol.md` before editing.

Run:

```powershell
python scripts/task_doctor.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

Then read `<workdir>/task_doctor_summary.md` and `<workdir>/resume_note.md`. Continue only from `run_state.json` field `next_command` / `next_action`. Do not infer completion or next steps from chat history, terminal scrollback, or prior shell state.

### 1. Create A Safe Workspace

1. Create a working directory near the task, such as `work/pdf-md-proofread/<paper-stem>/`.
2. Copy or read the PDF and draft MD from their original locations, but never overwrite them.
3. The only final deliverable should be `<paper-stem>.corrected.md` unless the user asks for logs.
4. Keep audit JSON, rendered pages, extracted tables, state files, issue ledgers, scoring notes, subagent issue files, and temporary notes inside the working directory.
5. Treat `run_state.json`, `progress_ledger.json`, `review_ledgers.json`, `issue_ledger.json`, and `scorecard.json` as mandatory for high-accuracy delivery.

### 2. Run Initial Audit

Run:

```powershell
python scripts/audit_pdf_md.py --pdf "<source.pdf>" --md "<draft.md>" --out "<workdir>"
```

Use the audit to identify:

- PDF page count and text-layer quality.
- Markdown headings, formulas, tables, image links, HTML tables, and suspicious characters.
- Malformed Markdown tables, empty table blocks, inconsistent columns, broken math fences, marker artifacts, mojibake, and replacement characters.
- PDF pages where `pdfplumber` sees possible tables.
- Two-column or mixed-layout risks: journal articles with two text columns, cross-column figures/tables, footnotes, and references.

The audit is only a triage aid. It does not prove correctness.

After auditing, create a section map before correction begins. At minimum, record title/abstract, each numbered section, references, appendices, English abstract/summary, and the PDF page range for each part.

Then initialize required ledgers:

```powershell
python scripts/initialize_review_ledgers.py --pdf "<source.pdf>" --md "<draft.md>" --out "<workdir>" --paper-dir "<paper-dir>"
```

If no safe paper directory is available for the last-run pointer, omit `--paper-dir`; the script will write the pointer inside the workdir.

This creates `review_ledgers.json`, `issue_ledger.json`, `scorecard.json`, `progress_ledger.json`, `run_state.json`, a `.pdf-md-proofreader-last-run.json` pointer, and an initial `<paper-stem>.corrected.md` copied from the draft Markdown. These files are mandatory for final delivery. Do not let `formula_ledger` remain empty when the Markdown contains displayed formulas. Do not let `table_ledger` remain empty when the PDF or Markdown contains tables. Do not let `footnote_ledger` remain empty when the Markdown contains footnote markers such as `<sup>39</sup>` or `[^39]`.

Immediately refresh the resumable status note:

```powershell
python scripts/check_run_state.py --workdir "<workdir>"
```

For any continuation after compaction, script error, validation failure, or unclear next step, run the doctor before broad file discovery:

```powershell
python scripts/task_doctor.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

Use `scripts/update_progress_unit.py` instead of hand-editing `progress_ledger.json`; see `references/resumable-workflow.md` for examples and limits.

For resumed runs, legacy ledgers, or any run that started before a skill update, normalize the review ledger schema before scoring:

```powershell
python scripts/normalize_review_ledgers.py --workdir "<workdir>" --md "<paper.corrected.md>"
```

The normalizer adds missing schema fields, formula-explanation candidates, table/figure/footnote compatibility fields, and repeated footnote marker locations. It does not mark evidence as verified. Treat warnings in `ledger_normalization_report.json` as blockers until the main agent visually verifies the affected PDF pages and updates `review_ledgers.json`.

After any large Markdown structure change, rebind ledger locations before scoring:

```powershell
python scripts/reconcile_review_ledgers.py --workdir "<workdir>" --md "<paper.corrected.md>"
```

Run this after converting pipe tables to HTML, moving footnotes to the end, deleting image links, moving formula explanations, or rebuilding body sections. It updates line ranges and candidate evidence only; it does not replace visual verification.

`review_ledgers.json` also contains:

- `footnote_ledger`: every footnote marker and note text must be visually verified.
- `reading_order_ledger`: two-column or mixed-layout pages must be marked verified after visual inspection.
- `source_anomaly_ledger`: record suspicious final text that is actually present in the PDF, such as a visibly missing figure/table number.

If the PDF is two-column or the Markdown shows paragraph-order problems, generate candidate page reading order before correcting body text:

```powershell
python scripts/extract_reading_order.py --pdf "<source.pdf>" --out "<workdir>/reading-order"
```

If rendered pages are not in `<workdir>/pages`, add `--pages-dir "<rendered-pages-dir>"`.

The script outputs `reading_order_manifest.json`, per-page `page_0001_reading_order.txt` files, and `reading_order_ledger_template.json` with expected `rendered_page_image` paths. Treat this output as candidate evidence only. The main agent must visually inspect the rendered PDF page before using a candidate reading-order page to rebuild Markdown, then merge or copy verified page entries into `review_ledgers.json` under `reading_order_ledger`.

### 3. Render PDF Evidence

Render all pages or the pages containing formulas/tables:

```powershell
python scripts/render_pdf_pages.py --pdf "<source.pdf>" --out "<workdir>/pages" --dpi 220
```

Use rendered images for:

- Formula structure: fractions, radicals, limits, integrals, matrices, cases, accents, hats, bars, Greek letters, operators, and equation numbers.
- Table structure: headers, spanner headers, row labels, merged cells, panel labels, notes, significance stars, standard errors, and decimal precision.
- Content that PDF text extraction breaks into misleading fragments.

Do not rely on raw PDF text for formulas or complex tables.

After rendering, every hard-gate ledger entry must include specific PDF page evidence and an existing rendered page image. Table ledger evidence must bind caption, Markdown line range, table-note line range when the PDF table has notes, and PDF page; read `references/table-format-standards.md` for evidence-binding rules.

### 4. Dispatch Subagents For Issue Detection When Useful

Use subagents for large papers, many formulas/tables, long references, or when high confidence requires independent passes. Subagents are issue detectors only: give them bounded evidence packets, require issue-only reports, and never let them edit the final Markdown. The main agent must adjudicate every issue against the PDF image, apply accepted edits to one canonical file, and record decisions in `issue_ledger.json`.

Before dispatching subagents, read `references/subagent-workflow.md` and follow its prompt template, severity rules, issue schema, dispatch strategy, scoring rubric, persistence rules, and final validation gates.

### 5. Correct Body Text Page By Page

Work in document order. For each section:

1. Compare draft MD to PDF text extraction for broad coverage.
2. Use rendered PDF pages to resolve doubtful phrases, footnotes, punctuation around citations, and line-break artifacts.
3. Remove page headers, footers, page numbers, DOI running headers, and journal running titles unless they are part of the article content.
4. Preserve article title, authors, affiliations, abstract/summary, keywords, section headings, footnotes, acknowledgments, references, appendices, and English abstract/summary.
5. Do not over-normalize wording. Punctuation can be cleaner than PDF, but words, numbers, citations, names, dates, and claims must match.
6. For Chinese papers, check names, Chinese punctuation-adjacent text, citation years, policy quotes, and full-width/half-width OCR confusions.
7. For English papers, check hyphenation across line breaks, Greek symbols, apostrophes, en-dash ranges, author names with diacritics, equations referenced as text, reference capitalization, and high-risk OCR confusions such as independent `AI` becoming `Al` or `A1`.

If a paragraph cannot be verified, stop and inspect the PDF page image. Do not invent missing text from context.

For two-column pages, do not rely on whole-page text extraction or global y/x sorting. Use column-aware candidate extraction plus visual verification. If the source Markdown has severe order corruption, rebuild that page or section from verified page reading order instead of layering regex repairs on top of the corrupted Markdown.

For any page with footnotes, page-bottom notes, formulas, or tables inserted between body paragraphs, perform a linear assembly check even if the page is single-column. Body text, formulas, and tables must follow the PDF visual order. Footnote text may move to the final Footnotes/Notes section, but the body marker must remain at the PDF location.

For title pages and journal first pages, check that author notes, acknowledgments, email/correspondence notes, publication metadata, copyright lines, download/source footers, and page-number furniture are not inserted into the article body. If a note is moved to Footnotes/Notes, the same note text must not remain duplicated in the body.

When the PDF itself visibly contains an odd reference such as `Figure )`, `Table.`, `Appendix Tables -`, or missing appendix/table numbers, do not silently "fix" it from context. Either preserve the PDF wording and add a verified entry to `source_anomaly_ledger`, or report the ambiguity. This prevents automatic cleanup from changing text that genuinely appears in the PDF.

### 6. Correct Formulas With A Formula Ledger

Create an internal formula ledger while working. For each displayed equation record:

- PDF page number.
- Rendered PDF page image path.
- PDF equation number exactly as shown.
- `formula_number_verified` for numbered equations.
- Draft MD formula.
- Corrected LaTeX.
- Formula explanation paragraph line range and verification status.
- Formula explanation PDF page, rendered image evidence, and `explanation_visual_checked_by_main_agent`.
- `explanation_not_applicable: true` plus a reason only when the PDF has no explanation paragraph to check.
- Verification status.

Rules:

- Final formulas must render in Markdown math where the target reader supports MathJax/KaTeX.
- Preserve PDF equation numbers. Prefer `\tag{n}` inside `$$...$$` for numbered display equations.
- If the PDF shows an equation number outside the formula and the renderer does not support `\tag{}`, put the number immediately after the display equation, but keep it visibly associated.
- Keep inline formulas as `$...$`.
- Use LaTeX commands for complex structures: `\frac`, `\sum`, `\prod`, `\int`, `\left...\right`, `\begin{cases}`, `\begin{matrix}`, `\underbrace`, `\overline`, `\hat`, `\tilde`, `\boldsymbol`, `\operatorname{}`.
- Check subscripts and superscripts one character at a time for nested structures such as `X_{ijkt}^0`, `r^{T}`, `\theta_{kt}`, or `\Delta Labor\_Share_{it}`.
- Escape literal underscores in text, but do not over-escape underscores inside math unless the target Markdown parser requires it.

Never accept a formula because it "looks plausible." Confirm it against the PDF page image. For regression or variable-definition formulas, verify the following explanation paragraph and read `references/footnote-and-linear-assembly.md` for formula-explanation checks.

### 7. Correct Tables For Fidelity

Tables are high-risk. Use the PDF image as the authority and `pdfplumber` extraction only as a helper:

```powershell
python scripts/extract_pdf_tables.py --pdf "<source.pdf>" --out "<workdir>/tables"
```

Choose the final Markdown table representation by fidelity:

- Use pipe Markdown tables for simple rectangular tables with no meaningful merged cells.
- Use pipe Markdown only when the separator row is the second row. Standard Markdown pipe tables do not support true multi-row headers.
- Use inline HTML `<table>` with `rowspan`/`colspan` when the PDF table has essential spanner headers, panels, merged cells, dependent-variable bands, grouped column numbers, or non-rectangular structure that a pipe table cannot reproduce.
- Use a fenced plain-text table only as a last resort when exact visual alignment is more important than machine readability and the user accepts it. Do not use this for formulas that must render.

For economics regression tables, default to HTML unless the table is genuinely simple. Read `references/table-format-standards.md` before editing regression tables.

Regression-table minimum checks:

- Table number and title.
- Full table notes or sources exactly enough to preserve clustering, sample restrictions, abbreviations, and significance-star definitions.
- Dependent variable label.
- Column numbers and model labels.
- Every coefficient sign, decimal, significance star, and parenthesized standard error.
- Interaction terms, group labels, fixed effects, controls, observations, R-squared/adjusted R-squared, clustering notes, sample notes, and footnotes.
- Continuation markers such as "continued table" or "续表".
- Blank cells: preserve meaningful blanks; do not fill them from nearby columns.

If table extraction creates an empty shell, duplicated separator row, shifted column, or extra blank column, discard that extraction and transcribe from the PDF image.

Do not deliver a Markdown file containing a pipe table where the separator row appears after multiple header rows. That is invalid for GitHub/CommonMark-style pipe tables and must be converted to HTML or restructured.

### 8. Handle Images, Figures, And Captions

Remove Markdown image links such as `![](...)` from the final corrected MD.

Keep:

- Figure numbers.
- Figure titles/captions.
- Figure notes.
- Body references such as "see Figure 1" or "见图1".

If the image itself contains non-caption data that the article discusses, preserve the caption and nearby explanatory text; do not recreate the image unless the user explicitly asks. After deleting image links, inspect figure captions and notes for duplicated numbering fragments, truncated list text, and repeated OCR tail fragments.

### 9. References, Footnotes, And English Material

Fully verify references, footnotes, and English summaries:

- Preserve every reference entry.
- Check author names, initials, years, article titles, journal names, volume/issue/pages, DOI, Chinese punctuation-adjacent text, and capitalization.
- For English summaries/abstracts, check line-break hyphenation, apostrophes, Greek words/symbols, and terms like TFP, labor share, IV, DID, OLS, standard error, fixed effects.
- Footnote markers must point to the right note. Default body footnotes to a final `## Footnotes` or `## Notes` section immediately before References while preserving the body marker at the PDF location.
- A footnote note text must appear in only one final location. Do not leave a long note both inline in the body and again in the final Footnotes/Notes section.
- Footnotes are a hard gate. Read `references/footnote-and-linear-assembly.md` for footnote ledger fields, endnote exceptions, and linear-assembly checks.
- Footnote rebuilds must be transactional. If mixed marker systems remain, or if body markers exist while `footnote_ledger` is empty, enter recovery mode through `task_doctor.py` and do not edit scorecard gates until markers, notes, and ledger entries are aligned.

### 10. Final Validation And Scoring

Before delivery, run the single final readiness command:

```powershell
python scripts/final_readiness_check.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

This command runs the strict validator, runs `encoding_guard.py`, runs the independent final audit, checks that the paper-directory deliverable exists and matches the validated Markdown, refreshes `run_state.json`, writes `final_readiness_report.json`, and prints `READY` or `NOT READY`. Deliver only when it prints `READY`. `NOT READY` is a valid verdict, not a tool crash; use `--strict-exit` only when a nonzero exit code is desired for automation.

Use the lower-level validator for debugging failed categories:

```powershell
python scripts/validate_corrected_md.py --pdf "<source.pdf>" --md "<paper.corrected.md>" --ledger "<workdir>/review_ledgers.json" --issues "<workdir>/issue_ledger.json" --scorecard "<workdir>/scorecard.json"
```

For ordinary repair rounds, prefer the wrapper that captures failures without treating `NOT READY` as a crash:

```powershell
python scripts/run_validation_round.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

This wrapper runs both the strict validator and the independent final audit; either one can keep the round in `FAIL`.

After any validator or readiness failure, follow `final_readiness_report.json`, `resume_note.md`, and `run_state.json` field `next_action`; fix listed blockers instead of delivering.

If a repair loop does not reduce blockers for two validation rounds, generate a user-visible status report and report it before continuing:

```powershell
python scripts/generate_status_report.py --workdir "<workdir>"
```

The final file must satisfy:

- The paper-directory deliverable `<paper-stem>.corrected.md` exists and matches the Markdown passed to `final_readiness_check.py`.
- No Markdown image links.
- No replacement characters, obvious mojibake, or marker artifacts.
- No HTML comments or agent/editorial scaffolding such as `<!-- ... -->`, `PDF text-layer artifact`, `glued footnote`, `agent note`, `TODO`, or `FIXME`.
- No LaTeX/marker residue such as `\begin{tabular}`, math-wrapped reference fragments, duplicated formula fragments, missing figure labels, or split DOI/URL artifacts.
- Balanced display math fences.
- No empty or malformed table blocks.
- Formula numbers preserved from the PDF and every formula ledger entry verified.
- Formula explanation paragraphs verified for variable symbols and fixed-effect dimensions.
- Tables checked against the PDF page image, not merely against extraction output, and every substantive table ledger entry verified.
- Table ledger evidence binds the caption, final Markdown line range, table-note line range when applicable, and cited PDF page.
- Every image link recorded in `figure_ledger` is removed from the final Markdown and its caption is preserved.
- Figure captions and notes have no duplicated or truncated OCR/list fragments.
- Footnotes moved to a final Footnotes/Notes section before references unless the user explicitly requests a different style; references and English abstract/summary checked.
- No duplicated footnote note text remains in both the article body and the final Footnotes/Notes section.
- Every final Footnotes/Notes definition has a matching body marker, every body marker has a final definition, numeric footnote sequences have no unexplained gaps, and no footnote definition text remains as a body paragraph or list item.
- No PDF page furniture remains in the article body/front matter: page headers, journal page footers, download/source lines, copyright/permissions lines, and publication metadata must be removed unless verified as article content.
- Key quantitative body claims from the PDF, especially percentages, percentage-point claims, and currency amounts, are preserved in the corrected Markdown.
- Footnote ledger line evidence points to real final Markdown lines: body marker lines contain that marker, and `final_note_md_line` is inside the Footnotes/Notes section before References and starts with the same marker.
- No isolated body footnote marker line such as `<sup>8</sup>` and no repeated body footnote marker unless the PDF really repeats that marker and `footnote_ledger` documents `allow_multiple_body_markers: true`.
- No PDF-backed high-risk OCR confusion such as `AI` becoming `Al` or `A1` in titles, abstracts, figure/table notes, formula explanations, or references.
- No unresolved TODO markers, "unclear", "guess", or placeholder text unless the user explicitly accepts an unresolved note.
- No unresolved P0/P1 issues in the issue ledger.
- Quality score is at least 98/100 under the scoring rubric in `references/subagent-workflow.md`.
- `review_ledgers.json`, `issue_ledger.json`, and `scorecard.json` pass the strict schema and evidence checks in `references/subagent-workflow.md`.
- `scorecard.json` hard gates include and pass `formula_gate`, `formula_explanation_gate`, `table_gate`, `table_evidence_gate`, `footnote_gate`, `footnote_endnote_gate`, `reading_order_gate`, `linear_assembly_gate`, `latex_artifact_gate`, `figure_caption_sequence_gate`, `formula_residual_gate`, `reference_entry_gate`, `independent_audit_gate`, `issue_gate`, and `validator_gate`; category `awarded` values sum exactly to the claimed score.
- `run_state.json` has `delivery_status: "ready"` and `validator_passed: true`.
- `final_readiness_report.json` has `verdict: "READY"`.
- `final_independent_audit_report.json` has `verdict: "PASS"`.
- State files pass `encoding_guard.py`; terminal display mojibake alone is not a blocker, but file-level U+FFFD replacement characters, unparseable JSON, or mojibake inside ledgers are hard blockers.

If validation or scoring fails, fix the Markdown and rerun a targeted review round. If a source ambiguity remains after visual inspection, report the exact PDF page and reason instead of silently guessing.

## Delivery Standard

Deliver only `<paper-stem>.corrected.md` unless the user asks for supporting files. In the final response, state that the corrected Markdown was produced and mention any unverified or ambiguous items. If there are no unresolved items, say so plainly.

## Additional Reference

For detailed checklists and table-format examples, read `references/proofreading-checklist.md`.

For multi-agent issue detection, adjudication, and quality scoring, read `references/subagent-workflow.md`.

For resumable long-running work, state files, and safe continuation after context compaction, read `references/resumable-workflow.md`.

For cold-start resume, failed transactions, encoding recovery, ledger reconciliation, validation loops, and user-visible status reports, read `references/recovery-protocol.md`.

For the independent final audit, conversion-residue blockers, figure-label completeness, and reference-entry artifact checks, read `references/final-independent-audit.md`.

For footnote endnotes and single-column linear assembly checks, read `references/footnote-and-linear-assembly.md`.

For regression-table representation rules and HTML templates, read `references/table-format-standards.md`.

For two-column reading-order reconstruction, read `references/two-column-workflow.md`.
