"""Write a page spec for every page of a coverage-policy run, from its final.html. No model call.

    python src/coverage_page_specs.py RUN_DIR            # writes RUN_DIR/pages/page-NNN/spec/page-spec.json
    python src/coverage_page_specs.py RUN_DIR --dry-run  # print the summary only

A spec records, side by side: the content of final.html as structured blocks (headings, paragraphs, list items,
tables), the native PyMuPDF layout of the source page (text blocks, table boxes, images), and a verification of
the one against the other. Where the page has no text layer (image-only pages) there is nothing to verify
against, and the spec says so instead of claiming a pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

import pymupdf
from bs4 import BeautifulSoup, Tag

SCHEMA_VERSION = 1
BLOCK_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "table", "figure"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKD", value).casefold())


def rounded(box) -> list[float]:
    return [round(float(v), 2) for v in box]


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def parse_blocks(html: str) -> list[dict]:
    """Ordered content blocks. Nested lists are flattened with a depth; tables keep their cell grid."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["style", "script", "head"]):
        tag.decompose()
    body = soup.body or soup
    blocks: list[dict] = []

    def walk(node: Tag, list_depth: int) -> None:
        for child in node.children:
            if not isinstance(child, Tag):
                continue
            name = child.name
            if name == "table":
                head = child.find("thead")
                header_rows = [[clean(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
                               for tr in (head.find_all("tr") if head else [])]
                body_rows = [[clean(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
                             for tr in child.find_all("tr") if not head or tr.find_parent("thead") is None]
                blocks.append({"type": "table", "headers": header_rows[0] if header_rows else [], "rows": body_rows})
            elif name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
                blocks.append({"type": "heading", "level": int(name[1]), "text": clean(child.get_text(" "))})
            elif name == "p":
                text = clean(child.get_text(" "))
                if text:
                    blocks.append({"type": "paragraph", "text": text})
            elif name in {"ul", "ol"}:
                for item in child.find_all("li", recursive=False):
                    text = clean("".join(
                        part.get_text(" ") if isinstance(part, Tag) else str(part)
                        for part in item.children
                        if not (isinstance(part, Tag) and part.name in {"ul", "ol"})))
                    if text:
                        blocks.append({"type": "list_item", "ordered": name == "ol",
                                       "depth": list_depth, "text": text})
                    for nested in item.find_all(["ul", "ol"], recursive=False):
                        walk_list(nested, list_depth + 1)
            elif name in {"div", "section", "main", "article", "header", "footer", "body", "figure"}:
                walk(child, list_depth)

    def walk_list(list_tag: Tag, depth: int) -> None:
        holder = BeautifulSoup("<div></div>", "html.parser").div
        holder.append(list_tag.__copy__())
        walk(holder, depth)

    walk(body, 0)
    return blocks


def native_layout(pdf_path: Path) -> tuple[dict, str]:
    with pymupdf.open(pdf_path) as doc:
        page = doc[0]
        words = page.get_text("words")
        text = page.get_text("text")
        layout = {
            "page_size_pt": rounded(page.rect)[2:],
            "has_text_layer": len(words) > 0,
            "word_count": len(words),
            "text_blocks": [{"box_pt": rounded(b[:4]), "text": clean(b[4])}
                            for b in page.get_text("blocks") if b[6] == 0 and clean(b[4])],
            "table_boxes_pt": [rounded(t.bbox) for t in page.find_tables().tables],
            "images": [rounded(i["bbox"]) for i in page.get_image_info()],
        }
    return layout, text


def verify(blocks: list[dict], native_text: str, has_text_layer: bool) -> dict:
    if not has_text_layer:
        return {"status": "no_text_layer",
                "note": "image-only page: content cannot be checked against native text"}
    native = norm(native_text)
    cells = [clean(c) for b in blocks if b["type"] == "table" for row in [b["headers"], *b["rows"]] for c in row]
    texts = [b["text"] for b in blocks if b["type"] in {"heading", "paragraph", "list_item"}]
    items = [t for t in cells + texts if norm(t)]
    missing = [t for t in items if norm(t) not in native]
    html_norm = norm(" ".join(items))
    native_tokens = [w for w in re.findall(r"[A-Za-z0-9]{4,}", native_text)]
    absent = sorted({w for w in native_tokens if norm(w) not in html_norm})
    return {"status": "checked", "items_checked": len(items),
            "html_items_not_in_native_text": missing[:25],
            "native_words_absent_from_html": absent[:25],
            "native_words_absent_count": len(absent)}


def build_page_spec(run_dir: Path, page_dir: Path) -> dict:
    manifest = json.loads((page_dir / "page-manifest.json").read_text(encoding="utf-8"))
    final = page_dir / "final.html"
    html = final.read_text(encoding="utf-8")
    pdf = page_dir / "source.pdf"
    layout, native_text = native_layout(pdf)
    blocks = parse_blocks(html)
    flags_file = page_dir / "review-flags.json"
    flags = json.loads(flags_file.read_text(encoding="utf-8")).get("flags", []) if flags_file.exists() else []
    return {
        "schema_version": SCHEMA_VERSION,
        "kind": "coverage_page_spec",
        "source": {"run": run_dir.name, "document_id": run_dir.parent.name, "page": manifest["page"],
                   "pdf": f"{page_dir.name}/source.pdf", "pdf_sha256": sha256_bytes(pdf.read_bytes()),
                   "page_size_pt": layout["page_size_pt"]},
        "produced_by": {"tool_id": manifest.get("tool_id"), "status": manifest.get("status"),
                        "final_html_sha256": sha256_bytes(final.read_bytes()),
                        "open_review_flags": [f for f in flags if f.get("status") == "open"]},
        "native_layout": layout,
        "content_blocks": blocks,
        "verification": verify(blocks, native_text, layout["has_text_layer"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    run_dir = args.run_dir.resolve()
    for page_dir in sorted((run_dir / "pages").glob("page-*")):
        if not (page_dir / "final.html").exists():
            print(f"{page_dir.name}: no final.html, skipped")
            continue
        spec = build_page_spec(run_dir, page_dir)
        v = spec["verification"]
        counts = {t: sum(b["type"] == t for b in spec["content_blocks"]) for t in ("heading", "paragraph", "list_item", "table")}
        print(page_dir.name, spec["produced_by"]["tool_id"], spec["produced_by"]["status"], counts, v["status"],
              {k: v[k] for k in ("items_checked", "native_words_absent_count") if k in v})
        if not args.dry_run:
            out = page_dir / "spec" / "page-spec.json"
            out.parent.mkdir(exist_ok=True)
            out.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
