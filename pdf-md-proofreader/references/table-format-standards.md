# Table Format Standards

## Table of Contents

- [Hard Rule](#hard-rule)
- [Default For Economics Regression Tables](#default-for-economics-regression-tables)
- [HTML Regression Table Template](#html-regression-table-template)
- [Evidence Binding](#evidence-binding)
- [Table Notes](#table-notes)
- [Unnumbered Source Tables](#unnumbered-source-tables)
- [Verification Checklist](#verification-checklist)

Use this reference whenever a paper contains regression tables, multi-panel tables, or tables with grouped headers.

## Hard Rule

Do not use an invalid pipe table. In GitHub/CommonMark-style Markdown, a pipe table must have the separator row as the second row:

```markdown
| Header 1 | Header 2 |
|---|---|
| value | value |
```

This is invalid and must not be delivered:

```markdown
| model | (1) | (2) |
| dependent variable | wage | wage |
|---|---|---|
| x | 1.23 | 1.45 |
```

If a table needs multiple header rows, spanner headers, panels, or grouped columns, use HTML.

## Default For Economics Regression Tables

Use HTML for regression tables with:

- Multiple header rows.
- Column-number rows plus dependent-variable rows.
- Spanner headers such as "Stock" and "Flow".
- Panels, continuation rows, or grouped column labels.
- Blank columns that carry meaning.
- Notes that define fixed effects, controls, clustering, or significance stars.

## HTML Regression Table Template

Use this template and fill every cell from the PDF page image. Keep blank cells only when the PDF has a meaningful blank.

```html
<table>
  <caption><strong>Table N.</strong> Title from PDF</caption>
  <thead>
    <tr>
      <th scope="col">Dependent variable:</th>
      <th scope="col">(1)</th>
      <th scope="col">(2)</th>
      <th scope="col">(3)</th>
      <th scope="col">(4)</th>
    </tr>
    <tr>
      <th scope="col">Outcome label</th>
      <th scope="col" colspan="2">Group A</th>
      <th scope="col" colspan="2">Group B</th>
    </tr>
    <tr>
      <th scope="col">Estimator or sublabel</th>
      <th scope="col">OLS</th>
      <th scope="col">OLS</th>
      <th scope="col">Poisson</th>
      <th scope="col">Poisson</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th scope="row">$\ln(1 + Tariff_{f,t-1}^{US})$</th>
      <td>-3.322**</td>
      <td>-4.200**</td>
      <td>-0.492**</td>
      <td>-0.651**</td>
    </tr>
    <tr>
      <th scope="row"></th>
      <td>(1.145)</td>
      <td>(1.582)</td>
      <td>(0.224)</td>
      <td>(0.311)</td>
    </tr>
    <tr>
      <th scope="row">Observations</th>
      <td>189,272</td>
      <td>188,909</td>
      <td>188,705</td>
      <td>188,479</td>
    </tr>
  </tbody>
</table>

<p><em>Notes:</em> Copy the PDF table note exactly enough to preserve definitions, sample, controls, clustering, and significance stars.</p>
```

## Evidence Binding

The table ledger must bind three things to the same table:

- The final Markdown line range.
- The table caption or number.
- The rendered PDF page evidence.
- The final Markdown note/source line range when the PDF table has a note.

Do not mark a table verified if `Table N` points to a Markdown range near another table, or if `pdf_page_range` points to a page that does not visibly contain Table N. Do not use page 1 as a placeholder. If the table page cannot be located automatically, leave the page field blank and keep the entry unverified until the main agent visually finds the table.

## Table Notes

Treat table notes as table data. If the PDF page shows a `Notes:`, `Note:`, `Source:`, `注:`, or similar line under a table, the final Markdown must preserve it directly after that table or its continued block.

For every table with a PDF note, set:

- `pdf_note_present: true`.
- `pdf_note_snippet`: a short PDF-extracted or manually transcribed snippet proving that a note exists.
- `md_note_line_range`: final Markdown line range containing the table note.
- `notes_verified: true` only after comparing clustering, controls, sample restrictions, abbreviations, and significance-star definitions against the PDF page image.

Do not mark `notes_verified` if the table note is missing, attached to the wrong table, or has a malformed star sequence such as `*, **, and *` when the PDF defines `***, **, and *`.

## Unnumbered Source Tables

Default to strict caption evidence. A blank `caption` fails unless the PDF itself visibly has an unnumbered table-like block.

To pass an unnumbered source table, the table ledger entry must include:

- `caption_status: "unnumbered_source_table"`.
- Valid `md_start_line` and `md_end_line` near the final Markdown table block.
- Specific `pdf_page_range`.
- Existing rendered page evidence in `pdf_page_image` or `pdf_page_images`.
- `visual_checked_by_main_agent: true`.
- A note explaining why the source table is genuinely unnumbered.

Do not invent a table number that is absent from the PDF.

## Verification Checklist

For each table ledger entry, set these fields only after checking the rendered PDF page:

- `caption`: exact table number/title from the final Markdown.
- `md_start_line` and `md_end_line`: line range near that same table number/title.
- `pdf_page_range`: PDF page or pages that actually contain that table number/title.
- `pdf_page_image` or `pdf_page_images`: rendered image paths whose filenames match the cited pages.
- `pdf_note_present`, `pdf_note_snippet`, and `md_note_line_range` when the PDF table has notes.
- `header_verified`: column numbers, spanners, dependent variable, units.
- `body_verified`: every coefficient, sign, standard error, star, blank cell, observation count, R-squared.
- `notes_verified`: full table notes, clustering, controls, fixed effects, sample restrictions.
- `format_verified`: final representation is valid Markdown/HTML and renders predictably.

If any field is not verified, the table hard gate fails.
