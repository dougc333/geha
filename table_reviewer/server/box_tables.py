"""Read the table inside each reviewer box: python box_tables.py < request.json > result.json

Run with the repo's main .venv, which has PyMuPDF; the API server's own environment does not.
Request: {"pdf": path, "boxes": [{"id", "page", "x0", "y0", "x1", "y1"}]} with 0-1 coordinates.
Every row lists one entry per column: {"text", "colspan", "rowspan"}, or null where a merged cell covers it.
With {"pdf": path, "pages": true} the result is {page: {"size", "words", "blocks"}} for the whole PDF.
Result: {id: {"contents", "ruled", "fields", "spaced": table or null, "words": count, "text": all text in the box}}.
"""

import contextlib
import json
import re
import sys

try:
    import pymupdf
except ImportError:  # only reading boxes from a PDF needs it, and that runs in the repo's main environment
    pymupdf = None
import pypdfium2 as pdfium
import pypdfium2.raw as raw

from drawn_lines import drawn_tables, rules_of
from text_lines import full_lines, join, lines_of, runs_of, segments_of, starts_after_gap, text_of

# Read what is printed, not the screen-reader text behind it ("asterisk" or "Note 1" where the page shows *).
_WORD_FLAGS = pymupdf.TEXTFLAGS_WORDS | pymupdf.TEXT_IGNORE_ACTUALTEXT if pymupdf else 0


def merge_close(values):
    """Sorted positions with near-identical ones (the two sides of one drawn line) merged."""
    out = []
    for v in sorted(values):
        if not out or v - out[-1] > 3:
            out.append(v)
    return out


# "Title ........ 12", or an index entry such as "Hospice care ..... 84, 114-116".
_ENTRY = re.compile(r"^(.*?)[\s.]*\.{3,}[\s.]*(\d[\d,\s\u2013-]*)$")
_PAGES_ONLY = re.compile(r"^\d[\d,\s\u2013-]*$")


def contents_table(words, least=5):
    """A table of contents or index: entries joined to their page numbers by dots."""
    if not words:
        return None
    rows, pending, entries, lines = [], "", 0, lines_of(words)
    for line in lines:
        text = line["text"].strip()
        if match := _ENTRY.match(text):
            if pending.endswith("."):  # a sentence above the entries, not the start of a title
                rows.append([pending, ""])
                pending = ""
            rows.append([join(pending, match[1]).strip(), match[2].strip()])
            pending, entries = "", entries + 1
        elif _PAGES_ONLY.match(text) and rows and not pending:
            rows[-1][1] = f"{rows[-1][1]} {text}"  # page list that wrapped
        else:
            if pending:
                rows.append([pending, ""])
            pending = text
    if pending:
        rows.append([pending, ""])
    if entries < least or entries < 0.6 * len(lines):
        return None
    return {"rows": rows, "edges": [round(min(w[0] for w in words)), round(max(w[2] for w in words))], "used": len(words)}


_FIELD = re.compile(r"^([^:]{2,70}):\s+(\S.*)$")


def fields_table(segments):
    """Lines of "Label: value", one row per printed line. Other lines fill the row; bold ones are headers.

    `segments` must already carry the "hard" marks from runs_of, so wrapped lines rejoin the row above.
    """
    rows, fields = [], 0
    for s in segments:
        match = _FIELD.match(s["text"])
        if match:
            fields += 1
            rows.append([
                {"text": part, "colspan": 1, "rowspan": 1, "header": s["bold"]}
                for part in (match[1].strip() + ":", match[2].strip())
            ])
        elif rows and not s["hard"]:
            rows[-1][-1 if rows[-1][-1] else 0]["text"] = join(rows[-1][-1 if rows[-1][-1] else 0]["text"], s["text"])
        else:
            rows.append([{"text": s["text"], "colspan": 2, "rowspan": 1, "header": s["bold"]}, None])
    if fields < 3 or fields < 0.5 * len(rows):
        return None
    for row in rows:  # lines above the first field title the table
        if row[1] is not None:
            break
        row[0]["header"] = True
    return {"rows": rows, "edges": [], "used": sum(len(s["words"]) for s in segments)}


def index_blocks(words):
    """The columns of an alphabetical index: several columns of dotted entries side by side."""
    dotted = [w for w in words if re.search(r"\.{4,}", w[4])]
    if len(dotted) < 4:
        return []
    top, bottom = min(w[1] for w in dotted) - 1, max(w[3] for w in dotted) + 1
    rows = [w for w in words if top <= (w[1] + w[3]) / 2 <= bottom]
    columns = []
    for w in sorted(rows, key=lambda w: w[0]):
        if columns and w[0] - columns[-1][0] < 9:
            columns[-1][0] = max(columns[-1][0], w[2])
            columns[-1][1].append(w)
        else:
            columns.append([w[2], [w]])
    if len(columns) < 2:
        return []
    blocks = []
    for _, column in columns:
        if table := contents_table(column, least=2):
            table["rows"] = [[{"text": c, "colspan": 1, "rowspan": 1} for c in row] for row in table["rows"]]
            area = [min(w[0] for w in column), min(w[1] for w in column), max(w[2] for w in column), max(w[3] for w in column)]
            blocks.append({"area": area, "table": table})
    return blocks


def ruled_table(page, box, words, drawn=()):
    """The table drawn with lines, if there is one that holds nearly all the text in the box."""
    for d in drawn:
        x0, y0, x1, y1 = d["area"]
        held = sum(x0 - 2 <= (w[0] + w[2]) / 2 <= x1 + 2 and y0 <= (w[1] + w[3]) / 2 <= y1 for w in words)
        if not words or held < 0.97 * len(words):
            continue
        # Only the rows inside the box: the rest of the same drawn table may be another box's.
        rows = []
        for row in d["table"]["rows"]:
            top, bottom = next(c for c in row if c)["band"]
            here = sum(x0 - 2 <= (w[0] + w[2]) / 2 <= x1 + 2 and top <= (w[1] + w[3]) / 2 < bottom for w in words)
            if here >= 0.5 * sum(len(c["text"].split()) for c in row if c):
                rows.append(row)
        if rows:
            return {**d["table"], "rows": rows, "used": held}
    best = None
    for table in page.find_tables(clip=box + (-4, -4, 4, 4), strategy="lines_strict").tables:
        if table.col_count < 2:
            continue
        drawn = [cell for row in table.rows for cell in row.cells if cell]
        lefts = merge_close(cell[0] for cell in drawn)
        tops = merge_close(cell[1] for cell in drawn)
        rows, used = [], 0
        for row in table.rows:
            cells = []
            for cell in row.cells:
                if not cell:  # covered by a merged cell to the left or above
                    cells.append(None)
                    continue
                x0, y0, x1, y1 = cell
                inside = [w for w in words if x0 <= (w[0] + w[2]) / 2 < x1 and y0 <= (w[1] + w[3]) / 2 < y1]
                used += len(inside)
                cells.append({
                    "text": text_of(inside),
                    "colspan": max(1, sum(x0 - 2 <= x < x1 - 2 for x in lefts)),
                    "rowspan": max(1, sum(y0 - 2 <= y < y1 - 2 for y in tops)),
                })
            rows.append(cells)
        if best is None or used > best["used"]:
            best = {"rows": rows, "edges": [round(x) for x in lefts], "used": used}
    return best if best and best["used"] >= 0.9 * len(words) else None


def spaced_table(words, segments):
    """Columns separated only by white space, such as a side heading beside its text."""
    spans = []
    for x0, x1 in sorted((w[0], w[2]) for w in words):
        if spans and x0 - spans[-1][1] < 9:
            spans[-1][1] = max(spans[-1][1], x1)
        else:
            spans.append([x0, x1])
    if not spans:
        return None
    if len(spans) == 1:  # a plain list: one row per line, with wrapped lines rejoined
        return {"rows": [[line] for line in full_lines(words, segments)], "edges": [round(spans[0][0])], "used": len(words)}

    def column(w):
        return max(i for i, s in enumerate(spans) if w[0] >= s[0] - 0.1)

    rows, last_label = [], None
    for line in lines_of(words):
        new = not rows
        if any(column(w) == 0 for w in line["words"]):
            # A first-column entry that wraps stays in its row; one after a gap starts the next.
            new = new or last_label is None or starts_after_gap(line, last_label)
            if len(spans) > 2 and len({column(w) for w in line["words"]}) > 1:
                new = True
            last_label = line
        if new:
            rows.append([[] for _ in spans])
        for w in line["words"]:
            rows[-1][column(w)].append(w)
    return {
        "rows": [[text_of(cell) for cell in row] for row in rows],
        "edges": [round(s[0]) for s in spans],
        "used": len(words),
    }


def slanted_areas(path, index):
    """Areas of text that is slanted by its matrix rather than set in an italic font, which PyMuPDF doesn't report."""
    pdf = pdfium.PdfDocument(path)
    try:
        page = pdf[index]
        text, height = page.get_textpage(), page.get_height()
        matrix, areas = raw.FS_MATRIX(), []
        for i in range(text.count_chars()):
            raw.FPDFText_GetMatrix(text, i, matrix)
            if abs(matrix.c) <= 0.1 * abs(matrix.a or 1) or abs(matrix.b) > 0.01 * abs(matrix.a or 1):
                continue
            x0, y0, x1, y1 = text.get_charbox(i, loose=True)
            areas.append((x0, height - y1, x1, height - y0))
        return areas
    finally:
        pdf.close()


def words_of(page):
    """Every printed word as (x0, y0, x1, y1, text, block, line, bold, italic)."""
    spans = [
        span
        for block in page.get_text("dict", flags=_WORD_FLAGS)["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
    ]
    bold = [s["bbox"] for s in spans if "bold" in s["font"].lower() or s["flags"] & pymupdf.TEXT_FONT_BOLD]
    slanted = [s["bbox"] for s in spans if "ital" in s["font"].lower() or s["flags"] & pymupdf.TEXT_FONT_ITALIC]
    # Some fonts claim to be several lines tall. Use the letters' real height instead.
    tall = [s for s in spans if s["bbox"][3] - s["bbox"][1] > 1.8 * s["size"]]

    tilted = sorted(slanted_areas(page.parent.name, page.number))

    def is_tilted(w):
        y = (w[1] + w[3]) / 2
        return sum(w[0] <= (a[0] + a[2]) / 2 <= w[2] and a[1] <= y <= a[3] for a in tilted) > 0.5 * len(w[4])

    def is_in(w, areas):
        x, y = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        return any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in areas)

    def real_height(w):
        x, y = (w[0] + w[2]) / 2, (w[1] + w[3]) / 2
        for s in tall:
            x0, y0, x1, y1 = s["bbox"]
            if x0 <= x <= x1 and abs((y0 + y1) / 2 - y) < 1:
                return (w[0], s["origin"][1] - 0.9 * s["size"], w[2], s["origin"][1] + 0.25 * s["size"], *w[4:7])
        return w[:7]

    return [(*real_height(w), is_in(w, bold), is_in(w, slanted) or is_tilted(w)) for w in page.get_text("words", flags=_WORD_FLAGS)]


def read_pages(request):
    """For every page: its size, words, and lines, tables drawn with lines, and index columns."""
    result = {}
    with pymupdf.open(request["pdf"]) as doc:
        for page in doc:
            w, h = page.rect.width, page.rect.height
            words = words_of(page)
            rules = rules_of(page)
            blocks = drawn_tables(rules, words, w) or index_blocks(words)
            for block in blocks:
                x0, y0, x1, y1 = block["area"]
                block["area"] = [x0 / w, y0 / h, x1 / w, y1 / h]
            result[page.number + 1] = {"size": [w, h], "words": words, "rules": rules, "blocks": blocks}
    return result


def read_boxes(request):
    result, pages = {}, {}
    plain = lambda t: t and {**t, "rows": [[{"text": c, "colspan": 1, "rowspan": 1} for c in r] for r in t["rows"]]}  # noqa: E731
    with pymupdf.open(request["pdf"]) as doc:
        for b in request["boxes"]:
            page = doc[b["page"] - 1]
            if b["page"] not in pages:
                segments = segments_of(words_of(page))
                runs_of(segments)  # marks which lines start afresh
                pages[b["page"]] = segments, drawn_tables(rules_of(page), words_of(page), page.rect.width)
            segments, drawn = pages[b["page"]]
            w, h = page.rect.width, page.rect.height
            box = pymupdf.Rect(b["x0"] * w, b["y0"] * h, b["x1"] * w, b["y1"] * h)
            words, inside = [], []
            for s in segments:
                shared = min(s["right"], box.x1) - max(s["left"], box.x0)
                if shared < 0.5 * (s["right"] - s["left"]):
                    continue  # a line of the surrounding text that the box only clips
                if shared >= 0.9 * (s["right"] - s["left"]) and box.y0 <= (s["top"] + s["bottom"]) / 2 <= box.y1:
                    kept = s["words"]  # Docling's edges often cut the last word off a line
                else:
                    kept = [x for x in s["words"] if box.contains(pymupdf.Point((x[0] + x[2]) / 2, (x[1] + x[3]) / 2))]
                words += kept
                if kept:
                    inside.append(s)
            one_column = inside and max(s["left"] for s in inside) - min(s["left"] for s in inside) <= 2
            result[b["id"]] = {
                "contents": plain(contents_table(words)),
                "ruled": ruled_table(page, box, words, drawn),
                "fields": fields_table(inside) if one_column else None,
                "spaced": plain(spaced_table(words, segments)),
                "words": len(words),
                "text": " ".join(w[4] for w in words),
            }
    return result


if __name__ == "__main__":
    with contextlib.redirect_stdout(sys.stderr):  # find_tables prints advice; keep stdout for the result
        request = json.load(sys.stdin)
        output = read_pages(request) if request.get("pages") else read_boxes(request)
    json.dump(output, sys.stdout)
