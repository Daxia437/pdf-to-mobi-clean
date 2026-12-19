#!/usr/bin/env python3
"""Staged, resumable pipeline for PDF -> clean MOBI with QC and Kindle simulation.

Stages:
    extract -> clean -> epub -> mobi -> verify -> qc -> simulate -> gate -> package

Each stage records status, duration, inputs, outputs and a log under
OUTPUT_DIR/.pipeline/. A completed stage is skipped on re-run unless --force
is given, so an interrupted run can be resumed without redoing work.

Final decision is one of RELEASE / HOLD / REJECT, derived from the QC verdict
and the Kindle simulator metrics (see release_decision).

Usage:
    python3 pipeline.py INPUT.pdf --output-dir DIR --title TITLE --authors AUTHORS
    python3 pipeline.py INPUT.pdf --output-dir DIR --resume
    python3 pipeline.py INPUT.pdf --output-dir DIR --force
"""

import argparse
import contextlib
import datetime
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import pdf_to_mobi as conv  # noqa: E402

VERSION = 1
STAGES = [
    ("extract", "Extract text from PDF"),
    ("clean", "Clean artifacts and rebuild paragraphs"),
    ("epub", "Build clean EPUB"),
    ("mobi", "Convert EPUB to Kindle MOBI"),
    ("verify", "Read back MOBI and check artifacts"),
    ("qc", "Run deterministic QC gate"),
    ("simulate", "Generate Kindle layout simulator"),
    ("gate", "Compute final release decision"),
    ("package", "Write checksums and conversion report"),
]
STAGE_ORDER = [name for name, _ in STAGES]


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class Tee:
    """Write to multiple streams, ignoring streams that are closed."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            try:
                stream.write(text)
            except Exception:
                pass

    def flush(self):
        for stream in self.streams:
            try:
                stream.flush()
            except Exception:
                pass

    def isatty(self):
        return False


def release_decision(qc, sim):
    """Derive a final release decision from QC and simulator reports."""
    verdict = qc.get("verdict", "UNKNOWN")
    critical = qc.get("critical", []) or []
    major = qc.get("major", []) or []
    long_tokens = int(sim.get("long_unbreakable_tokens", 0) or 0)

    if verdict == "FAIL" or critical:
        reasons = ["QC gate failed"] + [f"Critical: {x}" for x in critical]
        return "REJECT", reasons

    decision = "RELEASE"
    reasons = []
    if verdict == "REVIEW":
        decision = "HOLD"
        reasons.append("QC verdict REVIEW: human inspection required")
    if major:
        reasons.append(f"{len(major)} major finding(s): " + "; ".join(major))
    if long_tokens > 30:
        if decision == "RELEASE":
            decision = "HOLD"
        reasons.append(f"Simulator flagged {long_tokens} long unbreakable tokens")
    if not reasons:
        reasons.append("All automated gates passed")
    return decision, reasons


class Pipeline:
    def __init__(self, pdf, output_dir, title, authors, force=False, verbose=False):
        self.pdf = pdf
        self.output_dir = output_dir
        self.title = title
        self.authors = authors
        self.force = force
        self.verbose = verbose

        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.work = self.output_dir / ".pipeline"
        self.logs = self.work / "logs"
        self.work.mkdir(parents=True, exist_ok=True)
        self.logs.mkdir(parents=True, exist_ok=True)
        self.state_path = self.work / "state.json"

        stem = pdf.stem
        base = output_dir / stem
        self.epub = base.with_name(base.name + "_clean.epub")
        self.mobi = base.with_name(base.name + "_clean.mobi")
        self.txt = base.with_name(base.name + "_clean.txt")
        self.conversion_report = base.with_name(base.name + "_conversion_report.json")
        self.qc_report = base.with_name(base.name + "_qc_report.json")
        self.qc_checklist = base.with_name(base.name + "_qc_manual_checklist.md")
        self.sim_html = base.with_name(base.name + "_kindle_simulator.html")
        self.sim_report = base.with_name(base.name + "_kindle_sim_report.json")
        self.sums = output_dir / "SHA256SUMS"
        self.pipeline_report = output_dir / "pipeline_report.json"
        self.pipeline_summary = output_dir / "PIPELINE_SUMMARY.md"

        self.started_at = now_iso()
        self.start_time = time.time()
        self.state = self.load_state()
        previous = (
            self.state.get("input"),
            self.state.get("title"),
            self.state.get("authors"),
        )
        current = (str(pdf), title, authors)
        self.input_changed = bool(self.state) and previous != current
        if self.input_changed:
            # Different book or metadata: cached stages are no longer valid.
            self.state["stages"] = {}
        self.state["version"] = VERSION
        self.state["input"], self.state["title"], self.state["authors"] = current
        self.state.setdefault("stages", {})
        self.state.setdefault("started_at", self.started_at)

    def load_state(self):
        if self.state_path.exists():
            try:
                data = json.loads(self.state_path.read_text())
                if isinstance(data, dict) and data.get("version") == VERSION:
                    return data
            except Exception:
                pass
        return {}

    def save_state(self):
        self.state["updated_at"] = now_iso()
        self.state_path.write_text(json.dumps(self.state, ensure_ascii=False, indent=2))

    def stage_done(self, name, info):
        if self.force:
            return False
        if info.get("status") != "done":
            return False
        outputs = info.get("outputs", [])
        if not outputs:
            return True
        for raw in outputs:
            path = Path(raw)
            if not path.exists() or (path.is_file() and path.stat().st_size == 0):
                return False
        return True

    def invalidate_from(self, name):
        """Mark a stage and every downstream stage as pending."""
        start = STAGE_ORDER.index(name)
        for downstream in STAGE_ORDER[start:]:
            info = self.state["stages"].get(downstream)
            if info and info.get("status") == "done":
                info["status"] = "pending"
                info["invalidated_by"] = name
                info.pop("result", None)

    def execute(self, name, desc, fn):
        idx = STAGE_ORDER.index(name) + 1
        info = self.state["stages"].get(name, {})
        if self.stage_done(name, info):
            print(f"[{idx}/{len(STAGES)}] {name}: SKIP (done, use --force to rerun)", file=sys.stderr)
            return info.get("result")
        if info.get("status") == "done":
            # Cached stage whose outputs vanished: rerun it and all downstream.
            self.invalidate_from(name)
        log_path = self.logs / f"{idx:02d}_{name}.log"
        print(f"[{idx}/{len(STAGES)}] {name}: {desc}", file=sys.stderr)
        began = time.time()
        with log_path.open("w") as logf:
            tee = Tee(logf, sys.stderr) if self.verbose else Tee(logf)
            with contextlib.redirect_stdout(tee), contextlib.redirect_stderr(tee):
                try:
                    result = fn()
                    status, error = "done", None
                except Exception as exc:
                    status, error = "failed", f"{type(exc).__name__}: {exc}"
                    self.state["stages"][name] = {
                        "status": status,
                        "error": error,
                        "started_at": now_iso(),
                        "duration_s": round(time.time() - began, 3),
                        "log": str(log_path),
                    }
                    self.save_state()
                    raise

        self.state["stages"][name] = {
            "status": "done",
            "started_at": now_iso(),
            "duration_s": round(time.time() - began, 3),
            "log": str(log_path),
            "result": result,
            "outputs": result.get("_outputs", []) if isinstance(result, dict) else [],
        }
        self.save_state()
        return result

    # ---- stage implementations -------------------------------------------------

    def stage_extract(self):
        raw = conv.extract_text(self.pdf, self.work, verbose=self.verbose)
        path = self.work / "extracted.txt"
        if not path.exists():
            path.write_text(raw)
        return {"chars": len(raw), "path": str(path), "_outputs": [str(path)]}

    def stage_clean(self):
        raw = (self.work / "extracted.txt").read_text(errors="ignore")
        paragraphs = conv.clean_text(raw)
        self.txt.write_text("\n\n".join(paragraphs))
        return {"paragraphs": len(paragraphs), "path": str(self.txt), "_outputs": [str(self.txt)]}

    def stage_epub(self):
        paragraphs = [p for p in self.txt.read_text().split("\n\n") if p.strip()]
        conv.build_epub(paragraphs, self.epub, self.title, self.authors)
        return {
            "path": str(self.epub),
            "size": self.epub.stat().st_size,
            "_outputs": [str(self.epub)],
        }

    def stage_mobi(self):
        log = conv.convert_epub_to_mobi(
            self.epub, self.mobi, self.title, self.authors, verbose=self.verbose
        )
        return {
            "path": str(self.mobi),
            "size": self.mobi.stat().st_size,
            "converter_log_tail": log[-1500:],
            "_outputs": [str(self.mobi)],
        }

    def stage_verify(self):
        warnings = conv.verify_mobi(self.mobi, self.work)
        path = self.work / "verify.json"
        path.write_text(json.dumps(warnings, ensure_ascii=False, indent=2))
        return {**warnings, "_outputs": [str(path)]}

    def stage_qc(self):
        cmd = [
            sys.executable, str(SCRIPT_DIR / "qc_gate.py"),
            "--raw", str(self.work / "extracted.txt"),
            "--clean", str(self.txt),
            "--epub", str(self.epub),
            "--mobi", str(self.mobi),
            "--out", str(self.qc_report),
            "--checklist", str(self.qc_checklist),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"qc_gate.py failed:\n{result.stdout}\n{result.stderr}")
        data = json.loads(self.qc_report.read_text())
        return {
            "verdict": data.get("verdict"),
            "counts": data.get("counts", {}),
            "critical": data.get("critical", []),
            "major": data.get("major", []),
            "_outputs": [str(self.qc_report), str(self.qc_checklist)],
        }

    def stage_simulate(self):
        cmd = [
            sys.executable, str(SCRIPT_DIR / "kindle_sim.py"),
            "--mobi", str(self.mobi),
            "--output-dir", str(self.output_dir),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"kindle_sim.py failed:\n{result.stdout}\n{result.stderr}")
        generated_html = self.output_dir / "kindle_simulator.html"
        generated_report = self.output_dir / "kindle_sim_report.json"
        if generated_html.exists():
            generated_html.replace(self.sim_html)
        if generated_report.exists():
            generated_report.replace(self.sim_report)
        data = json.loads(self.sim_report.read_text())
        return {
            "profiles": list(data.get("profiles", {}).keys()),
            "long_unbreakable_tokens": data.get("long_unbreakable_tokens", 0),
            "blocks": data.get("blocks", 0),
            "_outputs": [str(self.sim_html), str(self.sim_report)],
        }

    def stage_gate(self):
        qc = json.loads(self.qc_report.read_text())
        sim = json.loads(self.sim_report.read_text())
        decision, reasons = release_decision(qc, sim)
        result = {
            "decision": decision,
            "reasons": reasons,
            "qc_verdict": qc.get("verdict"),
            "critical": qc.get("critical", []),
            "major": qc.get("major", []),
            "long_unbreakable_tokens": sim.get("long_unbreakable_tokens", 0),
            "_outputs": [],
        }
        path = self.work / "gate.json"
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        result["_outputs"] = [str(path)]
        return result

    def stage_package(self):
        outputs = [
            p for p in (
                self.mobi, self.epub, self.txt, self.qc_report,
                self.qc_checklist, self.sim_html, self.sim_report,
            ) if p.exists()
        ]
        self.sums.write_text(
            "\n".join(f"{sha256(p)}  {p.name}" for p in outputs) + "\n"
        )
        report = {
            "input": str(self.pdf),
            "title": self.title,
            "authors": self.authors,
            "outputs": {p.suffix.lstrip("."): str(p) for p in outputs},
            "sha256": {p.name: sha256(p) for p in outputs},
        }
        self.conversion_report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2)
        )
        return {
            "files": len(outputs),
            "_outputs": [str(self.sums), str(self.conversion_report)],
        }

    # ---- orchestration ---------------------------------------------------------

    def run(self):
        handlers = {
            "extract": self.stage_extract,
            "clean": self.stage_clean,
            "epub": self.stage_epub,
            "mobi": self.stage_mobi,
            "verify": self.stage_verify,
            "qc": self.stage_qc,
            "simulate": self.stage_simulate,
            "gate": self.stage_gate,
            "package": self.stage_package,
        }
        failed = None
        for name, desc in STAGES:
            try:
                self.execute(name, desc, handlers[name])
            except Exception as exc:
                failed = {"stage": name, "error": str(exc)}
                print(f"PIPELINE FAILED at stage '{name}': {exc}", file=sys.stderr)
                break

        report = self.finalize(failed)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if failed is None else 2

    def finalize(self, failed):
        qc = {}
        sim = {}
        gate = {}
        if self.qc_report.exists():
            try:
                qc = json.loads(self.qc_report.read_text())
            except Exception:
                qc = {}
        if self.sim_report.exists():
            try:
                sim = json.loads(self.sim_report.read_text())
            except Exception:
                sim = {}
        gate_path = self.work / "gate.json"
        if gate_path.exists():
            try:
                gate = json.loads(gate_path.read_text())
            except Exception:
                gate = {}

        stages = []
        for name, desc in STAGES:
            info = self.state["stages"].get(name, {})
            stages.append({
                "name": name,
                "description": desc,
                "status": info.get("status", "pending"),
                "duration_s": info.get("duration_s"),
                "error": info.get("error"),
                "log": info.get("log"),
            })

        if failed is None:
            overall = gate.get("decision", "UNKNOWN")
        else:
            overall = "INCOMPLETE"

        report = {
            "pipeline_version": VERSION,
            "input": str(self.pdf),
            "title": self.title,
            "authors": self.authors,
            "started_at": self.started_at,
            "finished_at": now_iso(),
            "duration_s": round(time.time() - self.start_time, 3),
            "resumed": any(
                s.get("status") == "done" for s in self.state["stages"].values()
            ) and not self.force,
            "input_changed": self.input_changed,
            "force": self.force,
            "overall_decision": overall,
            "decision_reasons": gate.get("reasons", []),
            "failed_stage": failed,
            "stages": stages,
            "qc_verdict": qc.get("verdict"),
            "qc_counts": qc.get("counts", {}),
            "kindle_profiles": list(sim.get("profiles", {}).keys()),
            "long_unbreakable_tokens": sim.get("long_unbreakable_tokens", 0),
            "outputs": {
                "mobi": str(self.mobi) if self.mobi.exists() else None,
                "epub": str(self.epub) if self.epub.exists() else None,
                "txt": str(self.txt) if self.txt.exists() else None,
                "qc_report": str(self.qc_report) if self.qc_report.exists() else None,
                "qc_checklist": str(self.qc_checklist) if self.qc_checklist.exists() else None,
                "kindle_simulator": str(self.sim_html) if self.sim_html.exists() else None,
                "kindle_sim_report": str(self.sim_report) if self.sim_report.exists() else None,
                "pipeline_report": str(self.pipeline_report),
                "pipeline_summary": str(self.pipeline_summary),
                "sha256sums": str(self.sums) if self.sums.exists() else None,
            },
        }
        self.pipeline_report.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        self.pipeline_summary.write_text(self.render_summary(report))
        return report

    def render_summary(self, report):
        lines = [
            "# PDF to clean MOBI - Pipeline Report",
            "",
            f"**Overall decision: {report['overall_decision']}**",
            "",
            f"- Input: `{report['input']}`",
            f"- Title: {report['title']}",
            f"- Authors: {report['authors']}",
            f"- Started: {report['started_at']}",
            f"- Finished: {report['finished_at']}",
            f"- Duration: {report['duration_s']}s",
            "",
            "## Stages",
            "",
            "| # | Stage | Status | Duration (s) |",
            "|---|-------|--------|--------------|",
        ]
        for i, stage in enumerate(report["stages"], 1):
            lines.append(
                f"| {i} | {stage['name']} | {stage['status']} | "
                f"{stage['duration_s'] if stage['duration_s'] is not None else '-'} |"
            )
        lines += [
            "",
            "## Decision reasons",
            "",
        ]
        lines += [f"- {r}" for r in report["decision_reasons"]] or ["- None"]
        if report["failed_stage"]:
            lines += [
                "",
                "## Failure",
                "",
                f"- Stage: {report['failed_stage']['stage']}",
                f"- Error: {report['failed_stage']['error']}",
            ]
        qc = report["qc_counts"] or {}
        lines += [
            "",
            "## QC summary",
            "",
            f"- Verdict: {report['qc_verdict']}",
            f"- Chapters: {qc.get('chapters', '-')}",
            f"- Page markers / pipe headers / drop-cap artifacts: "
            f"{qc.get('page_markers', '-')} / {qc.get('pipe_headers', '-')} / "
            f"{qc.get('drop_cap_artifacts', '-')}",
            f"- Token missing ratio: {qc.get('token_missing_ratio', '-')}",
            f"- Long unbreakable tokens: {report['long_unbreakable_tokens']}",
            "",
            "## Outputs",
            "",
        ]
        for key, path in report["outputs"].items():
            lines.append(f"- {key}: `{path}`")
        lines += [
            "",
            "## Manual QC",
            "",
            "Automated gates are necessary but not sufficient. Complete the checklist in "
            "`_qc_manual_checklist.md` and open the MOBI on a real Kindle device or app "
            "before treating this as a final deliverable.",
            "",
        ]
        return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(
        description="Run the staged PDF to clean MOBI pipeline with QC and Kindle simulation."
    )
    parser.add_argument("input_pdf", type=Path, help="Input PDF path")
    parser.add_argument("--output-dir", type=Path, default=None, help="Output directory")
    parser.add_argument("--title", default=None, help="Book title")
    parser.add_argument("--authors", default="Unknown", help="Book author(s)")
    parser.add_argument("--resume", action="store_true", help="Skip stages already done (default)")
    parser.add_argument("--force", action="store_true", help="Re-run all stages from scratch")
    parser.add_argument("--verbose", action="store_true", help="Print stage logs to stderr")
    args = parser.parse_args()

    pdf = args.input_pdf.expanduser().resolve()
    if not pdf.exists() or pdf.suffix.lower() != ".pdf":
        raise SystemExit(f"Input PDF not found or not a PDF: {pdf}")

    output_dir = (
        args.output_dir or pdf.parent / f"{pdf.stem}_pipeline"
    ).expanduser().resolve()
    title = args.title or pdf.stem

    pipeline = Pipeline(
        pdf=pdf,
        output_dir=output_dir,
        title=title,
        authors=args.authors,
        force=args.force,
        verbose=args.verbose,
    )
    return pipeline.run()


if __name__ == "__main__":
    raise SystemExit(main())
