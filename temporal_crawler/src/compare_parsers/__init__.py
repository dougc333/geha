"""Normalized table/figure detector adapters used by the comparison UI."""

from importlib import import_module


PARSERS = {
    "docling": {"label": "Docling", "color": "#ff8a65"},
    "pymupdf": {"label": "PyMuPDF", "color": "#66bb6a"},
    "unstructured": {"label": "Unstructured", "color": "#42a5f5"},
    "llamaparse": {"label": "LlamaParse", "color": "#ec407a"},
    "liteparse": {"label": "LiteParse", "color": "#ab47bc"},
    "ae": {"label": "LandingAI ADE", "color": "#ffca28"},
}


def adapter(name: str):
    if name not in PARSERS:
        raise ValueError(f"Unknown comparison parser: {name}")
    return import_module(f"compare_parsers.{name}")

