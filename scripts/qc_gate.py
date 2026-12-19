#!/usr/bin/env python3
"""Quality gate for PDF-derived clean EPUB/MOBI output."""

import argparse
import html
import json
import re
import zipfile
from collections import Counter
from pathlib import Path

PAGE_MARKER = re.compile(r"<!-- Page \d+ -->")
PIPE_HEADER = re.compile(r"\|\s*(?:\d+|[ivxlcIVXLC]+)")
DROP_CAP = re.compile(r"\b(?:W e|I t|T he|Y ou|S ome|O nce|S uppose)\b")
CHAPTER = re.compile(r"^CHAPTER\s+\d+$")
TOKEN = re.compile(r"[A-Za-z][A-Za-z'’-]+")


def read(path):
    return Path(path).read_text(errors="ignore")


def count(pattern, text):
    return len(pattern.findall(text))


def token_counter(text):
    return Counter(t.lower() for t in TOKEN.findall(text))


def validate_epub(epub_path):
    issues = []
    try:
        with zipfile.ZipFile(epub_path) as z:
            names = z.namelist()
            if not names or names[0] != "mimetype":
                issues.append("EPUB mimetype is not first entry")
            else:
                info = z.getinfo("mimetype")
                if info.compress_type != zipfile.ZIP_STORED:
                    issues.append("EPUB mimetype is not stored uncompressed")
            if "OEBPS/book.xhtml" not in names:
                issues.append("EPUB missing OEBPS/book.xhtml")
            else:
                import xml.etree.ElementTree as ET
                try:
                    ET.fromstring(z.read("OEBPS/book.xhtml"))
                except Exception as exc:
                    issues.append(f"EPUB XHTML parse error: {exc}")
    except Exception as exc:
        issues.append(f"EPUB zip error: {exc}")
    return issues


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True, help="Raw extracted text")
    parser.add_argument("--clean", required=True, help="Cleaned text")
    parser.add_argument("--epub", required=True)
    parser.add_argument("--mobi", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--checklist", required=True)
    args = parser.parse_args()

    raw = read(args.raw)
    clean = read(args.clean)
    paragraphs = [p for p in clean.split("\n\n") if p.strip()]

    critical = []
    major = []
    minor = []

    checks = {
        "page_markers": count(PAGE_MARKER, clean),
        "pipe_headers": count(PIPE_HEADER, clean),
        "drop_cap_artifacts": count(DROP_CAP, clean),
        "replacement_chars": clean.count("\ufffd"),
        "empty_paragraphs": clean.count("\n\n\n"),
    }

    for name, value in checks.items():
        if value:
            critical.append(f"{name}={value}")

    chapters = [i for i, p in enumerate(paragraphs) if CHAPTER.match(p.strip())]
    chapter_count = len(chapters)
    heading_count = chapter_count + sum(
        1 for p in paragraphs if p in {"PREFACE", "ACKNOWLEDGMENTS", "CONTENTS", "NOTES", "BIBLIOGRAPHY", "INDEX"}
    )

    empty_chapters = []
    for i in chapters:
        if i + 2 >= len(paragraphs):
            empty_chapters.append(i)
            continue
        body = paragraphs[i + 2]
        if len(body) < 80:
            empty_chapters.append(i)

    long_paragraphs = sum(1 for p in paragraphs if len(p) > 4000)
    short_paragraphs = sum(
        1 for p in paragraphs if 0 < len(p) < 20 and not CHAPTER.match(p.strip())
    )

    raw_tokens = token_counter(raw)
    clean_tokens = token_counter(clean)
    missing = sum(max(0, n - clean_tokens.get(tok, 0)) for tok, n in raw_tokens.items())
    total = sum(raw_tokens.values()) or 1
    missing_ratio = missing / total

    boxes = sum(1 for p in paragraphs if re.match(r"^Box\s+\d+", p))
    figures = sum(1 for p in paragraphs if re.match(r"^Figure\s+\d+", p))
    tables = sum(1 for p in paragraphs if re.match(r"^Table\s+\d+", p))

    if chapter_count == 0:
        critical.append("no chapter headings detected")
    if empty_chapters:
        major.append(f"empty_or_short_chapters={len(empty_chapters)}")
    if missing_ratio > 0.10:
        critical.append(f"token_missing_ratio={missing_ratio:.3f}")
    elif missing_ratio > 0.02:
        major.append(f"token_missing_ratio={missing_ratio:.3f}")
    if long_paragraphs > 20:
        major.append(f"long_paragraphs={long_paragraphs}")
    if short_paragraphs > 50:
        minor.append(f"short_paragraphs={short_paragraphs}")

    epub_issues = validate_epub(args.epub)
    for issue in epub_issues:
        critical.append(issue)

    mobi = Path(args.mobi)
    if not mobi.exists() or mobi.stat().st_size == 0:
        critical.append("MOBI missing or empty")

    if critical:
        verdict = "FAIL"
    elif len(major) > 3:
        verdict = "REVIEW"
    else:
        verdict = "PASS"

    report = {
        "verdict": verdict,
        "thresholds": {
            "critical": "must be zero",
            "major": "at most three",
            "minor": "record only",
        },
        "counts": {
            **checks,
            "paragraphs": len(paragraphs),
            "chapters": chapter_count,
            "headings": heading_count,
            "empty_or_short_chapters": len(empty_chapters),
            "long_paragraphs": long_paragraphs,
            "short_paragraphs": short_paragraphs,
            "boxes": boxes,
            "figures": figures,
            "tables": tables,
            "token_missing_ratio": round(missing_ratio, 4),
        },
        "critical": critical,
        "major": major,
        "minor": minor,
    }

    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2))

    checklist = f"""# QC manual checklist

Verdict: **{verdict}**

## Automated summary

- Critical: {len(critical)}
- Major: {len(major)}
- Minor: {len(minor)}
- Chapters: {chapter_count}
- Boxes / Figures / Tables: {boxes} / {figures} / {tables}
- Token missing ratio: {missing_ratio:.4f}

## Mandatory human review

- [ ] Front matter: title page, copyright, preface, acknowledgments
- [ ] Table of contents: no page-header contamination
- [ ] First chapter opening: no duplicated title, no drop-cap artifacts
- [ ] Middle chapter opening and closing
- [ ] Last chapter opening and closing
- [ ] Notes section: first, middle, last pages
- [ ] Bibliography
- [ ] Index: first, middle, last pages
- [ ] All tables and figure captions
- [ ] Kindle simulator: Paperwhite / Basic / Phone / Tablet at small, medium, large font
- [ ] Search works in Kindle app
- [ ] TOC links jump correctly

## Blocking defects

{chr(10).join('- ' + x for x in critical) if critical else '- None'}

## Major defects to review

{chr(10).join('- ' + x for x in major) if major else '- None'}
"""
    Path(args.checklist).write_text(checklist)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
