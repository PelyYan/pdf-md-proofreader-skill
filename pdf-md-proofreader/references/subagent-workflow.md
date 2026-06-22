# Multi-Agent Workflow For PDF-MD Proofreading

## Table of Contents

- [Why Use Subagents This Way](#why-use-subagents-this-way)
- [When To Use Subagents](#when-to-use-subagents)
- [The Six-Step Quality Loop](#the-six-step-quality-loop)
- [Subagent Prompt Template](#subagent-prompt-template)
- [Severity Rules](#severity-rules)
- [Issue Ledger Fields](#issue-ledger-fields)
- [Durable Subagent Files](#durable-subagent-files)
- [Practical Dispatch Strategy](#practical-dispatch-strategy)
- [Final Validation Command](#final-validation-command)

Use this reference when the paper is long, has many formulas or tables, or the user requires high accuracy. The central rule is:

**Subagents are detectors, not editors. The main agent is the adjudicator and the only editor of the final corrected Markdown.**

## Why Use Subagents This Way

Direct multi-agent editing creates inconsistent table styles, formula syntax, footnote formats, and reference formatting. It also makes it difficult to know which change came from verified PDF evidence. Issue-only subagents reduce those risks: they independently look for mismatches, while the main agent verifies every candidate issue against the PDF and applies one consistent edit.

## When To Use Subagents

Use subagents when at least one condition is true:

- The PDF has more than 10 pages.
- The draft Markdown has more than 5 displayed formulas.
- The paper contains regression tables, multi-panel tables, or tables spanning pages.
- The paper has references or English abstract/summary that must be fully verified.
- The user explicitly asks for subagents, delegation, independent review, or a high score threshold.

Do not use subagents when:

- The task is a short one-page correction.
- The PDF is scanned and no visual/OCR path is available for subagents.
- The evidence packet cannot be scoped clearly.
- The user asks for one quick direct fix.

## The Six-Step Quality Loop

### Step 1: Global Audit And Segmentation

Run the audit and rendering scripts first. Build a section map before delegating.

Immediately initialize mandatory ledgers:

```powershell
python scripts/initialize_review_ledgers.py --pdf "<source.pdf>" --md "<draft.md>" --out "<workdir>"
```

The generated `review_ledgers.json`, `issue_ledger.json`, `scorecard.json`, `progress_ledger.json`, `run_state.json`, and initial `<paper-stem>.corrected.md` are not optional. Final validation and resumable work must use these files. If a runtime cannot execute the script, create equivalent JSON files manually with the same fields.

Minimum section map fields:

- Section id.
- Section title.
- PDF page range.
- Markdown line or heading range if available.
- Whether the scope contains formulas, tables, figures, footnotes, references, or English text.

Recommended split:

- Formula ledger pass.
- Table ledger pass.
- Footnote and two-column layout pass when the paper has footnotes or two-column pages.
- Linear assembly pass for pages where footnotes, formulas, tables, or figures interrupt body text.
- Body sections by page range or heading.
- References and English abstract/summary as separate scopes.

### Step 2: High-Risk Ledger Pass

Build formula and table ledgers before body review.

Formula ledger fields:

- Formula id.
- PDF page.
- Existing rendered PDF page image path.
- PDF equation number.
- `formula_number_verified` for numbered equations.
- Draft MD formula.
- Corrected formula candidate.
- Formula explanation paragraph line range and verification status.
- Formula explanation PDF page, rendered image evidence, and `explanation_visual_checked_by_main_agent`.
- `explanation_not_applicable: true` plus a reason only when the PDF has no explanation paragraph to check.
- Verification status.
- Whether the main agent visually checked the rendered PDF page.
- Rendered PDF page image path and exact PDF page number.
- Notes.

Table ledger fields:

- Table id.
- PDF page range.
- Existing rendered PDF page image path or image list.
- Table title.
- Draft MD table block id.
- Final Markdown line range near the same table title.
- Final Markdown note/source line range when the PDF table has notes.
- PDF note/source snippet proving that a table note exists.
- Representation choice: pipe table, HTML table, or fenced text.
- Verification status for header, body, notes, and continuation.
- Whether the main agent visually checked the rendered PDF page.
- Format verification status: pipe table is valid, or complex table is represented as HTML.
- Notes.

Footnote ledger fields:

- Footnote id and marker.
- Specific PDF page and existing rendered page image.
- Final marker text and final Markdown location.
- Final Footnotes/Notes section location for the note text.
- Whether the note was moved to endnotes, except title-page notes or table notes.
- Marker verification status.
- Text verification status.
- Whether the main agent visually checked the rendered PDF page.
- Notes about page-bottom, two-column, or cross-page placement.

Figure ledger fields:

- Figure/image entry id.
- Original Markdown image link.
- Whether the image link was removed from the final Markdown.
- Whether the figure number, title, caption, notes, and body references were preserved.
- Caption line and note/source line range when available.
- Whether the caption/note was checked for duplicated numbering fragments or truncated OCR tails.

Reading-order ledger fields for two-column or mixed-layout pages:

- PDF page.
- Existing rendered PDF page image.
- Layout classification and candidate text file.
- Whether visual verification is required.
- Whether the candidate order was used for final assembly.
- Final Markdown line range when known.
- Whether the main agent visually checked the page.
- Whether footnotes, cross-column objects, and header/footer removal were checked.
- Verification status.

Source anomaly ledger fields:

- PDF page and rendered page image.
- Final MD line or excerpt.
- The suspicious text preserved in final MD.
- Why it is preserved.
- Whether the main agent visually checked the PDF.

Hard gates:

- Every displayed formula is accounted for.
- Every PDF equation number is preserved.
- Every regression or variable-definition formula has its following explanation paragraph checked for symbol consistency.
- Every table number/title is accounted for.
- Every table data cell, star, standard error, observation count, and note is checked.
- Every table ledger entry binds the same table caption to the final Markdown line range and cited PDF page.
- Every PDF table note has `pdf_note_snippet`, `md_note_line_range`, and `notes_verified` evidence.
- No complex regression table is represented as an invalid multi-header pipe table.
- Every footnote marker is at the right body location and every body footnote text is complete in a Footnotes/Notes section before References.
- No page-bottom footnote text remains inside ordinary body paragraphs.
- Every Markdown image link is removed and the matching figure caption is preserved.
- Every two-column page used for final assembly has verified reading order.
- Every page with footnotes, formulas, or table/body interruptions has a verified linear assembly check when extraction order is risky.
- Every suspicious missing figure/table reference preserved from the source PDF is documented in `source_anomaly_ledger`.
- No hard-gate ledger entry may use blank, `null`, `various`, `unknown`, or inconsistent page/image evidence. If an image filename says `page_0006` but the ledger says `pdf_page: 1`, validation must fail.

### Step 3: Issue-Only Subagent Detection

Spawn independent subagents only after the evidence packet is ready. Give each subagent one narrow scope.

Good scopes:

- "Check formulas on PDF pages 5-7 against these MD formula blocks."
- "Check the assigned table batch against the rendered PDF pages and the draft MD tables."
- "Check footnotes and two-column reading order on PDF pages 10-13 against rendered page images and the MD excerpt."
- "Check the introduction section, PDF pages 1-3, against this MD excerpt."
- "Check references and English summary, PDF pages 15-17, against this MD excerpt."

Avoid broad scopes:

- "Fix the whole paper."
- "Improve this Markdown."
- "Check everything and rewrite it."

Before dispatch, write a durable task spec in `<workdir>/subagent_tasks/<task_id>.json`. Include the assigned PDF pages, rendered page images, MD excerpt or line range, ledger entries in scope, and output schema. This makes the task rerunnable after context compaction.

Subagents must report only issues. They may include suggested corrections, but they must not rewrite full sections unless a single issue requires a short replacement.

After each subagent returns, save the issue-only result in `<workdir>/subagent_issues/<task_id>.issues.json`, then copy each issue into `issue_ledger.json` after main-agent adjudication. Do not keep issue reports only in chat history.

### Step 4: Main-Agent Adjudication And Unified Edits

The main agent must:

- Merge all issue reports into one issue ledger.
- Deduplicate overlapping reports.
- Recheck every P0/P1 issue against the rendered PDF.
- Recheck every formula/table/footnote/reading-order issue regardless of severity.
- Decide whether to accept, reject, or defer each issue.
- Apply accepted changes to one canonical corrected Markdown file.
- Keep formula, table, footnote, and reference style consistent across the file.
- Set `main_agent_decision`, `verification_evidence`, `edit_applied`, and `recheck_status` for every issue ledger item.
- Set the relevant formula/table ledger verification fields only after visually inspecting the rendered PDF page.
- Set footnote and reading-order ledger verification fields only after visually inspecting the rendered PDF page.
- Add `final_text_must_contain` to issue entries when a concrete marker, formula, table cell, or corrected phrase must appear in the final Markdown.

If subagents disagree, inspect the PDF page image. The PDF image is authoritative.

### Step 5: Global Scoring And Validation

Run the validation script and score the paper.

Suggested scoring rubric:

- Formulas: 25 points.
- Tables: 35 points.
- Body text and key claims: 20 points.
- References, footnotes, and English abstract/summary: 10 points.
- Structure, figure-caption handling, and no image links: 5 points.
- Mechanical validation: 5 points.

Hard score caps:

- Any unresolved P0 issue: maximum score 70 and do not deliver.
- Any unresolved P1 issue: maximum score 90 and do not deliver.
- Any unverified displayed formula: maximum score 85.
- Any unverified table data cell in a substantive table: maximum score 85.
- Any missing or unverified substantive table note/source line: maximum score 90.
- Any malformed significance-star note in a substantive table: maximum score 90.
- Any truncated or duplicated figure caption/note artifact: maximum score 95, or lower if content is lost.
- Any unverified footnote marker or footnote text: maximum score 90.
- Any unverified two-column page used to rebuild final text: maximum score 90.
- Any high-risk source anomaly left undocumented: maximum score 95.
- Any remaining Markdown image link: maximum score 95.
- Validator failure: maximum score 95, or lower if the failure affects content.

Passing standard:

- Score at least 98/100.
- No unresolved P0/P1 issues.
- Formula hard gate passed.
- Formula explanation hard gate passed.
- Table hard gate passed.
- Table evidence-binding hard gate passed.
- Footnote hard gate passed.
- Footnote endnote hard gate passed.
- Reading-order hard gate passed with `reading_order_gate: true`, or explicitly marked not applicable with `reading_order_gate: "not_applicable"` and a non-empty `reading_order_not_applicable_reason`.
- Linear assembly hard gate passed for pages with footnotes/formulas/table interruptions.
- Independent final audit hard gates passed: `latex_artifact_gate`, `figure_caption_sequence_gate`, `formula_residual_gate`, `reference_entry_gate`, and `independent_audit_gate`.
- Before the final readiness run, `scorecard.json` hard gates are set to the main agent's verified final claims, including `validator_gate: true`; `final_readiness_check.py` runs the validator and independent audit, then checks those claims against the ledgers and Markdown.
- `python scripts/final_readiness_check.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"` printed `READY`.
- `final_independent_audit_report.json` says `verdict: "PASS"`.
- `scorecard.json` category `awarded` values sum to `score`, the category `points` values sum to 100, and `total_score` matches `score` when present.

### Step 6: Repeat Until Threshold

If the score is below 98 or any hard gate fails:

1. Identify the failed category.
2. Run a targeted review pass, with subagents if useful.
3. Main agent adjudicates the new issues.
4. Apply edits.
5. Re-run validation and scoring, preferably through `scripts/run_validation_round.py` during repair loops.
6. If two validation rounds show no blocker reduction, run `scripts/generate_status_report.py --workdir "<workdir>"` and report the blockers before continuing.

For very high-risk documents, require two consecutive review rounds with no new P0/P1 issues before delivery.

## Subagent Prompt Template

Use a prompt like this. Fill in the scope precisely.

```text
Use the pdf-md-proofreader skill for issue detection only.

You are checking one bounded scope of a PDF-grounded Markdown proofreading task.
Do not edit files.
Do not produce a corrected Markdown file.
Do not rewrite full sections unless a single issue needs a short replacement.
Report only mismatches or risks found in your assigned scope.

Scope:
- PDF: <path>
- Rendered PDF pages: <paths or page numbers>
- Draft Markdown excerpt or line range: <path/range>
- Assigned content: <formulas/tables/section/references>

Evidence rule:
- The PDF page image is authoritative.
- PDF text extraction and extracted tables are helper evidence only.
- If you cannot verify an item, report it as uncertain instead of guessing.

Output format:
## Issues Found

### <severity> / <type> / PDF p.<page> / MD <location>
- Issue id suggestion: <scope>-<number>
- MD excerpt: <short excerpt>
- PDF evidence: <what the PDF shows>
- Problem: <specific mismatch or risk>
- Suggested correction: <short correction, if clear>
- Confidence: high | medium | low
- Needs main-agent verification: yes

If no issues are found, write:
No issues found in the assigned scope. I checked: <brief checklist>.
```

## Severity Rules

- `P0`: Content is wrong or missing. Examples: formula wrong, table number wrong, coefficient/sign/star/standard error wrong, paragraph omitted, reference missing, English summary sentence missing.
- `P1`: Important accuracy risk. Examples: variable name mismatch, footnote marker mismatch, repeated or isolated body footnote marker, wrong citation year, table note incomplete, formula reference mismatch, PDF-backed OCR confusion such as `AI` becoming `Al` or `A1`.
- `P2`: Formatting/readability issue that does not change content. Examples: heading hierarchy, table style awkward but accurate, repeated blank row.
- `P3`: Optional cleanup. Examples: punctuation normalization, extra whitespace, minor style consistency.

## Issue Ledger Fields

The main agent should maintain an internal ledger with these fields:

- Issue id.
- Source subagent or main pass.
- Severity.
- Type: formula, table, body, figure, footnote, reference, English summary, structure, validation.
- PDF page.
- Markdown location.
- Reported problem.
- Suggested correction.
- Main-agent decision: accept, reject, defer.
- Verification evidence.
- Edit applied: yes/no.
- Recheck status: use `resolved`, `verified`, or `closed` for accepted issues; use `verified` or `closed` for rejected issues with a recorded rejection reason.
- Final text must contain: optional exact string that the validator can search for after edits.

## Durable Subagent Files

Use subagent files only as recovery-safe evidence, not as the source of final edits.

Task file fields:

- Task id.
- Scope type: formula, table, body, footnote, reading-order, references, English summary, or mixed.
- PDF path.
- Rendered PDF page images.
- Markdown file and line range or excerpt.
- Relevant ledger ids.
- Expected output schema.

Issue output fields:

- Task id.
- Issues found, following the issue schema above.
- If no issues were found, a checklist of what was actually checked.

The main agent must merge useful findings into `issue_ledger.json`, then update the affected unit through:

```powershell
python scripts/update_progress_unit.py --workdir "<workdir>" --unit "<unit_id>" --status verified --pdf-page <page> --evidence "<rendered-page.png>"
```

Use `blocked` with `--blocked-reason` and `--reported-to-user` when a unit cannot be verified. The progress update does not update `review_ledgers.json`; the main agent must still set the matching formula, table, footnote, figure, source-anomaly, or reading-order verification fields after visual PDF evidence checks. Subagent files do not by themselves prove that a unit is verified.

## Practical Dispatch Strategy

First round:

- Agent F: formula ledger and formula references.
- Agent T: all tables, table notes, continuation labels, and significance-star definitions.
- Agent G: figure captions, figure notes, image-link deletion, and caption/OCR-tail artifacts when figures or appendices are present.
- Agent L: two-column reading order, footnotes, page headers/footers, and cross-column captions.
- Agent B1/B2/B3: body sections split by page ranges.
- Agent R: references, footnotes, and English abstract/summary.

Second round:

- Dispatch only failed categories or high-risk changed sections.
- Do not ask subagents to recheck already verified areas unless a new edit touched them.

Main agent should continue non-overlapping work while subagents run: build ledgers, render pages, inspect formula/table pages, and prepare the canonical corrected file.

## Final Validation Command

Use the strict readiness command below. If it prints `NOT READY`, do not deliver.

```powershell
python scripts/final_readiness_check.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

For ordinary repair rounds before final delivery, prefer the wrapper below so validator failures are captured as a repair list rather than mistaken for a tool crash:

```powershell
python scripts/run_validation_round.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

Use the lower-level validator below only to debug failed categories. Passing this command alone is not sufficient for delivery:

```powershell
python scripts/validate_corrected_md.py --pdf "<source.pdf>" --md "<paper.corrected.md>" --ledger "<workdir>/review_ledgers.json" --issues "<workdir>/issue_ledger.json" --scorecard "<workdir>/scorecard.json"
```
