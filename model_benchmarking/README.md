# model_benchmarking

Compares vision models on the "page image -> standalone HTML" step of the figure-aware ingestion path,
on a fixed set of 10 pages (`pages.json`): vector charts, dense tables, merged-cell grids, and two raster
exhibits that have no text layer.

Routing rule (enforced by `check_routing` in `bench.py`, tested in `test_bench.py`): OpenAI and Anthropic
models go through **Nous** (`NOUS_API_KEY`); every other model goes through **Fireworks**
(`FIREWORKS_API_KEY`). Keys are read from the environment only and are never written to disk or logs.

```bash
python3 bench.py --dry-run                         # plan only, no calls
python3 bench.py --pages aap-schedule              # smoke test: 1 page x all models
python3 bench.py --run-id r1                       # 10 pages x 9 models (resumable: finished calls are skipped)
python3 score.py --run-id r1                       # results/r1/scores.csv + report.md
python3 -m unittest test_bench                     # offline tests
```

What is sent: only rendered page images from public PDFs under `/Users/dc/geha/crawl_dir/raw`, plus the
fixed prompt in `bench.py`. No OCR or text-layer evidence is given, so this tests the model's own reading.

How it is scored (`score.py`, no model judge): word and number recall against the PDF text layer (every dropped
value counts), precision on distinct tokens (repeating a printed value in a chart data table is allowed), and
agreement with the majority of models on the two raster pages, which have no ground truth. It does NOT measure
table structure (rows, columns, merged cells) or whether a chart value is attached to the right series; add that
before choosing a model for table-heavy pages. `render_sim` is a coarse layout signal.

Notes
- DeepSeek and Kimi burn the whole token budget on hidden reasoning by default, so `models.json` disables
  thinking for them (`extra_body`). GLM rejects that setting with an image error, so it uses low reasoning effort.
- Nous prices are read live; Fireworks prices are not exposed by its API. Add `price_per_million` to a model in
  `models.json` to get a cost column for it.
- `results/` and the JPEG page cache are git-ignored.

## Results

<!-- results:start -->
Run `r1`: 10 models x 10 pages, one pass per page, page image in and HTML out. Quality is scored against the PDF text layer on 7 pages, and by agreement with the other models on 3 pages that have no or only a partial text layer. **A page with no usable result (failed call, empty or truncated output, no table) counts as 0**, so reliability is part of every score. 10 pages is a small sample: treat differences of a few points as noise.

### Table 1: text and number accuracy, without table-structure metrics

| model | via | complete HTML | quality, text-layer pages | quality, agreement pages | render sim | in tokens/page | out tokens/page | of which reasoning | sec/page | $/1000 pages |
|---|---|---|---|---|---|---|---|---|---|---|
| deepseek-v4p1-flash | fireworks | 10/10 | 0.975 | 0.969 | 0.888 | 1082.4 | 3411.6 | 0.0 | 14.046 | $1.86* |
| glm-5p3-flash | fireworks | 9/10 | 0.96 | 0.96 | 0.901 | 2720.0 | 3900.5 | 78.4 | 25.065 | n/a |
| minimax-m3p1-flash | fireworks | 7/10 | 0.791 | 0.654 | 0.889 | 752.0 | 6581.2 | 3836.0 | 38.2 | n/a |
| kimi-k3 | fireworks | 10/10 | 0.969 | 1.0 | 0.885 | 2737.0 | 3035.7 | 0.0 | 45.615 | n/a |
| qwen4-max | fireworks | 7/10 | 0.933 | 0.846 | 0.909 | 2057.0 | 9809.4 | 5903.3 | 53.371 | n/a |
| claude-haiku-5.5 | nous | 10/10 | 0.979 | 1.0 | 0.919 | 2768.0 | 5895.1 | 1208.4 | 21.062 | $2.58 |
| claude-sonnet-5.5 | nous | 9/10 | 0.979 | 0.667 | 0.914 | 2768.0 | 4646.3 | 171.1 | 24.163 | $41.60 |
| gpt-6-luna | nous | 10/10 | 0.976 | 1.0 | 0.924 | 2443.0 | 5542.0 | 1463.7 | 34.12 | $2.41 |
| gpt-5.4-mini | nous | 10/10 | 0.981 | 1.0 | 0.893 | 2443.0 | 3294.7 | 0.0 | 12.076 | $13.33 |
| gpt-4o | nous | 10/10 | 0.938 | 0.931 | 0.867 | 868.0 | 1632.0 | 0.0 | 11.144 | $14.79 |
| gemini-4-neon | nous | not run | not run | not run | not run | 2768.0 | 4646.3 | not run | not run | $78.00† |

### Table 2: the same quality scores with table-structure metrics added

Two structure scores, because a table needs a reliable reference to be graded against:

- **Against the PDF** (2 pages: `hac-2024-tables`, `hac-2026-table`). The reference is the table PyMuPDF finds in the text layer; each model's HTML table is parsed with colspan/rowspan expanded. shape = row and column counts; cell F1 = cell text, ignoring position; position = cell in the same row and column (a small header shift is allowed); row / col = the cells of a reference row or column stay together. structure = mean of shape, position, row and col.
- **Agreement between models** (3 pages: `ahr-dc-summary`, `kff-raster-table`, `aap-schedule`). No usable reference exists (PyMuPDF garbles the AHR table, the AAP grid's checkmarks are graphics, the KFF table is an image), so each model's largest table is scored with the same structure measure against every other model's table and averaged. This measures consistency, not correctness: models can agree and be wrong.

| model | quality, text-layer pages | quality, agreement pages | structure vs PDF | shape | cell F1 | position | row | col | structure, agreement | complete HTML | in tokens/page | out tokens/page | sec/page | $/1000 pages |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| deepseek-v4p1-flash | 0.975 | 0.969 | 0.887 | 1.0 | 0.896 | 0.824 | 0.896 | 0.828 | 0.827 | 10/10 | 1082.4 | 3411.6 | 14.046 | $1.86* |
| glm-5p3-flash | 0.96 | 0.96 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.604 | 9/10 | 2720.0 | 3900.5 | 25.065 | n/a |
| minimax-m3p1-flash | 0.791 | 0.654 | 0.984 | 1.0 | 0.979 | 0.979 | 0.979 | 0.979 | 0.507 | 7/10 | 752.0 | 6581.2 | 38.2 | n/a |
| kimi-k3 | 0.969 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.783 | 10/10 | 2737.0 | 3035.7 | 45.615 | n/a |
| qwen4-max | 0.933 | 0.846 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.573 | 7/10 | 2057.0 | 9809.4 | 53.371 | n/a |
| claude-haiku-5.5 | 0.979 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.856 | 10/10 | 2768.0 | 5895.1 | 21.062 | $2.58 |
| claude-sonnet-5.5 | 0.979 | 0.667 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.862 | 9/10 | 2768.0 | 4646.3 | 24.163 | $41.60 |
| gpt-6-luna | 0.976 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.603 | 10/10 | 2443.0 | 5542.0 | 34.12 | $2.41 |
| gpt-5.4-mini | 0.981 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 0.854 | 10/10 | 2443.0 | 3294.7 | 12.076 | $13.33 |
| gpt-4o | 0.938 | 0.931 | 1.0 | 1.0 | 0.994 | 1.0 | 1.0 | 1.0 | 0.508 | 10/10 | 868.0 | 1632.0 | 11.144 | $14.79 |
| gemini-4-neon | not run | not run | not run | not run | not run | not run | not run | not run | not run | not run | 2768.0 | 4646.3 | not run | $78.00† |

### Cost per 1,000 pages

| model | $/1000 pages |
|---|---|
| deepseek-v4p1-flash | $1.86* |
| gpt-6-luna | $2.41 |
| claude-haiku-5.5 | $2.58 |
| gpt-5.4-mini | $13.33 |
| gpt-4o | $14.79 |
| claude-sonnet-5.5 | $41.60 |
| gemini-4-neon | $78.00† |

† `gemini-4-neon` was not benchmarked. Priced at Nous Research's list price for `google/gemini-4-neon` ($3.00 in / $15.00 out per million tokens) on `claude-sonnet-5.5`'s measured tokens per page (2768.0 in, 4646.3 out), so the figure compares directly with that model's row. Reasoning tokens are billed as output and are assumed to be inside that output count. Running it on the 10 pages would cost about $0.78.

\* Priced at Nous Research's list price for `deepseek/deepseek-v4.1-flash` as a stand-in; the calls ran on Fireworks, whose price is not exposed by its API.

Full per-page numbers, problems and notes: `results/r1/report.md` and `scores.csv`.
<!-- results:end -->
