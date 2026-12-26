"""Tables and footnotes of the GEHA benefits guides, read from the PDF without a language model.

A guide marks a footnote in one of three ways: a small raised number ("$2,500" then a raised 4), the
words "Note 4, Page 8", or hidden screen-reader words ("Superscript 4 refers to footnote 4 on page 8.").
Plain text extraction turns the first into "$2,5004" and mixes the others into the text. This harness
separates each mark from the text it sits on and links it to its note, which can be on the same
page, on the facing page ("*Refer to previous page for disclaimers") or on the page the mark names.

    python guide_harness.py build [WORD ...]   # write specs/<guide>.json, all guides or those whose name has a WORD
    python guide_harness.py check [WORD ...]   # read the PDFs again and compare with the saved specs
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import pymupdf

HERE = Path(__file__).resolve().parent
RAW = HERE.parent / "raw"
SPECS = HERE / "specs"
GUIDES = ("medical/fehb/*-guide.pdf", "medical/pshb/*-guide.pdf", "dental/fedvip/*-guide.pdf")

SMALL = 8.5  # notes are printed at 7 points, body text at 10 or more
RAISED = re.compile(r"\d{1,2}(?:\s*,\s*\d{1,2})*,?")
SYMBOL = re.compile(r"(?<=\S)(\*{1,3}|†|‡)(?=\s|$)")
NAMED = re.compile(r"Note\s+(\d{1,2})\s*,\s*Page\s+(\d{1,3})|Superscripts?\s+(\d{1,2})\s+refers?\s+to\s+(?:footnote\s+)?\d{1,2}\s+on\s+page\s+(?:no\.?\s+)?(\d{1,3})\.?")
LEFT_OVER = re.compile(r"\bNote\s+\d+\s*,|Superscript|refers\s+to\s+footnote", re.I)
NUMBERED = re.compile(r"(\d{1,2}|\*{1,3}|†|‡)(?:\.?\s+|(?=[A-Z]))(?=\S)")
POINTER = re.compile(r"\*?\s*Refer to (next|previous) page", re.I)

Run = dict[str, str]  # {"text": …} or {"mark": "4"} or {"mark": "4", "page": "8"}


# ------------------------------------------------------------------- lines, with the marks taken out


def _named(text: str) -> list[Run]:
    runs, end = [], 0
    for match in NAMED.finditer(text):
        runs += [{"text": text[end:match.start()]}, {"mark": match[1] or match[3], "page": match[2] or match[4]}]
        end = match.end()
    return [run for run in [*runs, {"text": text[end:]}] if run.get("mark") or run["text"]]


def _lines(page: pymupdf.Page) -> list[dict[str, Any]]:
    """The page's lines from top to bottom. Each piece of a line keeps its place, for finding its table cell."""
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            pieces = []
            for span in line["spans"]:
                text = span["text"]
                if not text.strip():
                    if pieces:
                        pieces[-1]["runs"].append({"text": " "})
                    continue
                alone = len(line["spans"]) == 1 and span["size"] <= SMALL
                raised = (span["flags"] & pymupdf.TEXT_FONT_SUPERSCRIPT or alone) and RAISED.fullmatch(text.strip())
                runs = [{"mark": mark} for mark in re.findall(r"\d+", text)] if raised else _named(text)
                pieces.append({"bbox": span["bbox"], "size": span["size"], "runs": runs, "raw": text})
            if pieces:
                lines.append({"bbox": line["bbox"], "pieces": pieces, "raw": "".join(piece["raw"] for piece in pieces)})
    return sorted(lines, key=lambda line: (round(line["bbox"][1]), line["bbox"][0]))


def tidy(runs: list[Run]) -> list[Run]:
    """Join the text between marks and drop the spaces and commas that only separated marks."""
    joined: list[Run] = []
    for run in runs:
        if "text" in run and joined and "text" in joined[-1]:
            joined[-1] = {"text": joined[-1]["text"] + run["text"]}
        else:
            joined.append(dict(run))
    result: list[Run] = []
    for index, run in enumerate(joined):
        if "text" in run:
            text = re.sub(r"\s+", " ", run["text"])
            after = index > 0 and "mark" in joined[index - 1]
            if after:
                text = re.sub(r"^\s+(?=[,.;:])", "", text)
                if index + 1 < len(joined) and "mark" in joined[index + 1] and text.strip() in ("", ","):
                    continue
            if not index:
                text = text.lstrip()
            if index == len(joined) - 1 or "mark" in joined[index + 1]:
                text = text.rstrip()
            if text:
                result.append({"text": text})
        else:
            result.append(run)
    return result


def plain(runs: list[Run]) -> str:
    return "".join(run.get("text", "") for run in runs).strip()


# ------------------------------------------------------------------- notes


def _notes(lines: list[dict[str, Any]], number: int) -> tuple[list[dict[str, Any]], set[int]]:
    """The notes printed on a page, and which lines they use."""
    notes, used = [], set()
    for index, line in enumerate(lines):
        first, raw = line["pieces"][0], line["raw"].strip()
        if POINTER.match(raw):
            used.add(index)
            continue
        named = NAMED.match(raw)
        numbered = NUMBERED.match(raw)
        small = first["size"] <= SMALL
        if small and (named or numbered) and len(raw) > 12:
            if named:
                mark, home, text = named[1] or named[3], int(named[2] or named[4]), raw[named.end():]
            else:
                mark, home, text = numbered[1], number, raw[numbered.end():]
            notes.append({"mark": mark, "page": number, "for_page": home, "text": text.strip(), "bbox": list(line["bbox"]),
                          "indent": line["bbox"][0], "size": line["pieces"][-1]["size"]})
            used.add(index)
        elif notes and notes[-1]["page"] == number and index not in used:
            last = notes[-1]
            gap = line["bbox"][1] - last["bbox"][3]
            if line["bbox"][0] > last["indent"] + 2 and -4 <= gap <= 4 and abs(first["size"] - last["size"]) < 0.6:
                last["text"] = f"{last['text']} {raw}"
                last["bbox"] = _union([last["bbox"], line["bbox"]])
                used.add(index)
    for note in notes:
        note["text"] = re.sub(r"\s+", " ", note["text"]).strip()
        note["bbox"] = [round(value, 1) for value in note["bbox"]]
        del note["indent"], note["size"]
    return notes, used


def _union(boxes: list[Any]) -> list[float]:
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


# ------------------------------------------------------------------- tables


def _inside(bbox: Any, cell: Any) -> bool:
    x, y = (bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2
    return cell[0] <= x <= cell[2] and cell[1] <= y <= cell[3]


def _split(cells: list[Any], starts: list[float | None], lines: list[dict[str, Any]]) -> list[Any]:
    """The table finder sometimes joins two columns of a row. Part them where the words leave a clear gap."""
    cells = list(cells)
    for column in range(1, len(cells)):
        owner = next((index for index in range(column - 1, -1, -1) if cells[index]), None)
        edge = starts[column]
        if cells[column] or owner is None or edge is None or not cells[owner][0] < edge < cells[owner][2]:
            continue
        boxes = [piece["bbox"] for line in lines for piece in line["pieces"] if _inside(piece["bbox"], cells[owner])]
        left = [box[2] for box in boxes if box[0] < edge]
        right = [box[0] for box in boxes if box[0] >= edge]
        if left and right and min(right) - max(left) >= 12:
            x0, y0, x1, y1 = cells[owner]
            cells[owner], cells[column] = (x0, y0, edge, y1), (edge, y0, x1, y1)
    return cells


def _cell(lines: list[dict[str, Any]], bbox: Any) -> dict[str, Any]:
    runs: list[Run] = []
    raw = ""
    for line in lines:
        pieces = [piece for piece in line["pieces"] if _inside(piece["bbox"], bbox)]
        if pieces:
            runs += [{"text": " "}] if runs else []
            raw += " " if raw else ""
            for piece in pieces:
                runs += piece["runs"]
                raw += piece["raw"]
    return {"runs": tidy(runs), "raw": re.sub(r"\s+", " ", raw).strip(), "bbox": [round(value, 1) for value in bbox]}


def _tables(page: pymupdf.Page, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tables = []
    for found in page.find_tables().tables:
        rows = []
        starts = [next((row.cells[column][0] for row in found.rows if row.cells[column]), None) for column in range(found.col_count)]
        for row in found.rows:
            cells = [None if bbox is None else _cell(lines, bbox) for bbox in _split(row.cells, starts, lines)]
            if any(cell and cell["raw"] for cell in cells):
                rows.append(cells)
        filled = [index for index in range(found.col_count) if any(row[index] and row[index]["raw"] for row in rows)]
        rows = [[row[index] for index in filled] for row in rows]
        if len(rows) >= 2 and len(filled) >= 2:
            tables.append({"bbox": [round(value, 1) for value in found.bbox], "rows": rows})
    return sorted(tables, key=lambda table: (table["bbox"][1], table["bbox"][0]))


# ------------------------------------------------------------------- one guide


def _stuck(runs: list[Run]) -> list[dict[str, str]]:
    """Marks that plain extraction would glue onto a number, such as "$2,5004"."""
    found = []
    for before, run in zip(runs, runs[1:]):
        amount = re.search(r"[$\d][\d,.]*$", before.get("text", ""))
        if amount and "mark" in run and "page" not in run:
            found.append({"reads_as": amount[0] + run["mark"], "is": amount[0], "mark": run["mark"]})
    return found


def extract(path: Path) -> dict[str, Any]:
    with pymupdf.open(path) as pdf:
        pages = []
        for number, page in enumerate(pdf, 1):
            lines = _lines(page)
            notes, used = _notes(lines, number)
            symbols = {note["mark"] for note in notes if not note["mark"].isdigit()}
            body = [line for index, line in enumerate(lines) if index not in used]
            for line in body if symbols else []:
                for piece in line["pieces"]:
                    piece["runs"] = [part for run in piece["runs"] for part in (_symbols(run["text"], symbols) if "text" in run else [run])]
            _glued(body, notes)
            pointer = next((match[1].lower() for line in lines if (match := POINTER.search(line["raw"]))), None)
            pages.append({"page": number, "size": [round(page.rect.width, 1), round(page.rect.height, 1)], "notes": notes,
                          "pointer": pointer, "tables": _tables(page, body), "lines": body})
    return {"pages": _link(pages)}


def _glued(lines: list[dict[str, Any]], notes: list[dict[str, Any]]) -> None:
    """Some marks are typed at full size against a word ("extra benefits1"). Accept one only when it follows a word,
    never a number, and only for a note on this page that no other mark uses."""
    pieces = [piece for line in lines for piece in line["pieces"]]
    marked = {run["mark"] for piece in pieces for run in piece["runs"] if "mark" in run}
    for mark in {note["mark"] for note in notes if note["mark"].isdigit()} - marked:
        glued = re.compile(rf"(?<=[A-Za-z][.,)])({mark})(?=\s|$)|(?<=[a-z]{{3}})({mark})(?=\s|$)")
        for piece in pieces:
            if len(piece["runs"]) == 1 and (match := glued.search(piece["runs"][0].get("text", ""))):
                text = piece["runs"][0]["text"]
                piece["runs"] = [run for run in ({"text": text[:match.start()]}, {"mark": mark}, {"text": text[match.end():]}) if run != {"text": ""}]


def _symbols(text: str, known: set[str]) -> list[Run]:
    runs, end = [], 0
    for match in SYMBOL.finditer(text):
        if match[1] in known:
            runs += [{"text": text[end:match.start()]}, {"mark": match[1]}]
            end = match.end()
    return [run for run in [*runs, {"text": text[end:]}] if run.get("mark") or run["text"]]


def _link(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    printed = {(note["for_page"], note["mark"]): note for page in pages for note in page["notes"]}

    def find(page: dict[str, Any], run: Run) -> dict[str, Any] | None:
        if "page" in run:
            return printed.get((int(run["page"]), run["mark"]))
        homes = [page["page"], {"next": page["page"] + 1, "previous": page["page"] - 1}.get(page["pointer"])]
        return next((printed[(home, run["mark"])] for home in homes if (home, run["mark"]) in printed), None)

    linked, result = set(), []
    for page in pages:
        tables, problems, stuck = [], [], []

        def use(run: Run, where: str) -> dict[str, Any] | None:
            note = find(page, run)
            if note is None:
                problems.append(f"No note {run['mark']} was found for “{where[:60]}”.")
            else:
                linked.add(id(note))
            return note

        for number, table in enumerate(page["tables"], 1):
            notes: dict[int, dict[str, Any]] = {}
            for row_number, row in enumerate(table["rows"], 1):
                for column, cell in enumerate(row, 1):
                    for run in cell["runs"] if cell else []:
                        if "mark" in run and (note := use(run, plain(cell["runs"]))):
                            entry = notes.setdefault(id(note), {**{key: note[key] for key in ("mark", "page", "text", "bbox")}, "applies_to": []})
                            entry["applies_to"].append([row_number, column])
                    for item in _stuck(cell["runs"]) if cell else []:
                        stuck.append({"table": number, "row": row_number, "column": column, **item})
                    if cell and LEFT_OVER.search(plain(cell["runs"])):
                        problems.append(f"A note reference was left in the text “{plain(cell['runs'])[:60]}”.")
            found = sorted(notes.values(), key=lambda note: (note["page"], note["bbox"][1]))
            here = [note["bbox"] for note in found if note["page"] == page["page"]]
            tables.append({
                "table": number, "bbox": table["bbox"], "full_bbox": [round(v, 1) for v in _union([table["bbox"], *here])],
                "rows": [[cell and {"runs": cell["runs"], "bbox": cell["bbox"]} for cell in row] for row in table["rows"]],
                "footnotes": found,
            })
        outside = []
        for line in page["lines"]:
            pieces = [piece for piece in line["pieces"] if not any(_inside(piece["bbox"], table["bbox"]) for table in page["tables"])]
            runs = tidy([run for piece in pieces for run in piece["runs"]])
            if LEFT_OVER.search(plain(runs)):
                problems.append(f"A note reference was left in the text “{plain(runs)[:60]}”.")
            if any("mark" in run for run in runs):
                notes = [note for run in runs if "mark" in run and (note := use(run, plain(runs)))]
                outside.append({"runs": runs, "bbox": [round(v, 1) for v in line["bbox"]], "notes": [[note["page"], note["mark"]] for note in notes]})
                stuck += [{"table": None, "row": None, "column": None, **item} for item in _stuck(runs)]
        result.append({"page": page["page"], "size": page["size"], "tables": tables, "text_marks": outside,
                       "notes": page["notes"], "amounts_fixed": stuck, "problems": problems})
    for page in result:
        for note, source in zip(page["notes"], pages[page["page"] - 1]["notes"]):
            note["used"] = id(source) in linked
    return result


# ------------------------------------------------------------------- specs


def guides(words: list[str]) -> list[Path]:
    found = [path for pattern in GUIDES for path in sorted(RAW.glob(pattern))]
    return [path for path in found if not words or any(word in path.stem for word in words)]


def spec_for(path: Path) -> dict[str, Any]:
    return {
        "schema_version": 1, "document_id": path.stem,
        "source": {"file": path.relative_to(HERE.parent).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
        "made_by": {"harness": "guide_harness.py", "pymupdf": pymupdf.VersionBind, "model_calls": 0},
        **extract(path),
    }


def summary(spec: dict[str, Any]) -> str:
    pages = spec["pages"]
    tables = [table for page in pages for table in page["tables"]]
    unused = sum(not note["used"] for page in pages for note in page["notes"])
    return (f"{len(tables)} tables, {sum(bool(table['footnotes']) for table in tables)} with footnotes, "
            f"{sum(len(page['notes']) for page in pages)} notes ({unused} without a mark), "
            f"{sum(len(page['amounts_fixed']) for page in pages)} amounts fixed, {sum(len(page['problems']) for page in pages)} problems")


def main() -> int:
    command, words = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if command not in ("build", "check"):
        print(__doc__)
        return 2
    changed = 0
    for path in guides(words):
        spec, target = spec_for(path), SPECS / f"{path.stem}.json"
        saved = json.loads(target.read_text(encoding="utf-8")) if target.is_file() else None
        same = saved is not None and saved["source"]["sha256"] == spec["source"]["sha256"] and saved["pages"] == spec["pages"]
        changed += not same
        state = "same" if same else "new" if saved is None else "changed"
        print(f"{state:8}{path.stem}: {summary(spec)}", flush=True)
        if command == "build" and not same:
            SPECS.mkdir(exist_ok=True)
            temporary = target.with_suffix(".tmp")
            temporary.write_text(json.dumps(spec, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            temporary.replace(target)
    return 1 if command == "check" and changed else 0


if __name__ == "__main__":
    sys.exit(main())
