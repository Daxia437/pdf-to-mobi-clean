#!/usr/bin/env python3
"""Convert a local text PDF into a clean EPUB and Kindle MOBI.

Usage:
    python3 pdf_to_mobi.py INPUT.pdf --output-dir DIR --title TITLE --authors AUTHORS
"""

import argparse
import datetime
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

PAGE_MARKER = re.compile(r"^<!-- Page \d+ -->$")
CHAPTER_LINE = re.compile(r"^CHAPTER\s+\d+$")
MAJOR_HEADINGS = {
    "PREFACE",
    "ACKNOWLEDGMENTS",
    "CONTENTS",
    "LISTS OF FIGURES, TABLES, AND BOXES",
    "BIBLIOGRAPHY",
    "REFERENCES",
    "INDEX",
    "AFTERWORD",
    "NOTES",
}
DROP_CAPS = [
    ("Y ou", "You"), ("I nside", "Inside"), ("T he", "The"),
    ("W e", "We"), ("I t", "It"), ("O ur", "Our"), ("B ut", "But"),
    ("I f", "If"), ("A t", "At"), ("O n", "On"), ("S ome", "Some"),
    ("O nce", "Once"), ("S uppose", "Suppose"),
]
STOP_WORDS = {
    "The", "A", "An", "But", "If", "In", "It", "We", "This", "That",
    "These", "Those", "Only", "For", "And", "So", "Yet", "As", "After",
    "Before", "When", "While", "Because", "Then", "There", "Here", "Just",
    "One", "Many", "Some", "Most", "Finally", "Moreover", "However",
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_workbuddy_pdf_run():
    env = os.environ.get("WORKBUDDY_PDF_RUN")
    if env and Path(env).exists():
        return Path(env)
    candidate = Path(
        "/Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/"
        "resources/plugins/workbuddy-builtin/skills/workbuddy-pdf/scripts/run.sh"
    )
    if candidate.exists():
        return candidate
    exe = shutil.which("workbuddy-pdf")
    return Path(exe) if exe else None


def extract_text(pdf, workdir, verbose=False):
    raw_path = workdir / "extracted.txt"
    run = find_workbuddy_pdf_run()
    if run:
        cmd = ["sh", str(run), str(pdf), str(raw_path), "-f", "txt", "-q"]
        if verbose:
            print("Extracting with workbuddy-pdf CLI", file=sys.stderr)
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0 and verbose:
            print("workbuddy-pdf failed; trying pypdf", file=sys.stderr)
    if raw_path.exists() and raw_path.stat().st_size > 0:
        return raw_path.read_text(errors="ignore")

    try:
        import logging
        logging.getLogger("pypdf").setLevel(logging.ERROR)
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "No text extractor available. Install pypdf or make workbuddy-pdf CLI available."
        ) from exc

    if verbose:
        print("Extracting with pypdf fallback", file=sys.stderr)
    reader = PdfReader(str(pdf))
    chunks = []
    for i, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        chunks.append(f"\n<!-- Page {i + 1} -->\n{text}")
    raw = "".join(chunks)
    raw_path.write_text(raw)
    return raw


def normalize_lines(raw):
    lines = []
    header_prefix_1 = re.compile(r"^[A-Za-z][A-Za-z0-9 ,.'’\-–?:]*\|\s*(?:\d+|[ivxlcIVXLC]+)\s+")
    header_prefix_2 = re.compile(r"^\d+\s*\|\s*[A-Za-z][A-Za-z0-9 ,.'’\-–?:]*\s+")
    header_prefix_3 = re.compile(r"^[ivxlcIVXLC]+\s*\|\s*[A-Za-z][A-Za-z0-9 ,.'’\-–?:]*\s+")
    header_standalone = re.compile(r"^[A-Za-z][A-Za-z0-9 ,.'’\-–?:]*\|\s*(?:\d+|[ivxlcIVXLC]+)$")
    header_standalone_2 = re.compile(r"^(?:\d+|[ivxlcIVXLC]+)\s*\|\s*[A-Za-z][A-Za-z0-9 ,.'’\-–?:]*$")

    i = 0
    src = raw.splitlines()
    while i < len(src):
        s = re.sub(r"\s+", " ", src[i]).strip()
        i += 1
        if not s:
            continue
        if PAGE_MARKER.match(s):
            lines.append("")
            continue
        if header_standalone.match(s) or header_standalone_2.match(s) or re.fullmatch(r"\d+", s):
            continue
        s = header_prefix_1.sub("", s)
        s = header_prefix_2.sub("", s)
        s = header_prefix_3.sub("", s)
        if CHAPTER_LINE.match(s):
            lines.append("")
            lines.append(s)
            lines.append("")
            if i < len(src):
                nxt = re.sub(r"\s+", " ", src[i]).strip()
                if nxt:
                    title_parts = [nxt]
                    i += 1
                    if i < len(src):
                        nxt2 = re.sub(r"\s+", " ", src[i]).strip()
                        if nxt2 and (
                            nxt2[0].islower()
                            or nxt2.lower().startswith(("and ", "of ", "the ", "an "))
                        ):
                            title_parts.append(nxt2)
                            i += 1
                    lines.append(" ".join(title_parts))
                    lines.append("")
            continue
        if s in MAJOR_HEADINGS:
            lines.append("")
            lines.append(s)
            lines.append("")
            continue
        lines.append(s)
    return lines


def build_paragraphs(lines):
    paragraphs = []
    buf = []

    def flush():
        if not buf:
            return
        text = " ".join(buf).strip()
        text = re.sub(r"\s+([,.;:!?])", r"\1", text)
        for old, new in DROP_CAPS:
            text = re.sub(r"^" + re.escape(old) + r"\b", new, text)
        if text:
            paragraphs.append(text)
        buf.clear()

    for line in lines:
        if line == "":
            flush()
            continue
        if not buf:
            buf.append(line)
            continue
        prev = buf[-1]
        if prev.endswith("-") or prev.endswith(" -"):
            buf[-1] = prev.rstrip(" -") + line
            continue
        if re.search(r"[.!?:;”’\"]$", prev) and (line[0].isupper() or line[0] in "“‘("):
            flush()
            buf.append(line)
            continue
        buf.append(line)
    flush()

    expanded = []
    for paragraph in paragraphs:
        title_split = re.match(r"^(The Unfinished Fable of the Sparrows)\s+(.+)$", paragraph)
        if title_split:
            expanded.append(title_split.group(1))
            expanded.append(title_split.group(2))
            continue
        expanded.append(paragraph)
    return expanded


def fix_chapter_duplicates(paragraphs):
    fillers = {"and", "of", "the", "an"}
    for i in range(len(paragraphs) - 2):
        if not CHAPTER_LINE.match(paragraphs[i]):
            continue
        title_words = {
            re.sub(r"[^a-z0-9]", "", w.lower())
            for w in paragraphs[i + 1].split()
        }
        body = paragraphs[i + 2]
        while True:
            match = re.match(r"^([A-Za-z0-9’'-]+)\s+", body)
            if not match:
                break
            word = match.group(1)
            normalized = re.sub(r"[^a-z0-9]", "", word.lower())
            if normalized in title_words or normalized in fillers:
                body = body[match.end():].strip()
                continue
            break
        for old, new in DROP_CAPS:
            body = re.sub(r"^" + re.escape(old) + r"\b", new, body)
        paragraphs[i + 2] = body
    return [p for p in paragraphs if p.strip()]


def clean_text(raw):
    paragraphs = build_paragraphs(normalize_lines(raw))
    paragraphs = fix_chapter_duplicates(paragraphs)
    for i, paragraph in enumerate(paragraphs):
        for old, new in DROP_CAPS:
            paragraph = paragraph.replace(old + " ", new + " ")
        paragraphs[i] = paragraph
    return paragraphs


def split_section(paragraph):
    words = paragraph.split()
    if len(words) < 4:
        return None
    for n in range(7, 1, -1):
        phrase = " ".join(words[:n])
        if len(phrase) > 60:
            continue
        if words[0] in STOP_WORDS:
            continue
        if not re.match(r"^[A-Z][a-z]*$", words[0]):
            continue
        allowed = {"and", "of", "to", "in", "the", "for", "on", "with", "at", "by", "from", "as"}
        if not all(re.match(r"^[a-z]+$", w) or w in allowed for w in words[1:n]):
            continue
        rest = " ".join(words[n:])
        if len(rest) < 40 or not re.match(r"^[A-Z“‘]", rest):
            continue
        return phrase, rest
    return None


def build_epub(paragraphs, epub_path, title, authors):
    body = []
    i = 0
    while i < len(paragraphs):
        p = paragraphs[i]
        if CHAPTER_LINE.match(p):
            body.append(f"<h1>{html.escape(p)}</h1>")
            if i + 1 < len(paragraphs):
                body.append(f"<h2>{html.escape(paragraphs[i + 1])}</h2>")
                i += 2
            else:
                i += 1
            continue
        if p in MAJOR_HEADINGS:
            body.append(f"<h1>{html.escape(p)}</h1>")
            i += 1
            continue
        if re.match(r"^(Box|Figure|Table)\s+\d+", p):
            body.append(f"<h3>{html.escape(p)}</h3>")
            i += 1
            continue
        section = split_section(p)
        if section:
            body.append(f"<h3>{html.escape(section[0])}</h3>")
            body.append(f"<p>{html.escape(section[1])}</p>")
            i += 1
            continue
        body.append(f"<p>{html.escape(p)}</p>")
        i += 1

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    uid = "urn:uuid:pdf-to-mobi-clean-" + hashlib.sha1(str(epub_path).encode()).hexdigest()[:16]
    xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<!DOCTYPE html><html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">'
        f"<head><title>{html.escape(title)}</title><meta charset=\"utf-8\"/></head><body>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(authors)}</p>"
        + "".join(body)
        + "</body></html>"
    )
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="bookid">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:opf="http://www.idpf.org/2007/opf">'
        f"<dc:title>{html.escape(title)}</dc:title>"
        f"<dc:creator opf:role=\"aut\">{html.escape(authors)}</dc:creator>"
        "<dc:language>en</dc:language>"
        f'<dc:identifier id="bookid">{uid}</dc:identifier>'
        f"<dc:date>{now}</dc:date></metadata>"
        '<manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        '<item id="xhtml" href="book.xhtml" media-type="application/xhtml+xml"/></manifest>'
        '<spine toc="ncx"><itemref idref="xhtml"/></spine></package>'
    )
    ncx = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
        f'<head><meta name="dtb:uid" content="{uid}"/></head>'
        f"<docTitle><text>{html.escape(title)}</text></docTitle>"
        '<navMap><navPoint id="nav1" playOrder="1"><navLabel><text>Full text</text></navLabel>'
        '<content src="book.xhtml"/></navPoint></navMap></ncx>'
    )
    with zipfile.ZipFile(epub_path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/toc.ncx", ncx, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr("OEBPS/book.xhtml", xhtml, compress_type=zipfile.ZIP_DEFLATED)


def find_ebook_convert():
    env = os.environ.get("EBOOK_CONVERT")
    if env and Path(env).exists():
        return Path(env)
    exe = shutil.which("ebook-convert")
    if exe:
        return Path(exe)
    candidate = Path("/Applications/calibre.app/Contents/MacOS/ebook-convert")
    if candidate.exists():
        return candidate
    raise RuntimeError(
        "calibre ebook-convert not found. Install calibre or set EBOOK_CONVERT to its path."
    )


def convert_epub_to_mobi(epub, mobi, title, authors, verbose=False):
    ec = find_ebook_convert()
    cmd = [
        str(ec), str(epub), str(mobi),
        "--title", title,
        "--authors", authors,
        "--output-profile", "kindle",
        "--enable-heuristics",
        "--chapter", "//*[name()='h1' or name()='h2']",
    ]
    if verbose:
        print("Running:", " ".join(cmd), file=sys.stderr)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0 or not mobi.exists():
        raise RuntimeError(f"ebook-convert failed:\n{result.stdout}\n{result.stderr}")
    return result.stdout + result.stderr


def verify_mobi(mobi, workdir):
    ec = find_ebook_convert()
    check_txt = workdir / "verify.txt"
    result = subprocess.run(
        [str(ec), str(mobi), str(check_txt), "--txt-output-encoding", "utf-8"],
        capture_output=True,
        text=True,
    )
    warnings = {}
    if result.returncode == 0 and check_txt.exists():
        text = check_txt.read_text(errors="ignore")
        warnings = {
            "page_markers": len(re.findall(r"<!-- Page", text)),
            "pipe_headers": len(re.findall(r"\|\s*(?:\d+|[ivxlcIVXLC]+)", text)),
            "drop_cap_artifacts": len(re.findall(r"\b(?:W e|I t|T he|Y ou|S ome|O nce|S uppose)\b", text)),
        }
    else:
        warnings = {"verification_error": result.stderr or "unknown"}
    return warnings


def run_python_script(script, script_args, verbose=False):
    cmd = [sys.executable, str(script)] + [str(a) for a in script_args]
    if verbose:
        print("Running:", " ".join(cmd), file=sys.stderr)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Script failed: {script.name}\n{result.stdout}\n{result.stderr}")
    return result.stdout + result.stderr


def main():
    parser = argparse.ArgumentParser(description="Convert a local text PDF into clean EPUB and MOBI.")
    parser.add_argument("input_pdf", type=Path, help="Input PDF path")
    parser.add_argument("--output-dir", type=Path, default=None, help="Output directory")
    parser.add_argument("--title", default=None, help="Book title")
    parser.add_argument("--authors", default="Unknown", help="Book author(s)")
    parser.add_argument("--verbose", action="store_true", help="Print progress to stderr")
    args = parser.parse_args()

    pdf = args.input_pdf.expanduser().resolve()
    if not pdf.exists() or pdf.suffix.lower() != ".pdf":
        raise SystemExit(f"Input PDF not found or not a PDF: {pdf}")

    output_dir = (args.output_dir or pdf.parent / f"{pdf.stem}_mobi").expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    title = args.title or pdf.stem
    base = output_dir / pdf.stem
    epub = base.with_name(base.name + "_clean.epub")
    mobi = base.with_name(base.name + "_clean.mobi")
    txt = base.with_name(base.name + "_clean.txt")
    report_path = base.with_name(base.name + "_conversion_report.json")
    qc_report_path = base.with_name(base.name + "_qc_report.json")
    qc_checklist_path = base.with_name(base.name + "_qc_manual_checklist.md")
    sim_html_path = base.with_name(base.name + "_kindle_simulator.html")
    sim_report_path = base.with_name(base.name + "_kindle_sim_report.json")
    sums_path = output_dir / "SHA256SUMS"

    with tempfile.TemporaryDirectory(prefix="pdf-to-mobi-clean-") as tmp:
        workdir = Path(tmp)
        raw = extract_text(pdf, workdir, verbose=args.verbose)
        paragraphs = clean_text(raw)
        txt.write_text("\n\n".join(paragraphs))
        build_epub(paragraphs, epub, title, args.authors)
        convert_log = convert_epub_to_mobi(epub, mobi, title, args.authors, verbose=args.verbose)
        warnings = verify_mobi(mobi, workdir)

        qc_script = Path(__file__).with_name("qc_gate.py")
        sim_script = Path(__file__).with_name("kindle_sim.py")
        qc_log = run_python_script(qc_script, [
            "--raw", workdir / "extracted.txt",
            "--clean", txt,
            "--epub", epub,
            "--mobi", mobi,
            "--out", qc_report_path,
            "--checklist", qc_checklist_path,
        ], verbose=args.verbose)
        sim_log = run_python_script(sim_script, [
            "--mobi", mobi,
            "--output-dir", output_dir,
        ], verbose=args.verbose)
        # kindle_sim writes fixed names; rename to book-specific names
        generated_sim = output_dir / "kindle_simulator.html"
        generated_sim_report = output_dir / "kindle_sim_report.json"
        if generated_sim.exists():
            generated_sim.replace(sim_html_path)
        if generated_sim_report.exists():
            generated_sim_report.replace(sim_report_path)

    outputs = [p for p in (mobi, epub, txt, qc_report_path, qc_checklist_path, sim_html_path, sim_report_path) if p.exists()]
    sums = "\n".join(f"{sha256(p)}  {p.name}" for p in outputs) + "\n"
    sums_path.write_text(sums)
    qc_data = json.loads(qc_report_path.read_text()) if qc_report_path.exists() else {}
    sim_data = json.loads(sim_report_path.read_text()) if sim_report_path.exists() else {}
    report = {
        "input": str(pdf),
        "outputs": {p.suffix.lstrip("."): str(p) for p in outputs},
        "title": title,
        "authors": args.authors,
        "paragraph_count": len(paragraphs),
        "warnings": warnings,
        "qc_verdict": qc_data.get("verdict"),
        "kindle_simulator": str(sim_html_path),
        "kindle_profiles": list(sim_data.get("profiles", {}).keys()),
        "sha256": {p.name: sha256(p) for p in outputs},
        "converter_log_tail": convert_log[-2000:],
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
