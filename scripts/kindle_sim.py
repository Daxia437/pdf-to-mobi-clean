#!/usr/bin/env python3
"""Generate a Kindle-like layout simulator and report from a MOBI file."""

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

PROFILES = {
    "paperwhite": {"label": "Kindle Paperwhite", "width": 1072, "height": 1448, "font": 19, "margin": 64, "cpl": 70},
    "basic": {"label": "Kindle Basic", "width": 600, "height": 800, "font": 16, "margin": 32, "cpl": 52},
    "phone": {"label": "Kindle App - Phone", "width": 390, "height": 844, "font": 16, "margin": 20, "cpl": 42},
    "tablet": {"label": "Kindle App - Tablet", "width": 800, "height": 1200, "font": 18, "margin": 48, "cpl": 64},
}
SCALES = {"small": 0.85, "medium": 1.0, "large": 1.2}


class BookParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks = []
        self.current_tag = None
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in {"h1", "h2", "h3", "p", "li", "blockquote"}:
            self.current_tag = tag
            self.buf = []

    def handle_endtag(self, tag):
        if tag == self.current_tag:
            text = " ".join("".join(self.buf).split())
            if text:
                self.blocks.append((tag, text))
            self.current_tag = None
            self.buf = []

    def handle_data(self, data):
        if self.current_tag:
            self.buf.append(data)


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
    raise RuntimeError("ebook-convert not found")


def mobi_to_blocks(mobi, workdir):
    ec = find_ebook_convert()
    out_dir = workdir / "sim_oeb"
    result = subprocess.run([str(ec), str(mobi), str(out_dir)], capture_output=True, text=True)
    if result.returncode != 0 or not out_dir.exists():
        raise RuntimeError(f"MOBI to OEB failed: {result.stderr}")
    html_files = sorted(out_dir.rglob("*.html"))
    if not html_files:
        raise RuntimeError("MOBI to OEB produced no HTML files")
    parser = BookParser()
    for path in html_files:
        parser.feed(path.read_text(errors="ignore"))
    return parser.blocks


def paginate(blocks, cpl, lines_per_page):
    chars_per_page = cpl * lines_per_page
    pages = []
    current = []
    count = 0
    for tag, text in blocks:
        if tag.startswith("h"):
            if current:
                pages.append(current)
                current = []
                count = 0
            current.append((tag, text))
            count += min(len(text), cpl)
            continue
        if count + len(text) > chars_per_page and current:
            pages.append(current)
            current = []
            count = 0
        current.append((tag, text))
        count += len(text)
    if current:
        pages.append(current)
    return pages


def sample_indices(page_count):
    if page_count <= 6:
        return list(range(page_count))
    return sorted(set([
        0, 1, page_count // 4, page_count // 2,
        min(page_count - 2, page_count * 3 // 4), page_count - 1,
    ]))


def render_page(page, profile, scale, page_no, total_pages):
    width = profile["width"]
    height = profile["height"]
    font = int(profile["font"] * scale)
    margin = int(profile["margin"] * scale)
    parts = []
    for tag, text in page:
        if tag == "h1":
            parts.append(f'<h1>{html.escape(text)}</h1>')
        elif tag == "h2":
            parts.append(f'<h2>{html.escape(text)}</h2>')
        elif tag == "h3":
            parts.append(f'<h3>{html.escape(text)}</h3>')
        else:
            parts.append(f'<p>{html.escape(text)}</p>')
    return f"""
<div class="device" style="width:{width}px;height:{height}px;padding:{margin}px;font-size:{font}px">
  <div class="device-meta">{profile['label']} · {page_no + 1}/{total_pages} · font {font}px</div>
  {''.join(parts)}
</div>
"""


def build_html(blocks, profiles, scales, out_path):
    normalized = []
    for tag, text in blocks:
        if tag == "p" and (
            re.match(r"^CHAPTER\s+\d+$", text)
            or text in {"PREFACE", "ACKNOWLEDGMENTS", "CONTENTS", "NOTES", "BIBLIOGRAPHY", "INDEX"}
        ):
            normalized.append(("h1", text))
        else:
            normalized.append((tag, text))
    blocks = normalized
    all_text = "\n".join(text for _, text in blocks)
    long_tokens = [t for t in re.findall(r"\S+", all_text) if len(t) > 30]
    report = {
        "profiles": {},
        "long_unbreakable_tokens": len(long_tokens),
        "long_token_examples": long_tokens[:10],
        "heading_blocks": sum(1 for tag, _ in blocks if tag.startswith("h")),
        "paragraph_blocks": sum(1 for tag, _ in blocks if tag == "p"),
        "blocks": len(blocks),
    }

    sections = []
    for pname, profile in profiles.items():
        lines_per_page = max(12, int((profile["height"] - 2 * profile["margin"]) / (profile["font"] * 1.45)))
        for sname, scale in scales.items():
            cpl = max(20, int(profile["cpl"] / scale))
            pages = paginate(blocks, cpl, lines_per_page)
            report["profiles"][f"{pname}_{sname}"] = {
                "estimated_pages": len(pages),
                "chars_per_line": cpl,
                "lines_per_page": lines_per_page,
            }
            for idx in sample_indices(len(pages)):
                sections.append(render_page(pages[idx], profile, scale, idx, len(pages)))

    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Kindle layout simulator</title>
<style>
body {{ font-family: Georgia, serif; background: #f6f6f6; margin: 24px; color: #111; }}
.grid {{ display: flex; flex-wrap: wrap; gap: 24px; align-items: flex-start; }}
.device {{ background: #fff; border: 1px solid #bbb; overflow: hidden; box-sizing: border-box; line-height: 1.45; }}
.device-meta {{ font: 12px sans-serif; color: #666; border-bottom: 1px solid #ddd; margin-bottom: 12px; padding-bottom: 6px; }}
h1 {{ font-size: 1.6em; margin: 0 0 0.6em; }}
h2 {{ font-size: 1.3em; margin: 0 0 0.5em; }}
h3 {{ font-size: 1.1em; margin: 0 0 0.4em; }}
p {{ margin: 0 0 0.8em; }}
</style></head><body>
<h1>Kindle layout simulator</h1>
<p>This is a heuristic page simulator, not an official Kindle renderer. Use it for overflow and reflow checks.</p>
<div class="grid">{''.join(sections)}</div>
</body></html>"""
    out_path.write_text(doc)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mobi", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    outdir = Path(args.output_dir).expanduser().resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kindle-sim-") as tmp:
        blocks = mobi_to_blocks(Path(args.mobi).expanduser().resolve(), Path(tmp))
    simulator = outdir / "kindle_simulator.html"
    report = build_html(blocks, PROFILES, SCALES, simulator)
    report_path = outdir / "kindle_sim_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({"simulator": str(simulator), "report": str(report_path), **report}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
