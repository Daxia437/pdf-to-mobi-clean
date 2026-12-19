---
name: pdf-to-mobi-clean
description: Convert a local text PDF into a clean Kindle MOBI and EPUB, run a structured QC gate, and generate a Kindle-like layout simulator report. Use when a user asks to convert a PDF to MOBI, clean a PDF-derived ebook, check ebook quality, or preview Kindle reflow without a device.
agent_created: true
---

# PDF to clean MOBI with QC

## Overview

This skill converts a local, text-based PDF into a clean MOBI and EPUB, removes PDF extraction artifacts, rebuilds paragraphs and headings, runs a QC gate, and generates a Kindle-like layout simulator. It cannot reproduce an official publisher ebook exactly, but it can produce a complete, readable, searchable personal format shift.

Only format-shift PDFs the user is allowed to convert for personal use. Do not download pirated ebooks.

## When to use

Use this skill when the user asks to:

- convert a local PDF to MOBI or Kindle format;
- clean a PDF-derived EPUB/MOBI;
- remove page markers, headers, or layout traces from an ebook conversion;
- run QC on a converted ebook;
- preview Kindle reflow without a physical device.

Do not use this skill for scanned PDFs without OCR text.

## Requirements

- Python 3.10+;
- a text-based PDF;
- `workbuddy-pdf` CLI or Python `pypdf` for extraction;
- calibre `ebook-convert` for EPUB/MOBI conversion and MOBI readback;
- no browser is required for the Kindle simulator.

On macOS, calibre's CLI is commonly at:

`/Applications/calibre.app/Contents/MacOS/ebook-convert`

If missing, install calibre or set `EBOOK_CONVERT` before continuing.

## Quick start (recommended: automated pipeline)

```bash
python3 scripts/pipeline.py INPUT.pdf --output-dir OUTPUT_DIR \
  --title "Book title" --authors "Author name"
```

The pipeline runs nine stages, records each stage's status/duration/log under
`OUTPUT_DIR/.pipeline/`, and can resume an interrupted run:

```bash
# resume: skip stages already done (default behaviour)
python3 scripts/pipeline.py INPUT.pdf --output-dir OUTPUT_DIR

# force: re-run every stage from scratch
python3 scripts/pipeline.py INPUT.pdf --output-dir OUTPUT_DIR --force

# verbose: mirror stage logs to stderr
python3 scripts/pipeline.py INPUT.pdf --output-dir OUTPUT_DIR --verbose
```

Single-shot alternative (no staged state, no resume):

```bash
python3 scripts/pdf_to_mobi.py INPUT.pdf --output-dir OUTPUT_DIR \
  --title "Book title" --authors "Author name"
```

Both write the same deliverables:

- `INPUT_clean.mobi`, `INPUT_clean.epub`, `INPUT_clean.txt`
- `INPUT_conversion_report.json`
- `INPUT_qc_report.json`, `INPUT_qc_manual_checklist.md`
- `INPUT_kindle_simulator.html`, `INPUT_kindle_sim_report.json`
- `SHA256SUMS`

The pipeline additionally writes:

- `pipeline_report.json` — machine-readable run summary and final decision
- `PIPELINE_SUMMARY.md` — human-readable stage table and decision reasons
- `.pipeline/state.json` — stage status, timings and output paths (enables resume)
- `.pipeline/logs/NN_stage.log` — per-stage logs

## Pipeline stages

1. `extract` — text via workbuddy-pdf, falling back to pypdf
2. `clean` — remove artifacts, rebuild paragraphs/headings
3. `epub` — build clean EPUB
4. `mobi` — convert to Kindle MOBI with calibre
5. `verify` — read back MOBI and count residual artifacts
6. `qc` — deterministic QC gate (PASS / REVIEW / FAIL)
7. `simulate` — Kindle reflow simulator and metrics
8. `gate` — combine QC + simulator into a final decision
9. `package` — checksums and conversion report

A completed stage is skipped on re-run if its recorded outputs still exist. If a
cached stage's outputs are missing, that stage and every downstream stage are
re-run. If the input PDF, title or authors change, all cached stages are
invalidated automatically. Use `--force` to bypass all caching.

## Workflow

1. Confirm the input PDF exists and is text-based.
2. Run `scripts/pipeline.py` (or `pdf_to_mobi.py` for a one-shot run).
3. The pipeline extracts, cleans, builds EPUB/MOBI, verifies, runs QC and the
   Kindle simulator, then computes a final decision.
4. Read `pipeline_report.json` / `PIPELINE_SUMMARY.md` for the decision and
   reasons; inspect `qc_report.json` and `kindle_simulator.html`.
5. Complete the manual QC checklist before treating the file as final.

## QC policy and final decision

Read `references/qc_policy.md` before interpreting QC results.

QC gate summary:

- Critical findings must be zero.
- Major findings must be at most three.
- Minor findings are recorded but do not block.
- `PASS`: deliverable.
- `REVIEW`: human inspection required.
- `FAIL`: do not present as clean output.

Critical checks include page markers, pipe headers, drop-cap artifacts, replacement characters, empty MOBI/EPUB, invalid EPUB structure, no chapter headings, and excessive token loss.

The pipeline's `gate` stage is stricter than the QC gate alone. It combines the
QC verdict with simulator metrics into `overall_decision`:

- `REJECT` — QC verdict `FAIL` or any critical finding.
- `HOLD` — QC verdict `REVIEW`, or more than 30 long unbreakable tokens
  (a reflow/overflow risk). Must be manually reviewed before delivery.
- `RELEASE` — all automated gates passed. Still requires the manual checklist
  and a real-device check before being called "official quality".
- `INCOMPLETE` — a stage failed; the pipeline report records which one.

## Kindle simulator

`scripts/kindle_sim.py` is a heuristic, not an official Kindle renderer. It:

- converts MOBI to HTML;
- extracts headings and paragraphs;
- estimates pagination for Paperwhite, Basic, Phone, and Tablet profiles;
- checks small/medium/large font scales;
- flags long unbreakable tokens;
- generates `kindle_simulator.html` with sample pages.

Use the simulator to catch obvious overflow and reflow defects. For final acceptance, open the MOBI on a real Kindle device or Kindle app and check TOC, search, font scaling, notes, and tables.

## Cleaning rules

The bundled script applies these rules:

- remove `<!-- Page N -->` markers;
- remove standalone page numbers and running headers containing `|` plus a page number;
- strip merged running-header prefixes from paragraph starts;
- join PDF-wrapped lines into paragraphs;
- join hyphenated words broken across lines;
- repair common drop-cap artifacts such as `W e`, `I t`, `T he`, `Y ou`, `S ome`;
- detect `CHAPTER N` headings and use following lines as chapter title;
- remove repeated chapter-title remnants from chapter bodies;
- infer section headings from short title-case lines;
- preserve tables, figures, and endnotes as text.

Cleaning is heuristic. For a long book, spot-check the first chapter, a middle chapter, notes, bibliography, and index.

## Resources

### scripts/pipeline.py

Recommended entry point. Orchestrates the nine stages, persists state for
resume, propagates invalidation to downstream stages, and writes the final
`pipeline_report.json` / `PIPELINE_SUMMARY.md` with a RELEASE / HOLD / REJECT decision.

### scripts/pdf_to_mobi.py

Single-shot converter. Executes extraction, cleaning, EPUB creation, MOBI conversion, QC, and Kindle simulation in one pass without staged state.

### scripts/qc_gate.py

Deterministic QC gate. Writes `qc_report.json` and `qc_manual_checklist.md`.

### scripts/kindle_sim.py

Heuristic Kindle reflow simulator. Writes `kindle_simulator.html` and `kindle_sim_report.json`.

### references/qc_policy.md

Acceptance thresholds and the meaning of PASS / REVIEW / FAIL.
