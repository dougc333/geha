# `coverage-policy-kit`

Self-contained, reusable Python library for deterministic PDF → HTML / Markdown / JSON extraction across all **35 GEHA coverage-policy PDFs (258 pages)** — with **zero imports from outside this package** (only `pymupdf` + Python stdlib).

## Why This Exists

- **251 / 258 pages (33 PDFs)** have clean native PDF text → extracted locally at **`$0`** via PyMuPDF.
- **7 / 258 pages (2 PDFs: `datroway` p1–4, `elrexfio` p1–3)** have vector-outlined fonts (`0` extractable chars) or full-page raster images.
- Instead of re-running an expensive **6-iteration Playwright HTML-to-PDF visual correction loop** on those 7 pages, `coverage-policy-kit` splits the workflow into:
  1. **Compile Once (`compile_ocr_specs`):** Runs a 2-pass Vision LLM compiler (Pass 1 full page @ **150 DPI** → Pass 2 zoomed, padded table crop @ **300 DPI**) and pins the verified structured JSON to `specs/ocr_pages/<doc_id>/page-NNN.json` keyed by `source_sha256`.
  2. **Replay Forever (`process_document` / `run_and_verify_corpus`):** Native pages run PyMuPDF; OCR pages replay their SHA-256-pinned specs through the **exact same deterministic HTML/Markdown renderer** — **`$0`, 0 LLM calls, 0 visual loops, 0 errors**.

## Install

```bash
cd /Users/dc/geha/coverage_policy_kit
pip install -e .
```

## Python API

```python
from pathlib import Path
from coverage_policy_kit import CoveragePolicyPipeline, LLMConfig

pipe = CoveragePolicyPipeline()  # uses bundled specs for all 35 PDFs
pdf_dir = Path("/Users/dc/geha/crawl_dir/raw/coverage-policies")

# 1. $0 preflight triage (identifies 251 native pages + 7 OCR pages in ~2s)
reports = pipe.preflight_corpus(pdf_dir)

# 2. Optional 1-time Vision LLM compile for new/changed OCR pages
#    (skips pages whose SHA-256 spec is already bundled unless force=True)
pipe.compile_ocr_specs(
    pdf_dir,
    llm=LLMConfig.from_env(provider="anthropic", model="claude-sonnet-4-5-20250929"),
)

# 3. Deterministic replay & 0-error verification across all 35 PDFs ($0, 0 LLM calls)
summary = pipe.run_and_verify_corpus(pdf_dir, out_root=Path("./out"))
assert summary["passed_pdfs"] == 35
assert summary["failed_pdfs"] == 0
assert summary["total_llm_calls"] == 0
```

## CLI

```bash
coverage-policy preflight  /Users/dc/geha/crawl_dir/raw/coverage-policies
coverage-policy compile-ocr /Users/dc/geha/crawl_dir/raw/coverage-policies --provider anthropic
coverage-policy render     /Users/dc/geha/crawl_dir/raw/coverage-policies/geha-coverage-policy-datroway.pdf ./out/datroway
coverage-policy verify-all /Users/dc/geha/crawl_dir/raw/coverage-policies --out-dir ./out
```

## React Inspector UI (PDF + BBox Overlays + HTML `<iframe>` + LLM Loop)

Terminal 1 — Start the zero-dependency Python API server (port `8791`):
```bash
PYTHONPATH=/Users/dc/geha/coverage_policy_kit/src \
  /Users/dc/geha/.venv/bin/python -m coverage_policy_kit.server \
  --pdf-dir /Users/dc/geha/crawl_dir/raw/coverage-policies --port 8791
```

Terminal 2 — Install & launch the React + Vite UI (port `5175`):
```bash
cd /Users/dc/geha/coverage_policy_kit/ui
npm install
npm run dev
```
Open `http://localhost:5175`.

