"""Write one spec per policy PDF to specs/<document_id>.json from its reviewed candidate/ tables.
Known reviewed-output problems are recorded as waivers (with a reason), never silently dropped."""
import json
from pathlib import Path
import harness

ROOT = Path("/Users/dc/geha/crawl_dir/runs/coverage-policies")
WAIVERS = {
    "pemetrexed": [{"match": "table count", "reason": "reviewed output keeps the page 2 and page 3 billing tables apart; harness merges the page-break continuation"},
                   {"match": "row count", "reason": "same page-break split"},
                   {"match": "table 2 (page 2)", "reason": "same page-break split"}],
    "intravenous-immune-globulin": [{"match": "row count 13 != 12", "reason": "reviewed output omits the Yimmugo row that continues onto page 4"}],
    "rituximab": [{"match": "table 1 (page 1)", "reason": "reviewed headers are garbled ('Requires Prior Drug', 'Name')"}],
    "bevacizumab": [{"match": "section", "reason": "reviewed section is a truncated title; PDF title wraps onto a second line"}],
    "erythropoietin-stimulating-agents": [{"match": "section", "reason": "reviewed section is a truncated title"}],
    "pluvicto": [{"match": "section", "reason": "reviewed says 'Billing codes'; PDF heading is 'Billing'"}],
}
for d in sorted(ROOT.glob("geha-coverage-policy-*")):
    runs = [r for r in d.iterdir() if (r / "input/source.pdf").exists() and (r / "candidate/tables").exists()]
    if not runs:
        continue
    run = sorted(runs, key=lambda r: (r.name.startswith("agent-demo"), r.name))[-1]
    spec = harness.spec_from_gold(run)
    spec["source"] = str((run / "input/source.pdf").relative_to(ROOT))
    short = d.name.replace("geha-coverage-policy-", "")
    spec["waivers"] = WAIVERS.get(short, [])
    res = harness.extract_tables(run / "input/source.pdf")
    if res["needs_ocr_pages"]:
        spec["needs_ocr_pages"] = res["needs_ocr_pages"]
    Path("specs", f"{d.name}.json").write_text(json.dumps(spec, indent=2, ensure_ascii=False))
    print(d.name, len(spec["tables"]), "tables", len(spec["waivers"]), "waivers", spec.get("needs_ocr_pages", ""))
