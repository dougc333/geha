# crawl_dir dashboard

React 19 + Vite + TypeScript + Tailwind app for the source files in
`crawl_dir/raw`: duplicates, downloads, scheduling, labels and approved documents.

## Hidden documents

`crawl_dir/src/hidden_in_app.json` lists the paths under `raw/` that the app
leaves out of every tab and total. Nothing is deleted, and the command-line
scripts and saved reports still cover every file. A document stays visible if
it has another copy in a folder that isn't hidden. Edit the list and refresh.

## Pipeline tab

Takes a document from PDF to approved chunks:

1. **Docling** runs `process_document` (extract and chunk), then writes
   `candidate/chunks.masked.jsonl`. One document is processed at a time.
2. **Review** shows each source page beside its extracted text. Every page is
   approved separately, in `page-approvals.json`. If a page file changes later,
   its approval no longer counts.
3. **Approve document** copies the run to `reviewed/`.
Pressing **Docling** on a document that already has chunks runs the same steps again. **Remove** (admins) takes a
document out of Labels, Chunk Review and BM25 Search. It keeps its place in this list with its
check marks off, and **Put back** restores it. No file is deleted.

Whoever starts a run can't approve it, so one person working alone needs a
second account. The terminal command `promote_run` doesn't check this.

A page image can't be masked, so only an admin can review a document that isn't
public. Image-only PDFs and the `geha_misc` folder can't be started here.

Chunk stats are not in this app:

```bash
.venv/bin/python -m crawl_dir.src.chunk_noise_report --batch BATCH_ID
```

## Guide Footnotes tab

The tables of the ten GEHA benefits guides, with each raised footnote number separated from its
amount ("$2,500" note 4, not "$2,5004") and linked to its note, beside the PDF page. The code is
`guide_tables/guide_harness.py` (no LLM) and it writes one spec per guide in `guide_tables/specs/`.
Approvals are in `guide_tables/approvals/` and stop counting when the PDF or the spec changes.

    python guide_tables/guide_harness.py build   # or: check

There is no independent test set: all ten guides come from GEHA and share a template. The code was
written on the 2027 guides and then ran on the 2026 guides unchanged (SHA-256 25c5314312ef), which only
shows that it works on this template. No one has checked the results by hand yet. In other PDFs
it often misses footnotes. The chunks and BM25 indexes don't use these specs yet.

## Chunk Review tab

Each document shows its newest run: the name, when it was made and the file. `src/pipeline/docling_chunks.py`
makes the chunks from the whole PDF, not page by page:

- A section of up to 700 tokens is one chunk, also across a page break. This is longer than the 512 tokens that
  bge-small reads. BM25 has no limit, but an embedding search would need a model that reads more.
- A longer section is split, and each part repeats the line that introduces its list.
- Lists keep the numbers printed in the PDF. Tables stay tables, and one that continues on the next page is joined.

On December 23, 2026 the 36 coverage policies that need no OCR were chunked again as `docling-20261223`, and the
older chunks were renamed `chunks.old.jsonl`. The Pipeline tab offers to chunk the rest again.

The PDF pages on the left and that run's chunks on the right. Scrolling one side moves
the other to the same page. **Good** and **Problem** are saved per chunk in
`data/app.db` (`chunk_reviews`). They are notes for improving the chunking; approving a
run is still done in the Pipeline tab. Code: `src/appdb/chunk_review.py`.

## BM25 Indexes and BM25 Search tabs

`index/plans/<group>-<year>.sqlite` holds one SQLite FTS5 index per plan group (PSHB,
FEHB, dental) and year, so a 2026 document and its 2027 revision are never mixed. The
group and year come from the path, such as `raw/medical/pshb/2027-….pdf`; a file with
no year in its name is left out and listed on the page.

These indexes hold the Docling chunks of each document's newest pipeline run, approved
or not. Label rules: Public as it is, Internal masked, everything else left out. Code:
`src/pipeline/plan_indexes.py` and `src/appdb/plan_search.py`.

**Chunk PDFs with Docling** queues every plan PDF that has no chunks yet, one at a
time, and rebuilds the indexes at the end. An index whose PDFs aren't chunked keeps its
old file. Chunks from contents pages are skipped. Scores compare only within one index.

**State Machine RAG** is an empty tab for now.

## Docling queue

**Docling** in the Pipeline tab and **Chunk PDFs with Docling** in BM25 Indexes add documents
to one queue. They run one at a time. While the queue isn't empty, both tabs show the
current document with a countdown, the documents waiting, and a **Remove** button for each.
Estimates start at 10 seconds plus 0.9 seconds a page and follow the last 9 runs on this
computer. Restarting the server clears the queue; the documents left can be added again.

## Harness / Spec tab

Shows generated HTML for 35 coverage policies beside each source PDF. The
harness (`coverage_tables/harness_fullpage.py`) builds it from the text in the
PDF and calls no LLM. The spec checks the result; it isn't an input. The harness
wasn't written for the 3 policies in `specs/untuned/`, so check those closely.

Pages that are only images have no text to build from. The tab shows the HTML
that an earlier pipeline run made with an LLM, from the newest run whose review
loop ended with no differences, and marks it as LLM-made.

**Approve this PDF** covers every page and is saved in
`coverage_tables/approvals/`. It stops counting if the PDF or any page changes.
It doesn't copy anything to `reviewed/`.

**Spec** switches between the Docling and PyMuPDF specs. The boxes on the PDF, the
approve button and the spec text below the page all follow it.

**Docling** draws the tables that Docling found over the PDF, in PDF points
from the top left of the page. **Find tables with Docling** runs
`coverage_tables/docling_specs.py` on this computer and writes
`coverage_tables/specs/docling/`: each table, and every cell with its row, column,
spans and text. Approvals are in `coverage_tables/docling-approvals/`.

**PyMuPDF** draws `boxes` from `coverage_tables/specs/fullpage/` instead. They are
approved separately, in `coverage_tables/box-approvals/`. Image-only pages have none.

**Rebuild and check** runs `coverage_tables/record_provenance.py`. It rebuilds
every page, compares it with the saved HTML and writes
`coverage_tables/provenance/<document>.json`: SHA-256 of the PDF, harness code,
spec and HTML, the PyMuPDF version, and the check results. It never changes the
saved HTML. Use the PyMuPDF version the project pins (below 2), because another
version finds some tables differently.

## Run

From the repository root, create the first admin once (it asks for a password),
then start the API and the dev server:

```bash
.venv/bin/python -m crawl_dir.src.appdb.manage create-admin NAME
.venv/bin/python -m crawl_dir.src.stats_server   # http://127.0.0.1:8520
npm --prefix crawl_dir/stats_app install
npm --prefix crawl_dir/stats_app run dev         # http://localhost:5180
```

Vite proxies `/api` to the API. After `npm run build`, the API also serves the
built app at http://127.0.0.1:8520.

## Accounts, labels and PII

Everything needs a sign-in. The server checks the role on every request; the
app only hides what a role can't use.

| Role | Can do |
| --- | --- |
| viewer | Read and search approved documents labeled public or internal |
| operator | Viewer, plus start pipeline runs and raw scans, and build the index |
| reviewer | See all documents, save review marks, approve pages and runs |
| admin | Everything, plus labels, users, the audit log and original text |

- Each document is labeled public, internal or contains PII in the Labels tab.
  An unlabeled document is treated as containing PII.
- Text of a document that isn't public is masked: SSN, birth date, member ID,
  medical record number, card, email, phone, and names after a label such as
  "Patient name:". Masking uses patterns. It misses names in ordinary
  sentences, street addresses, and anything in images. PDFs aren't masked, so
  only admins can open the PDF of a document that isn't public.
- These rules cover this app only. Files on disk, the command-line scripts and
  the page text the pipeline sends to language models are not covered.

The database is SQLite at `crawl_dir/data/app.db`, ignored by git. The files
stay the source of truth: the server loads new ones when it starts, and
"Reload from disk" in Labels does the same. Accounts, labels and the audit log
exist only in the database, so back it up. `manage --help` lists the commands.

The server listens on this computer only. To share it, put it behind an HTTPS
proxy and start it with `--behind-https`.

## API

Changes need the header `X-Crawl-App: 1`. `src/appdb/api.py` lists every route
and the permission it needs.

## The website

https://dougc333.github.io/geha/corpus/ is a read-only copy on GitHub Pages. It has no server and no sign-in: it reads what the
server answered when the copy was recorded, and both searches run in the browser on the same SQLite indexes. It leaves out accounts,
labels, the audit log and everything that changes something. Only documents labeled public are in it.

Record it again on the Mac that has the runs and the database, then open a pull request with the changes in `saved/`:

```
cd /Users/dc/geha
.venv/bin/python -m crawl_dir.src.export_site
```

`.github/workflows/pages.yml` publishes it when `main` changes. It makes the page images from the PDFs in `raw/`, so they aren't in git.
