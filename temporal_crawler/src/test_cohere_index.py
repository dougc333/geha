"""Offline regression test for Cohere index construction and all retrieval modes."""
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import cohere_index


class FakeCohereClient:
    def __init__(self, api_key):
        assert api_key == "test-key"

    def embed(self, *, texts, output_dimension, **kwargs):
        vectors = []
        for text in texts:
            vector = np.zeros(output_dimension, dtype=np.float32)
            for token in text.lower().split():
                index = int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big") % output_dimension
                vector[index] += 1
            norm = np.linalg.norm(vector)
            vectors.append((vector / norm if norm else vector).tolist())
        return SimpleNamespace(embeddings=SimpleNamespace(float=vectors))


def main():
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        with (
            patch.dict(os.environ, {"COHERE_API_KEY": "test-key"}),
            patch.object(cohere_index, "INDEX", root / "index"),
            patch.object(cohere_index, "STAGING", root / "staging"),
            patch.object(cohere_index, "require_document_approval", return_value={"approved": True, "approved_by": "test"}),
            patch.object(cohere_index.activity, "heartbeat"),
            patch("cohere.ClientV2", FakeCohereClient),
        ):
            plan = cohere_index.prepare_cohere_index()
            for batch in range(plan["batches"]):
                cohere_index.embed_cohere_batch(plan["id"], batch)
            report = cohere_index.finalize_cohere_index(plan["id"])
            assert report["vectors"] == report["bm25_records"] == 590
            assert np.load(root / "index" / "vectors.npy").shape == (590, 1024)
            for method in ("bm25", "vector", "hybrid"):
                results = cohere_index.query_cohere_index(method, "Microsoft Cloud revenue", 5)
                assert len(results) == 5
                assert all(row["method"] == method and row["pages"] for row in results)
        print("Verified Cohere batching, vector validation, BM25, vector, and hybrid retrieval offline.")


if __name__ == "__main__":
    main()
