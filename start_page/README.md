# GEHA sites

Every server and frontend in `/Users/dc/geha`: address, what it's for, and start command. Written from `sites.json` by `python3 /Users/dc/geha/start_page/server.py readme`; change `sites.json`, not this file.

## Start page

http://127.0.0.1:8550 shows which of these sites are running.

```bash
python3 /Users/dc/geha/start_page/server.py
```

## Corpus, Ingestion & Review Apps

### GEHA Corpus(crawl_dir) Analysis & Table Workflow

- Address: http://127.0.0.1:8520
- Harness: http://127.0.0.1:8520/#harness
- Raw Analysis: http://127.0.0.1:8520/#raw
- What it's for: 5-tier dedup, shingling, Pareto charts, 6-queue LPT ingestion schedule, harness & chunk review.
- Folder: crawl_dir/src/stats_server.py + crawl_dir/stats_app

```bash
cd /Users/dc/geha/crawl_dir && /Users/dc/geha/.venv/bin/python -m src.stats_server --port 8520
```

### Document Ingestion Scanner

- Address: http://127.0.0.1:8788
- What it's for: Local API and PDF scanner for the four GEHA ingestion collections.
- Folder: document_ingestion_workflow/scan_app

```bash
cd /Users/dc/geha/document_ingestion_workflow/scan_app && /Users/dc/geha/.venv/bin/python server.py
```

### Document Ingestion Workflow

- Address: http://127.0.0.1:8510
- What it's for: SSE backend and React dashboard for the public-document ingestion demo.
- Folder: document_ingestion_workflow

```bash
cd /Users/dc/geha/document_ingestion_workflow && PYTHONPATH=/Users/dc/geha PORT=8510 /Users/dc/geha/.venv/bin/python backend.py
```

### Advanced RAG Control Plane

- Address: http://127.0.0.1:8000
- What it's for: Local control-plane FastAPI & React dashboard for document ingestion and RAG.
- Folder: advanced_rag/src/aws_data_workflow + advanced_rag/web

```bash
cd /Users/dc/geha/advanced_rag && PYTHONPATH=/Users/dc/geha:src /Users/dc/geha/.venv/bin/python -m uvicorn aws_data_workflow.server:app --host 127.0.0.1 --port 8000
```

### Coverage Policy Kit Inspector

- Address: http://127.0.0.1:8791
- What it's for: Zero-dependency HTTP API and React Inspector UI for GEHA coverage policies.
- Folder: coverage_policy_kit

```bash
cd /Users/dc/geha/coverage_policy_kit && PYTHONPATH=src /Users/dc/geha/.venv/bin/python -m coverage_policy_kit.server --port 8791
```

### PDF Linter & Box-Highlight Compiler

- Address: http://127.0.0.1:8530
- What it's for: Interactive zoom/scroll/box-highlight PDF inspection server and React UI.
- Folder: PDF_processing/boflading_llinter_compiler

```bash
cd /Users/dc/geha/PDF_processing/boflading_llinter_compiler && /Users/dc/geha/.venv/bin/python server.py --port 8530
```

### Figure Bounding Box Reviewer

- Address: http://127.0.0.1:8511
- What it's for: Review and adjust detected figure bounding boxes on GEHA PDFs.
- Folder: bounding_box/figure_bbox_app

```bash
cd /Users/dc/geha/bounding_box/figure_bbox_app && /Users/dc/geha/.venv/bin/python backend.py --port 8511
```

### Contextual Retrieval Dashboard

- Address: http://127.0.0.1:8513
- What it's for: React dashboard for canonical corpus ingestion and Anthropic-style contextual retrieval.
- Folder: contextual_retrieval_dashboard

```bash
cd /Users/dc/geha/contextual_retrieval_dashboard && PYTHONPATH=/Users/dc/geha PORT=8513 /Users/dc/geha/.venv/bin/python backend.py
```

### Temporal Crawler Artifact Review

- Address: http://127.0.0.1:4190
- What it's for: Local artifact review API and approved extraction controls for the Temporal crawler.
- Folder: temporal_crawler/src

```bash
cd /Users/dc/geha/temporal_crawler && src/.venv/bin/python -B -m uvicorn review:app --app-dir src --host 127.0.0.1 --port 4190
```

## Table Reviewer & Agent Apps

### Table Reviewer Backend

- Address: http://127.0.0.1:8700
- What it's for: FastAPI backend for reviewing, adjusting, and segmenting Docling PDF table bounding boxes.
- Folder: table_reviewer/server

```bash
cd /Users/dc/geha/table_reviewer && /Users/dc/geha/.venv/bin/python -m uvicorn server.app:app --host 127.0.0.1 --port 8700
```

### Table Reviewer UI (Vite)

- Address: http://localhost:5175
- What it's for: React frontend for reviewing Docling table bounding boxes (proxies /api to 8700).
- Folder: table_reviewer/ui

```bash
PATH="/Users/dc/.nvm/versions/node/v22.23.5/bin:$PATH" npm --prefix /Users/dc/geha/table_reviewer/ui run dev -- --port 5175
```

### Table Reviewer Chatbot Backend

- Address: http://127.0.0.1:8701
- What it's for: FastAPI chatbot server over reviewed table extractions.
- Folder: table_reviewer/chatbot

```bash
cd /Users/dc/geha/table_reviewer && /Users/dc/geha/.venv/bin/python -m uvicorn chatbot.app:app --host 127.0.0.1 --port 8701
```

### Table Reviewer Agent UI (Vite)

- Address: http://localhost:5176
- What it's for: React chat UI for the Table Reviewer chatbot (proxies /api to 8701).
- Folder: table_reviewer/agent_ui

```bash
PATH="/Users/dc/.nvm/versions/node/v22.23.5/bin:$PATH" npm --prefix /Users/dc/geha/table_reviewer/agent_ui run dev -- --port 5176
```

### HAPI Fraud Detection Demo

- Address: http://127.0.0.1:8765
- What it's for: Fraud-scoring agent server and React UI.
- Folder: hapi/fraud

```bash
cd /Users/dc/geha/hapi/fraud && bash run_server.sh
```

### HAPI Self-Improving Agents Demo

- Address: http://127.0.0.1:8766
- What it's for: Self-improving agent demo server and React UI.
- Folder: hapi/self-improving-agents
- Note: run_server.sh defaults to port 8765 (shared with HAPI Fraud); override PORT if running both.

```bash
cd /Users/dc/geha/hapi/self-improving-agents && PORT=8766 bash run_server.sh
```

## Streamlit RAG & Chatbot Apps

### DSPy Dental Enrollment & Policy Q&A

- Address: http://127.0.0.1:8506
- What it's for: Streamlit UI for DSPy dental enrollment and policy Q&A.
- Folder: dspy_dental_chatbot/src/app.py

```bash
/Users/dc/geha/.venv/bin/python -m streamlit run /Users/dc/geha/dspy_dental_chatbot/src/app.py --server.port 8506 --server.address 127.0.0.1 --server.headless true
```

### Medical Claims Advisor UI

- Address: http://127.0.0.1:8507
- What it's for: Streamlit chat interface for the grounded medical claims advisor.
- Folder: chunking_benchmarks_RAG/medical_claims_advisor_ui.py

```bash
/Users/dc/geha/.venv/bin/python -m streamlit run /Users/dc/geha/chunking_benchmarks_RAG/medical_claims_advisor_ui.py --server.port 8507 --server.address 127.0.0.1 --server.headless true
```

### Deterministic vs. LLM Table-RAG

- Address: http://127.0.0.1:8508
- What it's for: Streamlit UI comparing deterministic vs. LLM table-RAG extraction.
- Folder: chunking_benchmarks_RAG/table_rag_ui.py

```bash
/Users/dc/geha/.venv/bin/python -m streamlit run /Users/dc/geha/chunking_benchmarks_RAG/table_rag_ui.py --server.port 8508 --server.address 127.0.0.1 --server.headless true
```

### Parent-Child Table Retrieval UI

- Address: http://127.0.0.1:8509
- What it's for: Streamlit UI for inspecting GEHA parent-child table retrieval.
- Folder: context_assembly_benchmarks/streamlit_app.py

```bash
/Users/dc/geha/.venv/bin/python -m streamlit run /Users/dc/geha/context_assembly_benchmarks/streamlit_app.py --server.port 8509 --server.address 127.0.0.1 --server.headless true
```

### Flat vs. Hierarchical Chunk Chat

- Address: http://127.0.0.1:8514
- What it's for: Streamlit chat comparing flat semantic chunks with hierarchical parent expansion.
- Folder: context_assembly_benchmarks/comparison_chat_app.py

```bash
/Users/dc/geha/.venv/bin/python -m streamlit run /Users/dc/geha/context_assembly_benchmarks/comparison_chat_app.py --server.port 8514 --server.address 127.0.0.1 --server.headless true
```

### Agentic Dental Corpus Search

- Address: http://127.0.0.1:8515
- What it's for: Streamlit UI for dental corpus retrieval and corrective answers.
- Folder: agentic_search_corpus/src/corpus_app.py

```bash
/Users/dc/geha/.venv/bin/python -m streamlit run /Users/dc/geha/agentic_search_corpus/src/corpus_app.py --server.port 8515 --server.address 127.0.0.1 --server.headless true
```

## Standalone Vite Dashboards & Viewers

### Context Assembly Benchmarks Dashboard

- Address: http://localhost:5183
- What it's for: Interactive dashboard for context assembly benchmark results.
- Folder: context_assembly_benchmarks/dashboard

```bash
PATH="/Users/dc/.nvm/versions/node/v22.23.5/bin:$PATH" npm --prefix /Users/dc/geha/context_assembly_benchmarks/dashboard run dev -- --port 5183
```

### Collection Downloader Frontend

- Address: http://localhost:5186
- What it's for: Production controls frontend for the GEHA collection downloader.
- Folder: production_controls/collection_downloader/frontend

```bash
PATH="/Users/dc/.nvm/versions/node/v22.23.5/bin:$PATH" npm --prefix /Users/dc/geha/production_controls/collection_downloader/frontend run dev -- --port 5186
```

### Temporal Crawler Approval UI

- Address: http://localhost:5187
- What it's for: Approval UI for Temporal crawler runs.
- Folder: temporal_crawler/approval_ui

```bash
PATH="/Users/dc/.nvm/versions/node/v22.23.5/bin:$PATH" npm --prefix /Users/dc/geha/temporal_crawler/approval_ui run dev -- --port 5187
```

## Stopping a site

Press Stop on the start page, press Ctrl+C in its Terminal window, or run this with the site's port:

```bash
kill $(lsof -ti tcp:PORT -sTCP:LISTEN)
```
