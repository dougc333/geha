"""LLM-assisted, review-gated figure reconstruction and deterministic specs."""
from __future__ import annotations

import base64
from hashlib import sha256
import html as html_module
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Callable

from bs4 import BeautifulSoup
from openai import OpenAI
from PIL import Image, ImageChops, ImageStat
import pymupdf as fitz

from common import read_json, write_json
from table_checks import header_rows, main_table, table_grid

MODES = {"visual", "text"}
MAX_ITERATIONS = 4
FIREWORKS_BASE_URL = os.environ.get("FIREWORKS_BASE_URL", "https://api.fireworks.ai/inference/v1")
DEFAULT_MODEL = (os.environ.get("FIREWORKS_FIGURE_MODEL")
                 or os.environ.get("FIREWORKS_MODEL")
                 or "accounts/fireworks/models/deepseek-v4p1-flash")


def digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def image_url(path: Path) -> str:
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"


def clean_html(value: str) -> str:
    value = value.strip()
    match = re.search(r"```(?:html)?\s*(.*?)```", value, flags=re.S | re.I)
    if match:
        value = match.group(1).strip()
    if "<html" not in value.lower() and "<!doctype" not in value.lower():
        value = "<!doctype html><html><head><meta charset='utf-8'></head><body>" + value + "</body></html>"
    return value


def fireworks_call(system: str, content: list[dict], *, model: str = DEFAULT_MODEL,
                   schema: dict | None = None) -> str:
    """One metered Fireworks vision request. Injectable so tests never call a model."""
    key = os.environ.get("FIREWORKS_API_KEY", "").strip()
    if not key:
        raise ValueError("Set FIREWORKS_API_KEY before reconstructing figures")
    kwargs = {}
    if schema:
        system += (" Return only a JSON object matching this schema; do not use Markdown fences:\n"
                   + json.dumps(schema, ensure_ascii=False))
        kwargs["response_format"] = {"type": "json_object"}
    response = OpenAI(api_key=key, base_url=FIREWORKS_BASE_URL.rstrip("/")).chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": content}],
        temperature=0,
        max_tokens=int(os.environ.get("FIREWORKS_FIGURE_MAX_TOKENS", "6000")),
        extra_body={"thinking": {"type": "disabled"}},
        **kwargs,
    )
    return response.choices[0].message.content or ""


def render_html(html_path: Path, png_path: Path, width: int, height: int,
                device_scale_factor: int = 2) -> None:
    """Render local standalone HTML with Chromium at high pixel density."""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        context = browser.new_context(
            viewport={"width": max(480, width), "height": max(360, height)},
            device_scale_factor=device_scale_factor,
            java_script_enabled=False,
        )
        context.route(re.compile(r"^https?://"), lambda route: route.abort())
        page = context.new_page()
        page.goto(html_path.resolve().as_uri(), wait_until="networkidle")
        page.screenshot(path=str(png_path), full_page=True)


def visual_similarity(first_path: Path, second_path: Path) -> float:
    with Image.open(first_path) as first, Image.open(second_path) as second:
        first = first.convert("RGB").resize((640, 480))
        second = second.convert("RGB").resize(first.size)
    difference = ImageChops.difference(first, second)
    mean = sum(ImageStat.Stat(difference).mean) / (3 * 255)
    return max(0.0, 1.0 - mean)


def visible_text(markup: str) -> str:
    soup = BeautifulSoup(markup, "html.parser")
    return " ".join(soup.get_text(" ", strip=True).split())


def html_to_markdown(markup: str) -> str:
    soup = BeautifulSoup(markup, "html.parser")
    rows = []
    for heading in soup.find_all(re.compile(r"^h[1-6]$")):
        rows.append("#" * int(heading.name[1]) + " " + heading.get_text(" ", strip=True))
    table = main_table(soup)
    grid = table_grid(table) if table else []
    if grid:
        # Markdown has one header row and no merged cells, so each column gets its full name:
        # "Less than 12 Months" over "Fair Value" becomes "Less than 12 Months Fair Value".
        count = header_rows(table, grid)
        header = [" ".join(dict.fromkeys(text for text, _ in column if text)) for column in zip(*grid[:count])]
        matrix = [header, ["---"] * len(header), *([text if start else "" for text, start in row] for row in grid[count:])]
        rows.append("\n".join("| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |" for row in matrix))
    if not rows:
        rows.append(visible_text(markup))
    return "\n\n".join(filter(None, rows)).strip() + "\n"


TABLE_RULES = ("This region is a printed table. Write only the words and numbers printed in it, each in its own column, "
               "with merged header cells where the print has them. Add no caption, note, summary or description. ")


def initial_prompt(source: Path, native_text: str, table: bool = False) -> list[dict]:
    if table:
        return [
            {"type": "text", "text": (
                "Create a standalone semantic HTML reconstruction of this table. " + TABLE_RULES + "Use HTML/CSS. Do not embed "
                "the source image, scripts, or external resources. Return HTML only. Native PDF text evidence follows:\n" + native_text)},
            {"type": "image_url", "image_url": {"url": image_url(source), "detail": "high"}},
        ]
    return [
        {"type": "text", "text": (
            "Create a standalone semantic HTML reconstruction of this figure. Preserve every visible "
            "title, label, legend, numeric value, axis, relationship, and annotation. Use HTML/CSS and "
            "inline SVG; also include an accessible data table. Do not embed the source image, scripts, "
            "or external resources. Return HTML only. Native PDF text evidence follows:\n" + native_text)},
        {"type": "image_url", "image_url": {"url": image_url(source), "detail": "high"}},
    ]


def review_prompt(source: Path, rendered: Path, candidate: str, native_text: str,
                  mode: str) -> tuple[str, list[dict]]:
    if mode == "text":
        criterion = ("Judge literal text equivalence only: titles, labels, legend text, numbers, units, "
                     "signs, ordering, and accessible table values. Ignore cosmetic layout differences.")
    else:
        criterion = ("Judge visual and semantic equivalence: layout, chart geometry, relative positions, "
                     "colors, labels, values, axes, legends, and accessible table content.")
    system = ("You are a strict figure reconstruction verifier. " + criterion +
              " Return every independent mismatch as one issue. A match has error_count 0.")
    content = [
        {"type": "text", "text": "SOURCE FIGURE. Native text evidence:\n" + native_text},
        {"type": "image_url", "image_url": {"url": image_url(source), "detail": "high"}},
        {"type": "text", "text": "RENDERED HTML CANDIDATE:"},
        {"type": "image_url", "image_url": {"url": image_url(rendered), "detail": "high"}},
        {"type": "text", "text": "Candidate HTML:\n" + candidate},
    ]
    return system, content


REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["match", "mismatch"]},
        "error_count": {"type": "integer", "minimum": 0},
        "issues": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
    "required": ["verdict", "error_count", "issues", "summary"],
    "additionalProperties": False,
}


def correction_prompt(source: Path, rendered: Path, candidate: str, review: dict,
                      native_text: str, mode: str, table: bool = False) -> list[dict]:
    return [
        {"type": "text", "text": (
            f"Correct this standalone HTML so it reaches zero {mode}-equivalence errors. "
            + (TABLE_RULES if table else "") + "Preserve correct content, fix every listed issue, use no scripts/external resources/source "
            "image, and return HTML only. Native text evidence:\n" + native_text +
            "\nVERIFIER ISSUES:\n" + json.dumps(review, ensure_ascii=False) +
            "\nCURRENT HTML:\n" + candidate)},
        {"type": "image_url", "image_url": {"url": image_url(source), "detail": "high"}},
        {"type": "image_url", "image_url": {"url": image_url(rendered), "detail": "high"}},
    ]


def check_errors(item: dict) -> int:
    return sum(len(result["issues"]) for result in item.get("checks", []))


def run_figure_reconstruction(page_pdf: Path, bounds: fitz.Rect, out: Path, mode: str,
                              record: Callable[[str], None], *, model: str = DEFAULT_MODEL,
                              call_model: Callable = fireworks_call,
                              renderer: Callable = render_html,
                              artifact_mode: str | None = None,
                              check: Callable[[str], list[dict]] | None = None) -> dict:
    """``check`` compares a table's HTML with the PDF in code. What it finds counts as an error, whatever the model says."""
    if mode not in MODES:
        raise ValueError("Figure verification mode must be visual or text")
    out.mkdir(parents=True, exist_ok=True)
    source = out / "source.png"
    with fitz.open(page_pdf) as pdf:
        page = pdf[0]
        page.get_pixmap(clip=bounds, matrix=fitz.Matrix(3, 3), alpha=False).save(source)
        native_text = page.get_text(clip=bounds, sort=True).strip()
    with Image.open(source) as image:
        render_width = max(640, image.width // 2)
        render_height = max(480, image.height // 2)

    record(f"Creating initial semantic HTML with Fireworks ({model})")
    candidate = clean_html(call_model(
        "You reconstruct document figures as accessible standalone HTML.",
        initial_prompt(source, native_text, check is not None), model=model,
    ))
    history = []
    iteration_prefix = f"iteration-{artifact_mode}-" if artifact_mode else "iteration-"
    final_prefix = f"figure-{artifact_mode}" if artifact_mode else "figure"
    for iteration in range(1, MAX_ITERATIONS + 1):
        html_path = out / f"{iteration_prefix}{iteration:02}.html"
        png_path = out / f"{iteration_prefix}{iteration:02}.png"
        html_path.write_text(candidate, encoding="utf-8")
        record(f"{mode.title()} loop {iteration}/{MAX_ITERATIONS}: rendering high-resolution PNG")
        renderer(html_path, png_path, render_width, render_height)
        record(f"{mode.title()} loop {iteration}/{MAX_ITERATIONS}: checking equivalence with Fireworks")
        system, content = review_prompt(source, png_path, candidate, native_text, mode)
        review = json.loads(call_model(system, content, model=model, schema=REVIEW_SCHEMA))
        issues = list(review.get("issues") or [])
        error_count = max(int(review.get("error_count", len(issues))), len(issues))
        passed = review.get("verdict") == "match" and error_count == 0
        checks = check(candidate) if check else []
        found = [f"{item['name']} check: {issue}" for item in checks for issue in item["issues"]]
        if check:
            record(f"{mode.title()} loop {iteration}/{MAX_ITERATIONS}: comparing words, numbers and columns with the PDF in code: "
                   + (f"{len(found)} issue(s)" if found else "all match"))
        issues += found
        error_count += len(found)
        passed = passed and not found
        review = {**review, "issues": issues, "error_count": error_count}
        history.append({
            "iteration": iteration, "error_count": error_count, "errors": issues,
            "summary": review.get("summary", ""), "passed": passed,
            "visual_similarity": round(visual_similarity(source, png_path), 4),
            "html": html_path.name, "png": png_path.name,
            **({"checks": checks} if check else {}),
        })
        if passed:
            record(f"{mode.title()} loop passed with zero errors at {iteration}/{MAX_ITERATIONS}; exiting early")
            break
        if iteration < MAX_ITERATIONS:
            record(f"{mode.title()} loop {iteration}/{MAX_ITERATIONS}: correcting {error_count} issue(s) with Fireworks")
            candidate = clean_html(call_model(
                "You correct semantic HTML reconstructions of document figures.",
                correction_prompt(source, png_path, candidate, review, native_text, mode, check is not None), model=model,
            ))

    # What the code finds decides first. The model's own review only settles ties.
    best = min(history, key=lambda item: (check_errors(item), item["error_count"], -item["visual_similarity"], item["iteration"]))
    shutil.copyfile(out / best["html"], out / f"{final_prefix}.html")
    shutil.copyfile(out / best["png"], out / f"{final_prefix}.png")
    (out / f"{final_prefix}.md").write_text(
        html_to_markdown((out / f"{final_prefix}.html").read_text(encoding="utf-8")), encoding="utf-8")
    return {
        "status": "passed" if best["passed"] else "needs-review",
        "content_type": "figure", "verification_mode": mode, "model": model,
        "provider": "fireworks",
        "max_iterations": MAX_ITERATIONS, "selected_iteration": best["iteration"],
        "error_count": best["error_count"], "iterations": history, "rows": 0,
        **({"checks": best["checks"]} if check else {}),
        "source_scale": 3, "browser_scale": 2,
        "reconstruction_approval": {"approved": False},
        "spec_approval": {"approved": False},
    }


def run_figure_pair(page_pdf: Path, bounds: fitz.Rect, out: Path,
                    record: Callable[[str], None], *, model: str = DEFAULT_MODEL,
                    call_model: Callable = fireworks_call,
                    renderer: Callable = render_html,
                    check: Callable[[str], list[dict]] | None = None) -> dict:
    """Create independently verified visual- and text-equivalent reconstructions."""
    modes = {}
    for mode in ("visual", "text"):
        record(f"Starting {mode}-equivalence reconstruction")
        modes[mode] = run_figure_reconstruction(
            page_pdf, bounds, out, mode, record, model=model,
            call_model=call_model, renderer=renderer, artifact_mode=mode, check=check,
        )
    # The main result is the visual one. For a table it is the text one if that has fewer errors against the PDF.
    main = min(modes, key=lambda mode: check_errors(modes[mode]))
    for suffix in ("html", "png", "md"):
        shutil.copyfile(out / f"figure-{main}.{suffix}", out / f"figure.{suffix}")
    passed = all(result["status"] == "passed" and result["error_count"] == 0
                 for result in modes.values())
    return {
        "status": "passed" if passed else "needs-review",
        "content_type": "figure", "verification_mode": "both", "model": model,
        "provider": "fireworks",
        "max_iterations": MAX_ITERATIONS,
        "error_count": sum(result["error_count"] for result in modes.values()),
        "iterations": [{**item, "mode": mode}
                       for mode, result in modes.items() for item in result["iterations"]],
        "mode_results": modes, "main_mode": main, "rows": 0, "source_scale": 3, "browser_scale": 2,
        "reconstruction_approval": {"approved": False},
        "spec_approval": {"approved": False},
    }


def create_spec(out: Path, document: str, page: int, box: dict, report: dict) -> None:
    markups = {mode: (out / f"figure-{mode}.html").read_text(encoding="utf-8")
               for mode in ("visual", "text")}
    soup = BeautifulSoup(markups["visual"], "html.parser")
    title_node = soup.find(["h1", "h2", "figcaption", "title"])
    title = title_node.get_text(" ", strip=True) if title_node else f"Figure on page {page}"
    texts = [text for text in (node.get_text(" ", strip=True) for node in soup.find_all(["text", "th", "td", "figcaption"])) if text]
    spec = {
        "schema_version": 1, "document_id": document, "page": page,
        "author": report.get("model", DEFAULT_MODEL),
        "verification_mode": "both",
        "figures": [{
            "id": box["id"], "label": box["id"], "title": title, "question": "",
            "box_pt": box["bbox"],
            "value_evidence": "llm_verified_visual_and_text",
            "raster_texts": list(dict.fromkeys(texts)),
            "chart": {"type": "semantic_html", "mode": "approved_reconstruction", "series": [], "categories": []},
            "reconstructions": {
                mode: {"format": "standalone_html", "html": markup,
                       "html_sha256": sha256(markup.encode()).hexdigest()}
                for mode, markup in markups.items()
            },
        }],
    }
    write_json(out / "figure-spec.json", spec)
    script = '''#!/usr/bin/env python3
"""Recreate approved figure HTML from a versioned figure specification."""
import json
from pathlib import Path
import sys

spec_path = Path(sys.argv[1])
output_path = Path(sys.argv[2])
mode = sys.argv[3]
if mode not in ("visual", "text"):
    raise SystemExit("mode must be visual or text")
spec = json.loads(spec_path.read_text(encoding="utf-8"))
output_path.write_text(spec["figures"][0]["reconstructions"][mode]["html"], encoding="utf-8")
'''
    script_path = out / "recreate_figure.py"
    script_path.write_text(script, encoding="utf-8")
    mode_results = {}
    for mode in ("visual", "text"):
        spec_html = out / f"spec-{mode}.html"
        spec_png = out / f"spec-{mode}.png"
        with Image.open(out / f"figure-{mode}.png") as rendered:
            width, height = max(480, rendered.width // 2), max(360, rendered.height // 2)
        iterations = []
        for iteration in range(1, MAX_ITERATIONS + 1):
            subprocess.run([sys.executable, str(script_path), str(out / "figure-spec.json"),
                            str(spec_html), mode], check=True)
            render_html(spec_html, spec_png, width, height)
            html_equal = spec_html.read_bytes() == (out / f"figure-{mode}.html").read_bytes()
            score = visual_similarity(out / f"figure-{mode}.png", spec_png)
            passed = html_equal and score >= .999
            iterations.append({"iteration": iteration, "html_exact": html_equal,
                               "visual_similarity": round(score, 6),
                               "error_count": 0 if passed else 1})
            if passed:
                break
        mode_results[mode] = {"status": "passed" if passed else "needs-review",
                              "error_count": 0 if passed else 1, "iterations": iterations}
    passed = all(item["status"] == "passed" for item in mode_results.values())
    write_json(out / "spec-verification.json", {
        "status": "passed" if passed else "needs-review",
        "error_count": 0 if passed else 1,
        "modes": mode_results,
        "max_iterations": MAX_ITERATIONS,
        "uses_llm": False,
    })


def approve_reconstruction(out: Path, document: str, page: int, box: dict, approved: bool) -> dict:
    report_path = out / "verification.json"
    report = read_json(report_path)
    if approved and (report.get("status") != "passed" or report.get("error_count") != 0):
        raise ValueError("Figure reconstruction must reach zero errors before approval")
    if approved and (report.get("verification_mode") != "both" or
                     any(not (out / f"figure-{mode}.html").is_file() for mode in ("visual", "text"))):
        raise ValueError("Re-extract this figure to create both visual and text reconstructions")
    decision = {"approved": approved,
                "html_sha256": ({mode: digest(out / f"figure-{mode}.html")
                                 for mode in ("visual", "text")} if approved else None)}
    write_json(out / "reconstruction-approval.json", decision)
    report["reconstruction_approval"] = decision
    if approved:
        create_spec(out, document, page, box, report)
        report["spec_verification"] = read_json(out / "spec-verification.json")
    write_json(report_path, report)
    return report


def approve_spec(out: Path, approved: bool) -> dict:
    report_path = out / "verification.json"
    report = read_json(report_path)
    if not report.get("reconstruction_approval", {}).get("approved"):
        raise ValueError("Approve the zero-error reconstruction before approving its spec")
    verification = read_json(out / "spec-verification.json")
    if approved and verification.get("status") != "passed":
        raise ValueError("The deterministic spec must reproduce the approved figure before approval")
    decision = {"approved": approved}
    if approved:
        decision.update({"spec_sha256": digest(out / "figure-spec.json"),
                         "code_sha256": digest(out / "recreate_figure.py")})
    write_json(out / "spec-approval.json", decision)
    report["spec_approval"] = decision
    write_json(report_path, report)
    return report
