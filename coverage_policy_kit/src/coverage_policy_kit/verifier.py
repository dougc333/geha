"""Deterministic 0-error verifier comparing compiled output against document specs."""

from __future__ import annotations

import html
import re
from collections import Counter
from typing import Any

from .models import CompiledDocument, VerifyResult
from .native_extractor import normalize_quotes


def _table_diffs(doc: CompiledDocument, spec: dict[str, Any]) -> list[str]:
    errs: list[str] = []
    got = doc.tables
    want = spec.get("tables", [])

    if len(got) != len(want):
        errs.append(f"table count: got {len(got)}, spec {len(want)}")

    want_excl = spec.get("excluded", [])
    unpaged = any(e.get("page") is None for e in want_excl)
    key = (lambda e: e.get("reason")) if unpaged else (lambda e: (e.get("page"), e.get("reason")))
    if [key(e) for e in doc.excluded] != [key(e) for e in want_excl]:
        errs.append(f"excluded: got {doc.excluded}, spec {want_excl}")

    for i, (g, w) in enumerate(zip(got, want), 1):
        tag = f"table {i} (page {g['page']})"
        if g["page"] != w["page"]:
            errs.append(f"{tag}: page {g['page']} != {w['page']}")
        if normalize_quotes(g.get("section", "")) != normalize_quotes(w.get("section", "")):
            errs.append(f"{tag}: section {g.get('section')!r} != {w.get('section')!r}")
        if g["headers"] != w["headers"]:
            errs.append(f"{tag}: headers {g['headers']} != {w['headers']}")
        if g.get("dropped_rows"):
            errs.append(f"{tag}: dropped non-table rows (informational): {len(g['dropped_rows'])}")
        if len(g["rows"]) != len(w["rows"]):
            errs.append(f"{tag}: row count {len(g['rows'])} != {len(w['rows'])}")
        for j, (gr, wr) in enumerate(zip(g["rows"], w["rows"]), 1):
            for h in w["headers"]:
                if normalize_quotes(str(gr.get(h, ""))) != normalize_quotes(str(wr.get(h, ""))):
                    errs.append(f"{tag} row {j} [{h}]: {gr.get(h)!r} != {wr.get(h)!r}")
    return errs


def verify_html_structure(doc: CompiledDocument) -> list[str]:
    """Deterministic HTML sanity checks (no browser/Playwright required)."""
    errs: list[str] = []
    if len(doc.pages) != doc.page_count:
        errs.append(f"rendered page count {len(doc.pages)} != PDF page count {doc.page_count}")
    for cp in doc.pages:
        if "<article" not in cp.html or "</article>" not in cp.html:
            errs.append(f"page {cp.page}: malformed HTML envelope")
        # Verify every data table block rendered the exact expected <tr> count
        data_tables = [b for b in cp.blocks if b.get("type") == "table"]
        rendered_tables = re.findall(r"<table\b.*?</table>", cp.html, flags=re.S)
        if len(rendered_tables) != len(data_tables):
            errs.append(
                f"page {cp.page}: rendered {len(rendered_tables)} <table> tags != {len(data_tables)} table blocks"
            )
        for idx, (blk, tbl_html) in enumerate(zip(data_tables, rendered_tables), 1):
            tbody_m = re.search(r"<tbody>(.*?)</tbody>", tbl_html, flags=re.S)
            tr_count = len(re.findall(r"<tr>", tbody_m.group(1))) if tbody_m else 0
            if tr_count != len(blk.get("rows", [])):
                errs.append(
                    f"page {cp.page} table {idx}: rendered {tr_count} <tr> != {len(blk.get('rows', []))} rows"
                )
        # Verify PDF link annotations appear in <a> tags
        hrefs = set(re.findall(r'href="([^"]+)"', cp.html))
        for uri in cp.links:
            if html.escape(uri, quote=True) not in hrefs and uri not in hrefs:
                errs.append(f"page {cp.page}: link annotation missing from HTML: {uri}")
    return errs


def verify_document(doc: CompiledDocument, table_spec: dict[str, Any]) -> VerifyResult:
    """Verify compiled tables + HTML structure against the document spec with waiver support."""
    hard: list[str] = []
    waived: list[str] = []
    notes: list[str] = []

    if table_spec.get("source_sha256") and table_spec["source_sha256"] != doc.source_sha256:
        hard.append(
            f"source_sha256 mismatch: pdf={doc.source_sha256[:12]} != spec={table_spec['source_sha256'][:12]}"
        )

    raw_errs = _table_diffs(doc, table_spec)
    waivers = table_spec.get("waivers", [])
    for e in raw_errs:
        if "informational" in e:
            notes.append(e)
            continue
        w = next((item for item in waivers if item["match"] in e), None)
        if w:
            waived.append(f"WAIVED: {e} [{w['reason']}]")
        else:
            hard.append(e)

    hard.extend(verify_html_structure(doc))

    ocr_used = [p.page for p in doc.pages if p.extraction_method in ("ocr_spec", "ocr_llm")]
    return VerifyResult(
        document_id=doc.document_id,
        passed=len(hard) == 0,
        hard_errors=hard,
        waived=waived,
        notes=notes,
        pages_checked=len(doc.pages),
        ocr_spec_pages_used=ocr_used,
    )
