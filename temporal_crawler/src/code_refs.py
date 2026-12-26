"""Say which function made or checked a result, and whether its file has changed since."""
from __future__ import annotations

import ast
from hashlib import sha256
from pathlib import Path

SRC = Path(__file__).resolve().parent
# The files a result can point to. The review page can open these and no others.
FILES = ("aligned_tables.py", "documents.py", "figure_reconstruction.py", "table_checks.py", "table_specs.py", "compare_parsers/pymupdf.py")


def digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()


# Read once, when the worker starts: this is the code it runs, even if a file is edited later.
LOADED = {name: (SRC / name).read_text(encoding="utf-8") for name in FILES}


def find(text: str, function: str) -> tuple[int, int] | None:
    """The first and last line of a function, such as "check_words" or "AlignedTable.html"."""
    body, node = ast.parse(text).body, None
    for part in function.split("."):
        node = next((item for item in body if isinstance(item, (ast.FunctionDef, ast.ClassDef)) and item.name == part), None)
        if node is None:
            return None
        body = node.body
    return node.lineno, node.end_lineno


def reference(function) -> dict:
    name = Path(function.__code__.co_filename).resolve().relative_to(SRC).as_posix()
    lines = find(LOADED[name], function.__qualname__)
    return {"function": function.__qualname__, "file": f"src/{name}", "line": lines[0], "sha256": digest(LOADED[name])}


def mark_current(provenance: dict | None) -> None:
    """Set ``current`` on each reference: false when the file on disk is no longer the code that ran."""
    if not provenance:
        return
    for item in [provenance["read_by"], *(check["checked_by"] for check in provenance["checks"])]:
        if item.get("file"):
            path = SRC / item["file"].removeprefix("src/")
            item["current"] = path.is_file() and digest(path.read_text(encoding="utf-8")) == item["sha256"]


def read_code(file: str, function: str) -> dict:
    name = file.removeprefix("src/")
    if name not in FILES:
        raise KeyError(file)
    text = (SRC / name).read_text(encoding="utf-8")
    lines = find(text, function)
    return {"file": file, "function": function, "text": text, "sha256": digest(text),
            "line": lines[0] if lines else None, "end_line": lines[1] if lines else None}
