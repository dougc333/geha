# Temporal SEC document benchmark

Run on November 26, 2026. The corpus comprises two annual reports downloaded directly from EDGAR. The three download configurations retrieved identical bytes for each report.

| Company | Filing | PDF pages | Bytes | Proposed tables | Proposed figures |
| --- | --- | ---: | ---: | ---: | ---: |
| Alphabet (Google) | [FY2024 annual report](https://www.sec.gov/Archives/edgar/data/1652044/000130817925000513/goog012714-ars.pdf) | 110 | 3,708,496 | 28 | 2 |
| Microsoft | [FY2026 annual report](https://www.sec.gov/Archives/edgar/data/789019/000119312526427876/0001193125-26-427876-index.html) | 88 | 437,387 | 19 | 2 |
| Meta | [FY2024 annual report filing](https://www.sec.gov/Archives/edgar/data/1326801/000132680125000043/0001326801-25-000043-index.htm) lists the annual report as HTML | — | — | — | — |

The pilot plus the three timed crawls downloaded these same PDFs eight times in total. The company PDFs are in [pdf/](pdf/). Each page has a single-page PDF, a PNG and a JSON file with proposed boxes in PDF points. Counts are detector proposals. An image, chart, or dense page layout still needs human review.

## Timings

| Stage | Temporal activity executor | Workload | Wall time |
| --- | --- | --- | ---: |
| Live download | One thread | Two PDFs | 6.149 s |
| Live download | Two threads | Two PDFs | 6.700 s |
| Live download | Two spawned processes | Two PDFs | 6.112 s |
| Split, render, detect | One thread, serial by document | 198 pages | 59.698 s |
| Split, render, detect | Two spawned processes, one activity per document | 198 pages | 39.206 s |

There was one trial per configuration. Live download results were close enough that this run cannot establish a throughput advantage. The two-process detection run had 34% lower wall time. Per-document timings, SHA-256s, and Temporal workflow IDs are in [crawl results](output/crawler-benchmark-sec.json) and [detection results](output/detection-benchmark.json). The process-worker pattern uses the SDK shared-state manager with a spawned process pool. The thread-worker pattern runs synchronous activities in a thread pool. [Temporal threaded activity sample](https://github.com/temporalio/samples-python/blob/main/hello/hello_activity_threaded.py) · [Temporal multiprocess activity sample](https://github.com/temporalio/samples-python/blob/main/hello/hello_activity_multiprocess.py)

The download activity accepts a fixed set of company keys and allows HTTPS only to the listed hosts, including redirects. It checks the PDF signature and caps each file at 42 MiB. Crawler trials use a separate task queue per configuration, have no automatic download retries, and write through a temporary file. Spawned workers give separate processes for timing and fault containment. All workers run with the same local OS permissions. The review server and Temporal bind to loopback.

### Visual extraction smoke test

| Region | Result | Render attempts | Activity time |
| --- | --- | ---: | ---: |
| Synthetic ruled table | Passed, 87.8% image agreement and 100% source token coverage | 2 | 0.85 s |
| Synthetic chart with printed values | Rows exported, visual review required | 3 | 0.68 s |

The smoke test also verified that an absent approval blocks extraction. It separately checked the dates, series and values in the printed data under the chart on Microsoft PDF page 11. The original detector box is around the chart itself. To include the printed values, resize or redraw its box to include the data grid beneath it before approval. No SEC page boxes were approved by the smoke test. [Visual smoke report](output/qa/visual-smoke.json)

Extraction records HTML and PNG candidates, a source crop, and a JSON report. A result with usable cells also gets `table.html`, `table.png` and `table.md`. The local loop adjusts table layout, tests that rendered cells match the extracted cells, checks PDF text coverage and a normalized ink mask, and exits on a pass or after three attempts. It keeps the strongest candidate for review. A converted chart can preserve its values and still fail visual comparison because its table has a different shape. Charts with no recoverable printed values are marked `needs-transcription`. This implementation does not estimate numbers from unlabeled marks or use a paid vision model.

## Chunking and retrieval

| Document | Whole-document Docling chunks | Native page chunks | Docling | Native chunking | Detected errors |
| --- | ---: | ---: | ---: | ---: | --- |
| Alphabet | 784 | 110 | 185.029 s | 0.016 s | No Docling provenance for text on PDF page 110 |
| Microsoft | 590 | 88 | 63.537 s | 0.014 s | None reported |

Docling times include table structure and, for Alphabet, first-run model loading. Native chunking times start from already extracted PyMuPDF text. Empty text pages are retained in the exports and omitted from the index, yielding 194 indexed native chunks. Three or more conversion or provenance errors switch the published `chunks_docling.md` to native page chunks. The diagnostic Docling JSON remains available for comparison if it has usable outputs. Full conversion failure leaves only the single-page strategy available to score. Alphabet did not reach the three-error threshold. The error checks detect missing provenance and invalid chunks. They do not catch every wrong glyph. Some Alphabet text layers contain visibly misencoded characters.

| Chunk strategy | Retrieval | Ragas precision | Ragas recall | MRR | Queries missing a required page |
| --- | --- | ---: | ---: | ---: | ---: |
| Docling | BM25 | 0.2348 | 0.6364 | 0.5758 | 4 / 11 |
| Docling | Vector | 0.2424 | 0.5909 | 0.5909 | 5 / 11 |
| Docling | Hybrid | 0.2273 | 0.6364 | 0.5303 | 4 / 11 |
| Single page | BM25 | 0.2424 | 0.6818 | 0.5152 | 4 / 11 |
| Single page | Vector | 0.2424 | 0.6818 | 0.6364 | 4 / 11 |
| Single page | Hybrid | 0.2424 | 0.6818 | 0.6364 | 4 / 11 |

Single-page vector and hybrid tied on all reported measures. Docling BM25 ranked the first relevant page higher on average than single-page BM25. All six configurations missed at least one required page for both cross-company questions and missed Alphabet page 39 for the dedicated buybacks question. Docling missed Microsoft PDF page 28 on the Azure product discussion across all three modes. All six found Microsoft PDF page 11 for the stock-chart question.

The independent Ragas workflow scored 11 manually sourced questions on the unique PDF page IDs in the top three chunks, with no LLM grading or token charges. It measures retrieval of the cited pages. It does not measure answer accuracy or exact cell extraction. Vector search is character n-gram TF-IDF cosine against a persisted sparse matrix. BM25 uses SQLite FTS5. Hybrid uses reciprocal rank fusion. These results represent two PDFs and this small labeled set. [Gold questions](src/gold.json) · [Per-query results](output/ragas-results.json) · [Ragas ID-based metrics](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall/)


## Microsoft FY2026 extraction audit, pages 1–34

**LLM extraction calls recorded across PDF pages 1–34: 0.** The registered worker path is [PageExtractionWorkflow](src/pipeline_workflows.py) → [extract_region](src/documents.py) → PyMuPDF and local layout rules. The worker checks the approved coordinates, tries a PyMuPDF table grid, and falls back to aligned text or bullet-list reconstruction when the layout calls for it. Chromium renders HTML to PNG. Python compares the rendered text and ink mask with the source.

The HTML/PNG correction loop runs up to three predetermined rendering passes over the same extracted cells. It stops on the first pass with matching extracted text, at least 88% source text coverage, and at least 60% visual ink agreement. Python records the checks and saves the selected artifacts and `verification.json`. React renders the review interface. In an LLM-based ReAct loop, a model would interpret observations and choose the next tool action.

| PDF pages | Verified outcome | LLM calls |
| --- | --- | ---: |
| 9, 10, 26, 27, 29, 30, 32, 33, 34 | 11 approved table regions produced verified table artifacts. Page 30 contains three regions. | 0 |
| 23 | The approved table-labeled region produced the source's 10-item bullet list. | 0 |
| 11 | The approved figure returned `needs-transcription`. | 0 |
| All other pages in 1–34 | The current review has zero approved table regions. | 0 |

The audit checked 25 retained Temporal extraction workflows. Their 29 scheduled activities were all `extract_region`. It also replayed the 12 approved table-labeled regions twice in isolated directories. Each replay pair produced byte-identical HTML, PNG, and Markdown and the same validation verdict. The 11 pre-existing Markdown exports matched the replays. Page 34 had an approval when the audit started and now has a verified extraction. Seven separately queued Docling candidates in this page range had no approval-based extraction in this audit.

## Table reader: two-level headers

| What | Where |
| --- | --- |
| Source file | [`src/aligned_tables.py`](src/aligned_tables.py) |
| Function that finds the headers | `labeled_columns_table()`, the last reader that `table_from_alignment()` tries |
| Function that writes the two header rows as HTML | `AlignedTable.grouped_header()` |
| Test | `check_group_headers()` in [`src/test_aligned_tables.py`](src/test_aligned_tables.py) |

Some tables have a group header over several columns, such as "Less than 12 Months" over "Fair Value" and
"Unrealized Losses" (Microsoft FY2026, page 56). No reader handled this, so extraction fell back to the LLM.

1. Find the header's last line. It starts with units, such as "(In millions)". The other words on it mark the columns.
2. Look at the header lines above. A line is a group when the printed rule under it covers two or more columns.
   Otherwise it belongs to the column whose right edge it shares.
3. Name each column with its group: "Less than 12 Months Unrealized Losses".
4. Reject the table if a header line fits nowhere or a row has a number missing. It then goes to the LLM fallback.

On page 56 the result passes in about 1 second with no LLM calls. The LLM fallback took 140 seconds and ended as
`needs-review`. Of the 70 Docling candidates in the Microsoft PDF, the readers now handle 46. Before, they handled 42.
The headers must have a units line such as "(In millions)" and the columns must be right-aligned.

The LLM fallback can also write equivalent HTML. On page 56 every number was right, but one version had an invented
footnote. The Markdown headers were in the wrong columns too, but that was `html_to_markdown()` ignoring merged
cells, not the LLM. It now repeats a group header for each column it covers.

Restart the extraction worker after changing this file. Run the test from `src`: `.venv/bin/python test_aligned_tables.py`.

## Checks on LLM tables

When the LLM writes a table, code compares its HTML with the PDF. No model is involved.

| Check | Function in [`src/table_checks.py`](src/table_checks.py) | Fails when |
| --- | --- | --- |
| Words and numbers | `check_words()` | A word or number is missing, changed or added |
| Columns | `check_columns()` | A number or header is in a column that doesn't match its place on the page |

The checks run in every loop. What they find goes back to the LLM to correct, and a table can't pass or be approved
while a check fails, whatever the LLM's own review says. They cover boxes marked as tables. Charts and figures aren't
checked. A scanned table has no text to compare, so it stays `needs-review`. A table with no columns of numbers gets
only the word check. Currency signs aren't compared.

The review page shows **How it was read and checked** under each result: the function or model that read it, each
check, and links that open the code. [`src/code_refs.py`](src/code_refs.py) saves a fingerprint of the code with each
result, so the page can say when a result was made with older code. Older results show "Not recorded" until re-extracted.

To test: 43 of the 46 Microsoft tables that the table reader handles passed when given to the checks as plain HTML. The
other three have header text that the reader reworded. In those 43, the checks caught every planted mistake: a changed
digit, a dropped number, swapped numbers, shifted headers, swapped headers, an invented note and a dropped row. Run
`.venv/bin/python test_table_checks.py` from `src`.

## Table specs

[`src/table_specs.py`](src/table_specs.py) reads every table in the three PDFs with Docling's accurate table model and
saves one spec file per table, such as `specs/microsoft/page-0056-table-1.json`. No LLM is involved. A spec holds the
table's cells, merged cells, headers, boxes on the page, the PDF's fingerprint, the Docling version and the result of the
two checks above.

| Document | Tables | Pages | To review |
| --- | --- | --- | --- |
| Microsoft | 70 | 42 | 6 |
| Alphabet | 73 | 47 | 5 |
| Airbnb | 67 | 39 | 7 |

These were made with Docling 2.159.1. There are two steps:

1. `read` runs Docling and saves everything it found, unchanged, in `output/<document>/docling/`: one JSON file per 8 pages.
2. `build` makes the specs from that JSON. It takes a few seconds and doesn't need Docling, unless a PDF is new or changed.

Docling sometimes puts the next column's currency sign at the end of a number (`$ 9,917 $`). `fix_currency()` moves it
back in the spec, and `currency_signs_moved` says how often. Docling's JSON keeps the mistake.

```sh
src/.venv/bin/python -B src/table_specs.py build             # all three; or name one, such as: build microsoft
src/.venv/bin/python -B src/table_specs.py read              # run Docling again, such as after an upgrade (about 20 minutes)
src/.venv/bin/python -B src/table_specs.py check             # compare the saved specs with the PDFs again
```

**Tables to review** lists the tables whose spec doesn't match the PDF, with **Previous table** and **Next table**. They have
a dashed outline on the PDF. Docling only reads the table; `check_spec()` compares the result with the PDF's own text.

The review page shows the spec under the figures, and **Show spec boxes** draws the table and cell boxes on the PDF. The
Docling candidates come from the specs. A table stays a candidate until a table box on the page covers it. 

**Extract** uses the spec when it passed its checks and the box holds just that table. No LLM is called. When the spec
failed, Extract tries `aligned_tables.py` and then the LLM, whose table goes through the same checks. On the three
reports, 192 of 210 tables come from specs, 4 from `aligned_tables.py`, and 14 go to the LLM. Before, 99 did. The code is
`docling_spec()` and `extract_from_spec()` in [`src/documents.py`](src/documents.py).

To test, run `.venv/bin/python test_table_specs.py`
from `src`.

## Tests

GitHub runs every `src/test_*.py` on each pull request. They need no Docling, model or API key. To run them all here:

```sh
cd temporal_crawler
for test in src/test_*.py; do src/.venv/bin/python -B "$test" || echo "FAILED $test"; done
```

## Run locally

Create the local runtime after cloning. Install the Python dependencies into a virtual environment, install the React dependencies, and make the [Temporal CLI](https://docs.temporal.io/cli) available on `PATH`.

```sh
cd temporal_crawler
python3 -m venv src/.venv
src/.venv/bin/pip install -r src/requirements.txt
npm --prefix src/ui ci
npm --prefix src/ui run build
```

In separate terminals, start the services from the project root. Temporal, Python and browser caches are local build/runtime dependencies and are not stored in Git.

```sh
./start_temporal.sh
```

This is GEHA's own Temporal server: address `127.0.0.1:7253`, web page http://127.0.0.1:8253, history in `output/temporal.db`. The `united` project has a separate server on ports 7243 and 8243, so both can run at the same time.

```sh
src/.venv/bin/python -B src/worker.py worker
```

```sh
src/.venv/bin/python -B -m uvicorn review:app --app-dir src --host 127.0.0.1 --port 4190
```

Open the [React review app](http://127.0.0.1:4190/) to choose the filing, scroll the pages, and draw, resize, or delete a green region. Drawing and resizing save on pointer release. **Save draft** also saves pending edits, such as deletions. **Approve boxes** records the reviewed coordinates under the page's `approvals/` folder. **Extract** starts a Temporal workflow for the approved revision. **Re-extract** starts a new attempt for the same approval and keeps earlier artifacts on disk. Inspect the HTML, PNG, Markdown, and source crop on the right. **Extraction progress** shows the current box and step, including queueing, rendering, validation, and when the worker writes `verification.json`. The per-box `progress.json` persists the timeline for that attempt. The [Temporal UI](http://127.0.0.1:8243/namespaces/default/workflows) shows the workflow timeline.

The following commands rerun the measured stages. The crawl is optional while the existing PDFs are available. Use a descriptive `SEC_USER_AGENT` with a contact for additional SEC runs.

```sh
src/.venv/bin/python -B src/crawler.py --configs threads-1 threads-2 processes-2
src/.venv/bin/python -B src/worker.py benchmark
src/.venv/bin/python -B src/worker.py chunk
src/.venv/bin/python -B src/worker.py evaluate
src/.venv/bin/python -B src/smoke_visual.py
```

The local MCP stdio entry point is `src/.venv/bin/python -B src/tools.py`. It exposes `crawl_sec_pdfs`, `detect_pdf_regions`, `extract_approved_page`, `chunkify_pdfs`, `evaluate_chunking`, `search_bm25`, `search_vector`, and `search_hybrid`. Tools return a Temporal workflow ID. The retrieval tools also return chunks with document, page and section metadata.

## Cohere dense retrieval

The optional Cohere index uses the canonical `pdf/microsoft/docling_hierarchial/chunks.jsonl` records for both dense and lexical retrieval. Document vectors use `embed-v5.0-pro` with `search_document`; query vectors use the compatible `embed-v5.0-fast` with `search_query`. Both use 1,024 float dimensions. SQLite FTS5 BM25 indexes the identical contextual text, and hybrid search combines the two rankings with reciprocal-rank fusion.

Chunking and Cohere indexing are approval-gated Temporal workflows. They wait until either every expected page is approved in `pdf/<document>-approvals.json`, or the complete `pdf/<document>.md` is approved in `pdf/<document>-md-approval.json`. Both approval paths are bound to the current source-PDF checksum; full-Markdown approval is also bound to the Markdown checksum. Changing either file invalidates the corresponding approval. The `/verify` React view provides both per-page approval and **Approve full Markdown** controls.

Configure the worker before starting it:

```sh
export COHERE_API_KEY="..."
src/.venv/bin/python -B src/worker.py worker
```

Build or rebuild the index through Temporal:

```sh
src/.venv/bin/python -B src/worker.py cohere-index
```

The completed index is written atomically under `output/indexes/cohere-docling-hierarchical/` as `vectors.npy`, `bm25.sqlite`, `records.json`, and `manifest.json`. The MCP server additionally exposes `index_cohere_embeddings`, `search_cohere_bm25`, `search_cohere_vector`, and `search_cohere_hybrid`. BM25 search does not require a Cohere API call after the index exists; vector and hybrid searches embed each query through Cohere.

For a dedicated MCP 2 server that exposes only those four Cohere operations, configure the client to run the following command, replacing `/path/to/geha` with the repository checkout:

```sh
/path/to/geha/temporal_crawler/src/.venv/bin/python -B /path/to/geha/temporal_crawler/src/cohere_tools.py
```

The server name is `cohere-retrieval` and it uses the standard MCP stdio transport. Temporal and the `sec-document-tools` worker must be running. The worker process must have `COHERE_API_KEY` in its environment for index creation, vector search, and hybrid search.
