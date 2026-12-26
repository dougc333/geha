"""Write a copy of a run's chunks with PII masked. The original chunks are not changed."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from ..appdb.pii import RULES_VERSION, mask, mask_json
from .artifact_io import atomic_json

MASKED = "chunks.masked.jsonl"
REPORT = "masking.json"


def read_chunks(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def mask_run_chunks(run_dir: Path) -> dict[str, Any]:
    candidate = run_dir / "candidate"
    chunks = read_chunks(candidate / "chunks.jsonl")
    counts: Counter[str] = Counter()
    for chunk in chunks:
        counts.update(mask(str(chunk.get("text", "")))[1])
    temporary = candidate / f".{MASKED}.tmp"
    temporary.write_text(
        "".join(json.dumps(mask_json(chunk), ensure_ascii=False) + "\n" for chunk in chunks), encoding="utf-8"
    )
    temporary.replace(candidate / MASKED)
    report = {"rules": RULES_VERSION, "chunks": len(chunks), "values_masked": dict(sorted(counts.items()))}
    atomic_json(candidate / REPORT, report)
    return report


def masking_report(run_dir: Path) -> dict[str, Any] | None:
    """The report for the current rules, or None if the chunks still need masking."""
    path = run_dir / "candidate" / REPORT
    if not path.is_file() or not (run_dir / "candidate" / MASKED).is_file():
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    return report if report.get("rules") == RULES_VERSION else None
