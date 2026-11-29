"""Merge contiguous canonical chunks into one record per Docling section."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

from common import document_pdf_dir, read_json, write_json


DOCUMENT_DIR = document_pdf_dir("microsoft")
SOURCE = DOCUMENT_DIR / "docling_hierarchial"
TARGET = DOCUMENT_DIR / "section_chunks"


def chunk_number(row: dict) -> int:
    return int(row["id"].rsplit("-", 1)[1])


def group_key(row: dict) -> tuple:
    path = tuple(row.get("section_path") or [])
    # Without a heading there is no reliable section boundary, so keep it atomic.
    return ("section", *path) if path else ("unsectioned", chunk_number(row))


def union_bounds(rows: list[dict]) -> dict[str, list[float]]:
    merged = {}
    for row in rows:
        for page, bounds in row.get("page_bounds", {}).items():
            if page not in merged:
                merged[page] = list(bounds)
            else:
                old = merged[page]
                merged[page] = [min(old[0], bounds[0]), min(old[1], bounds[1]),
                                max(old[2], bounds[2]), max(old[3], bounds[3])]
    return {page: merged[page] for page in sorted(merged, key=int)}


def merge(rows: list[dict]) -> dict:
    first = chunk_number(rows[0])
    last = chunk_number(rows[-1])
    source_ids = [row["id"] for row in rows]
    source_numbers = [chunk_number(row) for row in rows]
    provenance = []
    for row in rows:
        number = chunk_number(row)
        for item in row.get("provenance", []):
            provenance.append({**item, "source_chunk_id": row["id"], "source_chunk_number": number})
    text = "\n\n".join(row["text"].strip() for row in rows if row.get("text", "").strip())
    pages = sorted({page for row in rows for page in row.get("pages", [])})
    section_path = list(rows[0].get("section_path") or [])
    return {
        "schema_version": 1,
        "id": f"microsoft-section-{first:05}-{last:05}",
        "document": rows[0]["document"],
        "source_pdf": rows[0]["source_pdf"],
        "source_sha256": rows[0]["source_sha256"],
        "source_chunk_ids": source_ids,
        "source_chunk_numbers": source_numbers,
        "source_chunk_start": first,
        "source_chunk_end": last,
        "pages": pages,
        "page_start": pages[0],
        "page_end": pages[-1],
        "section": rows[0].get("section", ""),
        "section_path": section_path,
        "content_types": sorted({value for row in rows for value in row.get("content_types", [])}),
        "coordinate_space": "PDF points, top-left origin",
        "provenance": provenance,
        "page_bounds": union_bounds(rows),
        "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
        "text": text,
    }


def main() -> None:
    manifest = read_json(SOURCE / "manifest.json")
    rows = [json.loads(line) for line in (SOURCE / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()]
    groups = []
    for row in rows:
        key = group_key(row)
        if not groups or groups[-1][0] != key:
            groups.append((key, [row]))
        else:
            groups[-1][1].append(row)
    merged = [merge(group) for _, group in groups]

    staging = Path(tempfile.mkdtemp(prefix=".section-chunks-", dir=PDF))
    try:
        entries = []
        with (staging / "chunks.jsonl").open("w", encoding="utf-8") as stream:
            for row in merged:
                filename = f"chunk-{row['source_chunk_start']:05}_{row['source_chunk_end']:05}.json"
                write_json(staging / filename, row)
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
                entries.append({
                    "id": row["id"], "file": filename, "section_path": row["section_path"],
                    "source_chunk_ids": row["source_chunk_ids"], "pages": row["pages"],
                    "text_sha256": row["text_sha256"],
                })
        output_manifest = {
            "schema_version": 1,
            "document": manifest["document"],
            "source_pdf": manifest["source_pdf"],
            "source_sha256": manifest["source_sha256"],
            "generator": "contiguous section_path merger",
            "source_chunkifier": manifest["chunkifier"],
            "chunkifier": "docling_section_merged",
            "coordinate_space": manifest["coordinate_space"],
            "source_chunk_count": len(rows),
            "chunk_count": len(merged),
            "pdf_pages": manifest["pdf_pages"],
            "represented_pages": manifest["represented_pages"],
            "unrepresented_pages": manifest["unrepresented_pages"],
            "chunks": entries,
        }
        write_json(staging / "manifest.json", output_manifest)
        (staging / "README.md").write_text(
            "# Microsoft FY2026 section chunks\n\n"
            "Contiguous canonical Docling chunks sharing the same complete `section_path` are merged. "
            "Unsectioned chunks remain separate. Every record preserves source chunk IDs, item-level "
            "provenance, and per-page union bounds.\n",
            encoding="utf-8",
        )
        previous = TARGET.with_name(TARGET.name + ".previous")
        if previous.exists():
            shutil.rmtree(previous)
        if TARGET.exists():
            TARGET.replace(previous)
        staging.replace(TARGET)
        if previous.exists():
            shutil.rmtree(previous)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    print(f"Merged {len(rows)} canonical chunks into {len(merged)} section chunks at {TARGET}")


if __name__ == "__main__":
    main()
