"""Cohere dense embeddings and SQLite BM25 over the canonical Docling chunks."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from typing import Literal

import numpy as np
from temporalio import activity
from temporalio.exceptions import ApplicationError

from approval_gate import require_document_approval
from common import OUTPUT, document_pdf_dir, read_json, write_json


MICROSOFT_DIR = document_pdf_dir("microsoft")
CHUNKS = MICROSOFT_DIR / "docling_hierarchial" / "chunks.jsonl"
CHUNK_MANIFEST = MICROSOFT_DIR / "docling_hierarchial" / "manifest.json"
INDEX = OUTPUT / "indexes" / "cohere-docling-hierarchical"
LOCAL_INDEX = OUTPUT / "indexes" / "local-docling-hierarchical"
STAGING = OUTPUT / "indexes" / ".cohere-staging"
DOCUMENT_MODEL = "embed-v5.0-pro"
QUERY_MODEL = "embed-v5.0-fast"
DIMENSIONS = 1024
BATCH_SIZE = 96
CONTEXT_VERSION = "microsoft-annual-report-v1"


def configuration() -> dict:
    return {
        "document_model": os.getenv("COHERE_DOCUMENT_MODEL", DOCUMENT_MODEL),
        "query_model": os.getenv("COHERE_QUERY_MODEL", QUERY_MODEL),
        "dimensions": int(os.getenv("COHERE_EMBED_DIMENSIONS", str(DIMENSIONS))),
        "context_version": CONTEXT_VERSION,
    }


def chunks() -> list[dict]:
    if not CHUNKS.is_file() or not CHUNK_MANIFEST.is_file():
        raise ValueError(f"Canonical chunks are required at {CHUNKS}")
    rows = [json.loads(line) for line in CHUNKS.read_text(encoding="utf-8").splitlines() if line.strip()]
    identifiers = [row["id"] for row in rows]
    if not rows or len(identifiers) != len(set(identifiers)):
        raise ValueError("Canonical chunks are empty or contain duplicate IDs")
    if any(not row.get("text", "").strip() or not row.get("pages") for row in rows):
        raise ValueError("Every canonical chunk must contain text and page provenance")
    return rows


def retrieval_text(row: dict) -> str:
    """Add stable semantic scope while keeping non-semantic metadata out of the text."""
    section = " > ".join(row.get("section_path") or [])
    values = [
        "Microsoft | Annual Report | Fiscal Year 2026",
        f"Section: {section}" if section else "",
        row["text"].strip(),
    ]
    return "\n".join(value for value in values if value)


def require_api_key() -> str:
    key = os.getenv("COHERE_API_KEY", "").strip()
    if not key:
        raise ApplicationError("Set COHERE_API_KEY before building or querying Cohere vectors", non_retryable=True)
    return key


def plan_id(rows: list[dict], config: dict) -> str:
    manifest = read_json(CHUNK_MANIFEST)
    value = "|".join([
        manifest["source_sha256"],
        config["document_model"],
        str(config["dimensions"]),
        config["context_version"],
        str(len(rows)),
    ])
    return sha256(value.encode("utf-8")).hexdigest()[:20]


@activity.defn
def prepare_cohere_index() -> dict:
    approval = require_document_approval("microsoft")
    require_api_key()
    rows = chunks()
    config = configuration()
    identifier = plan_id(rows, config)
    folder = STAGING / identifier
    folder.mkdir(parents=True, exist_ok=True)
    plan = {
        "id": identifier,
        "chunks": len(rows),
        "batches": (len(rows) + BATCH_SIZE - 1) // BATCH_SIZE,
        "batch_size": BATCH_SIZE,
        "approval": approval,
        **config,
    }
    write_json(folder / "plan.json", plan)
    return plan


def plan_folder(identifier: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{20}", identifier):
        raise ValueError("Invalid Cohere index plan ID")
    folder = STAGING / identifier
    if not (folder / "plan.json").is_file():
        raise ValueError("Unknown Cohere index plan")
    return folder


@activity.defn
def embed_cohere_batch(identifier: str, batch: int) -> dict:
    import cohere

    folder = plan_folder(identifier)
    plan = read_json(folder / "plan.json")
    if not 0 <= batch < plan["batches"]:
        raise ApplicationError("Invalid Cohere batch number", non_retryable=True)
    target = folder / f"batch-{batch:04}.npy"
    metadata = folder / f"batch-{batch:04}.json"
    if target.is_file() and metadata.is_file():
        saved = read_json(metadata)
        matrix = np.load(target, allow_pickle=False)
        if matrix.shape == (saved["count"], plan["dimensions"]):
            return saved

    rows = chunks()
    start = batch * plan["batch_size"]
    selected = rows[start:start + plan["batch_size"]]
    activity.heartbeat({"batch": batch + 1, "batches": plan["batches"], "state": "requesting"})
    client = cohere.ClientV2(api_key=require_api_key())
    response = client.embed(
        model=plan["document_model"],
        texts=[retrieval_text(row) for row in selected],
        input_type="search_document",
        embedding_types=["float"],
        output_dimension=plan["dimensions"],
    )
    matrix = np.asarray(response.embeddings.float, dtype=np.float32)
    expected = (len(selected), plan["dimensions"])
    if matrix.shape != expected or not np.isfinite(matrix).all():
        raise RuntimeError(f"Cohere returned invalid embedding matrix {matrix.shape}; expected {expected}")
    with tempfile.NamedTemporaryFile("wb", dir=folder, delete=False) as stream:
        temporary = Path(stream.name)
        np.save(stream, matrix, allow_pickle=False)
    temporary.replace(target)
    result = {
        "batch": batch,
        "count": len(selected),
        "first": selected[0]["id"],
        "last": selected[-1]["id"],
    }
    write_json(metadata, result)
    activity.heartbeat({"batch": batch + 1, "batches": plan["batches"], "state": "saved"})
    return result


def build_bm25(path: Path, rows: list[dict]) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE VIRTUAL TABLE chunks_fts USING fts5(chunk_id UNINDEXED, body, tokenize='unicode61')")
        connection.executemany(
            "INSERT INTO chunks_fts VALUES (?, ?)",
            ((row["id"], retrieval_text(row)) for row in rows),
        )


@activity.defn
def build_canonical_local_index() -> dict:
    """Build deterministic BM25 and TF-IDF vector indexes over canonical chunks."""
    from scipy.sparse import save_npz
    from sklearn.feature_extraction.text import TfidfVectorizer

    approval = require_document_approval("microsoft")
    rows = chunks()
    texts = [retrieval_text(row) for row in rows]
    LOCAL_INDEX.parent.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix=".local-index-", dir=LOCAL_INDEX.parent))
    try:
        build_bm25(target / "bm25.sqlite", rows)
        encoder = TfidfVectorizer(
            analyzer="char_wb", ngram_range=(3, 5), dtype=np.float32, sublinear_tf=True,
        )
        vectors = encoder.fit_transform(texts)
        save_npz(target / "vectors.npz", vectors)
        write_json(target / "vector-config.json", {
            "analyzer": "char_wb",
            "ngram_range": [3, 5],
            "vocabulary": {key: int(value) for key, value in encoder.vocabulary_.items()},
            "idf": encoder.idf_.tolist(),
        })
        write_json(target / "records.json", rows)
        manifest = read_json(CHUNK_MANIFEST)
        report = {
            "backend": "local",
            "retrieval_methods": ["bm25", "vector", "hybrid"],
            "source_pdf": manifest["source_pdf"],
            "source_sha256": manifest["source_sha256"],
            "chunkifier": manifest.get("chunkifier", "docling_hierarchical"),
            "chunks": len(rows),
            "vectors": int(vectors.shape[0]),
            "dimensions": int(vectors.shape[1]),
            "approval": approval,
            "storage": {
                "vectors": "vectors.npz", "vector_config": "vector-config.json",
                "bm25": "bm25.sqlite", "records": "records.json",
            },
        }
        write_json(target / "manifest.json", report)
        previous = LOCAL_INDEX.with_name(LOCAL_INDEX.name + ".previous")
        if previous.exists():
            shutil.rmtree(previous)
        if LOCAL_INDEX.exists():
            LOCAL_INDEX.replace(previous)
        target.replace(LOCAL_INDEX)
        if previous.exists():
            shutil.rmtree(previous)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return report


@activity.defn
def finalize_cohere_index(identifier: str) -> dict:
    folder = plan_folder(identifier)
    plan = read_json(folder / "plan.json")
    rows = chunks()
    matrices = []
    for batch in range(plan["batches"]):
        path = folder / f"batch-{batch:04}.npy"
        metadata = folder / f"batch-{batch:04}.json"
        if not path.is_file() or not metadata.is_file():
            raise RuntimeError(f"Cohere batch {batch} is incomplete")
        matrices.append(np.load(path, allow_pickle=False))
    vectors = np.concatenate(matrices)
    if vectors.shape != (len(rows), plan["dimensions"]) or not np.isfinite(vectors).all():
        raise RuntimeError("Final Cohere vector index failed validation")

    target = Path(tempfile.mkdtemp(prefix=".cohere-index-", dir=INDEX.parent))
    try:
        with (target / "vectors.npy").open("wb") as stream:
            np.save(stream, vectors, allow_pickle=False)
        write_json(target / "records.json", rows)
        build_bm25(target / "bm25.sqlite", rows)
        manifest = read_json(CHUNK_MANIFEST)
        report = {
            **plan,
            "source_pdf": manifest["source_pdf"],
            "source_sha256": manifest["source_sha256"],
            "chunkifier": manifest.get("chunkifier", "docling_hierarchical"),
            "vectors": len(rows),
            "bm25_records": len(rows),
            "storage": {"vectors": "vectors.npy", "bm25": "bm25.sqlite", "records": "records.json"},
        }
        write_json(target / "manifest.json", report)
        previous = INDEX.with_name(INDEX.name + ".previous")
        if previous.exists():
            shutil.rmtree(previous)
        if INDEX.exists():
            INDEX.replace(previous)
        target.replace(INDEX)
        if previous.exists():
            shutil.rmtree(previous)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return report


def index_manifest() -> dict:
    path = INDEX / "manifest.json"
    if not path.is_file():
        raise ValueError("Build the Cohere index before searching it")
    return read_json(path)


def bm25_results(query: str, limit: int) -> list[tuple[str, float]]:
    terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.lower())))
    expression = " OR ".join(f'"{term}"' for term in terms)
    if not expression:
        return []
    with closing(sqlite3.connect(f"file:{INDEX / 'bm25.sqlite'}?mode=ro", uri=True)) as connection:
        return connection.execute(
            "SELECT chunk_id, -bm25(chunks_fts) AS score FROM chunks_fts "
            "WHERE chunks_fts MATCH ? ORDER BY score DESC LIMIT ?",
            (expression, limit),
        ).fetchall()


def query_embedding(query: str, manifest: dict) -> np.ndarray:
    import cohere

    response = cohere.ClientV2(api_key=require_api_key()).embed(
        model=manifest["query_model"],
        texts=[query],
        input_type="search_query",
        embedding_types=["float"],
        output_dimension=manifest["dimensions"],
    )
    vector = np.asarray(response.embeddings.float[0], dtype=np.float32)
    if vector.shape != (manifest["dimensions"],) or not np.isfinite(vector).all():
        raise RuntimeError("Cohere returned an invalid query embedding")
    return vector


def vector_results(query: str, manifest: dict, limit: int) -> list[tuple[str, float]]:
    records = read_json(INDEX / "records.json")
    vectors = np.load(INDEX / "vectors.npy", mmap_mode="r", allow_pickle=False)
    scores = vectors @ query_embedding(query, manifest)
    best = np.argsort(-scores)[:limit]
    return [(records[index]["id"], float(scores[index])) for index in best]


def reciprocal_rank_fusion(rankings: list[list[tuple[str, float]]], limit: int) -> list[tuple[str, float]]:
    combined = {}
    for ranking in rankings:
        for rank, (identifier, _) in enumerate(ranking, 1):
            combined[identifier] = combined.get(identifier, 0) + 1 / (60 + rank)
    return sorted(combined.items(), key=lambda row: (-row[1], row[0]))[:limit]


@activity.defn
def query_cohere_index(method: Literal["bm25", "vector", "hybrid"], query: str, limit: int) -> list[dict]:
    if method not in {"bm25", "vector", "hybrid"} or not 1 <= limit <= 20 or not query.strip():
        raise ApplicationError("Invalid Cohere retrieval request", non_retryable=True)
    manifest = index_manifest()
    candidates = max(limit * 4, 20)
    rankings = []
    if method in {"bm25", "hybrid"}:
        rankings.append(bm25_results(query, candidates))
    if method in {"vector", "hybrid"}:
        rankings.append(vector_results(query, manifest, candidates))
    ranked = reciprocal_rank_fusion(rankings, limit) if method == "hybrid" else rankings[0][:limit]
    records = {row["id"]: row for row in read_json(INDEX / "records.json")}
    return [{**records[identifier], "score": score, "method": method} for identifier, score in ranked]
