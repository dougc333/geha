# Bill of Lading 3-Layer Linter, Template Compiler & Canonical Extractor

Located in `/Users/dc/geha/PDF_processing/boflading_llinter_compiler/`.

Implements the **3-layer document architecture** so any Bill of Lading layout (`alt_1`, `alt_2`, `alt_3`, `atlantic`, `indian`, `mediterranean`, `oceanic`, `pacific`, `standard` — different block counts, 4-col vs. 5-col cargo tables, 1-row vs. multi-row cargo bodies, blank vs. populated freight tables) flows through the same linter, canonical schema, and verifier:

```text
Layer 1: Universal Prompt Linter
  layout_prompt_lint_spec.yaml + lint_layout_prompt.py
    └── 7 deterministic checks (R1..R7) + optional --pdf OCR leakage cross-check
         │
         ▼
Layer 2: Canonical Domain Schema (shared across ALL carriers)
  bol_canonical_schema.json
    └── Carrier-agnostic fields, typed container rows, cross-field invariants
         │
         ▼
Layer 3: Template Compiler, Cell-Cropped OCR & Ground-Truth Verifier
  template_compiler.py + bol_extractor.py + verify_ground_truth.py
    └── OpenCV ruling-line segmentation -> layout fingerprint -> cell-cropped
        Tesseract TSV (min_word_conf gate) -> canonical JSON -> GT scoring
```

## Quick Commands

```bash
cd /Users/dc/geha/PDF_processing/boflading_llinter_compiler

# 1. Lint any layout prompt (Layer 1)
/Users/dc/geha/.venv/bin/python lint_layout_prompt.py ../bill_lading/recreate_bol_layout_prompt.md
/Users/dc/geha/.venv/bin/python lint_layout_prompt.py ../bill_lading/alt_2/prompt.md \
  --pdf /Users/dc/ocr-mini-bench/bench_documents/Logistics/bill_of_lading_alt_2.pdf
/Users/dc/geha/.venv/bin/python lint_layout_prompt.py prompts/alt_2_clean_prompt.md \
  --pdf /Users/dc/ocr-mini-bench/bench_documents/Logistics/bill_of_lading_alt_2.pdf

# 2. Compile any carrier layout with OpenCV + save 3px red overlay & clean 7/7 prompt
/Users/dc/geha/.venv/bin/python template_compiler.py \
  /Users/dc/ocr-mini-bench/bench_documents/Logistics/bill_of_lading_alt_2.pdf \
  --out-dir /tmp/bol_alt2_compiled

# 3. Extract canonical JSON and verify against ocr-mini-bench Logistics ground_truth
/Users/dc/geha/.venv/bin/python bol_extractor.py \
  /Users/dc/ocr-mini-bench/bench_documents/Logistics/bill_of_lading_alt_1.pdf \
  --gt /Users/dc/ocr-mini-bench/bench_documents/Logistics/ground_truth/bill_of_lading_alt_1.json

# 4. Run full unittest suite (unit mutations + alt_1/alt_2 + all 9 Logistics BoLs vs ground_truth)
/Users/dc/geha/.venv/bin/python -m unittest -v tests/test_linter_and_compiler.py

# 5. Export a new immutable timestamped run under runs/<YYYY-MM-DDTHHMMSSZ>-<engine>-<mode>/
#    (exact UTC format used in crawl_dir/src/pipeline/artifact_io.py)
/Users/dc/geha/.venv/bin/python export_results.py --ocr-engine tesseract --ocr-dpi 144              # Tesseract 5 Tier-1 ($0)
/Users/dc/geha/.venv/bin/python export_results.py --ocr-engine rapidocr --ocr-dpi 144               # RapidOCR (PP-OCRv6) Tier-1 ($0)
/Users/dc/geha/.venv/bin/python export_results.py --ocr-engine tesseract --ocr-dpi 144 --tier2-vlm  # + Tier-2 VLM (local MLX Qwen3.5-4B or cloud)

# 6. Run 1-call full-page local MLX Qwen3.5-4B (zero regexes, native embedded PNG, $0 local Metal GPU)
/Users/dc/geha/.venv/bin/python run_fullpage_vlm.py --model mlx-community/Qwen3.5-4B-MLX-4bit

# Optional: benchmark Qwen3.5 0.8B vs 2B vs 4B on hard cells + 1-call full-page
/Users/dc/geha/.venv/bin/python bench_qwen35_mlx.py

# 7. Start the React Inspector UI + API server (single command -> http://127.0.0.1:8530/)
#    Defaults to local Apple Silicon mlx-vlm (Qwen3.5-4B-MLX-4bit) when no cloud API key is set,
#    or auto-detects NOUS_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY (e.g. via `source ~/.zshrc`).
source ~/.zshrc
/Users/dc/geha/.venv/bin/python server.py --port 8530

# Optional hot-reload frontend dev server (proxies /api -> :8530, opens http://127.0.0.1:5185/)
cd ui && npm run dev
```

## Benchmark Results Across All 9 Logistics Bills of Lading (\$0 Local)

Evaluated against `/Users/dc/ocr-mini-bench/bench_documents/Logistics/ground_truth/` (9 PDFs across 6 distinct carrier layouts; all 9 PDFs are single-image embedded raster PNG/JPEGs at `1602 × 2262..2920 px`, native `108 DPI`).

### Grand Comparison (All Local \$0 Pipelines)

| Pipeline (All \$0 Local) | Regexes? | Critical (`138`) | Core Scalars (`156`) | Containers (`96`) | 100% Critical PDFs | Wall Time |
|---|---|---:|---:|---:|---:|---:|
| **`Qwen3.5-4B` 1-Call Full-Page (`mlx-vlm`)** | **None** | **135/138 (97.8%)** | **153/156 (98.1%)** | **94/96 (97.9%)** | **7 / 9** *(6/9 at 100% all metrics)* | 415.2 s |
| Tesseract 144 + `Qwen3.5-4B` Tier-2 (`mlx-vlm`) | Yes | 135/138 (97.8%)\* | 144/156 (92.3%) | 92/96 (95.8%) | 6 / 9 *(8/9 w/ 2 regex fixes)* | 352.6 s |
| **Tesseract 144 DPI (Tier-1 only)** | Yes | **136/138 (98.6%)** | 144/156 (92.3%) | 90/96 (93.8%) | **7 / 9** | **70.0 s** |
| Tesseract 300 DPI (Tier-1 only) | Yes | 132/138 (95.7%) | 144/156 (92.3%) | 84/96 (87.5%) | 4 / 9 | 84.1 s |
| RapidOCR `PP-OCRv6` 144 DPI (Tier-1 only) | Yes | 127/138 (92.0%) | 143/156 (91.7%) | 85/96 (88.5%) | 4 / 9 | 173.1 s |
| RapidOCR `PP-OCRv6` 300 DPI (Tier-1 only) | Yes | 124/138 (89.9%) | 139/156 (89.1%) | 85/96 (88.5%) | 2 / 9 | 187.3 s |

*\*In Tesseract + `Qwen3.5-4B` Tier-2, `Qwen3.5-4B` made zero OCR errors (fixing `indian` to 16/16 critical + 17/17 core + 12/12 containers, and `alt_1`/`atlantic` to 100% core); the two 1-point drops on `mediterranean` and `standard` were parser regex formatting bugs (`PORT OF DISCHARGE` without newline and `OCEAN FREIGHT...COLLECT` without `re.S`).*

### Per-PDF Breakdown: `Qwen3.5-4B-MLX-4bit` 1-Call Full-Page (Zero Regexes)

| PDF | Latency | Critical | Core Scalars | Container Fields | Missed Critical |
|---|---:|---:|---:|---:|---|
| `bill_of_lading_alt_1` | 48.7 s | **16/16 (100%)** | **17/17 (100%)** | **12/12 (100%)** | — |
| `bill_of_lading_alt_2` | 55.1 s | 12/13 (92.3%) | 16/17 (94.1%) | **6/6 (100%)** | `consignee_name` (`C/O` GT quirk) |
| `bill_of_lading_alt_3` | 35.1 s | **13/13 (100%)** | 16/18 (88.9%) | **6/6 (100%)** | — |
| `bill_of_lading_atlantic` | 53.8 s | **19/19 (100%)** | **17/17 (100%)** | **18/18 (100%)** | — |
| `bill_of_lading_indian` | 43.0 s | **16/16 (100%)** | **17/17 (100%)** | **12/12 (100%)** | — |
| `bill_of_lading_mediterranean` | 39.1 s | **13/13 (100%)** | **17/17 (100%)** | **6/6 (100%)** | — |
| `bill_of_lading_oceanic` | 44.2 s | **16/16 (100%)** | **18/18 (100%)** | **12/12 (100%)** | — |
| `bill_of_lading_pacific` | 48.8 s | 17/19 (89.5%) | **17/17 (100%)** | 16/18 (88.9%) | `container[2..3].hs_code` (shifted by 1 row) |
| `bill_of_lading_standard` | 40.9 s | **13/13 (100%)** | **18/18 (100%)** | **6/6 (100%)** | — |
| **Total (All 9 BoLs)** | **415.2 s** | **135/138 (97.8%)** | **153/156 (98.1%)** | **94/96 (97.9%)** | **6/9 PDFs at 100% / 100% / 100%** |

### Local `Qwen3.5` MLX Model Size Comparison (4 Hard OCR Cells + Full-Page `indian`)

| Model (`mlx-community`) | Load | 4 Hard OCR Cells | Cell Latency | 1-Call Full-Page (`indian`) | Full-Page Latency |
|---|---:|---:|---:|---|---:|
| `Qwen3.5-0.8B-MLX-8bit` | 1.8 s | **4/4 (100%)** | 0.27 – 1.76 s | `crit 12/16 · core 15/17 · cont 9/12` | 10.4 s |
| `Qwen3.5-2B-MLX-4bit` | 1.7 s | **4/4 (100%)** | 0.50 – 2.89 s | `crit 8/16 · core 15/17 · cont 0/12` | 16.0 s |
| **`Qwen3.5-4B-MLX-4bit`** | 2.4 s | **4/4 (100%)** | 1.02 – 5.42 s | **`crit 16/16 · core 17/17 · cont 12/12`** | **29.2 s** |

## Immutable Run History, Benchmark Tab & Tier-2 Escalation in the UI

- **`Inspector` & `Benchmark Runs` tabs**: Switch between the side-by-side PDF/JSON cell inspector and the live **Benchmark Runs** comparison table (showing every saved run's Critical, Core Scalars, Container Fields, 100% PDFs, and per-PDF breakdown — click any run or PDF row to jump straight into inspecting it).
- **Run selector dropdown**: Lists every run under `runs/<YYYY-MM-DDTHHMMSSZ>-*/` (newest first) using `crawl_dir`'s exact UTC timestamp format. Switching runs updates the LHS PDF/overlay, top stats bar, and RHS JSON cards.
- **`Tier-1 OCR` & `PNG DPI` toggles**: Choose `Tesseract` vs. `RapidOCR (PP-OCRv6)` and `144` vs. `300` DPI before rerunning.
- **`Tier-2 Vision LLM: ON / OFF` toggle**: Escalates low-confidence (`min_conf < 90`) non-boilerplate cells using local `mlx-vlm` (`Qwen3.5-4B-MLX-4bit`, \$0) or cloud API keys (`NOUS_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`), displaying `Tier-1 OCR` and `Tier-2 VLM` side-by-side in the RHS cards (marked with `⚡`).
