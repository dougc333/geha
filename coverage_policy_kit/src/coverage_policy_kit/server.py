"""Zero-dependency HTTP API server for the Coverage Policy Kit React Inspector UI.

Uses Python stdlib ThreadingHTTPServer + pymupdf + coverage_policy_kit only.
Run with:
    python -m coverage_policy_kit.server --pdf-dir /Users/dc/geha/crawl_dir/raw/coverage-policies --port 8791
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pymupdf

from . import boxes as boxlib
from .llm_compiler import LLMConfig
from .openapi import DOCS_HTML, build_spec
from .pipeline import CoveragePolicyPipeline
from .preflight import expand_norm_bbox, render_page_png
from .renderer import render_standalone_table_html


class PolicyApiContext:
    def __init__(
        self,
        pdf_dir: Path,
        specs_dir: Path | None = None,
        ui_dist: Path | None = None,
        reviewed_root: Path | None = None,
        box_reviews_dir: Path | None = None,
    ):
        self.pdf_dir = Path(pdf_dir)
        # crawl_dir/raw/<family> -> crawl_dir/reviewed/<family>
        self.reviewed_root = Path(
            reviewed_root or self.pdf_dir.resolve().parents[1] / "reviewed" / self.pdf_dir.name
        )
        self.pipeline = CoveragePolicyPipeline(specs_dir=specs_dir)
        self.ui_dist = Path(ui_dist) if ui_dist else None
        reviews_dir = Path(box_reviews_dir or Path(__file__).resolve().parents[2] / "box_reviews")
        self.box_store = boxlib.BoxReviewStore(reviews_dir)
        self.docling = boxlib.DoclingBoxes(reviews_dir)
        self._doc_cache: dict[str, tuple[float, dict[str, Any]]] = {}

    def pdf_path(self, doc_id: str) -> Path | None:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", doc_id):
            return None
        p = self.pdf_dir / f"{doc_id}.pdf"
        return p if p.is_file() else None

    # ---------------------------------------------------------- harness verdicts
    def harness_info(self, doc_id: str, pno: int) -> dict[str, Any] | None:
        """Verdicts from judge/judge_report.json (written by judge_harness.py), or None if absent."""
        f = Path(__file__).resolve().parents[2] / "judge" / "judge_report.json"
        if not f.is_file():
            return None
        mtime = f.stat().st_mtime
        if getattr(self, "_harness_cache", (0, None))[0] != mtime:
            self._harness_cache = (mtime, json.loads(f.read_text(encoding="utf-8")))
        doc = self._harness_cache[1].get("documents", {}).get(doc_id)
        if not doc:
            return None
        return {
            "doc_verdict": doc["verdict"],
            "page": doc["pages"].get(str(pno)),
            "pages": {n: v["verdict"] for n, v in doc["pages"].items()},
        }

    # ------------------------------------------------------------ box review
    def get_boxes(self, doc_id: str, pno: int) -> dict[str, Any]:
        pdf = self.pdf_path(doc_id)
        if pdf is None:
            raise FileNotFoundError(f"Unknown PDF: {doc_id}")
        pf = self.pipeline.preflight_pdf(pdf, document_id=doc_id)
        if pno < 1 or pno > pf.page_count:
            raise IndexError(f"Page {pno} out of range 1..{pf.page_count}")
        saved = self.box_store.page(doc_id, pno)
        dec = saved["decisions"]

        def mk(source: str, found: list[dict[str, Any]]) -> list[dict[str, Any]]:
            return [
                {
                    "id": f"{source}-{i}",
                    "source": source,
                    "bbox": b["bbox"],
                    "schema": b["schema"],
                    "status": dec.get(f"{source}-{i}", "pending"),
                }
                for i, b in enumerate(found)
            ]

        dl = self.docling.get(doc_id, pf.source_sha256, pdf, pno)
        return {
            "document_id": doc_id,
            "page": pno,
            "boxes": mk("docling", dl["boxes"]),
            "docling_status": dl["status"],
            "docling_error": dl.get("error"),
            "custom": saved["custom"],
            "default_prompt": boxlib.DEFAULT_PROMPT,
            "default_schema": boxlib.DEFAULT_SCHEMA,
            "default_model": boxlib.DEFAULT_MODEL,
            "vision_model": boxlib.VISION_MODEL,
            "nous_key_configured": bool(boxlib.nous_api_key()),
        }

    def table_html(self, doc_id: str, pno: int, body: dict[str, Any]) -> dict[str, Any]:
        pdf = self.pdf_path(doc_id)
        if pdf is None:
            raise FileNotFoundError(f"Unknown PDF: {doc_id}")
        bbox = [int(v) for v in body.get("bbox", [])]
        if len(bbox) != 4 or not (0 <= bbox[0] < bbox[2] <= 1000 and 0 <= bbox[1] < bbox[3] <= 1000):
            raise ValueError("Invalid bbox")
        template = str(body.get("prompt") or boxlib.DEFAULT_PROMPT)
        text = boxlib.region_text(pdf, pno, bbox)
        include_image = bool(body.get("include_image"))
        if not text.strip() and not include_image:
            raise ValueError("No extractable text in this region (scanned page?). Enable 'Send crop image' and use a vision model.")
        prompt = boxlib.render_prompt(
            template, document=doc_id, page=pno, bbox=bbox, text=text, schema=str(body.get("schema") or "")
        )
        html = boxlib.table_html_from_llm(
            prompt=prompt,
            model=str(body.get("model") or boxlib.DEFAULT_MODEL),
            pdf=pdf,
            pno=pno,
            bbox=bbox,
            include_image=include_image,
        )
        return {"html": html, "prompt_sent": prompt}

    # ---------------------------------------------------------------- review
    def _review_dir(self, doc_id: str, sha256: str) -> Path:
        return self.reviewed_root / doc_id / sha256[:12]

    def approved_pages(self, doc_id: str, sha256: str) -> list[int]:
        f = self._review_dir(doc_id, sha256) / "approvals.json"
        if not f.is_file():
            return []
        return sorted(int(n) for n in json.loads(f.read_text(encoding="utf-8")).get("pages", {}))

    def apply_page_review(self, doc_id: str, pno: int, action: str) -> dict[str, Any]:
        """Approve/unapprove ONE page: only that page's files are written to / removed from reviewed/."""
        if action not in ("approve", "unapprove"):
            raise ValueError(f"Unknown action: {action}")
        pdf = self.pdf_path(doc_id)
        if pdf is None:
            raise FileNotFoundError(f"Unknown PDF: {doc_id}")
        bundle = self.get_compiled_bundle(doc_id)
        doc = bundle["doc"]
        if pno < 1 or pno > doc.page_count:
            raise IndexError(f"Page {pno} out of range 1..{doc.page_count}")
        dest = self._review_dir(doc_id, doc.source_sha256)
        approvals_file = dest / "approvals.json"
        approvals = (
            json.loads(approvals_file.read_text(encoding="utf-8"))
            if approvals_file.is_file()
            else {"document_id": doc_id, "source_sha256": doc.source_sha256, "pages": {}}
        )
        page_name = f"page-{pno:03d}"
        page_tables = [t for t in doc.tables if t.get("page") == pno or pno in t.get("pages", [])]

        def write(path: Path, text: str) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(path)

        if action == "approve":
            cp = doc.pages[pno - 1]
            dest.mkdir(parents=True, exist_ok=True)
            if not (dest / "source.pdf").is_file():
                shutil.copy2(pdf, dest / "source.pdf")
            write(dest / "pages" / f"{page_name}.html", cp.html)
            write(dest / "pages" / f"{page_name}.md", cp.markdown)
            for tbl in page_tables:
                write(dest / "tables" / f"{tbl['table_id']}.json", json.dumps(tbl, indent=2, ensure_ascii=False) + "\n")
                write(dest / "tables" / f"{tbl['table_id']}.html", render_standalone_table_html(tbl, doc.source_name))
            approvals["pages"][str(pno)] = {
                "approved_at": datetime.now(timezone.utc).isoformat(),
                "extraction_method": cp.extraction_method,
                "tables": [t["table_id"] for t in page_tables],
            }
            write(approvals_file, json.dumps(approvals, indent=2) + "\n")
            write(dest / "manifest.json", json.dumps({**approvals, "promotion_status": "partial"}, indent=2) + "\n")
        else:
            entry = approvals["pages"].pop(str(pno), None)
            for suffix in (".html", ".md"):
                (dest / "pages" / f"{page_name}{suffix}").unlink(missing_ok=True)
            for tid in (entry or {}).get("tables", []):
                # keep a table file if another approved page still references it
                if any(tid in e.get("tables", []) for e in approvals["pages"].values()):
                    continue
                for suffix in (".json", ".html"):
                    (dest / "tables" / f"{tid}{suffix}").unlink(missing_ok=True)
            if approvals["pages"]:
                write(approvals_file, json.dumps(approvals, indent=2) + "\n")
                write(dest / "manifest.json", json.dumps({**approvals, "promotion_status": "partial"}, indent=2) + "\n")
            elif dest.is_dir():
                shutil.rmtree(dest)
                if dest.parent.is_dir() and not any(dest.parent.iterdir()):
                    dest.parent.rmdir()
        return {
            "document_id": doc_id,
            "page": pno,
            "approved_pages": self.approved_pages(doc_id, doc.source_sha256),
        }

    def list_documents(self) -> list[dict[str, Any]]:
        return [
            {**d, "approved_pages": self.approved_pages(d["document_id"], d["source_sha256"])}
            for d in self._list_documents()
        ]

    def _list_documents(self) -> list[dict[str, Any]]:
        docs: list[dict[str, Any]] = []
        manifest_file = self.pipeline.specs_dir / "corpus_manifest.json"
        if manifest_file.is_file():
            manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
            for item in manifest.get("documents", []):
                doc_id = item["document_id"]
                if self.pdf_path(doc_id):
                    docs.append({**item, "has_ocr": bool(item.get("ocr_pages"))})
            return docs

        for p in sorted(self.pdf_dir.glob("*.pdf")):
            pf = self.pipeline.preflight_pdf(p)
            docs.append(
                {
                    "document_id": pf.document_id,
                    "source_name": pf.source_name,
                    "source_sha256": pf.source_sha256,
                    "page_count": pf.page_count,
                    "native_pages": pf.native_pages,
                    "ocr_pages": pf.ocr_pages,
                    "has_ocr": bool(pf.ocr_pages),
                }
            )
        return docs

    def get_compiled_bundle(self, doc_id: str) -> dict[str, Any]:
        pdf = self.pdf_path(doc_id)
        if pdf is None:
            raise FileNotFoundError(f"Unknown PDF: {doc_id}")
        mtime = pdf.stat().st_mtime
        cached = self._doc_cache.get(doc_id)
        if cached and cached[0] == mtime:
            return cached[1]

        pf = self.pipeline.preflight_pdf(pdf, document_id=doc_id)
        doc = self.pipeline.process_document(pdf, document_id=doc_id)
        vr = self.pipeline.verify_document(doc)
        table_spec = self.pipeline.load_table_spec(doc_id)
        bundle = {
            "preflight": pf,
            "doc": doc,
            "verify": vr,
            "table_spec": table_spec,
        }
        self._doc_cache[doc_id] = (mtime, bundle)
        return bundle

    def get_page_payload(self, doc_id: str, pno: int) -> dict[str, Any]:
        bundle = self.get_compiled_bundle(doc_id)
        pf = bundle["preflight"]
        doc = bundle["doc"]
        vr = bundle["verify"]
        table_spec = bundle["table_spec"]

        if pno < 1 or pno > doc.page_count:
            raise IndexError(f"Page {pno} out of range 1..{doc.page_count}")

        pf_page = pf.pages[pno - 1]
        cp = doc.pages[pno - 1]

        # Build pre-LLM spec & Python-calculated bounding boxes + table schemas
        spec_tables_on_page = [t for t in table_spec.get("tables", []) if t.get("page") == pno]
        spec_excl_on_page = [e for e in table_spec.get("excluded", []) if e.get("page") == pno]

        page_tables_out: list[dict[str, Any]] = []
        standalone_htmls: list[dict[str, Any]] = []

        # Collect tables rendered on this page (both data and revision_history)
        tbl_idx = 0
        for blk in cp.blocks:
            if blk.get("type") != "table":
                continue
            tbl_idx += 1
            bbox_norm = blk.get("bbox_norm") or [50, 120, 950, 620]
            zoom_crop = blk.get("zoom_crop_bbox") or expand_norm_bbox(bbox_norm, pad_x=20, pad_y=22)
            headers = blk.get("headers", [])
            rows = blk.get("rows", [])
            kind = blk.get("kind", "data")
            section = blk.get("section", "") or ("Revision History" if kind != "data" else f"Table {tbl_idx}")

            rec = {
                "table_id": f"p{pno:03d}-t{tbl_idx:02d}",
                "page": pno,
                "section": section,
                "kind": kind,
                "extraction_method": cp.extraction_method,
                "table_bbox": bbox_norm,
                "zoom_crop_bbox": zoom_crop,
                "schema": {
                    "num_header_rows": 1,
                    "num_data_rows": len(rows),
                    "num_cols": len(headers),
                    "columns": [{"index": i, "name": h} for i, h in enumerate(headers)],
                },
                "rows_preview": rows[:10],
            }
            page_tables_out.append(rec)
            standalone_htmls.append(
                {
                    "table_id": rec["table_id"],
                    "section": section,
                    "kind": kind,
                    "html": render_standalone_table_html(
                        {
                            "table_id": rec["table_id"],
                            "page": pno,
                            "section": section,
                            "headers": headers,
                            "rows": rows,
                            "extraction_method": cp.extraction_method,
                        },
                        doc.source_name,
                    ),
                }
            )

        # Load pinned OCR spec + LLM corrective loop trace for the 7 OCR pages
        llm_section: dict[str, Any] | None = None
        if pf_page.needs_ocr:
            ocr_spec, spec_path = self.pipeline.load_ocr_page_spec(doc_id, pno, doc.source_sha256)
            if ocr_spec is not None:
                trace = ocr_spec.get("llm_trace", {})
                llm_section = {
                    "is_ocr_page": True,
                    "spec_file": str(spec_path.name),
                    "compiled_by": ocr_spec.get("compiled_by", "vision_llm"),
                    "compiled_model": ocr_spec.get("compiled_model") or ocr_spec.get("compiled_source_run", ""),
                    "compiled_at": ocr_spec.get("compiled_at", ""),
                    "source_sha256": ocr_spec.get("source_sha256", ""),
                    "page_png_sha256": ocr_spec.get("page_png_sha256", ""),
                    "pass1_full_page": trace.get("pass1_full_page", {}),
                    "pass2_zoomed_table_crops": trace.get("pass2_zoomed_table_crops", []),
                    "corrective_loop_history": trace.get("corrective_loop_history", []),
                    "returned_blocks": ocr_spec.get("blocks", []),
                }

        return {
            "document_id": doc_id,
            "approved_pages": self.approved_pages(doc_id, doc.source_sha256),
            "harness": self.harness_info(doc_id, pno),
            "review_dir": str(self._review_dir(doc_id, doc.source_sha256).resolve()),
            "review_dir_exists": self._review_dir(doc_id, doc.source_sha256).is_dir(),
            "source_name": doc.source_name,
            "source_sha256": doc.source_sha256,
            "page": pno,
            "page_count": doc.page_count,
            "native_pages": doc.native_pages,
            "ocr_pages": doc.ocr_pages,
            "extraction_method": cp.extraction_method,
            "preflight": pf_page.to_dict(),
            "verify": vr.to_dict(),
            "pre_llm_spec": {
                "spec_tables_expected": [
                    {
                        "page": t.get("page"),
                        "section": t.get("section", ""),
                        "num_cols": len(t.get("headers", [])),
                        "num_data_rows": len(t.get("rows", [])),
                        "headers": t.get("headers", []),
                    }
                    for t in spec_tables_on_page
                ],
                "spec_excluded_expected": spec_excl_on_page,
                "waivers": table_spec.get("waivers", []),
                "calculated_tables": page_tables_out,
            },
            "llm_response": llm_section,
            "extracted_html": cp.html,
            "extracted_markdown": cp.markdown,
            "standalone_tables": standalone_htmls,
        }


def make_handler(ctx: PolicyApiContext):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _send_bytes(self, data: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=300")
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self._send_cors()
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/openapi.json":
                self._send_json(build_spec())
                return

            if path == "/docs":
                self._send_bytes(DOCS_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return

            if path == "/api/health":
                docs = ctx.list_documents()
                self._send_json(
                    {
                        "status": "ok",
                        "total_pdfs": len(docs),
                        "total_pages": sum(d.get("page_count", 0) for d in docs),
                        "ocr_pdfs": sum(1 for d in docs if d.get("has_ocr")),
                        "ocr_pages": sum(len(d.get("ocr_pages", [])) for d in docs),
                        "llm_key_configured": bool(
                            os.getenv("ANTHROPIC_API_KEY") or os.getenv("OPENAI_API_KEY")
                        ),
                    }
                )
                return

            if path == "/api/documents":
                self._send_json({"documents": ctx.list_documents()})
                return

            m_page = re.fullmatch(r"/api/documents/([^/]+)/page/(\d+)", path)
            if m_page:
                doc_id, pno = m_page.group(1), int(m_page.group(2))
                try:
                    self._send_json(ctx.get_page_payload(doc_id, pno))
                except (FileNotFoundError, IndexError) as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=500)
                return

            m_boxes = re.fullmatch(r"/api/documents/([^/]+)/page/(\d+)/boxes", path)
            if m_boxes:
                try:
                    self._send_json(ctx.get_boxes(m_boxes.group(1), int(m_boxes.group(2))))
                except (FileNotFoundError, IndexError) as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=500)
                return

            m_img = re.fullmatch(r"/api/documents/([^/]+)/page/(\d+)/image\.png", path)
            if m_img:
                doc_id, pno = m_img.group(1), int(m_img.group(2))
                pdf = ctx.pdf_path(doc_id)
                if pdf is None:
                    self._send_json({"error": "PDF not found"}, status=404)
                    return
                dpi = max(72, min(300, int(qs.get("dpi", ["180"])[0])))
                with pymupdf.open(pdf) as doc:
                    if pno < 1 or pno > len(doc):
                        self._send_json({"error": "Page out of range"}, status=404)
                        return
                    png, _, _, _ = render_page_png(doc[pno - 1], dpi=dpi, max_long_edge_px=None)
                self._send_bytes(png, "image/png")
                return

            m_crop = re.fullmatch(r"/api/documents/([^/]+)/page/(\d+)/crop\.png", path)
            if m_crop:
                doc_id, pno = m_crop.group(1), int(m_crop.group(2))
                pdf = ctx.pdf_path(doc_id)
                if pdf is None:
                    self._send_json({"error": "PDF not found"}, status=404)
                    return
                bbox_str = qs.get("bbox", ["0,0,1000,1000"])[0]
                try:
                    bbox = [int(v) for v in bbox_str.split(",")]
                    assert len(bbox) == 4
                except Exception:
                    self._send_json({"error": "Invalid bbox query param"}, status=400)
                    return
                dpi = max(72, min(400, int(qs.get("dpi", ["300"])[0])))
                with pymupdf.open(pdf) as doc:
                    if pno < 1 or pno > len(doc):
                        self._send_json({"error": "Page out of range"}, status=404)
                        return
                    png, _, _, _ = render_page_png(
                        doc[pno - 1], dpi=dpi, clip_norm_bbox=bbox, max_long_edge_px=2048
                    )
                self._send_bytes(png, "image/png")
                return

            # Serve built React static UI if present
            if ctx.ui_dist and ctx.ui_dist.is_dir():
                rel = path.lstrip("/") or "index.html"
                candidate = (ctx.ui_dist / rel).resolve()
                if not str(candidate).startswith(str(ctx.ui_dist.resolve())) or not candidate.is_file():
                    candidate = ctx.ui_dist / "index.html"
                if candidate.is_file():
                    ctype, _ = mimetypes.guess_type(str(candidate))
                    self._send_bytes(candidate.read_bytes(), ctype or "application/octet-stream")
                    return

            self._send_json({"error": f"Not found: {path}"}, status=404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            m_cmp = re.fullmatch(r"/api/documents/([^/]+)/compile-ocr", parsed.path)
            if m_cmp:
                doc_id = m_cmp.group(1)
                pdf = ctx.pdf_path(doc_id)
                if pdf is None:
                    self._send_json({"error": "PDF not found"}, status=404)
                    return
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                force = bool(body.get("force", False))
                try:
                    cfg = LLMConfig.from_env(provider=body.get("provider"), model=body.get("model"))
                    res = ctx.pipeline.compile_ocr_specs(pdf, llm=cfg, force=force)
                    ctx._doc_cache.pop(doc_id, None)
                    self._send_json({"result": res[0]})
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=400)
                return

            m_bx = re.fullmatch(r"/api/documents/([^/]+)/page/(\d+)/(boxes|table-html)", parsed.path)
            if m_bx:
                doc_id, pno, kind = m_bx.group(1), int(m_bx.group(2)), m_bx.group(3)
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                try:
                    if ctx.pdf_path(doc_id) is None:
                        raise FileNotFoundError(f"Unknown PDF: {doc_id}")
                    if kind == "table-html":
                        self._send_json(ctx.table_html(doc_id, pno, body))
                    else:
                        if body.get("retry_docling"):
                            pf = ctx.pipeline.preflight_pdf(ctx.pdf_path(doc_id), document_id=doc_id)
                            ctx.docling.retry(doc_id, pf.source_sha256)
                        else:
                            ctx.box_store.update(
                                doc_id,
                                pno,
                                box_id=body.get("box_id"),
                                status=body.get("status"),
                                custom=body["custom"] if "custom" in body else "_",
                            )
                        self._send_json(ctx.get_boxes(doc_id, pno))
                except FileNotFoundError as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except (ValueError, KeyError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, status=422)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=502)
                return

            m_rev = re.fullmatch(r"/api/documents/([^/]+)/page/(\d+)/review", parsed.path)
            if m_rev:
                doc_id, pno = m_rev.group(1), int(m_rev.group(2))
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
                try:
                    self._send_json(ctx.apply_page_review(doc_id, pno, str(body.get("action", ""))))
                except (FileNotFoundError, IndexError) as exc:
                    self._send_json({"error": str(exc)}, status=404)
                except ValueError as exc:
                    self._send_json({"error": str(exc)}, status=422)
                except Exception as exc:
                    self._send_json({"error": str(exc)}, status=500)
                return

            self._send_json({"error": f"Not found: {parsed.path}"}, status=404)

    return Handler


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Coverage Policy Kit Inspector API Server")
    ap.add_argument(
        "--pdf-dir",
        type=Path,
        default=Path("/Users/dc/geha/crawl_dir/raw/coverage-policies"),
    )
    ap.add_argument("--specs-dir", type=Path, default=None)
    ap.add_argument(
        "--ui-dist",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "ui" / "dist",
    )
    ap.add_argument("--reviewed-root", type=Path, default=None)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8791)
    args = ap.parse_args(argv)

    ctx = PolicyApiContext(pdf_dir=args.pdf_dir, specs_dir=args.specs_dir, ui_dist=args.ui_dist, reviewed_root=args.reviewed_root)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(ctx))
    print(f"Coverage Policy Kit API listening on http://{args.host}:{args.port} (pdf_dir={args.pdf_dir})")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
