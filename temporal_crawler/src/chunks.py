"""Build separate whole-PDF Docling and one-chunk-per-page retrieval indexes."""
import re
import sqlite3
import time
from contextlib import closing

from temporalio import activity

from approval_gate import require_document_approval
from common import OUTPUT, doc_dir, local_cache, read_json, source_pdf, write_json

STRATEGIES = ("docling", "single-page")


def record(document, number, text, pages, section=""):
    return {"id": f"{document}-{number:05}", "document": document,
            "pages": sorted(set(pages)), "section": section, "text": text}


def single_pages(document):
    found = []
    for path in sorted((doc_dir(document) / "pages").glob("page-*/text.txt")):
        page = int(path.parent.name.rsplit("-", 1)[1])
        found.append(record(document, page, path.read_text(encoding="utf-8").strip(), [page]))
    inspected = read_json(doc_dir(document) / "detection.json")["pages"]
    if len(found) != inspected:
        raise ValueError(f"{document}: expected {inspected} split pages, found {len(found)}")
    return found


def chunk_docling(document, baseline):
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling_core.transforms.chunker import HierarchicalChunker

    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True)
    options.accelerator_options.num_threads = 2
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    converted = converter.convert(source_pdf(document), raises_on_error=False)
    if converted.status.value not in ("success", "partial_success"):
        raise RuntimeError(f"Docling reports {converted.status.value}")
    errors = [{"type": "docling", "message": str(error.error_message)} for error in converted.errors]
    doc = converted.document
    found = []
    for i, item in enumerate(HierarchicalChunker().chunk(doc), 1):
        pages = {int(prov.page_no) for element in item.meta.doc_items for prov in element.prov}
        if not item.text.strip() or not pages or not pages <= set(range(1, len(baseline)+1)):
            errors.append({"type": "bad-chunk", "chunk": i})
            continue
        headings = item.meta.headings or []
        found.append(record(document, i, item.text, pages, headings[-1] if headings else ""))
    represented = {page for row in found for page in row["pages"]}
    for entry in baseline:
        if entry["text"] and entry["pages"][0] not in represented:
            errors.append({"type": "missing-page", "page": entry["pages"][0]})
    return found, errors


@activity.defn
def chunk_document(document: str) -> dict:
    approval = require_document_approval(document)
    local_cache()
    folder = doc_dir(document)
    report = read_json(folder / "detection.json")
    start = time.perf_counter()
    baseline = single_pages(document)
    single_seconds = time.perf_counter() - start
    start = time.perf_counter()
    try:
        docling, errors = chunk_docling(document, baseline)
        status = "page-fallback" if len(errors) >= 3 else "docling"
    except Exception as error:
        # A failed conversion is a separate outcome. The baseline remains usable.
        docling = []
        errors = [{"type": "conversion-failed", "message": str(error)}]
        status = "docling-failed"
    elapsed = time.perf_counter() - start

    for strategy, rows in (("docling", docling), ("single-page", baseline)):
        write_json(folder / f"chunks-{strategy}.json", rows)
        md = ["# " + ("Docling chunks" if strategy == "docling" else "Single-page chunks")]
        if strategy == "docling" and status != "docling":
            md.append(f"Status: {status}. This Markdown export uses native single-page chunks.")
        published = baseline if strategy == "docling" and status != "docling" else rows
        for row in published:
            pages = ", ".join(map(str, row["pages"]))
            md.append(f"## {row['id']} · PDF page {pages}\n\n{row['text']}")
        (folder / ("chunks_docling.md" if strategy == "docling" else "chunks_single_page.md")).write_text(
            "\n\n".join(md) + "\n", encoding="utf-8")
    stats = {"document": document, "dataset": report["dataset"], "status": status,
             "approval": approval,
             "docling_chunks": len(docling), "page_chunks": len(baseline), "errors": errors,
             "published_strategy": "docling" if status == "docling" else "single-page",
             "docling_seconds": round(elapsed, 4), "single_page_seconds": round(single_seconds, 4)}
    write_json(folder / "chunk-report.json", stats)
    return stats


def index_path(strategy):
    if strategy not in STRATEGIES:
        raise ValueError("Unknown chunking strategy")
    return OUTPUT / "indexes" / strategy


@activity.defn
def index_chunks(documents: list[str]) -> dict:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from scipy.sparse import save_npz

    statuses = {}
    for strategy in STRATEGIES:
        folder = index_path(strategy)
        rows = [row for key in documents for row in read_json(doc_dir(key) / f"chunks-{strategy}.json") if row["text"]]
        if not rows or (strategy == "docling" and any(
            read_json(doc_dir(key) / "chunk-report.json")["status"] == "docling-failed" for key in documents
        )):
            statuses[strategy] = {"available": False, "reason": "Missing chunks for one or more documents"}
            continue
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / "bm25.sqlite"
        staging = folder / "bm25.build.sqlite"
        staging.unlink(missing_ok=True)
        with closing(sqlite3.connect(staging)) as connection, connection:
            connection.execute("CREATE VIRTUAL TABLE fts USING fts5(idx UNINDEXED, body)")
            connection.executemany("INSERT INTO fts VALUES (?, ?)",
                                   ((i, row["section"] + "\n" + row["text"]) for i, row in enumerate(rows)))
        staging.replace(target)
        encoder = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), dtype="float32", sublinear_tf=True)
        # sklearn requires a NumPy dtype for some versions.
        import numpy as np
        encoder.set_params(dtype=np.float32)
        matrix = encoder.fit_transform([row["section"] + "\n" + row["text"] for row in rows])
        save_npz(folder / "vectors.npz", matrix)
        write_json(folder / "vector-config.json", {"vocabulary": {key: int(value) for key, value in encoder.vocabulary_.items()},
                                                   "idf": encoder.idf_.tolist()})
        write_json(folder / "records.json", rows)
        statuses[strategy] = {"available": True, "chunks": len(rows)}
    write_json(OUTPUT / "index-report.json", statuses)
    return statuses


def search(strategy, method, query, limit):
    if not 1 <= limit <= 20 or method not in {"bm25", "vector", "hybrid"}:
        raise ValueError("Invalid retrieval arguments")
    if not read_json(OUTPUT / "index-report.json")[strategy]["available"]:
        raise ValueError(f"{strategy} index unavailable")
    folder = index_path(strategy)
    rows = read_json(folder / "records.json")
    rankings = []
    if method in ("bm25", "hybrid"):
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.lower())))
        with closing(sqlite3.connect(f"file:{folder / 'bm25.sqlite'}?mode=ro", uri=True)) as connection:
            expression = " OR ".join(f'"{term}"' for term in terms)
            hits = connection.execute("SELECT idx, -bm25(fts) AS score FROM fts WHERE fts MATCH ? ORDER BY score DESC, idx LIMIT ?",
                                      (expression, limit * 3)).fetchall() if expression else []
        rankings.append(hits)
    if method in ("vector", "hybrid"):
        from scipy.sparse import load_npz
        from sklearn.feature_extraction.text import TfidfVectorizer
        import numpy as np
        config = read_json(folder / "vector-config.json")
        scorer = TfidfVectorizer(analyzer="char_wb", ngram_range=(3,5), vocabulary=config["vocabulary"],
                                 dtype=np.float32, sublinear_tf=True)
        scorer.idf_ = np.asarray(config["idf"], dtype=np.float32)
        scores = (load_npz(folder / "vectors.npz") @ scorer.transform([query]).T).toarray().ravel()
        best = sorted((i for i, score in enumerate(scores) if score > 0), key=lambda i:(-scores[i],i))
        rankings.append([(i, float(scores[i])) for i in best[:limit*3]])
    combined = {}
    for ranking in rankings:
        for rank, (i, score) in enumerate(ranking, 1):
            combined[i] = combined.get(i, 0) + (1/(60+rank) if method == "hybrid" else score)
    return [dict(rows[i], score=score) for i, score in
            sorted(combined.items(), key=lambda pair:(-pair[1],pair[0]))[:limit]]


@activity.defn
def query_index(strategy: str, method: str, query: str, limit: int) -> list[dict]:
    return search(strategy, method, query, limit)
