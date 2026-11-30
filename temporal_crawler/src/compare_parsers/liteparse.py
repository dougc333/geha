"""LiteParse local SDK adapter for table and figure layout blocks."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pymupdf

from compare_parsers.common import ParserUnavailable


def availability() -> tuple[bool, str]:
    executable = shutil.which("lit")
    return (True, f"LiteParse SDK found via {executable}") if executable else (
        False, "Install @llamaindex/liteparse so the `lit` CLI is on PATH")


def _bbox(value):
    if isinstance(value, list) and len(value) == 4:
        return [float(number) for number in value]
    if not isinstance(value, dict):
        return None
    if all(key in value for key in ("x", "y", "w", "h")):
        return [float(value["x"]), float(value["y"]),
                float(value["x"]) + float(value["w"]), float(value["y"]) + float(value["h"])]
    if all(key in value for key in ("x", "y", "width", "height")):
        return [float(value["x"]), float(value["y"]),
                float(value["x"]) + float(value["width"]),
                float(value["y"]) + float(value["height"])]
    if all(key in value for key in ("left", "top", "right", "bottom")):
        return [float(value[key]) for key in ("left", "top", "right", "bottom")]
    return None


def detect(source: Path, output: Path) -> tuple[list[dict], dict]:
    executable = shutil.which("lit")
    if not executable:
        raise ParserUnavailable("Install @llamaindex/liteparse so the `lit` CLI is on PATH")
    output.mkdir(parents=True, exist_ok=True)
    raw = output / "raw-liteparse.json"
    sdk_module = Path(executable).resolve().with_name("lib.js")
    runner = Path(__file__).with_name("liteparse_runner.mjs")
    model = Path.home() / ".cache" / "liteparse" / "models" / "ocria-nano" / "tablenet.bin"
    command = ["node", str(runner), str(sdk_module), str(source), str(raw)]
    if model.exists():
        command.append(str(model))
    subprocess.run(command, check=True, timeout=1800)
    data = json.loads(raw.read_text(encoding="utf-8"))
    with pymupdf.open(source) as pdf:
        pages = {number: {"page": number, "width": float(page.rect.width),
                          "height": float(page.rect.height), "boxes": []}
                 for number, page in enumerate(pdf, 1)}
    for page_index, item in enumerate(data.get("pages", []), 1):
        page = int(item.get("pageNum", item.get("page_number", item.get("page", page_index))))
        if page not in pages:
            continue
        for index, block in enumerate(item.get("blocks", []), 1):
            value = str(block.get("type", block.get("kind", block.get("label", "")))).lower()
            kind = "table" if "table" in value or value == "grid_fallback" else (
                "figure" if "figure" in value or value in {"image", "picture"} else None)
            box = _bbox(block.get("bbox", block.get("box", block.get("bounds"))))
            if kind and box:
                pages[page]["boxes"].append({"id": f"p{page:04}-{kind}-{index:03}",
                                               "kind": kind, "bbox": box,
                                               "evidence": f"LiteParse {value} block"})
    return list(pages.values()), {"message": "LiteParse SDK classified block detection completed",
                                  "raw_artifact": raw.name}

