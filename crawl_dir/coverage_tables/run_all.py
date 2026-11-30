"""Run the harness on every PDF that has a spec in specs/ and report per document."""
import json
from pathlib import Path
import harness

ROOT = Path("/Users/dc/geha/crawl_dir/runs/coverage-policies")
counts = {"PASS": 0, "WAIVED": 0, "SKIP": 0, "FAIL": 0}
for sp in sorted(Path("specs").glob("*.json")):
    spec = json.loads(sp.read_text())
    res = harness.cmd_extract(ROOT / spec["source"], Path("out") / sp.stem.replace("geha-coverage-policy-", ""))
    errs = [e for e in harness.check(res, spec) if "informational" not in e]
    hard = [e for e in errs if not e.startswith(("WAIVED", "SKIP"))]
    status = "FAIL" if hard else "SKIP" if errs and errs[0].startswith("SKIP") else "WAIVED" if errs else "PASS"
    counts[status] += 1
    print(f"{status} {sp.stem.replace('geha-coverage-policy-', '')}: {len(res['tables'])} got / {len(spec['tables'])} spec")
    for e in errs[:6]:
        print("     ", e[:170])
print("\n" + ", ".join(f"{v} {k}" for k, v in counts.items()))
