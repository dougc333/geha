"""Score source-page retrieval with Ragas using human-authored gold references."""
from collections import defaultdict
from statistics import mean

from temporalio import activity

from chunks import STRATEGIES, search
from common import OUTPUT, ROOT, doc_dir, read_json, write_json

METHODS = ("bm25", "vector", "hybrid")


@activity.defn
async def evaluate_retrieval(documents: list[str]) -> dict:
    from ragas import SingleTurnSample
    from ragas.metrics import IDBasedContextPrecision, IDBasedContextRecall

    settings = read_json(OUTPUT / "index-report.json")
    data = [read_json(doc_dir(key) / "detection.json") for key in documents]
    fixture = all(row["dataset"] == "fixture" for row in data)
    path = OUTPUT / "fixture-gold.json" if fixture else ROOT / "src" / "gold.json"
    if not path.is_file():
        raise ValueError(f"Gold references are required at {path}")
    gold = read_json(path)
    pages = {row["document"]: row["pages"] for row in data}
    for case in gold:
        for ref in case["references"]:
            document, page = ref.split(":")
            if document not in pages or not 1 <= int(page) <= pages[document]:
                raise ValueError(f"Gold reference is outside the evaluated corpus: {ref}")

    precision, recall = IDBasedContextPrecision(), IDBasedContextRecall()
    breakdown = []
    summary = []
    for strategy in STRATEGIES:
        for method in METHODS:
            if not settings[strategy]["available"]:
                summary.append({"strategy": strategy, "method": method, "status": "unavailable"})
                continue
            results = []
            for case in gold:
                matches = search(strategy, method, case["question"], 3)
                ids = list(dict.fromkeys(f"{hit['document']}:{page}" for hit in matches for page in hit["pages"]))
                references = case["references"]
                sample = SingleTurnSample(retrieved_context_ids=ids, reference_context_ids=references)
                p = await precision.single_turn_ascore(sample)
                r = await recall.single_turn_ascore(sample)
                positions = [rank for rank, source in enumerate(ids, 1) if source in references]
                row = {"case": case["id"], "strategy": strategy, "method": method,
                       "precision": p, "recall": r, "rr": 1/min(positions) if positions else 0,
                       "references": references, "retrieved_pages": ids,
                       "missing": [ref for ref in references if ref not in ids]}
                results.append(row)
                breakdown.append(row)
            summary.append({"strategy": strategy, "method": method, "status": "scored",
                            **{key: round(mean(row[key] for row in results), 4)
                               for key in ("precision", "recall", "rr")},
                            "misses": sum(bool(row["missing"]) for row in results)})
    report = {"dataset": "fixture" if fixture else "sec", "k": 3, "questions": len(gold),
              "summary": summary, "queries": breakdown}
    write_json(OUTPUT / "ragas-results.json", report)
    return report
