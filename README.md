# pdf-md-proofreader skill

`pdf-md-proofreader` is an agent skill for proofreading and repairing Markdown papers against an authoritative PDF.

It is **not** a PDF-to-Markdown converter. The expected workflow is:

1. Convert the source PDF to draft Markdown with [`datalab-to/marker`](https://github.com/datalab-to/marker).
2. Use this skill to compare the draft Markdown against the original PDF.
3. Produce a final image-free `paper.corrected.md` that preserves formulas, tables, footnotes, references, abstracts, and substantive wording as closely as possible.

## What This Skill Does

This skill is designed for academic papers, especially Chinese and English economics or social-science papers converted from PDF to Markdown.

It focuses on:

- Formula correctness, including equation numbers, subscripts, superscripts, Greek letters, and formula explanation paragraphs.
- Complex tables, including regression tables, spanner headers, notes, significance stars, standard errors, sample sizes, and fixed-effect rows.
- Body-text proofreading against the source PDF, including double-column reading-order issues.
- Footnote reconstruction, with a preference for moving footnote text into a final `## Footnotes` or `## Notes` section before references.
- Figure handling: remove Markdown image links while preserving figure captions, figure notes, and body references to figures.
- References, English abstracts/summaries, appendices, and other high-risk paper sections.
- Durable review ledgers, resumable checkpoints, validation reports, and final readiness checks for long-running proofreading jobs.

## Latest Update

The current version strengthens the workflow for long academic papers where a simple PDF-text comparison is not reliable.

Highlights:

- Added a final independent audit gate that checks the corrected Markdown without trusting ledger self-reports.
- Added hard footnote-completeness checks so orphan footnote definitions, missing body anchors, numeric footnote gaps, body-resident footnote text, and incomplete footnote ledger coverage cannot pass `READY`.
- Expanded `final_readiness_check.py` so delivery requires the validator, encoding guard, independent audit, scorecard gates, and paper-directory deliverable match to pass together.
- Improved resumable execution with `task_doctor.py`, `run_validation_round.py`, `generate_status_report.py`, durable `next_command` fields, and clearer recovery behavior after context compaction or interrupted runs.
- Strengthened ledger normalization and reconciliation for formulas, tables, figures, footnotes, reading-order evidence, and source anomalies.
- Improved two-column and mixed-layout handling through candidate reading-order extraction plus visual verification requirements.
- Improved Chinese and English footnote handling, including endnote-style output before references, safer handling of circled Chinese footnote markers, and stronger checks that every note definition is attached to a real body marker.
- Tightened table, figure caption, reference, formula-residual, OCR-artifact, and encoding checks to catch errors that can survive ordinary Markdown validation.
- Added more Windows/NAS-friendly atomic file writing and UTF-8/UTF-8-SIG handling.

This update does not make the workflow fully automatic. It makes long jobs safer to resume and harder to falsely mark as complete.

## Prerequisite: Convert PDF With Marker

Install and use Marker according to its upstream documentation:

```powershell
pip install marker-pdf
marker_single "path/to/paper.pdf" --output_format markdown --output_dir "path/to/output"
```

Marker also supports batch conversion:

```powershell
marker "path/to/pdf-folder" --output_format markdown --output_dir "path/to/output-folder"
```

The generated Markdown is only a draft. This skill assumes the original PDF remains available and treats that PDF as the only authority.

## Repository Layout

```text
.
|-- README.md
|-- pdf-md-proofreader/
|   |-- SKILL.md
|   |-- agents/
|   |-- references/
|   `-- scripts/
```

The installable skill folder is `pdf-md-proofreader/`.

`README.md` lives outside the skill folder so the skill package itself stays clean and follows skill packaging conventions.

## Installation

For Codex or another compatible agent runtime, copy or link the skill folder into the user skills directory:

```powershell
Copy-Item -Recurse -Force ".\pdf-md-proofreader" "$env:USERPROFILE\.codex\skills\pdf-md-proofreader"
```

For Kimi CLI or other runtimes that read compatible skill folders, install `pdf-md-proofreader/` into the runtime's user-level skills directory.

If your runtime already reads `~/.codex/skills`, maintaining a single copy there may be enough.

## Typical Usage

After Marker creates `paper.md`, ask the agent to use this skill with both files:

```text
Use pdf-md-proofreader to check paper.md against paper.pdf and produce paper.corrected.md. Do not include images.
```

The skill expects the agent to:

- Render PDF pages as evidence.
- Build formula, table, figure, footnote, reading-order, issue, progress, and scorecard ledgers.
- Correct the Markdown only after checking the PDF.
- Run the final readiness command before delivery.
- Deliver only `paper.corrected.md` unless supporting files are requested.

## Long-Running Jobs And Interruptions

This workflow is not fully automatic. High-fidelity proofreading often requires visual PDF checks, table/formula verification, ledger updates, and repeated validation rounds. Long papers may take a long time, and an agent session may pause, compact its context, or stop before the final `READY` verdict.

You normally do **not** need to start over. Ask the agent to continue the same job and point it to the existing working directory or paper folder. The skill is designed to resume from its state files, especially:

- `run_state.json`
- `progress_ledger.json`
- `review_ledgers.json`
- `issue_ledger.json`
- `scorecard.json`
- `resume_note.md`
- `final_readiness_report.json`

For a resumed task, tell the agent something like:

```text
Continue the previous pdf-md-proofreader run for this paper. Do not restart from scratch. Read the existing state files and follow resume_note.md / run_state.json.
```

The agent should rerun the recovery or status scripts, inspect the next recorded action, and continue from the last verified unit instead of rebuilding the whole job.

## Important Notes

- The skill does not perform the initial PDF-to-Markdown conversion.
- It does not recreate images. Image links are removed, but captions and figure references are preserved.
- Complex economics tables often require HTML tables rather than pipe Markdown tables.
- Two-column PDFs require column-aware reading-order reconstruction and visual verification.
- Long jobs are resumable through the bundled state files and recovery scripts.

## Marker Reference

Marker is maintained at [`datalab-to/marker`](https://github.com/datalab-to/marker). Its README describes installation with `pip install marker-pdf` and CLI usage such as `marker_single /path/to/file.pdf`.
