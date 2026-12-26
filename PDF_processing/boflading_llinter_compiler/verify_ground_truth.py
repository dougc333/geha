#!/usr/bin/env python3
"""Ground-truth verifier for Layer 2 canonical Bill of Lading extractions.

Evaluates extracted canonical BoL JSON against ocr-mini-bench Logistics ground truth:
  /Users/dc/ocr-mini-bench/bench_documents/Logistics/ground_truth/<stem>.json

Supports:
- Single expected value or list of acceptable variants (e.g. alt_2 shipper_name).
- Case/whitespace/punctuation normalization for strings and exact numeric tolerance for numbers.
- Separate scoring for `critical` fields, all scalar fields, and `containers[]` rows.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


def _norm_str(value: Any) -> str:
    s = str(value or "").strip().casefold()
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"[\s\r\n]+", " ", s)
    s = re.sub(r"[.,;:!?\"'`]+", "", s)
    return s.strip()


def _to_number(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"-?\d[\d,]*(?:\.\d+)?", value)
        if m:
            try:
                return float(m.group(0).replace(",", ""))
            except ValueError:
                return None
    return None


def _unwrap_gt(entry: Any) -> tuple[Any, bool, str]:
    if isinstance(entry, dict) and "value" in entry:
        return entry["value"], bool(entry.get("critical", False)), str(entry.get("type", "string"))
    return entry, False, "string"


def _values_match(extracted: Any, expected: Any, ftype: str) -> bool:
    if expected is None:
        return extracted is None or str(extracted).strip() == ""
    if extracted is None or str(extracted).strip() == "":
        return False

    # Ground truth may supply a list of acceptable variants
    if isinstance(expected, list):
        return any(_values_match(extracted, opt, ftype) for opt in expected)

    if ftype in ("number", "integer", "float") or isinstance(expected, (int, float)):
        a, b = _to_number(extracted), _to_number(expected)
        if a is not None and b is not None:
            return abs(a - b) <= 1e-2
        return False

    na, nb = _norm_str(extracted), _norm_str(expected)
    if na == nb:
        return True
    # Allow minor unit suffix / parenthetical port code match (e.g. "Singapore, Singapore" vs "... (SGSINN)")
    nb_no_paren = re.sub(r"\s*\([^)]*\)", "", nb).strip()
    na_no_paren = re.sub(r"\s*\([^)]*\)", "", na).strip()
    if na_no_paren and nb_no_paren and na_no_paren == nb_no_paren:
        return True
    # Phone normalization (digits only)
    da, db = re.sub(r"\D+", "", str(extracted)), re.sub(r"\D+", "", str(expected))
    if len(db) >= 7 and da == db:
        return True
    return False


def verify_against_ground_truth(extracted: dict[str, Any], gt_path: Path) -> dict[str, Any]:
    """Compare a canonical extracted BoL dict against a Logistics ground_truth JSON file."""
    gt = json.loads(gt_path.read_text(encoding="utf-8"))
    fields = extracted.get("fields", extracted)

    scalar_results: list[dict[str, Any]] = []
    # Only score fields that our canonical schema defines and that exist in this GT file
    for key, raw_entry in gt.items():
        if key in ("containers", "freight_and_charges", "Freight_and_charges"):
            continue
        expected, critical, ftype = _unwrap_gt(raw_entry)
        if expected is None:
            continue
        actual = fields.get(key)
        matched = _values_match(actual, expected, ftype)
        scalar_results.append({
            "field": key,
            "critical": critical,
            "type": ftype,
            "expected": expected,
            "actual": actual,
            "matched": matched,
        })

    # Container row verification (matched by container_no first, else positional)
    gt_conts = gt.get("containers", [])
    if isinstance(gt_conts, dict):
        gt_conts = gt_conts.get("value", [])
    ext_conts = extracted.get("containers", [])

    ext_by_no = {_norm_str(c.get("container_no")): c for c in ext_conts if c.get("container_no")}
    container_checks: list[dict[str, Any]] = []
    for idx, gtc in enumerate(gt_conts):
        exp_no, _, _ = _unwrap_gt(gtc.get("container_no"))
        cand = ext_by_no.get(_norm_str(exp_no))
        if cand is None and idx < len(ext_conts):
            cand = ext_conts[idx]
        cand = cand or {}
        row_fields = {}
        for ck in ("container_no", "seal_no", "number_of_packages", "gross_weight", "measurement", "hs_code"):
            if ck not in gtc:
                continue
            exp_v, crit, ftype = _unwrap_gt(gtc[ck])
            if exp_v is None:
                continue
            act_v = cand.get(ck)
            ok = _values_match(act_v, exp_v, ftype)
            row_fields[ck] = {"expected": exp_v, "actual": act_v, "matched": ok, "critical": crit}
        container_checks.append({
            "row": idx + 1,
            "container_no_expected": exp_no,
            "fields": row_fields,
            "matched_count": sum(1 for v in row_fields.values() if v["matched"]),
            "total_count": len(row_fields),
        })

    # Aggregate metrics
    crit_scalar = [r for r in scalar_results if r["critical"]]
    crit_cont = [
        v for row in container_checks for v in row["fields"].values() if v["critical"]
    ]
    all_crit = crit_scalar + crit_cont
    crit_passed = sum(1 for r in all_crit if r["matched"])

    all_cont = [v for row in container_checks for v in row["fields"].values()]
    core_scalar_keys = {
        "document_id", "bl_number", "booking_number", "scac", "carrier_name",
        "shipper_name", "consignee_name", "notify_party_name",
        "vessel", "voyage", "port_of_loading", "port_of_discharge",
        "place_of_receipt", "place_of_delivery", "freight_terms",
        "date_of_issue", "place_of_issue", "total_packages",
    }
    core_scalar = [r for r in scalar_results if r["field"] in core_scalar_keys]
    core_passed = sum(1 for r in core_scalar if r["matched"])

    return {
        "ground_truth": str(gt_path),
        "critical_matched": crit_passed,
        "critical_total": len(all_crit),
        "critical_accuracy": round(crit_passed / len(all_crit), 4) if all_crit else 1.0,
        "core_scalar_matched": core_passed,
        "core_scalar_total": len(core_scalar),
        "core_scalar_accuracy": round(core_passed / len(core_scalar), 4) if core_scalar else 1.0,
        "container_fields_matched": sum(1 for v in all_cont if v["matched"]),
        "container_fields_total": len(all_cont),
        "container_count_expected": len(gt_conts),
        "container_count_actual": len(ext_conts),
        "scalar_results": scalar_results,
        "container_results": container_checks,
        "missed_critical": [
            {"field": r.get("field", "container"), "expected": r["expected"], "actual": r["actual"]}
            for r in crit_scalar if not r["matched"]
        ] + [
            {"field": f"container[{row['row']}].{k}", "expected": v["expected"], "actual": v["actual"]}
            for row in container_checks for k, v in row["fields"].items() if v["critical"] and not v["matched"]
        ],
    }
