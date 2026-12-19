# QC policy for PDF-derived ebook output

Official-quality ebook output cannot be guaranteed from a print PDF alone. The target is a high-quality personal format shift: complete content, clean reflow, valid structure, no PDF artifacts, and readable Kindle rendering.

## Verdicts

- `PASS`: zero critical findings and at most three major findings.
- `REVIEW`: zero critical findings but more than three major findings.
- `FAIL`: at least one critical finding.

## Critical findings

Any critical finding blocks delivery:

- page markers or running headers remain;
- drop-cap artifacts remain;
- replacement characters or乱码 remain;
- no chapter headings detected;
- EPUB is not a valid zip, mimetype is not first/stored, or XHTML does not parse;
- MOBI is missing or empty;
- token missing ratio exceeds 0.10.

## Major findings

Major findings require human review:

- empty or very short chapters;
- token missing ratio above 0.02;
- more than twenty very long paragraphs;
- notes, bibliography, or index missing from the text flow.

## Minor findings

Record only:

- unusual but valid short paragraphs;
- loss of original italics, small caps, or precise typography;
- table presentation differing from the printed book.

## Pipeline final decision (`pipeline.py`)

The `gate` stage is deliberately stricter than the QC gate alone. It reads both
`qc_report.json` and `kindle_sim_report.json` and emits `overall_decision`:

- `REJECT`: QC verdict `FAIL`, or at least one critical finding.
- `HOLD`: QC verdict `REVIEW`, or more than 30 long unbreakable tokens in the
  simulator (a reflow/overflow risk). A HOLD file must be manually reviewed
  before delivery.
- `RELEASE`: all automated gates passed. Still requires the manual checklist
  and a real-device check before being called "official quality".
- `INCOMPLETE`: a pipeline stage failed; `failed_stage` names the stage.

Note that a QC `PASS` can still become a pipeline `HOLD` when the simulator
finds reflow risks. This is intentional: the pipeline is the release authority,
not the QC gate alone.

## Resume and invalidation

- A stage with status `done` whose outputs still exist is skipped on re-run.
- If a cached stage's outputs are missing, that stage and all downstream stages
  are re-run (`invalidated_by` records the trigger).
- If the input PDF, title, or authors differ from the cached run, all stages are
  invalidated automatically.
- `--force` re-runs every stage regardless of cache.

## Kindle simulator limitation

`kindle_sim.py` is a heuristic CSS reflow simulator, not an official Kindle renderer. It checks estimated pagination, long unbreakable tokens, heading counts, and sample layouts at several viewport/font-size profiles. Use it to catch obvious overflow and reflow problems. For final acceptance, also open the MOBI on a real Kindle device or the Kindle app.
