"""Run one demo document through IngestionDemoAgent with every LLM call mocked, and log what happens.

    python document_ingestion_workflow/trace_ingestion_mock.py [DOCUMENT] [--out DIR]

DOCUMENT defaults to coverage-policies/geha-coverage-policy-bendamustine.pdf. Nothing leaves the machine:
the download is skipped (the PDF must already be in crawl_dir/raw), all model clients are replaced by a mock
that records the call, and output goes to a temporary root instead of crawl_dir/runs.

Writes to --out: events.jsonl (what the UI would see), llm-calls.json (every mocked model call),
call-trace.txt (project-function call tree), files.txt (files created).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import types
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

# crawl_dir/src/ingestion_mcp.py needs FastMCP, which this environment's mcp 2.x no longer ships.
if "mcp.server.fastmcp" not in sys.modules:
    stub = types.ModuleType("mcp.server.fastmcp")

    class _FastMCP:
        def __init__(self, *a, **k): ...
        def tool(self, *a, **k): return lambda fn: fn
        def resource(self, *a, **k): return lambda fn: fn
        def prompt(self, *a, **k): return lambda fn: fn
    stub.FastMCP = _FastMCP
    import importlib
    importlib.import_module("mcp.server")  # keep the real package (mcp.types is still needed)
    sys.modules["mcp.server.fastmcp"] = stub

os.environ.setdefault("ANTHROPIC_API_KEY", "mock-key")
os.environ.setdefault("OPENAI_API_KEY", "mock-key")

LLM_CALLS: list[dict] = []


def _record(kind: str, **info) -> None:
    frame = sys._getframe(2)
    stack = []
    while frame and len(stack) < 6:
        if "site-packages" not in frame.f_code.co_filename:
            stack.append(f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno} {frame.f_code.co_name}")
        frame = frame.f_back
    LLM_CALLS.append({"n": len(LLM_CALLS) + 1, "kind": kind, **info, "called_from": stack})


def _summarize(content) -> dict:
    blocks = content if isinstance(content, list) else []
    return {"images": sum(1 for b in blocks if isinstance(b, dict) and b.get("type") == "image"),
            "text_chars": sum(len(b.get("text", "")) for b in blocks if isinstance(b, dict)),
            "has_schema": False}


def _canned(schema) -> str:
    return json.dumps({"verdict": "match", "errors": []}) if schema else "<html><body>mock</body></html>"


def install_llm_mocks() -> None:
    """Replace the model entry points everywhere they were imported, plus the raw SDK clients as a safety net."""
    from crawl_dir.src.pipeline import claude_client, model_client

    def ask_claude(model, system, content, *args, **kwargs):
        _record("ask_claude", model=model, schema=kwargs.get("schema") is not None, **_summarize(content))
        return _canned(kwargs.get("schema"))

    def ask_model(model, system, content, *args, **kwargs):
        _record("ask_model", model=model, schema=kwargs.get("schema") is not None, **_summarize(content))
        return _canned(kwargs.get("schema"))

    def ask_model_json(model, system, content, *args, **kwargs):
        _record("ask_model_json", model=model, **_summarize(content))
        return {"verdict": "match", "errors": []}

    def ask_claude_json(model, system, content, *args, **kwargs):
        _record("ask_claude_json", model=model, **_summarize(content))
        return {"verdict": "match", "errors": []}

    replacements = {id(claude_client.ask_claude): ask_claude, id(model_client.ask_model): ask_model,
                    id(model_client.ask_model_json): ask_model_json, id(claude_client.ask_claude_json): ask_claude_json}
    for module in list(sys.modules.values()):
        for attr in ("ask_claude", "ask_model", "ask_model_json", "ask_claude_json"):
            value = getattr(module, attr, None) if module else None
            if value is not None and id(value) in replacements:
                try:
                    setattr(module, attr, replacements[id(value)])
                except Exception:  # noqa: BLE001
                    pass

    class _Client:  # raw SDK calls that bypass the helpers
        def __init__(self, path="client"): self._path = path
        def __getattr__(self, name):
            return _Client(f"{self._path}.{name}")
        def __call__(self, *args, **kwargs):
            _record("raw_sdk", call=self._path, model=kwargs.get("model"))
            raise RuntimeError(f"unexpected raw SDK call {self._path}")

    for module_name, cls in (("anthropic", "Anthropic"), ("openai", "OpenAI")):
        try:
            module = __import__(module_name)
            setattr(module, cls, lambda *a, **k: _Client(module_name))
        except ImportError:
            pass


# ---- call-tree tracer -------------------------------------------------------------------------------
TRACKED = ("crawl_dir/src/pipeline", "crawl_dir/src/ingestion_mcp", "document_ingestion_workflow/",
           "geha_processing/", "PDF_processing/")
LIBRARIES = {"pymupdf": "PyMuPDF", "fitz": "PyMuPDF", "docling": "Docling", "docling_core": "Docling",
             "playwright": "Playwright", "bs4": "BeautifulSoup", "pandas": "pandas", "lxml": "lxml"}
LIB_FUNCS = {"get_pixmap", "get_text", "find_tables", "convert", "new_page", "goto", "screenshot", "read_html",
             "load_page", "get_image_info", "page_count", "open"}


class Tracer:
    def __init__(self, max_depth: int = 7) -> None:
        self.lines: list[tuple[int, str]] = []
        self.depth = 0
        self.max_depth = max_depth
        self.cache: dict = {}
        self.thread = threading.get_ident()

    def classify(self, code):
        hit = self.cache.get(code)
        if hit is None:
            name = code.co_filename.replace("\\", "/")
            if any(t in name for t in TRACKED) and "trace_ingestion_mock" not in name:
                hit = ("project", name.split("/geha/")[-1])
            elif "site-packages/" in name and name.split("site-packages/")[1].split("/")[0] in LIBRARIES \
                    and code.co_name in LIB_FUNCS:
                lib = name.split("site-packages/")[1].split("/")[0]
                hit = ("library", LIBRARIES[lib])
            else:
                hit = ("skip", "")
            self.cache[code] = hit
        return hit

    def __call__(self, frame, event, arg) -> None:
        if threading.get_ident() != self.thread or event not in ("call", "return"):
            return
        kind, label = self.classify(frame.f_code)
        if kind == "skip":
            return
        if event == "call":
            if self.depth < self.max_depth:
                where = f"{label}:{frame.f_code.co_firstlineno}"
                text = f"{frame.f_code.co_name}  [{where}]" if kind == "project" else \
                       f"{label}.{frame.f_code.co_name}()  (library)"
                self.lines.append((self.depth, text))
            self.depth += 1
        else:
            self.depth = max(0, self.depth - 1)

    def render(self) -> str:
        out, i = [], 0
        while i < len(self.lines):
            depth, text = self.lines[i]
            run = 1
            while i + run < len(self.lines) and self.lines[i + run] == (depth, text):
                run += 1
            out.append("  " * depth + text + (f"  x{run}" if run > 1 else ""))
            i += run
        return "\n".join(out) + "\n"


class Sink:
    run_id = "mock-trace-run"

    def __init__(self) -> None:
        self.events: list[dict] = []

    def emit(self, event: dict) -> None:
        self.events.append({"t": round(time.time(), 3), **event})

    def finish(self) -> None: ...


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("document", nargs="?", default="coverage-policies/geha-coverage-policy-bendamustine.pdf")
    parser.add_argument("--out", type=Path, default=Path(tempfile.mkdtemp(prefix="ingestion-trace-")))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    install_llm_mocks()
    from document_ingestion_workflow import backend

    config = backend.DEMO_DOCUMENTS[args.document]
    source = REPO / "crawl_dir" / "raw" / args.document
    if not source.is_file():
        raise SystemExit(f"source PDF not found (download is disabled): {source}")
    root = Path(tempfile.mkdtemp(prefix="ingestion-root-"))
    (root / "raw" / config["family"]).mkdir(parents=True)
    shutil.copy2(source, root / "raw" / config["family"] / config["filename"])
    shutil.copy2(REPO / "crawl_dir" / "src" / "documents.json", root / "documents.json") \
        if (REPO / "crawl_dir" / "src" / "documents.json").is_file() else None

    backend.ROOT = root
    backend.download_public_pdf = lambda document, confirm=False: {
        "status": "skipped_by_mock_harness", "destination": str(root / "raw" / config["family"] / config["filename"])}

    sink = Sink()
    agent = backend.IngestionDemoAgent(sink, args.document, delay_seconds=0)
    tracer = Tracer()
    started = time.perf_counter()
    sys.setprofile(tracer)
    try:
        agent.execute()
    finally:
        sys.setprofile(None)
    elapsed = time.perf_counter() - started

    (args.out / "events.jsonl").write_text("".join(json.dumps(e, default=str) + "\n" for e in sink.events))
    (args.out / "llm-calls.json").write_text(json.dumps(LLM_CALLS, indent=2))
    (args.out / "call-trace.txt").write_text(tracer.render())
    files = sorted(p for p in root.rglob("*") if p.is_file())
    (args.out / "files.txt").write_text("".join(f"{p.relative_to(root)}  {p.stat().st_size}\n" for p in files))
    errors = [e for e in sink.events if e.get("type") == "agent_error"]
    print(json.dumps({"document": args.document, "seconds": round(elapsed, 1), "events": len(sink.events),
                      "event_types": dict(Counter(e["type"] for e in sink.events)),
                      "mock_llm_calls": len(LLM_CALLS), "files_created": len(files),
                      "agent_error": errors[0]["message"] if errors else None,
                      "out": str(args.out), "temp_root": str(root)}, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
