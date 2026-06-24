# Recovery Protocol

Use this reference when a proofreading run is resumed after compaction, a script fails midway, validation fails repeatedly, or the corrected Markdown and ledgers no longer agree.

## Table of Contents

- [Cold-Start Resume](#cold-start-resume)
- [Task Doctor](#task-doctor)
- [Status Reports](#status-reports)
- [Encoding Recovery](#encoding-recovery)
- [Ledger Reconciliation](#ledger-reconciliation)
- [Footnote Transactions](#footnote-transactions)
- [Validation Rounds](#validation-rounds)
- [Graceful Stop Rules](#graceful-stop-rules)

## Cold-Start Resume

Treat every compacted or interrupted continuation as a new agent handoff.

Before editing any file:

1. Re-read `SKILL.md`.
2. Re-read `references/resumable-workflow.md`.
3. Re-read any references listed in `run_state.json.required_references`.
4. Run `scripts/task_doctor.py`.
5. Follow `run_state.json.next_command` only.

For script commands, `next_command.args` is the complete executable argument array, starting with the Python executable and the resolved bundled script path. Execute that array as-is; do not rebuild it from memory.

Do not infer progress from chat history, terminal scrollback, a prior shell working directory, or memory of earlier steps.

## Task Doctor

Run:

```powershell
python scripts/task_doctor.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

The doctor writes:

- `task_doctor_report.json`
- `task_doctor_summary.md`
- updated `run_state.json` fields `current_phase`, `next_action`, `next_command`, and `required_references`

Use the doctor phase as the authoritative recovery mode:

- `encoding_recovery`: repair damaged state files before any content work.
- `footnote_recovery`: rebuild markers, notes, and `footnote_ledger` together.
- `front_matter_repair`: remove title-page/page-footer furniture or misplaced front-matter note text before rerunning validation.
- `ledger_reconciliation`: rebind Markdown line ranges and evidence paths before validation.
- `validation_repair`: fix validator blockers from the latest validation report.
- `ready`: report and deliver.
- `blocked`: report the blocker or request user input.

## Status Reports

Run:

```powershell
python scripts/generate_status_report.py --workdir "<workdir>"
```

Generate and report `status_report.md` when:

- a phase completes;
- validation fails;
- a recovery phase starts;
- two validation rounds show no blocker reduction;
- a long repair loop is about to continue silently.

The user-visible report should state current phase, delivery status, open units, blockers, and next action.

## Encoding Recovery

Run:

```powershell
python scripts/encoding_guard.py --workdir "<workdir>"
```

Terminal mojibake is not enough to prove file corruption. File corruption is a blocker when a state or Markdown file:

- cannot be read as UTF-8/UTF-8-SIG;
- contains U+FFFD replacement characters;
- contains typical mojibake patterns;
- has JSON that cannot parse.

Use UTF-8 for all Markdown and JSON reads/writes. Do not create ledger JSON by redirecting terminal output. State JSON should be written through the bundled atomic writer.

## Ledger Reconciliation

Run after large Markdown structure changes:

```powershell
python scripts/reconcile_review_ledgers.py --workdir "<workdir>" --md "<paper.corrected.md>"
```

Required after:

- pipe tables become HTML tables;
- footnotes move to a final Footnotes/Notes section;
- image links are removed;
- formula explanations move;
- large body sections are reassembled.

The script rebinds line ranges and candidate evidence paths only. It does not perform visual verification and must not be treated as a substitute for checking rendered PDF pages.

Use `--prune-stale` only after confirming that removed table or figure ledger entries truly no longer exist in the final Markdown:

```powershell
python scripts/reconcile_review_ledgers.py --workdir "<workdir>" --md "<paper.corrected.md>" --prune-stale
```

## Footnote Transactions

Footnote rebuilds must be transactional:

1. Scan all marker forms, including inline circled markers.
2. Build a plan that maps old marker, body location, note text, target number, and PDF page evidence.
3. Apply to temporary Markdown and temporary ledger files.
4. Self-check marker continuity, one-to-one note mapping, and final Footnotes/Notes placement.
5. Replace official files only after the temporary files pass.

If mixed marker systems remain, or if body markers exist while `footnote_ledger` is empty, enter `footnote_recovery` and do not edit scorecard gates.

After reconciliation, every body footnote ledger entry must bind to real final Markdown lines: `body_marker_md_line` or each `body_marker_md_lines` value must contain the marker, and `final_note_md_line` must be inside the final Footnotes/Notes section before References and start with the same marker.

If `task_doctor.py` reports duplicated footnote text in the body, repair it in one transaction: remove the duplicated note text from the body/front matter, keep the body marker at the PDF location, keep a single final Footnotes/Notes entry, run `reconcile_review_ledgers.py`, then rerun validation.

## Validation Rounds

For repair iteration, prefer:

```powershell
python scripts/run_validation_round.py --workdir "<workdir>" --pdf "<source.pdf>" --md "<paper.corrected.md>"
```

This captures validator and independent-audit output as `validation_round_report.json` and keeps `FAIL` or `NOT READY` from looking like a tool crash. Use `validate_corrected_md.py` directly only for low-level debugging or strict automation.

## Graceful Stop Rules

- Do not run more than two validation-repair rounds with no blocker reduction before generating `status_report.md` and reporting to the user.
- Do not continue after a state-write, encoding, or transaction failure without a recovery report.
- Do not mark scorecard gates true while the matching ledger, validator, or `final_independent_audit_report.json` evidence is empty, stale, or unverified.
- If broad discovery commands are used repeatedly without reaching `next_command`, stop and run `task_doctor.py`.
