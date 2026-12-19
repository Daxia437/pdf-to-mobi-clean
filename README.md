# pdf-to-mobi-clean

A WorkBuddy skill (also usable as standalone scripts) that converts a local,
text-based PDF into a clean Kindle MOBI and EPUB, runs a deterministic QC gate,
and generates a Kindle-like layout simulator — all through a **staged,
resumable pipeline** with a final RELEASE / HOLD / REJECT decision.

## Why

A print PDF is a layout artifact: page markers, running headers, hard-wrapped
lines and drop-cap letters do not survive conversion to a reflowable ebook.
This tool removes those artifacts, rebuilds paragraphs and headings, verifies
the result, and gives you an explicit release decision instead of a silent
"success".

## Install

```bash
git clone https://github.com/Daxia437/pdf-to-mobi-clean.git \
  ~/.workbuddy/skills/pdf-to-mobi-clean
```

Reload WorkBuddy; the skill `pdf-to-mobi-clean` is ready. See
[USER_MANUAL.md](USER_MANUAL.md) section 2 for other agents and an **agent
install prompt** you can copy verbatim.

## Quick start

```bash
python3 scripts/pipeline.py INPUT.pdf \
  --output-dir OUT --title "Book title" --authors "Author"
```

Common flags: `--force` (re-run all stages), `--resume` (default), `--verbose`.

## What you get

- `INPUT_clean.mobi`, `INPUT_clean.epub`, `INPUT_clean.txt`
- `INPUT_qc_report.json`, `INPUT_qc_manual_checklist.md`
- `INPUT_kindle_simulator.html`, `INPUT_kindle_sim_report.json`
- `pipeline_report.json`, `PIPELINE_SUMMARY.md`, `SHA256SUMS`
- `.pipeline/` with per-stage state and logs (enables resume)

## Pipeline at a glance

```
extract -> clean -> epub -> mobi -> verify -> qc -> simulate -> gate -> package
```

Each stage is cached. Re-running skips completed stages; a missing output or a
changed input invalidates that stage and its downstream stages. The `gate`
stage merges QC and simulator findings into `overall_decision`:

- `REJECT` — QC FAIL or any critical finding
- `HOLD` — QC REVIEW or > 30 long unbreakable tokens
- `RELEASE` — all automated gates passed
- `INCOMPLETE` — a stage failed (see `failed_stage`)

## Requirements

- Python 3.10+
- text-based PDF (no scanned images / OCR)
- [calibre](https://calibre-ebook.com/) `ebook-convert`
- `pypdf` (fallback text extractor)

## Contents

| Path | Purpose |
|------|---------|
| `SKILL.md` | Skill manifest and description |
| `scripts/pipeline.py` | Recommended entry point: staged, resumable orchestrator |
| `scripts/pdf_to_mobi.py` | Single-shot converter (no staged state) |
| `scripts/qc_gate.py` | Deterministic QC gate |
| `scripts/kindle_sim.py` | Heuristic Kindle reflow simulator |
| `references/qc_policy.md` | Acceptance thresholds and decision semantics |
| `USER_MANUAL.md` | Full user manual including agent install prompt |
| `LICENSE` | MIT License |

## Caveats

This is a personal format-shift tool, not a publisher-grade ebook generator.
It cannot reproduce official styling, fonts, footnotes or tables from a PDF,
and it does not perform OCR, DRM removal, or any downloading of copyrighted
material. Only convert documents you are entitled to convert.

## License

MIT — see [LICENSE](LICENSE).
