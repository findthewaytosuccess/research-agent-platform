# IEEE PES Word template adapter contract

Reference: originals/pg4-sample-word-template-2.docx, checksum pinned in catalog.json.
Reference rendered with the configured bundled renderer and independent Word COM;
all four pages inspected in runs/template-reference-review.

Preserve the original styles, numbering, theme and section geometry. The reference
has one Letter section (12240 x 15840 twips), margins 960 twips, two columns with
240-twip gap. Title and Authors use full-width floating frames inherited from
their named styles. Title is 24pt, Authors 11pt, Abstract 9pt, Text body 10pt,
Heading 1 centered with original numbering, References and captions 8pt.
Keep the existing page-number header; do not invent volume/issue or submission dates.

Editable slots: replace example body, title, authors, abstract, references,
tables, equations and pictures with validated manuscript fields. Remove example
footnotes, comments, external links, OLE objects and unused demo media in the
working copy. The input document remains unchanged. Use actual Authors only in
named mode; anonymous mode emits Anonymous Authors and does not bundle canonical
author-bearing JSON in the shareable package. Required missing keywords,
affiliations and publication metadata remain review items, not invented text.

Tables in the reference are illustrative graphics; generated editable tables
use 8pt text, column-bounded width and simple rules. Pictures are column-bounded.
This is an intentional editable-table adaptation, not a claim of pixel identity.
Template font/layout rules override the generic SimSun export profile. Chinese
content is retained with an explicit compatibility warning; it is not translated.

Gates: preserve styles/numbering/section properties structurally, ensure sample
authors and biographies are absent, compare canonical content/evidence, render
every output page, check for overlap/clipping, and retain author review status.
