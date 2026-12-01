"""Build a page-level spec envelope from an existing figure spec plus PyMuPDF layout. No model call.

    python src/page_spec_envelope.py            # page-004 defaults -> results/page-004-envelope/
    python src/page_spec_envelope.py SPEC.json SOURCE.pdf -o OUT.json

The original figure spec is embedded verbatim and never modified (its hash is recorded), so this is a
read-only adapter. PyMuPDF supplies page geometry and native text boxes; the spec supplies the meaning.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = ROOT / "inputs" / "page-004-spec.json"
DEFAULT_PDF = ROOT / "inputs" / "page-004-source.pdf"
DEFAULT_OUT = ROOT / "results" / "page-004-envelope" / "page-004.envelope.json"
SCHEMA_VERSION = 1
EDGE_STRIP_PT = 10  # full-height slivers (page edge bars) are decoration, not content


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rounded(box) -> list[float]:
    return [round(float(v), 2) for v in box]


def contains(outer: list[float], inner: list[float], tolerance: float = 2.0) -> bool:
    return (inner[0] >= outer[0] - tolerance and inner[1] >= outer[1] - tolerance
            and inner[2] <= outer[2] + tolerance and inner[3] <= outer[3] + tolerance)


def build(spec_path: Path, pdf_path: Path) -> dict:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    with pymupdf.open(pdf_path) as doc:
        page = doc[spec["page"] - 1] if len(doc) >= spec["page"] else doc[0]
        page_box = rounded(page.rect)
        blocks = [(rounded(b[:4]), b[4].strip()) for b in page.get_text("blocks") if b[6] == 0 and b[4].strip()]
        images = [rounded(i["bbox"]) for i in page.get_image_info()]

    regions: list[dict] = []
    for figure in spec["figures"]:
        box = rounded(figure["box_pt"])
        if not contains(page_box, box):
            raise ValueError(f"{figure['id']} box_pt {box} is outside the page {page_box}")
        inside = [text for b, text in blocks if contains(box, b)]
        regions.append({
            "id": figure["id"], "kind": "figure", "box_pt": box,
            "provenance": {"origin": "figure_spec", "author": spec.get("author"),
                           "file": spec_path.name, "file_sha256": sha256(spec_path)},
            "native_text_blocks_inside": len(inside),
            "payload": figure,  # verbatim copy of the authored figure
        })

    figure_boxes = [r["box_pt"] for r in regions]
    for index, (box, text) in enumerate(blocks, 1):
        if any(contains(fb, box) for fb in figure_boxes):
            continue  # already carried by the figure payload
        regions.append({
            "id": f"text-{index:02d}", "kind": "text", "box_pt": box,
            "provenance": {"origin": "pymupdf", "call": "page.get_text('blocks')"},
            "payload": {"text": text},
        })
    unspecified = []
    for index, box in enumerate(images, 1):
        if box[3] - box[1] >= page_box[3] - 1 and box[2] - box[0] <= EDGE_STRIP_PT:
            continue  # page-edge bar
        if any(contains(fb, box) or contains(box, fb) for fb in figure_boxes):
            continue
        region = {"id": f"image-{index:02d}", "kind": "image", "box_pt": box,
                  "provenance": {"origin": "pymupdf", "call": "page.get_image_info()"},
                  "payload": {"note": "embedded raster with no spec; content unknown"}}
        regions.append(region)
        unspecified.append(region["id"])

    regions.sort(key=lambda r: (r["box_pt"][1], r["box_pt"][0]))
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "page_spec",
        "source": {"document_id": spec["document_id"], "page": spec["page"],
                   "pdf": pdf_path.name, "sha256": sha256(pdf_path), "page_size_pt": page_box[2:]},
        "regions": regions,
        "coverage": {"specified_regions": [r["id"] for r in regions if r["provenance"]["origin"] == "figure_spec"],
                     "native_only_regions": [r["id"] for r in regions if r["provenance"]["origin"] == "pymupdf"],
                     "unspecified_images": unspecified},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", nargs="?", type=Path, default=DEFAULT_SPEC)
    parser.add_argument("pdf", nargs="?", type=Path, default=DEFAULT_PDF)
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    envelope = build(args.spec, args.pdf)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(envelope, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(args.output)
    print(json.dumps(envelope["coverage"], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
