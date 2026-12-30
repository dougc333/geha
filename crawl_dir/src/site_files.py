"""Make the page images and PDFs for the app's read-only copy, from the PDFs in ``raw/``.

    python crawl_dir/src/site_files.py SITE/saved     # needs pymupdf and pillow

``SITE/saved/sources.json`` (from ``export_site``) lists the files to use. It names public documents only.
"""

from __future__ import annotations

import json
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pymupdf
from PIL import Image

RAW = Path(__file__).resolve().parents[1] / "raw"
DPI, QUALITY = 110, 55  # the app's own page images are 110 dpi too


def render(job: tuple[str, Path]) -> int:
    name, saved = job
    folder = saved / "page" / name.removesuffix(".pdf")
    folder.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(RAW / name) as pdf:
        for number, page in enumerate(pdf, start=1):
            pixels = page.get_pixmap(dpi=DPI, alpha=False)
            Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples).save(folder / f"{number}.webp", quality=QUALITY)
        return len(pdf)


def main() -> None:
    saved = Path(sys.argv[1]).resolve()
    sources = json.loads((saved / "sources.json").read_text(encoding="utf-8"))
    shown = sorted({name for kind in ("runs", "harness", "guides") for name in sources[kind].values()})
    with ProcessPoolExecutor() as pool:
        pages = sum(pool.map(render, [(name, saved) for name in shown]))
    linked = sorted({name for kind in ("approved", "pdfs") for name in sources[kind].values()})
    for name in linked:
        target = saved / "pdf" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(RAW / name, target)
    print(f"{pages} page images from {len(shown)} PDFs, {len(linked)} PDFs copied")


if __name__ == "__main__":
    main()
