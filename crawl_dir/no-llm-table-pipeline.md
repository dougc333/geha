# No-LLM Call Table Extraction Pipeline

Two deterministic pipelines in `crawl_dir` that extract tables from PDFs **without an LLM call**.

---

## Pipeline 1: Docling (docling-20261223 runs)

**Location:** `runs/coverage-policies/<policy>/docling-20261223/`
**Library:** Docling v2.126.0 with PyMuPDF backend
**Evidence of no LLM:** `page-content.json` classifier in `deterministic_fallback` mode; no `model_calls` field; `masking.json.values_masked: {}`; no LLM provider references in any JSON.

```
┌─────────────────────────────────────────────────────────────────┐
│                     DOCLING PDF PIPELINE                        │
│                  (standard_pdf_pipeline.py)                     │
│                                                                 │
│  INPUT: source.pdf (coverage policy PDF)                       │
│                                                                 │
│  ┌─────────────┐    ┌─────────────┐    ┌──────────────────┐   │
│  │ 1. PREPROCESS│───▶│ 2. OCR       │───▶│ 3. LAYOUT        │   │
│  │   (page      │    │   (optional) │    │   (detect text,  │   │
│  │   preproc)   │    │   Tesseract  │    │    tables, figures│   │
│  │              │    │   or none)   │    │    via layout     │   │
│  └─────────────┘    └─────────────┘    │    model)         │   │
│                                         └────────┬─────────┘   │
│                                                  │             │
│                                         ┌────────▼─────────┐   │
│                                         │ 4. LAYOUT        │   │
│                                         │   POSTPROCESS    │   │
│                                         │   (reading order,│   │
│                                         │    heading hier.) │   │
│                                         └────────┬─────────┘   │
│                                                  │             │
│                                         ┌────────▼─────────┐   │
│                                         │ 5. TABLE         │   │
│                                         │   STRUCTURE      │   │
│                                         │                  │   │
│                                         │ Configurable:    │   │
│                                         │ • TableFormer    │   │
│                                         │   (specialized   │   │
│                                         │    table model,  │   │
│                                         │    NOT an LLM)   │   │
│                                         │ • Granite Vision │   │
│                                         │   (VLM — would   │   │
│                                         │    use LLM, but  │   │
│                                         │    NOT selected  │   │
│                                         │    in docling-   │   │
│                                         │    20261223)     │   │
│                                         │ • Heuristic      │   │
│                                         │   fallback when  │   │
│                                         │   no model avail.│   │
│                                         └────────┬─────────┘   │
│                                                  │             │
│                                         ┌────────▼─────────┐   │
│                                         │ 6. ASSEMBLE      │   │
│                                         │   (build DocIter,│   │
│                                         │    render HTML)  │   │
│                                         └────────┬─────────┘   │
│                                                  │             │
│                                  OUTPUT:                        │
│  ┌─────────────────┐  ┌─────────────────┐  ┌────────────────┐  │
│  │ candidate/      │  │ candidate/      │  │ candidate/     │  │
│  │ tables/         │  │ chunks.jsonl    │  │ document.md    │  │
│  │ table-001.json  │  │ (text+table as  │  │ (full doc      │  │
│  │ table-002.json  │  │  Markdown)      │  │  markdown)     │  │
│  │ (structured     │  │                 │  │                │  │
│  │  tables)        │  │                 │  │                │  │
│  └─────────────────┘  └─────────────────┘  └────────────────┘  │
│                                                                 │
│  ALSO:                                                          │
│  ┌─────────────────┐  ┌─────────────────┐                     │
│  │ page-content.json│  │ qc-report.json  │                     │
│  │ (page분류:       │  │ (table_count,   │                     │
│  │  table/figure/   │  │  page_content,  │                     │
│  │  narrative)      │  │  structural     │                     │
│  │                  │  │  warnings)      │                     │
│  └─────────────────┘  └─────────────────┘                     │
│                                                                 │
│  KEY: When TYPESAFE_API_KEY unavailable →                      │
│       classifier.mode = "deterministic_fallback"               │
│       (no ML, no LLM for page classification)                 │
│                                                                 │
│  Table extraction: PyMuPDF reads PDF → layout model detects    │
│  table regions → TableStructure model (TableFormer) parses     │
│  cell structure. TableFormer is a specialized table model,     │
│  NOT a general-purpose LLM. Granite Vision (VLM) is available  │
│  but was NOT selected in docling-20261223 runs.               │
└─────────────────────────────────────────────────────────────────┘
```

### Evidence from bendamustine docling-20261223 run

```
run-manifest.json:
  chunker: "docling-sections-1"          # Docling's section chunker
  promotion_status: "not_promoted"

page-content.json:
  classifier.mode: "deterministic_fallback"
  fallback_reason: "typesafe-sdk or TYPESAFE_API_KEY is unavailable"
  page 1 → type: "table", table_ids: ["table-001"]
  page 2 → type: "table", table_ids: ["table-002"]
  page 3 → type: "narrative"

qc-report.json:
  table_count: 2
  table_pages: [1, 2]

table-001.json (structured, no LLM needed):
  headers: ["Preference","Requires Prior Auth","Drug Name","HCPCS Code","Description"]
  rows: [5 rows of drug coverage data]
  source_pages: [1]
  source_table_numbers: [1]

masking.json:
  values_masked: {}          # nothing masked → no LLM preprocessing
```

---

## Pipeline 2: guide_harness.py (guide_tables/)

**Location:** `crawl_dir/guide_tables/guide_harness.py`
**Library:** PyMuPDF directly
**Evidence of no LLM:** `model_calls: 0` in the harness code.

```
┌─────────────────────────────────────────────────────────────────┐
│                 GUIDE_HARNESS.PY (pure PyMuPDF)                 │
│                                                                 │
│  INPUT: source.pdf (GEHA benefits guide PDF)                   │
│                                                                 │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │ 1. OPEN PDF with PyMuPDF                                │   │
│  │   doc = pymupdf.open(source_pdf)                        │   │
│  │                                                         │   │
│  │ 2. FIND TABLES with PyMuPDF's built-in detector         │   │
│  │   doc.find_tables()                                     │   │
│  │   → returns TableList with Table objects                │   │
│  │   → each Table has:                                     │   │
│  │     • bbox (bounding box)                               │   │
│  │     • extract() → list of rows (cell text)              │   │
│  │     • header_row → bool                                 │   │
│  │                                                         │   │
│  │   NO ML MODEL. NO LLM.                                 │   │
│  │   PyMuPDF's table detection is heuristic:               │   │
│  │   ruling lines + word alignment.                       │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                    │                            │
│                                    ▼                            │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │ 3. ANALYZE FOOTNOTES                                     │   │
│  │   Scan text spans for footnote markers                  │   │
│  │   (→, *, †, superscript numbers)                        │   │
│  │   Separate footnote text from table text                │   │
│  │                                                         │   │
│  │   NO LLM. Pure text-span analysis.                     │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                    │                            │
│                                    ▼                            │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │ 4. PRODUCE SPEC JSON                                     │   │
│  │   schema_version: 1                                      │   │
│  │   tables: [{bbox, header, rows, footnotes}]            │   │
│  │   page_size_points: {width, height}                     │   │
│  │   source_sha256                                         │   │
│  └─────────────────────────────────────────────────────────┘   │
│                                    │                            │
│                                    ▼                            │
│  OUTPUT: 10 spec JSON files in guide_tables/specs/            │
│  (5 plan types × 2 years: FEDVIP/FEHB/PSHB × 2025/2026/2027) │
│                                                                 │
│  COMMANDS:                                                      │
│  • guide_harness.py build  → generate specs from PDFs         │
│  • guide_harness.py check  → validate specs                  │
│                                                                 │
│  model_calls: 0                                                 │
└─────────────────────────────────────────────────────────────────┘
```

---

## Comparison

```
┌──────────────────────┬──────────────────────┬──────────────────────┐
│                     │   DOCLING            │   GUIDE_HARNESS      │
│                     │   (docling-20261223) │   (guide_tables/)    │
├──────────────────────┼──────────────────────┼──────────────────────┤
│ PyMuPDF?            │ Yes (backend)        │ Yes (direct API)     │
│ LLM call?           │ No                   │ No                   │
│ Table detection     │ Layout model →       │ find_tables()        │
│                     │ TableStructure model │ (heuristic: lines +  │
│                     │ (TableFormer,        │  word alignment)     │
│                     │  specialized, not    │                      │
│                     │  general LLM)        │                      │
│ Page classification │ deterministic        │ N/A (specs, not      │
│                     │ fallback             │  page classification)│
│ Output              │ table-*.json         │ spec JSONs           │
│                     │ (structured tables)  │ (tables + footnotes)│
│ Model calls         │ 0 (in run artifacts) │ 0 (in harness code) │
│ Location            │ per-policy runs/     │ crawl_dir/guide_tables│
└──────────────────────┴──────────────────────┴──────────────────────┘
```

---

## Where to find the code

| Component | File |
|---|---|
| Docling pipeline stages | `/Users/dc/.pyenv/versions/3.12.13/lib/python3.12/site-packages/docling/pipeline/standard_pdf_pipeline.py` |
| Docling table stage wiring | `standard_pdf_pipeline.py` line 752 — `table = ThreadedPipelineStage(...)` |
| Docling table structure options | `/Users/dc/.pyenv/versions/3.12.13/lib/python3.12/site-packages/docling/datamodel/pipeline_options.py` lines 120–185 |
| Docling Table datamodel | `/Users/dc/.pyenv/versions/3.12.13/lib/python3.12/site-packages/docling/datamodel/base_models.py` line 408 — `class Table` |
| Guide harness (find_tables) | `/Users/dc/geha/crawl_dir/guide_tables/guide_harness.py` |
| Figure native evidence (pymupdf_native_words_centred_in_box) | `/Users/dc/geha/crawl_dir/src/pipeline/figure_specs.py` — `native_box_evidence()` |
| Alternative figure method (clipped_to_figure) | `/Users/dc/geha/crawl_dir/src/pipeline/figure_segmentation.py` line 84 |

---

## Key distinction

- **TableFormer** (Docling's default table structure model) is a *specialized table model* trained on table structure — it is not a general-purpose LLM. It runs locally.
- **Granite Vision** (also available in Docling) IS a VLM and would use an LLM — but it was NOT selected in the docling-20261223 runs.
- **guide_harness.py** has no model at all — just PyMuPDF's built-in `find_tables()` heuristic.
- Both pipelines produce table artifacts **without an LLM call**.
