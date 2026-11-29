"""LandingAI ADE v2 asynchronous REST adapter."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pymupdf
import requests

from compare_parsers.common import ParserUnavailable


def availability() -> tuple[bool, str]:
    if not os.environ.get("VISION_AGENT_API_KEY"):
        return False, "Set VISION_AGENT_API_KEY to run LandingAI ADE"
    return True, "LandingAI ADE REST credentials are available"


def _value(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


def _walk(node):
    value = _value(node)
    if not isinstance(value, dict):
        return
    yield value
    for child in value.get("children", []) or []:
        yield from _walk(child)


def _json(response: requests.Response) -> dict:
    response.raise_for_status()
    value = response.json()
    if not isinstance(value, dict):
        raise RuntimeError("LandingAI ADE returned a non-object JSON response")
    return value


def _parse_job(source: Path, api_key: str, *, timeout: float = 600.0) -> tuple[dict, dict]:
    headers = {"Authorization": f"Basic {api_key}"}
    with source.open("rb") as stream:
        created = _json(requests.post(
            "https://api.ade.landing.ai/v2/parse/jobs",
            headers=headers,
            files=[("document", (source.name, stream, "application/pdf"))],
            data={"model": "dpt-3-pro-latest"},
            timeout=120,
        ))
    job_id = created.get("job_id")
    if not job_id:
        raise RuntimeError(f"LandingAI ADE did not return a job_id: {created}")

    deadline = time.monotonic() + timeout
    while True:
        status = _json(requests.get(
            f"https://api.ade.landing.ai/v2/parse/jobs/{job_id}",
            headers=headers,
            timeout=60,
        ))
        state = str(status.get("status", "")).lower()
        if state in {"completed", "failed", "cancelled"}:
            break
        if time.monotonic() > deadline:
            raise TimeoutError(f"LandingAI ADE job {job_id} still {state or 'pending'} after {timeout:.0f}s")
        time.sleep(2)

    if state != "completed":
        raise RuntimeError(f"LandingAI ADE job {job_id} ended with {state}: {status.get('error') or status}")
    result = status.get("result")
    if result is None:
        output_url = status.get("output_url")
        if not output_url:
            raise RuntimeError(f"LandingAI ADE job {job_id} has neither result nor output_url")
        result = _json(requests.get(output_url, timeout=120))
    if not isinstance(result, dict):
        raise RuntimeError(f"LandingAI ADE job {job_id} returned a non-object result")
    return result, status


def detect(source: Path, output: Path) -> tuple[list[dict], dict]:
    api_key = os.environ.get("VISION_AGENT_API_KEY", "").strip()
    if not api_key:
        raise ParserUnavailable("Set VISION_AGENT_API_KEY to run LandingAI ADE")
    output.mkdir(parents=True, exist_ok=True)
    raw = output / "raw-ade.json"
    response, job = _parse_job(source, api_key)
    raw.write_text(json.dumps(response, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with pymupdf.open(source) as pdf:
        pages = {number: {"page": number, "width": float(page.rect.width),
                          "height": float(page.rect.height), "boxes": []}
                 for number, page in enumerate(pdf, 1)}
    counts = {"table": 0, "figure": 0}
    for node in _walk(response.get("structure", {})):
        value = str(node.get("type", "")).lower()
        kind = "table" if value == "table" else "figure" if value == "figure" else None
        grounding = node.get("grounding") or {}
        page = int(grounding.get("page", 0) or 0)
        box = grounding.get("box") or {}
        if not kind or page not in pages or not all(key in box for key in ("xmin", "ymin", "xmax", "ymax")):
            continue
        counts[kind] += 1
        pages[page]["boxes"].append({
            "id": str(node.get("id") or f"p{page:04}-{kind}-{counts[kind]:03}"),
            "kind": kind,
            "bbox": [float(box["xmin"]) * pages[page]["width"],
                     float(box["ymin"]) * pages[page]["height"],
                     float(box["xmax"]) * pages[page]["width"],
                     float(box["ymax"]) * pages[page]["height"]],
            "evidence": f"LandingAI ADE {value} block",
        })
        # A table's child cells are deliberately not included as independent regions.
    return list(pages.values()), {
        "message": f"LandingAI ADE grounded structure detection completed (job {job.get('job_id', 'unknown')})",
        "raw_artifact": raw.name,
    }
