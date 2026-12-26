"""Rebuild every page with the harness and record where its HTML came from. This calls no LLM.

    python record_provenance.py

Writes provenance/<document_id>.json: the hashes of the source PDF, harness code, spec and HTML,
the PyMuPDF version, whether the rebuilt HTML is identical to the saved HTML, and the spec check.
A page that is only an image has no text to build from. For those, the record points to the page that
an earlier pipeline run made with an LLM and a review loop, if that loop ended with no differences.
The saved HTML in out-fullpage/ is not changed.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

import harness
import harness_fullpage as fp

HERE = Path(__file__).resolve().parent
RUNS = HERE.parent / "runs" / "coverage-policies"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def described(path: Path) -> dict[str, str]:
    return {"file": path.relative_to(HERE).as_posix(), "sha256": sha256(path)}


def llm_pages(document_id: str, source_sha256: str, numbers: list[int]) -> dict[int, dict]:
    """The newest run of this exact PDF whose review loop ended with no differences on every one of these pages."""
    for run in sorted((RUNS / document_id).glob("agent-demo-*"), key=lambda path: path.name, reverse=True):
        found = {}
        for number in numbers:
            folder = run / "pages" / f"page-{number:03d}"
            try:
                manifest = json.loads((folder / "page-manifest.json").read_text(encoding="utf-8"))
                history = json.loads((folder / "review-history.json").read_text(encoding="utf-8"))
                same_pdf = json.loads((run / "run-manifest.json").read_text(encoding="utf-8"))["source_sha256"] == source_sha256
                html = folder / manifest["html"]
                clean = manifest["status"] == "passed" and history[-1]["verdict"] == "match" and not history[-1]["errors"]
                if same_pdf and clean and manifest.get("tool_id") == "whole_page_semantic_html":
                    found[number] = {
                        "html": {"file": html.relative_to(HERE.parent).as_posix(), "sha256": sha256(html)},
                        "tool": manifest["tool_id"], "run": run.name,
                        "review_rounds": len(history), "remaining_differences": len(history[-1]["errors"]),
                    }
            except (OSError, KeyError, IndexError, TypeError, ValueError):
                break
        if numbers and len(found) == len(numbers):
            return found
    return {}


def record(spec_path: Path) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    document_id, source = spec["document_id"], RUNS / spec["source"]
    saved_dir = HERE / "out-fullpage" / document_id.removeprefix("geha-coverage-policy-")
    tuned = "tables" in spec  # specs/untuned/ lists policies that the harness was not written for
    problems = harness.check(harness.extract_tables(source), spec) if tuned else []
    problems = [problem for problem in problems if "informational" not in problem]
    pages = []
    with tempfile.TemporaryDirectory() as scratch:
        for page, number, data in fp.process(source):
            html = fp.render_html(page, number, data, Path(scratch) / "assets")
            saved = saved_dir / f"page-{number:03d}.html"
            entry = {
                "page": number,
                "method": "harness",
                "html": described(saved) if saved.is_file() else None,
                "reproduced": saved.is_file() and hashlib.sha256(html.encode()).hexdigest() == sha256(saved),
                "needs_ocr": bool(data.get("needs_ocr")),
                "spec": None, "spec_status": None, "check": None, "errors": [],
            }
            page_spec = fp.spec_path(HERE / "specs" / "fullpage" / document_id, number)
            if page_spec.is_file():
                content = json.loads(page_spec.read_text(encoding="utf-8"))
                errors = fp.check_page(content, page, data, html)
                entry.update(spec=described(page_spec), spec_status=content.get("status"),
                             check="failed" if errors else "passed", errors=errors[:10])
            if not entry["needs_ocr"]:
                entry["fidelity"] = {key: round(value, 4) for key, value in fp.fidelity(page, html, data).items()}
            pages.append(entry)
    source_sha256 = sha256(source)
    made_by_llm = llm_pages(document_id, source_sha256, [page["page"] for page in pages if page["needs_ocr"]])
    for page in pages:
        if page["page"] in made_by_llm:
            page.update(method="llm", reproduced=None, llm=made_by_llm[page["page"]], html=made_by_llm[page["page"]].pop("html"))
    return {
        "schema_version": 2,
        "document_id": document_id,
        "harness_model_calls": 0,
        "tuned": tuned,
        "source": {"file": source.relative_to(HERE.parent).as_posix(), "sha256": source_sha256},
        "harness": [described(HERE / name) for name in ("harness.py", "harness_fullpage.py")],
        "pymupdf": pymupdf.VersionBind,
        "table_spec": {
            **described(spec_path), "expected_from": f"{spec['gold']} in runs/coverage-policies/{spec['source'].split('/input/')[0]}",
            "check": "failed" if [p for p in problems if not p.startswith(("WAIVED", "SKIP"))] else "passed",
            "messages": problems[:10],
        } if tuned else None,
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "pages": pages,
    }


def main() -> int:
    target = HERE / "provenance"
    target.mkdir(exist_ok=True)
    pages = []
    for spec_path in [*sorted((HERE / "specs").glob("*.json")), *sorted((HERE / "specs" / "untuned").glob("*.json"))]:
        result = record(spec_path)
        (target / spec_path.name).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        pages += [(result["document_id"], page) for page in result["pages"]]
    for document_id, page in pages:
        if page["reproduced"] is False or page["check"] == "failed":
            print(f"{document_id} page {page['page']}: reproduced={page['reproduced']} check={page['check']}")
    print(f"{len(pages)} pages, {sum(page['reproduced'] is True for _, page in pages)} identical when rebuilt, "
          f"{sum(page['check'] == 'passed' for _, page in pages)} passed their spec, "
          f"{sum(page['check'] == 'failed' for _, page in pages)} failed it, "
          f"{sum(page['method'] == 'llm' for _, page in pages)} made by an LLM (PyMuPDF {pymupdf.VersionBind})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
