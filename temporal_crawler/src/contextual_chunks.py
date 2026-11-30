"""Fireworks contextual retrieval artifacts for canonical Microsoft chunks."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import time

import httpx
from temporalio import activity
from temporalio.exceptions import ApplicationError

from common import document_pdf_artifact, document_pdf_dir, read_json, source_pdf, write_json


MICROSOFT_DIR = document_pdf_dir("microsoft")
SOURCE = source_pdf("microsoft")
DOCUMENT_TEXT = document_pdf_artifact("microsoft", "markdown")
CHUNKS = MICROSOFT_DIR / "docling_hierarchial"
OUTPUT = MICROSOFT_DIR / "chunks_contextembeddings"
MANIFEST = OUTPUT / "manifest.json"
MODEL = "accounts/fireworks/models/deepseek-v4p1-flash"
BASE_URL = "https://api.fireworks.ai/inference/v1"
PROMPT_VERSION = "microsoft-contextual-retrieval-v1"
SYSTEM_PROMPT = (
    "You create short retrieval context for a chunk from a document. "
    "Return only the context, not analysis or the chunk itself. Use 1-3 concise sentences "
    "that locate the chunk within the document and state the subject, period, and section "
    "needed to retrieve it. Do not invent facts."
)
CHUNK_INSTRUCTION = (
    "The complete document appears above. Write retrieval context for the chunk below. "
    "The changing chunk is deliberately last so the document prefix can be cached.\n\n"
    "<chunk>\n{chunk}\n</chunk>"
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def estimate_tokens(text: str) -> int:
    """Transparent preflight approximation; provider usage replaces it after a call."""
    return max(1, math.ceil(len(text) / 4))


def pricing() -> dict:
    defaults = {
        "FIREWORKS_INPUT_PRICE_PER_MILLION": 0.30,
        "FIREWORKS_CACHED_INPUT_PRICE_PER_MILLION": 0.006,
        "FIREWORKS_OUTPUT_PRICE_PER_MILLION": 1.20,
    }
    def value(name: str):
        raw = os.getenv(name, "").strip()
        return float(raw) if raw else defaults[name]
    return {
        "currency": "USD",
        "unit": "per_million_tokens",
        "input": value("FIREWORKS_INPUT_PRICE_PER_MILLION"),
        "cached_input": value("FIREWORKS_CACHED_INPUT_PRICE_PER_MILLION"),
        "output": value("FIREWORKS_OUTPUT_PRICE_PER_MILLION"),
        "configured": True,
        "source": "https://fireworks.ai/models/deepseek-ai/deepseek-v4p1-flash",
        "as_of": "2026-11-27",
        "overridden_by_environment": any(os.getenv(name, "").strip() for name in defaults),
    }


def canonical_chunks() -> list[dict]:
    manifest = read_json(CHUNKS / "manifest.json")
    rows = [read_json(CHUNKS / item["file"]) for item in manifest["chunks"]]
    if len(rows) != manifest["chunk_count"]:
        raise ValueError("Canonical chunk manifest count does not match its files")
    return rows


def output_path(number: int) -> Path:
    return OUTPUT / f"chunk-{number:05}.json"


def context_record(row: dict, number: int) -> dict:
    copied = dict(row)
    copied.update({
        "context_schema_version": 1,
        "source_chunk_file": f"../docling_hierarchial/chunk-{number:05}.json",
        "context_status": "unprocessed",
        "retrieval_context": None,
        "contextual_retrieval_text": None,
        "context_model": os.getenv("FIREWORKS_MODEL", MODEL),
        "prompt_version": PROMPT_VERSION,
        "processed_at": None,
        "usage": None,
        "cache": None,
        "error": None,
    })
    return copied


def initialize_catalog() -> dict:
    rows = canonical_chunks()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for number, row in enumerate(rows, 1):
        path = output_path(number)
        if not path.is_file():
            write_json(path, context_record(row, number))
        else:
            saved = read_json(path)
            if saved.get("context_status") == "completed" and saved.get("usage"):
                calculated = estimate_cost(saved["usage"])
                if saved.get("cost") != calculated:
                    saved["cost"] = calculated
                    write_json(path, saved)
    document = DOCUMENT_TEXT.read_text(encoding="utf-8")
    source_manifest = read_json(CHUNKS / "manifest.json")
    existing = read_json(MANIFEST) if MANIFEST.is_file() else {}
    manifest = {
        "schema_version": 1,
        "document": "microsoft",
        "source_pdf": SOURCE.name,
        "document_prompt_source": DOCUMENT_TEXT.name,
        "source_sha256": source_manifest["source_sha256"],
        "document_text_sha256": sha256(document.encode()).hexdigest(),
        "source_chunk_folder": "docling_hierarchial",
        "output_folder": OUTPUT.name,
        "chunk_count": len(rows),
        "preprocess_limit": 10,
        "model": os.getenv("FIREWORKS_MODEL", MODEL),
        "model_context_length": 1_048_576,
        "prompt_version": PROMPT_VERSION,
        "document_estimated_tokens": estimate_tokens(document),
        "pricing": pricing(),
        "created_at": existing.get("created_at", utc_now()),
        "updated_at": utc_now(),
    }
    write_json(MANIFEST, manifest)
    return manifest


def parse_usage(payload: dict) -> dict:
    usage = payload.get("usage") or {}
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    cached = details.get("cached_tokens", usage.get("cached_tokens", 0)) or 0
    return {
        "prompt_tokens": usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0,
        "completion_tokens": usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0,
        "total_tokens": usage.get("total_tokens", 0) or 0,
        "cached_tokens": cached,
        "provider": usage,
    }


def estimate_cost(usage: dict) -> dict:
    rates = pricing()
    if rates["input"] is None or rates["output"] is None:
        return {"available": False, "usd": None, "reason": "Fireworks pricing is unavailable"}
    cached = min(usage["cached_tokens"], usage["prompt_tokens"])
    uncached = usage["prompt_tokens"] - cached
    cached_rate = rates["cached_input"] if rates["cached_input"] is not None else rates["input"]
    amount = (uncached * rates["input"] + cached * cached_rate + usage["completion_tokens"] * rates["output"]) / 1_000_000
    return {"available": True, "usd": round(amount, 8), "rates": rates}


@activity.defn
def initialize_context_catalog() -> dict:
    return initialize_catalog()


@activity.defn
def contextualize_fireworks_chunk(number: int, force: bool = False) -> dict:
    manifest = initialize_catalog()
    if not 1 <= number <= manifest["chunk_count"]:
        raise ApplicationError(f"Chunk {number} is outside 1-{manifest['chunk_count']}", non_retryable=True)
    path = output_path(number)
    record = read_json(path)
    if record.get("context_status") == "completed" and not force:
        return {"chunk": number, "status": "completed", "cached_artifact": True}
    key = os.getenv("FIREWORKS_API_KEY", "").strip()
    if not key:
        raise ApplicationError("Set FIREWORKS_API_KEY before contextualizing chunks", non_retryable=True)

    document = DOCUMENT_TEXT.read_text(encoding="utf-8")
    user_prompt = CHUNK_INSTRUCTION.format(chunk=record["text"].strip())
    record.update({"context_status": "processing", "error": None, "started_at": utc_now()})
    write_json(path, record)
    started = time.perf_counter()
    try:
        response = httpx.post(
            f"{os.getenv('FIREWORKS_BASE_URL', BASE_URL).rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": os.getenv("FIREWORKS_MODEL", MODEL),
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"<document>\n{document}\n</document>"},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0,
                "max_tokens": int(os.getenv("FIREWORKS_CONTEXT_MAX_TOKENS", "220")),
                "thinking": {"type": "disabled"},
            },
            timeout=httpx.Timeout(180.0, connect=20.0),
        )
        response.raise_for_status()
        payload = response.json()
        context = payload["choices"][0]["message"]["content"].strip()
        if not context:
            raise ValueError("Fireworks returned an empty context")
        usage = parse_usage(payload)
        record.update({
            "context_status": "completed",
            "retrieval_context": context,
            "contextual_retrieval_text": f"{context}\n\n{record['text'].strip()}",
            "context_model": os.getenv("FIREWORKS_MODEL", MODEL),
            "processed_at": utc_now(),
            "seconds": round(time.perf_counter() - started, 4),
            "usage": usage,
            "cache": {"cached_tokens": usage["cached_tokens"], "reported_by_provider": bool(usage["cached_tokens"])},
            "cost": estimate_cost(usage),
            "prompt": {
                "system": SYSTEM_PROMPT,
                "document_source": DOCUMENT_TEXT.name,
                "document_sha256": manifest["document_text_sha256"],
                "chunk_instruction": user_prompt,
                "ordering": "system, complete document, changing chunk",
            },
            "error": None,
        })
        write_json(path, record)
        return {"chunk": number, "status": "completed", "usage": usage, "seconds": record["seconds"]}
    except Exception as error:
        record.update({"context_status": "failed", "error": str(error), "processed_at": utc_now(),
                       "seconds": round(time.perf_counter() - started, 4)})
        write_json(path, record)
        raise

