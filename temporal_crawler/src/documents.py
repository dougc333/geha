"""Detect editable PDF regions and extract only reviewed boxes."""
from __future__ import annotations

from collections import Counter
from statistics import median
import html
import re
import time

from PIL import Image, ImageChops, ImageFilter, ImageStat
import pymupdf as fitz
from temporalio import activity
from temporalio.exceptions import ApplicationError

from aligned_tables import bullet_list_from_alignment, table_from_alignment
from approval_gate import file_digest
from code_refs import reference
from common import extraction_dir, OUTPUT, doc_dir, local_cache, page_dir, read_json, source_pdf, write_json
from compare_parsers.pymupdf import coordinates, figure_boxes, overlap, rect, tables_on
from table_checks import check_columns, check_table, check_words, read_source
from table_specs import failed as spec_failed, saved as saved_specs, table_markup


@activity.defn
def detect_document(document: str, pass_name: str) -> dict:
    if pass_name not in {"serial", "parallel", "standard"}:
        raise ValueError("Unknown extraction benchmark pass")
    folder = (doc_dir(document) if pass_name != "serial" else OUTPUT / "serial" / document)
    source = source_pdf(document)
    start = time.perf_counter()
    totals = Counter()
    with fitz.open(source) as pdf:
        for n, page in enumerate(pdf, 1):
            target = folder / "pages" / f"page-{n:04}"
            target.mkdir(parents=True, exist_ok=True)
            text = page.get_text(sort=True).strip()
            found = tables_on(page)
            tables = [(bounds, method) for bounds, _, method, _ in found]
            figures = figure_boxes(page, [bounds for bounds, _ in tables])
            boxes = []
            for kind, group in (("table", tables), ("figure", figures)):
                for bounds, evidence in group:
                    boxes.append({"id": f"{kind}-{len(boxes)+1:02}", "kind": kind,
                                  "bbox": coordinates(bounds), "evidence": evidence})
            totals.update(box["kind"] for box in boxes)
            with fitz.open() as single:
                single.insert_pdf(pdf, from_page=n-1, to_page=n-1)
                single.save(target / "source.pdf")
            page.get_pixmap(matrix=fitz.Matrix(1.45, 1.45), alpha=False).save(target / "source.png")
            (target / "text.txt").write_text(text + "\n", encoding="utf-8")
            write_json(target / "detected.json", {"document": document, "page": n,
                       "width": page.rect.width, "height": page.rect.height, "boxes": boxes})
        count = len(pdf)
    report = {"document": document, "pages": count, "tables": totals["table"],
              "figures": totals["figure"], "dataset": "fixture" if source.parent.name == "fixtures" else "sec", "seconds": round(time.perf_counter() - start, 5)}
    write_json(folder / "detection.json", report)
    return report


def printed_matrix(page, bounds, numeric):
    """Read an aligned data table printed inside an approved chart region."""
    bands = []
    whole_words = page.get_text("words")
    clipped = [item for item in whole_words if not bounds.contains(rect(item[:4]))
               and (bounds & rect(item[:4])).get_area() > 0]
    words = sorted(page.get_text("words", clip=bounds), key=lambda item: (item[3], item[0]))
    for word in words:
        if bands and abs(word[3] - bands[-1][0][3]) <= 3:
            bands[-1].append(word)
        else:
            bands.append([word])
    for i, band in enumerate(bands):
        headers = sorted(band, key=lambda item: item[0])
        if len(headers) < 2 or not all(re.fullmatch(r"(?:[1-9]|1[0-2])/\d{2,4}|(?:19|20)\d{2}", item[4]) for item in headers):
            continue
        columns = [item[2] for item in headers]
        rows = []
        previous_y = headers[0][3]
        for data in bands[i+1:]:
            if data[0][3] - previous_y > 26:
                break
            data = sorted(data, key=lambda item: item[0])
            values = data[-len(headers):]
            labels = data[:-len(headers)]
            if (not labels or not re.search(r"[A-Za-z]", " ".join(item[4] for item in labels))
                or any(abs(item[3] - data[0][3]) <= 3 for item in clipped)
                or not all(numeric.fullmatch(item[4]) for item in values)
                or any(abs(expected - item[2]) > 12 for expected, item in zip(columns, values))):
                break
            rows.append([" ".join(item[4] for item in labels), *[item[4] for item in values]])
            previous_y = data[0][3]
        if len(rows) >= 2:
            return [["Series", *[item[4] for item in headers]], *rows]
    return []


def figure_data(page, bounds):
    numeric = re.compile(r"^[($+−-]?[\d][\d,.]*(?:%|x|[kKmMbB])?\)?$")
    printed = printed_matrix(page, bounds, numeric)
    if printed:
        return printed
    lines = []
    for block in page.get_text("dict", clip=bounds)["blocks"]:
        for line in block.get("lines", []):
            text = " ".join(s["text"].strip() for s in line["spans"]).strip()
            if text:
                lines.append((rect(line["bbox"]), text))
    rows = []
    for band, text in lines:
        match = re.fullmatch(r"(.+?)\s*[:–—]\s*([$+−-]?\d[\d,.]*(?:%|x|[kKmMbB])?)", text)
        if match:
            rows.append([*match.groups()])
            continue
        if not numeric.fullmatch(text):
            continue
        peers = [(band.x0 - label.x1, name) for label, name in lines
                 if label.x1 <= band.x0 and 0 < band.x0 - label.x1 <= 90
                 and abs((label.y0 + label.y1) - (band.y0 + band.y1)) <= 10
                 and re.search(r"[A-Za-z]", name)]
        if peers:
            rows.append([min(peers)[1], text])
    unique = list(dict.fromkeys(tuple(row) for row in rows))
    return [["Label", "Printed value"], *unique] if len(unique) >= 2 else []


def markdown_table(rows):
    width = max(map(len, rows))
    escaped = [[html.escape(cell).replace("|", "\\|").replace("\n", "<br>") for cell in row]
               for row in rows]
    return "\n".join("| " + " | ".join([*row, *([""] * (width-len(row)))]) + " |"
                     for row in [escaped[0], ["---"] * width, *escaped[1:]]) + "\n"


def table_html(rows, iteration, geometry=None):
    rules = ("#cbd5e1", "#64748b", "#334155")
    padding = (4, 6, 6)[iteration-1]
    colgroup = ""
    row_heights = []
    font_size = 14
    if geometry:
        widths, row_heights, font_size = geometry
        colgroup = "<colgroup>" + "".join(f'<col style="width:{width:.3f}%">' for width in widths) + "</colgroup>"
    body = []
    for i, row in enumerate(rows):
        columns = "".join(f"<td>{html.escape(cell).replace(chr(10), '<br>')}</td>" for cell in row)
        height = f' style="height:{row_heights[i]:.2f}px"' if row_heights and iteration > 1 else ""
        body.append(f"<tr{height}>{columns}</tr>")
    layout = "fixed" if colgroup and iteration > 1 else "auto"
    alignment = "middle" if iteration > 1 else "top"
    return ("<!doctype html><meta charset='utf-8'><style>"
            f"body{{margin:0;background:#fff;color:#151515;font:{font_size:.2f}px Arial}}"
            f"table{{border-collapse:collapse;table-layout:{layout};width:100%}}"
            f"td{{border:1px solid {rules[iteration-1]};padding:{padding}px;vertical-align:{alignment};overflow-wrap:anywhere}}"
            f"tr:first-child td{{font-weight:{'normal' if geometry else 'bold'}}}</style>"
            "<table>" + colgroup + "<tbody>" + "".join(body) + "</tbody></table>")


def table_geometry(table, text):
    bounds, rows, _, cells = table
    x_edges = sorted({round(cell[edge], 1) for cell in cells if cell for edge in (0, 2)})
    y_edges = sorted({round(cell[edge], 1) for cell in cells if cell for edge in (1, 3)})
    if len(x_edges) != len(rows[0]) + 1 or len(y_edges) != len(rows) + 1:
        return None
    widths = [100 * (right-left) / bounds.width for left, right in zip(x_edges, x_edges[1:])]
    heights = [1.45 * (bottom-top) for top, bottom in zip(y_edges, y_edges[1:])]
    sizes = [span["size"] for block in text["blocks"] for line in block.get("lines", [])
             for span in line["spans"] if span["text"].strip()]
    return widths, heights, min(21, max(9, 1.45 * median(sizes))) if sizes else 14


def tokens(text):
    return Counter(re.findall(r"[\w.%]+", text.casefold()))


def similarity(source, rendered):
    with Image.open(source) as original, Image.open(rendered) as candidate:
        first = original.convert("L").resize((160, 120))
        second = candidate.convert("L").resize(first.size)
    # Compare positions of visible ink, discounting the large white background.
    mask_a = first.point(lambda x: 255 if x < 210 else 0)
    mask_b = second.point(lambda x: 255 if x < 210 else 0)
    a_ink, b_ink = ImageStat.Stat(mask_a).sum[0], ImageStat.Stat(mask_b).sum[0]
    if not a_ink or not b_ink:
        return 0
    # A one-pixel tolerance compensates for normalized rasterization and antialiasing.
    hits_a = ImageStat.Stat(ImageChops.darker(mask_a, mask_b.filter(ImageFilter.MaxFilter(3)))).sum[0]
    hits_b = ImageStat.Stat(ImageChops.darker(mask_b, mask_a.filter(ImageFilter.MaxFilter(3)))).sum[0]
    return min(hits_a/a_ink, hits_b/b_ink)


def llm_provenance(report: dict) -> dict:
    """Which model wrote the HTML, and what the code found when it compared a table with the PDF."""
    from figure_reconstruction import run_figure_reconstruction
    checks = report["mode_results"][report["main_mode"]].get("checks", [])
    checkers = {"Words and numbers": check_words, "Columns": check_columns}
    return {"read_by": {"kind": "llm", "model": report["model"], **reference(run_figure_reconstruction)},
            "checks": [{**item, "checked_by": reference(checkers[item["name"]])} for item in checks]}


def docling_spec(document: str, number: int, bounds) -> dict | None:
    """The saved Docling spec of the one table in this box, unless the PDF has changed since it was made."""
    inside = [spec for spec in saved_specs(document, number)
              if (rect(spec["bbox"]) & bounds).get_area() >= .8 * rect(spec["bbox"]).get_area()]
    if len(inside) != 1 or inside[0]["source"]["sha256"] != file_digest(source_pdf(document)):
        return None
    return inside[0]


def extract_from_spec(spec: dict, page_pdf, out, record) -> dict:
    """Write a table's files from its spec. No model is called."""
    from figure_reconstruction import html_to_markdown, render_html
    record(f"Using the Docling spec {spec['id']}, which matches the PDF. No LLM call")
    table = table_markup(spec)
    (out / "table.html").write_text(
        "<!doctype html><meta charset='utf-8'><style>body{margin:0;background:#fff;color:#151515;font:12px/1.2 Arial}"
        "table{border-collapse:collapse;width:100%}th,td{border:1px solid #cbd5e1;padding:2px 5px;text-align:left;vertical-align:top}"
        "th{background:#eef2f6}</style>" + table, encoding="utf-8")
    (out / "table.md").write_text((f"## {spec['title']}\n\n" if spec["title"] else "") + html_to_markdown(table), encoding="utf-8")
    left, top, right, bottom = spec["bbox"]
    with fitz.open(page_pdf) as pdf:
        page = pdf[0]
        page.get_pixmap(clip=rect([left - 2, top - 2, right + 2, bottom + 2]) & page.rect, matrix=fitz.Matrix(1.45, 1.45)).save(out / "source.png")
    record("Creating PNG")
    render_html(out / "table.html", out / "table.png", round((right - left) * 1.45), 200, 1)
    checkers = {"Words and numbers": check_words, "Columns": check_columns}
    return {"status": "passed", "iterations": [], "method": "docling-spec", "title": spec["title"], "table_bbox": spec["bbox"],
            "rows": len({cell["row"] for cell in spec["cells"] if not cell["header"]}), "spec": f"specs/{spec['document']}/{spec['id']}.json",
            "provenance": {"read_by": {"kind": "code", **{key: spec["made_by"][key] for key in ("function", "file", "line", "sha256")}},
                           "checks": [{**check, "checked_by": reference(checkers[check["name"]])} for check in spec["checks"]]}}


def reader_provenance(reader, errors: list[str]) -> dict:
    """Which function read the PDF. The loop in extract_region compared its words with the PDF."""
    checked_by = reference(extract_region)
    return {"read_by": {"kind": "code", **reference(reader)}, "checks": [
        {"name": "Words and numbers", "status": "failed" if errors else "passed", "issues": errors,
         "note": "" if errors else "The HTML has the same words and numbers as the PDF text it was read from", "checked_by": checked_by},
        {"name": "Columns", "status": "by-position", "issues": [],
         "note": "Each value was read from its place on the page", "checked_by": reference(reader)},
    ]}


@activity.defn
def extract_region(document: str, number: int, revision: int, box_id: str, attempt: int = 0,
                   verification_mode: str = "both") -> dict:
    local_cache()
    target = page_dir(document, number)
    approval_path = target / "approvals" / f"{revision}.json"
    if not approval_path.is_file():
        raise ApplicationError("Approve the regions first", non_retryable=True)
    approval = read_json(approval_path)
    if approval.get("approved") is not True or approval.get("revision") != revision:
        raise ApplicationError("Invalid approval record", non_retryable=True)
    region = next((item for item in approval["boxes"] if item["id"] == box_id), None)
    if region is None:
        raise ApplicationError("Box is outside the approved revision", non_retryable=True)
    out = extraction_dir(target, revision, attempt) / box_id
    out.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    progress = []

    def record(message):
        progress.append({"message": message, "seconds": round(time.perf_counter() - start, 3)})
        write_json(out / "progress.json", progress)

    record("Reading PDF and extracting table cells" if region["kind"] == "table"
           else "Reading PDF and extracting figure data")
    bounds = rect(region["bbox"])
    if region["kind"] == "figure":
        from figure_reconstruction import run_figure_pair
        try:
            report = run_figure_pair(target / "source.pdf", bounds, out, record)
        except Exception as error:
            record(f"Figure reconstruction failed: {error}")
            raise
        report.update(seconds=round(time.perf_counter() - start, 5),
                      path=str(out.relative_to(OUTPUT)), provenance=llm_provenance(report))
        record("Writing verification.json")
        write_json(out / "verification.json", report)
        record("Saved verification.json")
        return report
    spec = docling_spec(document, number, bounds) if region["kind"] == "table" else None
    if spec and not spec_failed(spec):
        report = extract_from_spec(spec, target / "source.pdf", out, record)
        report.update(seconds=round(time.perf_counter() - start, 5), path=str(out.relative_to(OUTPUT)))
        record("Writing verification.json")
        write_json(out / "verification.json", report)
        record("Saved verification.json")
        return report
    geometry = None
    aligned = None
    bullets = None
    visual_source = out / "source.png"
    with fitz.open(target / "source.pdf") as pdf:
        page = pdf[0]
        page.get_pixmap(clip=bounds, matrix=fitz.Matrix(1.45, 1.45)).save(out / "source.png")
        original = page.get_text(clip=bounds)
        if region["kind"] == "table":
            padded = fitz.Rect(bounds.x0 - 1, bounds.y0 - 1, bounds.x1 + 1, bounds.y1 + 1) & page.rect
            # Where Docling failed, the simple table finder isn't trusted either: the LLM reads it and the same checks run.
            found = [] if spec else tables_on(page, clip=padded)
            selected = max(found, key=lambda table: overlap(table[0], bounds)) if found else None
            rows = selected[1] if selected else []
            if selected:
                geometry = table_geometry(selected, page.get_text("dict", clip=bounds))
            else:
                aligned = table_from_alignment(page, bounds)
                if aligned:
                    rows = aligned.rows
                else:
                    bullets = bullet_list_from_alignment(page, bounds)
                structured = aligned or bullets
                if structured:
                    original = page.get_text(clip=structured.bounds)
                    visual_source = out / ("list-source.png" if bullets else "table-source.png")
                    page.get_pixmap(clip=structured.bounds, matrix=fitz.Matrix(1.45, 1.45)).save(visual_source)
        else:
            rows = figure_data(page, bounds)

    structured = aligned or bullets
    if region["kind"] == "table" and not rows and not structured:
        from figure_reconstruction import run_figure_pair
        record("No deterministic table cells detected; switching to visual + text figure reconstruction")
        with fitz.open(target / "source.pdf") as pdf:
            printed = read_source(pdf[0], bounds)
        try:
            report = run_figure_pair(target / "source.pdf", bounds, out, record, check=lambda markup: check_table(markup, printed))
        except Exception as error:
            record(f"Figure reconstruction fallback failed: {error}")
            raise
        report.update(seconds=round(time.perf_counter() - start, 5),
                      path=str(out.relative_to(OUTPUT)), source_kind="table",
                      method="llm-figure-fallback", provenance=llm_provenance(report))
        record("Writing verification.json")
        write_json(out / "verification.json", report)
        record("Saved verification.json")
        return report
    stem = "list" if bullets else "table"
    preview_selector = "ul" if bullets else "table"
    content_selector = "ul li" if bullets else "table tr th, table tr td"
    if aligned:
        expected_text = aligned.source_text
    elif bullets:
        expected_text = " ".join(bullets.items)
    else:
        expected_text = " ".join(cell for row in rows for cell in row)
    history = []
    if rows or bullets:
        record("Starting the HTML and PNG correction loop")
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright, playwright.chromium.launch() as browser:
            tab = browser.new_page(viewport={"width": max(220, round(bounds.width * 1.45) + 3), "height": 180})
            for i in (1, 2, 3):
                record(f"Creating HTML (pass {i})")
                candidate = out / f"iteration-{i:02}.html"
                candidate.write_text(structured.html(i) if structured else table_html(rows, i, geometry), encoding="utf-8")
                record(f"Creating PNG (pass {i})")
                png = candidate.with_suffix(".png")
                tab.set_content(candidate.read_text(encoding="utf-8"))
                tab.locator(preview_selector).screenshot(path=str(png))
                record(f"Validating text and visual match (pass {i})")
                actual = " ".join(tab.locator(content_selector).all_inner_texts())
                source_tokens = tokens(original)
                rendered_tokens = tokens(actual)
                text_cover = sum((source_tokens & rendered_tokens).values()) / max(1, source_tokens.total())
                visual = similarity(visual_source, png)
                exact = tokens(expected_text) == rendered_tokens
                errors = []
                if not exact:
                    errors.append("Rendered text differs from extraction")
                if text_cover < .88:
                    errors.append("Source text coverage below 88%")
                if visual < .60:
                    errors.append("Ink-mask visual agreement below 60%")
                history.append({"iteration": i, "visual": round(visual, 4),
                                "coverage": round(text_cover, 4), "errors": errors})
                if not errors:
                    record(f"Validation passed (pass {i})")
                    break
                record(f"Validation found {len(errors)} issue(s) (pass {i})")
            record("Saving the selected HTML, PNG, and Markdown")
            best = min(history, key=lambda row: (len(row["errors"]), -row["visual"]))
            candidate = out / f"iteration-{best['iteration']:02}.html"
            (out / f"{stem}.html").write_bytes(candidate.read_bytes())
            if structured:
                tab.set_content(candidate.read_text(encoding="utf-8"))
                tab.locator("main").screenshot(path=str(out / f"{stem}.png"))
            else:
                (out / "table.png").write_bytes(candidate.with_suffix(".png").read_bytes())
        title = f"## {structured.title}\n\n" if structured and structured.title else ""
        markdown = "".join(f"- {item}\n" for item in bullets.items) if bullets else markdown_table(rows)
        if aligned and aligned.footnotes:
            markdown += "\n" + "".join(" ".join(line.text for line in note) + "\n\n" for note in aligned.footnotes)
        (out / f"{stem}.md").write_text(title + markdown, encoding="utf-8")
        status = "passed" if not best["errors"] else "needs-review"
    else:
        status = "needs-transcription" if region["kind"] == "figure" else "no-table-cells"
        record("Figure data needs transcription" if region["kind"] == "figure" else "No table cells detected")
    row_count = len(rows) - 1 - len(aligned.group_rows) if aligned else len(rows)
    report = {"status": status, "iterations": history, "rows": row_count,
              "seconds": round(time.perf_counter() - start, 5),
              "path": str(out.relative_to(OUTPUT))}
    if history:
        reader = aligned.reader if aligned else bullet_list_from_alignment if bullets else tables_on if region["kind"] == "table" else figure_data
        report["provenance"] = reader_provenance(reader, best["errors"])
    if aligned:
        report.update(method="pymupdf-aligned-text", title=aligned.title, table_bbox=coordinates(aligned.bounds))
        if aligned.group_rows:
            report["row_groups"] = len(aligned.group_rows)
    if bullets:
        report.update(method="pymupdf-aligned-bullets", content_type="list", title=bullets.title,
                      item_count=len(bullets.items), list_bbox=coordinates(bullets.bounds))
    record("Writing verification.json")
    write_json(out / "verification.json", report)
    record("Saved verification.json")
    return report
