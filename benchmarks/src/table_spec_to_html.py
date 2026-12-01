"""Render a table-spec.json into a standalone semantic HTML table. No model call.

    python src/table_spec_to_html.py                      # default spec -> results/.../table-spec.html
    python src/table_spec_to_html.py SPEC.json -o out.html --png
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SPEC = ROOT / "results" / "bendamustine-table-spec-poc" / "table-spec.json"

CSS = """
*{box-sizing:border-box}
body{margin:0;padding:16px;background:#fff;color:#111;font:14px/1.4 Arial,Helvetica,sans-serif}
table{border-collapse:collapse;width:100%}
th,td{border:1px solid #444;padding:6px 10px;text-align:left;vertical-align:top}
th{background:#e8edf5;font-weight:700}
"""


def validate(spec: dict) -> None:
    headers, rows = spec.get("headers"), spec.get("rows")
    if not headers or not isinstance(headers, list) or len(set(headers)) != len(headers):
        raise ValueError("spec.headers must be a non-empty list of unique names")
    if not isinstance(rows, list):
        raise ValueError("spec.rows must be a list")
    for index, row in enumerate(rows, 1):
        if set(row) != set(headers):
            raise ValueError(f"row {index} keys {sorted(row)} do not match headers {headers}")


def render(spec: dict) -> str:
    validate(spec)
    esc = html.escape
    headers = spec["headers"]
    head = "".join(f'<th scope="col">{esc(h)}</th>' for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{esc(str(row[h]))}</td>" for h in headers) + "</tr>"
        for row in spec["rows"]
    )
    attrs = {"data-document-id": spec.get("document_id"), "data-source-sha256": spec.get("source_sha256"),
             "data-page": spec.get("page"), "data-box-pt": json.dumps(spec["box_pt"]) if spec.get("box_pt") else None}
    attr_text = "".join(f' {k}="{esc(str(v))}"' for k, v in attrs.items() if v is not None)
    title = esc(spec.get("document_id") or "Table")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
            f"<style>{CSS}</style></head><body>"
            f"<table{attr_text}><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></body></html>\n")


def screenshot(html_path: Path, png_path: Path) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1100, "height": 400}, device_scale_factor=2)
        page.goto(html_path.resolve().as_uri())
        page.locator("table").screenshot(path=str(png_path))
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", nargs="?", type=Path, default=DEFAULT_SPEC)
    parser.add_argument("-o", "--output", type=Path, help="default: next to the spec, .html")
    parser.add_argument("--png", action="store_true", help="also write a Playwright screenshot")
    args = parser.parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    output = args.output or args.spec.with_suffix(".html")
    output.write_text(render(spec), encoding="utf-8")
    print(output)
    if args.png:
        png = output.with_suffix(".png")
        screenshot(output, png)
        print(png)
    return 0


if __name__ == "__main__":
    sys.exit(main())
