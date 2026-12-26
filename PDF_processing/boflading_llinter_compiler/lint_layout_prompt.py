#!/usr/bin/env python3
"""Layer 1: Deterministic 7-point layout prompt linter driven by layout_prompt_lint_spec.yaml.

Usage:
    python lint_layout_prompt.py <prompt.md> [--domain bol|generic] [--pdf sample.pdf] [--json]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_SPEC = HERE / "layout_prompt_lint_spec.yaml"

# Common printed form labels that are legitimate template anchors (never instance leakage)
FORM_LABEL_STOPWORDS = {
    "BILL", "LADING", "SHIPPER", "CONSIGNEE", "NOTIFY", "PARTY", "PARTIES",
    "CARRIER", "BOOKING", "REFERENCE", "VESSEL", "VOYAGE", "PORT", "LOADING",
    "DISCHARGE", "PLACE", "RECEIPT", "DELIVERY", "PRE-CARRIAGE", "SCAC",
    "CODE", "FREIGHT", "CHARGES", "PREPAID", "COLLECT", "BASIS", "RATE",
    "CONTAINER", "NUMBERS", "SEAL", "MARKS", "PACKAGES", "DESCRIPTION",
    "GOODS", "GROSS", "WEIGHT", "MEASUREMENT", "TOTAL", "ORIGINAL", "COPY",
    "NON-NEGOTIABLE", "PARTICULARS", "FURNISHED", "RESPONSIBLE", "SIGNATURE",
    "SIGNED", "AGENT", "ISSUE", "DATE", "BOARD", "SHIPPED", "DECLARED",
    "VALUE", "CLAUSE", "RIDER", "PAGES", "LLOYDS", "IMO", "NUMBER",
}


def find_tesseract() -> str | None:
    return shutil.which("tesseract") or (
        "/opt/homebrew/bin/tesseract" if Path("/opt/homebrew/bin/tesseract").is_file() else None
    )


def load_spec(spec_path: Path = DEFAULT_SPEC) -> dict[str, Any]:
    return yaml.safe_load(spec_path.read_text(encoding="utf-8"))


def _line_number_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _strip_exempt_tags(text: str, exempt_tags: list[str]) -> str:
    """Replace content inside <example>...</example> with spaces (preserving line numbers)."""
    out = text
    for tag in exempt_tags:
        pattern = re.compile(rf"<{re.escape(tag)}\b[^>]*>.*?</{re.escape(tag)}\s*>", re.I | re.S)
        out = pattern.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), out)
    return out


def _extract_pdf_ocr_tokens(pdf_path: Path, page: int = 1) -> list[str]:
    """Extract high-confidence non-trivial tokens from a sample PDF page for R5 leakage cross-check."""
    import pymupdf

    with pymupdf.open(pdf_path) as doc:
        pg = doc[page - 1]
        native = pg.get_text("text").strip()
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
        png = pix.tobytes("png")

    tokens: list[str] = []
    if len(native) >= 40:
        tokens.extend(re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/.,]{3,}", native))
    tess = find_tesseract()
    if tess:
        res = subprocess.run(
            [tess, "stdin", "stdout", "--psm", "6", "tsv"],
            input=png, capture_output=True, timeout=60,
        )
        if res.returncode == 0:
            for row in csv.DictReader(
                io.StringIO(res.stdout.decode("utf-8", "replace")),
                delimiter="\t",
                quoting=csv.QUOTE_NONE,
            ):
                word = (row.get("text") or "").strip().strip(".,;:()")
                try:
                    conf = float(row.get("conf") or -1)
                except ValueError:
                    conf = -1
                if word and conf >= 75 and len(word) >= 5:
                    tokens.append(word)
    return list(dict.fromkeys(tokens))


def _check_require_all(rule: dict[str, Any], text: str) -> list[dict[str, Any]]:
    when = rule.get("when")
    if when and not re.search(when, text, re.I):
        return []
    findings: list[dict[str, Any]] = []
    missing_keys = []
    for key, pattern in rule.get("checks", {}).items():
        if not re.search(pattern, text, re.I):
            missing_keys.append(key)
    if missing_keys:
        findings.append({
            "rule": rule["id"],
            "title": rule.get("title", rule["id"]),
            "severity": rule.get("severity", "error"),
            "line": 1,
            "match": f"missing: {', '.join(missing_keys)}",
            "missing": missing_keys,
            "fix_hint": rule.get("fix_hint", "").strip(),
        })
    return findings


def _check_topology(rule: dict[str, Any], text: str) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    declared_m = re.search(rule["declared_count_pattern"], text, re.I)
    declared_count = int(declared_m.group(1)) if declared_m else None

    # Prefer line-start numbering if present (Markdown lists), else inline "1) ... 2) ..."
    nums: list[tuple[int, int]] = []
    for pat in rule.get("enumerated_item_patterns", []):
        matches = [(int(m.group(1)), _line_number_at(text, m.start())) for m in re.finditer(pat, text)]
        if len(matches) >= 2:
            nums = matches
            break

    if not nums:
        if declared_count is not None:
            findings.append({
                "rule": rule["id"],
                "title": rule.get("title", rule["id"]),
                "severity": rule.get("severity", "error"),
                "line": _line_number_at(text, declared_m.start()) if declared_m else 1,
                "match": f"declared {declared_count} blocks/regions but found no numbered list",
                "fix_hint": rule.get("fix_hint", "").strip(),
            })
        return findings

    ids = [n for n, _ in nums]
    unique_ids = sorted(set(ids))
    expected_seq = list(range(1, len(unique_ids) + 1))

    if len(ids) != len(unique_ids):
        seen: set[int] = set()
        dups = [n for n in ids if n in seen or seen.add(n)]
        findings.append({
            "rule": rule["id"],
            "title": rule.get("title", rule["id"]),
            "severity": rule.get("severity", "error"),
            "line": nums[0][1],
            "match": f"duplicate region/block numbers: {dups}",
            "fix_hint": rule.get("fix_hint", "").strip(),
        })
    if unique_ids != expected_seq:
        findings.append({
            "rule": rule["id"],
            "title": rule.get("title", rule["id"]),
            "severity": rule.get("severity", "error"),
            "line": nums[0][1],
            "match": f"non-contiguous numbering {unique_ids} (expected {expected_seq})",
            "fix_hint": rule.get("fix_hint", "").strip(),
        })
    if declared_count is not None and declared_count != len(unique_ids):
        findings.append({
            "rule": rule["id"],
            "title": rule.get("title", rule["id"]),
            "severity": rule.get("severity", "error"),
            "line": _line_number_at(text, declared_m.start()) if declared_m else 1,
            "match": f"declared {declared_count} blocks/regions, but enumerated {len(unique_ids)} ({unique_ids})",
            "fix_hint": rule.get("fix_hint", "").strip(),
        })
    return findings


def _check_leakage(
    rule: dict[str, Any],
    text: str,
    domain_cfg: dict[str, Any],
    sample_pdf: Path | None = None,
    allowed_constants: list[str] | None = None,
) -> list[dict[str, Any]]:
    scrubbed = _strip_exempt_tags(text, rule.get("exempt_tags", ["example"]))
    allowed_upper = {c.upper() for c in (allowed_constants or [])}
    findings: list[dict[str, Any]] = []
    seen_matches: set[tuple[int, str]] = set()

    for entry in domain_cfg.get("leakage_patterns", []):
        for m in re.finditer(entry["pattern"], scrubbed):
            val = m.group(0)
            if val.upper() in allowed_upper:
                continue
            line = _line_number_at(scrubbed, m.start())
            key = (line, val)
            if key in seen_matches:
                continue
            seen_matches.add(key)
            findings.append({
                "rule": rule["id"],
                "title": rule.get("title", rule["id"]),
                "severity": rule.get("severity", "error"),
                "subrule": entry["name"],
                "line": line,
                "match": val,
                "fix_hint": entry.get("hint") or rule.get("fix_hint", "").strip(),
            })

    if sample_pdf is not None and sample_pdf.is_file():
        pdf_tokens = _extract_pdf_ocr_tokens(sample_pdf)
        for tok in pdf_tokens:
            # Focus on value-like tokens containing digits or unique hyphenated IDs (not form headers)
            if not re.search(r"\d", tok) or re.fullmatch(r"\d{1,3}", tok):
                continue
            if tok.upper() in allowed_upper or tok.upper() in FORM_LABEL_STOPWORDS:
                continue
            # Skip DPI / pixel dimensions already checked by R1
            if re.fullmatch(r"(?:144|150|180|200|300|2136|3016|3584|3894|3200|3286)", tok):
                continue
            m = re.search(rf"(?<!\w){re.escape(tok)}(?!\w)", scrubbed)
            if m:
                line = _line_number_at(scrubbed, m.start())
                if any(ln == line and tok in prev for ln, prev in seen_matches):
                    continue
                key = (line, tok)
                if key not in seen_matches:
                    seen_matches.add(key)
                    findings.append({
                        "rule": rule["id"],
                        "title": rule.get("title", rule["id"]),
                        "severity": rule.get("severity", "error"),
                        "subrule": "pdf_ocr_cross_check",
                        "line": line,
                        "match": tok,
                        "fix_hint": f"Token {tok!r} appears verbatim in {sample_pdf.name}; replace with a pattern or add to allowed_constants.",
                    })
    return findings


def lint_text(
    text: str,
    *,
    spec: dict[str, Any] | None = None,
    domain: str = "bol",
    sample_pdf: Path | None = None,
    allowed_constants: list[str] | None = None,
    source_name: str = "<memory>",
) -> dict[str, Any]:
    spec = spec or load_spec()
    domain_cfg = spec.get("domains", {}).get(domain, spec.get("domains", {}).get("generic", {}))
    findings: list[dict[str, Any]] = []
    rule_results: list[dict[str, Any]] = []

    for rule in spec["rules"]:
        kind = rule["kind"]
        if kind == "require_all":
            rf = _check_require_all(rule, text)
        elif kind == "topology_consistency":
            rf = _check_topology(rule, text)
        elif kind == "zero_instance_leakage":
            rf = _check_leakage(rule, text, domain_cfg, sample_pdf=sample_pdf, allowed_constants=allowed_constants)
        else:
            raise ValueError(f"Unsupported rule kind: {kind}")
        findings.extend(rf)
        rule_results.append({
            "id": rule["id"],
            "title": rule.get("title", rule["id"]),
            "severity": rule.get("severity", "error"),
            "passed": len(rf) == 0,
            "finding_count": len(rf),
        })

    passed_rules = sum(1 for r in rule_results if r["passed"])
    total_rules = len(rule_results)
    error_count = sum(1 for f in findings if f["severity"] == "error")
    warn_count = sum(1 for f in findings if f["severity"] == "warn")
    return {
        "file": source_name,
        "domain": domain,
        "score": f"{passed_rules}/{total_rules}",
        "passed_rules": passed_rules,
        "total_rules": total_rules,
        "passed": error_count == 0,
        "error_count": error_count,
        "warning_count": warn_count,
        "rules": rule_results,
        "findings": findings,
    }


def lint_file(
    prompt_path: Path,
    *,
    spec_path: Path = DEFAULT_SPEC,
    domain: str = "bol",
    sample_pdf: Path | None = None,
    allowed_constants: list[str] | None = None,
) -> dict[str, Any]:
    return lint_text(
        prompt_path.read_text(encoding="utf-8"),
        spec=load_spec(spec_path),
        domain=domain,
        sample_pdf=sample_pdf,
        allowed_constants=allowed_constants,
        source_name=str(prompt_path),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lint a document layout prompt against layout_prompt_lint_spec.yaml.")
    parser.add_argument("prompt", type=Path, help="Path to prompt.md")
    parser.add_argument("--spec", type=Path, default=DEFAULT_SPEC, help="Path to layout_prompt_lint_spec.yaml")
    parser.add_argument("--domain", default="bol", choices=["bol", "generic"])
    parser.add_argument("--pdf", type=Path, default=None, help="Optional sample PDF for R5 OCR leakage cross-check")
    parser.add_argument("--allow", action="append", default=[], help="Printed constant allowed verbatim (repeatable)")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit machine-readable JSON")
    args = parser.parse_args(argv)

    report = lint_file(
        args.prompt,
        spec_path=args.spec,
        domain=args.domain,
        sample_pdf=args.pdf,
        allowed_constants=args.allow,
    )
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        status = "PASS" if report["passed"] else "FAIL"
        print(f"[{status}] {report['file']} — score {report['score']} ({report['error_count']} errors, {report['warning_count']} warnings)")
        for f in report["findings"]:
            print(f"  - [{f['severity'].upper()}] {f['rule']} (line {f['line']}): {f['match']}")
            print(f"      fix: {f['fix_hint']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
