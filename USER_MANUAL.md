# pdf-to-mobi-clean — User Manual

Convert a text-based PDF into a clean, searchable Kindle MOBI and EPUB, run a
deterministic QC gate, and preview Kindle reflow without a physical device.

This is a **personal format-shift tool**. It cannot reproduce a publisher's
official ebook (which is built from source EPUB/DOCX/LaTeX, not from a print
PDF). The goal is a complete, readable, artifact-free conversion. Only convert
PDFs you are allowed to format-shift for personal use.

---

## 1. Requirements

- Python 3.10+
- A **text-based** PDF (not a scanned image; no OCR is performed)
- `pypdf` Python package (fallback extractor), or the `workbuddy-pdf` CLI
- [calibre](https://calibre-ebook.com/) `ebook-convert` (MOBI conversion and readback)

`ebook-convert` is discovered in this order:
1. `EBOOK_CONVERT` environment variable
2. `ebook-convert` on `PATH`
3. macOS default `/Applications/calibre.app/Contents/MacOS/ebook-convert`

Verify calibre:

```bash
ebook-convert --version
# or on macOS:
/Applications/calibre.app/Contents/MacOS/ebook-convert --version
```

Install pypdf if needed:

```bash
python3 -m pip install pypdf
```

---

## 2. Install

### 2.1 As a WorkBuddy skill (interactive install)

Copy this repository into your user-level skills directory so all agents and
projects can use it:

```bash
git clone https://github.com/Daxia437/pdf-to-mobi-clean.git \
  ~/.workbuddy/skills/pdf-to-mobi-clean
```

Then reload WorkBuddy. The skill will be listed as `pdf-to-mobi-clean`.

### 2.2 Agent install prompt

Give the following prompt to **any coding agent** (WorkBuddy, Claude Code,
Cursor, Codex, etc.) to have it install the skill for you. It is written to be
self-contained — the agent does not need any prior context.

```text
Install the `pdf-to-mobi-clean` skill from its public GitHub repository.

Repository: https://github.com/Daxia437/pdf-to-mobi-clean

Steps:
1. Determine the user-level skills directory for this environment:
   - WorkBuddy: ~/.workbuddy/skills/
   - Claude Code: ~/.claude/skills/
   - Cursor: ~/.cursor/skills/
   - Other agents: the agent's documented user-level skills directory.
   If unsure, ask the user rather than guessing.
2. Clone or copy the repository into `<skills-dir>/pdf-to-mobi-clean/`.
   The directory must contain SKILL.md at its root, plus scripts/ and references/.
   If the target already exists, back it up first (do not silently overwrite).
3. Verify the install:
   - SKILL.md exists and starts with YAML front matter containing `name: pdf-to-mobi-clean`.
   - scripts/ contains pipeline.py, pdf_to_mobi.py, qc_gate.py, kindle_sim.py.
   - references/qc_policy.md exists.
   - Run: python3 -m py_compile scripts/*.py  (all scripts must compile).
4. Check runtime dependencies:
   - calibre `ebook-convert` is available (or EBOOK_CONVERT is set to its path).
   - `pypdf` is importable, or the workbuddy-pdf CLI is available.
   Report any missing dependency and how to install it; do not attempt a
   system-wide install without the user's approval.
5. Confirm to the user that the skill is installed, list the installed path,
   and show the exact quick-start command from USER_MANUAL.md.

Do not modify the skill files. Do not download any ebook or PDF from the internet.
```

For WorkBuddy specifically, a shorter version also works:

```text
Install the skill from https://github.com/Daxia437/pdf-to-mobi-clean into
~/.workbuddy/skills/pdf-to-mobi-clean, verify SKILL.md and the four scripts,
then report the installed path and quick-start command.
```

---

## 3. Quick start

Recommended entry point — the staged, resumable pipeline:

```bash
python3 scripts/pipeline.py INPUT.pdf \
  --output-dir OUTPUT_DIR \
  --title "Book title" \
  --authors "Author name"
```

Single-shot alternative (no staging, no resume):

```bash
python3 scripts/pdf_to_mobi.py INPUT.pdf \
  --output-dir OUTPUT_DIR \
  --title "Book title" \
  --authors "Author name"
```

The pipeline prints a JSON report to stdout and progress lines to stderr.
Capture them separately if needed:

```bash
python3 scripts/pipeline.py INPUT.pdf --output-dir OUT \
  --title "Title" --authors "Author" > report.json 2> progress.log
```

### Options

| Flag | Meaning |
|------|---------|
| `--output-dir DIR` | Output directory (default: `<pdf>_pipeline` next to the PDF) |
| `--title TITLE` | Book title (default: PDF filename stem) |
| `--authors AUTHORS` | Author string (default: `Unknown`) |
| `--resume` | Skip stages already done (default behaviour) |
| `--force` | Re-run every stage from scratch |
| `--verbose` | Mirror per-stage logs to stderr |

---

## 4. The nine pipeline stages

| # | Stage | What it does |
|---|-------|--------------|
| 1 | `extract` | Extract text with workbuddy-pdf, falling back to pypdf |
| 2 | `clean` | Remove page markers/headers, join wrapped lines, rebuild paragraphs |
| 3 | `epub` | Build a clean EPUB with heading structure |
| 4 | `mobi` | Convert EPUB to Kindle MOBI with calibre |
| 5 | `verify` | Read the MOBI back and count residual artifacts |
| 6 | `qc` | Deterministic QC gate (PASS / REVIEW / FAIL) |
| 7 | `simulate` | Kindle reflow simulator, 4 devices × 3 font sizes |
| 8 | `gate` | Combine QC + simulator into a final decision |
| 9 | `package` | Write checksums and conversion report |

### Resume and invalidation

- A stage with status `done` whose outputs still exist is **skipped** on re-run.
- If a cached stage's outputs are missing, that stage **and all downstream
  stages** are re-run (the state records `invalidated_by`).
- If the input PDF, title, or authors differ from the cached run, **all stages
  are invalidated** automatically.
- `--force` bypasses all caching.

A second run on an unchanged input completes in milliseconds — all nine stages
are skipped.

### State and logs

Everything lives under `OUTPUT_DIR/.pipeline/`:

```
.pipeline/
├── state.json            # stage status, timing, outputs, invalidation
├── extracted.txt         # raw extracted text
├── verify.json           # MOBI readback artifact counts
├── gate.json             # final decision input
└── logs/
    ├── 01_extract.log
    ├── 02_clean.log
    └── ...
```

To start completely fresh: delete `OUTPUT_DIR/.pipeline/` or pass `--force`.

---

## 5. QC and the final decision

### QC gate (`qc_report.json`)

- **Critical** findings must be zero: page markers, running headers, drop-cap
  artifacts, replacement characters, no chapter headings, invalid EPUB,
  missing/empty MOBI, token missing ratio > 0.10.
- **Major** findings: at most three (empty/short chapters, token missing ratio
  > 0.02, many long paragraphs).
- **Minor** findings: recorded, not blocking.

Verdict logic: `FAIL` if any critical; `REVIEW` if > 3 major; otherwise `PASS`.

### Final decision (`pipeline_report.json`)

The `gate` stage is stricter than the QC gate alone:

| Decision | Meaning |
|----------|---------|
| `REJECT` | QC verdict `FAIL`, or any critical finding |
| `HOLD` | QC verdict `REVIEW`, or more than 30 long unbreakable tokens (reflow risk) |
| `RELEASE` | All automated gates passed |
| `INCOMPLETE` | A stage failed; `failed_stage` names it |

A QC `PASS` can still become a pipeline `HOLD` — intentional. The pipeline is
the release authority, not the QC gate alone. `RELEASE` still requires the
manual checklist and a real-device check before being called "official quality".

Failure behaviour: when a stage raises, the pipeline records the failure,
writes `pipeline_report.json` with `overall_decision: INCOMPLETE`, keeps all
completed stage state, and exits with code 2. Fix the cause and re-run without
`--force` to resume.

---

## 6. Kindle simulator

`kindle_sim.py` is a **heuristic**, not an official Kindle renderer. It converts
the MOBI to HTML, estimates pagination, and renders sample pages for:

- Kindle Paperwhite, Kindle Basic, Kindle App (Phone), Kindle App (Tablet)
- small / medium / large font scales (12 configurations)

It flags long unbreakable tokens and reports heading/paragraph block counts.
Use it to catch obvious overflow and reflow defects. For final acceptance, open
the MOBI in a real Kindle app/device and check TOC jumps, search, font scaling,
notes, and tables.

---

## 7. Output files

Given `INPUT.pdf` and `--output-dir OUT`:

```
OUT/
├── INPUT_clean.mobi                  # Kindle-ready MOBI
├── INPUT_clean.epub                  # Clean EPUB
├── INPUT_clean.txt                   # Cleaned text
├── INPUT_conversion_report.json      # Conversion metadata + checksums
├── INPUT_qc_report.json              # QC counts, verdict, findings
├── INPUT_qc_manual_checklist.md      # Human review checklist
├── INPUT_kindle_simulator.html       # Visual reflow simulator
├── INPUT_kindle_sim_report.json      # Simulator metrics
├── pipeline_report.json              # Machine-readable run summary + decision
├── PIPELINE_SUMMARY.md               # Human-readable run summary
├── SHA256SUMS                        # Checksums of deliverables
└── .pipeline/                        # Staging state and logs
```

---

## 8. Cleaning rules

Applied automatically:

- remove `<!-- Page N -->` markers;
- remove standalone page numbers and running headers containing `|` + page number;
- strip merged running-header prefixes from paragraph starts;
- join PDF-wrapped lines into paragraphs;
- join hyphenated words broken across lines;
- repair drop-cap artifacts such as `W e`, `I t`, `T he`, `S ome`;
- detect `CHAPTER N` headings and use the following lines as the chapter title;
- remove repeated chapter-title remnants from chapter bodies;
- infer section headings from short title-case lines;
- preserve tables, figures and endnotes as text.

Cleaning is heuristic. For a long book, spot-check the first chapter, a middle
chapter, notes, bibliography, and index.

---

## 9. Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `calibre ebook-convert not found` | calibre missing or not on PATH | Install calibre or set `EBOOK_CONVERT` |
| `No text extractor available` | pypdf missing and no workbuddy-pdf CLI | `python3 -m pip install pypdf` |
| Empty / near-empty output | Scanned PDF with no text layer | OCR the PDF first; this tool does not OCR |
| `overall_decision: HOLD` | Reflow risk or QC major findings | Read `pipeline_report.json` reasons; inspect simulator; run manual checklist |
| `overall_decision: INCOMPLETE` | A stage failed | Check `failed_stage` and `.pipeline/logs/NN_stage.log`, fix, re-run without `--force` |
| Stages re-run unexpectedly | Input/title/authors changed, or outputs missing | Expected invalidation; use `pipeline_report.json` `input_changed` to confirm |
| Garbled accents / ligatures | PDF font encoding | Manual text repair in `INPUT_clean.txt`, then re-run from `epub` (or edit and `--force`) |

---

## 10. Known limitations

- Not a publisher-quality ebook; no original styling, fonts, or semantic markup.
- Tables and figures are preserved as plain text, not reflowed layouts.
- Footnotes/endnotes are text, not clickable notes.
- The Kindle simulator is a heuristic estimate, not an official renderer.
- Text extraction quality depends entirely on the PDF's text layer.
- No OCR, no DRM removal, no download of copyrighted material.

---

## 11. License

See [LICENSE](LICENSE). This tool is provided as-is, for personal format shifting
of documents you are entitled to convert.
