"""Tables as the PDF draws them: rows and columns taken from the ruling lines on the page.

A rule is (x0, y0, x1, y1) in points from the page's top-left, either horizontal or vertical.
"""

try:
    from .text_lines import styled_entries, text_of
except ImportError:  # started from inside server/
    from text_lines import styled_entries, text_of


def rules_of(page):
    """Every straight horizontal or vertical line on a PyMuPDF page, including the edges of rectangles."""
    found = []
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                found.append((item[1].x, item[1].y, item[2].x, item[2].y))
            elif item[0] == "re":
                x0, y0, x1, y1 = item[1]
                if y1 - y0 < 3 or x1 - x0 < 3:  # a line drawn as a thin rectangle
                    x, y = (x0 + x1) / 2, (y0 + y1) / 2
                    found.append((x0, y, x1, y) if y1 - y0 < 3 else (x, y0, x, y1))
    lines = [(min(a, c), min(b, d), max(a, c), max(b, d)) for a, b, c, d in found]
    return sorted({tuple(round(v, 1) for v in r) for r in lines if r[2] - r[0] < 1.5 or r[3] - r[1] < 1.5})


def _joined(spans):
    """Touching (start, end) spans as one."""
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 3:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _horizontals(rules):
    """[(y, x0, x1)] with the pieces of one line joined."""
    levels = []
    for x0, y0, x1, y1 in sorted((r for r in rules if r[2] - r[0] > 3), key=lambda r: r[1]):
        if levels and y0 - levels[-1][0] <= 3:
            levels[-1][1].append((x0, x1))
        else:
            levels.append((y0, [(x0, x1)]))
    return [(y, a, b) for y, spans in levels for a, b in _joined(spans)]


def is_drawn(rules, area):
    """True if the PDF draws row or column lines inside this area, rather than just lining text up."""
    x0, y0, x1, y1 = area
    rows = [y for y, a, b in _horizontals(rules) if y0 - 4 <= y <= y1 + 4 and min(b, x1) - max(a, x0) > 0.5 * (x1 - x0)]
    columns = {
        round(r[0] / 4) for r in rules
        if r[2] - r[0] < 1.5 and x0 - 4 <= r[0] <= x1 + 4 and min(r[3], y1) - max(r[1], y0) > 0.5 * (y1 - y0)
    }
    return len(rows) >= 3 or len(columns) >= 2


def drawn_tables(rules, words, page_width):
    """[{"area", "table"}] for each table drawn with full-width row lines and no cells merged downwards."""
    lines = _horizontals(rules)
    groups = []
    for y, a, b in lines:
        if b - a < 0.4 * page_width:
            continue
        for group in groups:
            if abs(group[0][1] - a) <= 4 and abs(group[0][2] - b) <= 4:
                group.append((y, a, b))
                break
        else:
            groups.append([(y, a, b)])
    verticals = [r for r in rules if r[2] - r[0] < 1.5 and r[3] - r[1] > 3]
    tables = []
    for group in groups:
        x0, x1 = min(g[1] for g in group), max(g[2] for g in group)
        ys = [g[0] for g in group]
        if len(ys) < 5 and not (len(ys) >= 3 and any(x0 + 4 < v[0] < x1 - 4 and ys[0] <= (v[1] + v[3]) / 2 <= ys[-1] for v in verticals)):
            continue
        bands = []
        for top, bottom in zip(ys, ys[1:]):
            pieces = {}
            for v in verticals:
                if x0 + 4 < v[0] < x1 - 4:
                    pieces.setdefault(round(v[0]), []).append((max(v[1], top), min(v[3], bottom)))
            xs = []
            for x in sorted(pieces):
                covered = sum(b - a for a, b in _joined([p for p in pieces[x] if p[1] > p[0]]))
                if covered > 0.8 * (bottom - top) and (not xs or x - xs[-1] > 3):
                    xs.append(x)
            bands.append((top, bottom, [x0, *xs, x1]))
        edges = []
        for x in sorted(x for *_, xs in bands for x in xs):
            if not edges or x - edges[-1] > 4:
                edges.append(x)
        # A shorter line that runs from one column edge to another splits only some cells: not a plain grid.
        near = lambda x: any(abs(x - e) <= 4 for e in edges)  # noqa: E731
        if any(ys[0] + 4 < y < ys[-1] - 4 and near(a) and near(b) and b - a < x1 - x0 - 8 for y, a, b in lines):
            continue
        mid = lambda w: ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)  # noqa: E731
        within = [w for w in words if ys[0] < mid(w)[1] < ys[-1]]
        inside = [w for w in within if x0 - 2 <= mid(w)[0] <= x1 + 2]
        if not inside or len(inside) < len(within):
            continue
        cells = []
        for top, bottom, xs in bands:
            row = []
            for a, b in zip(xs, xs[1:]):
                held = [w for w in inside if top <= mid(w)[1] < bottom and (a <= mid(w)[0] < b or b == x1 and mid(w)[0] >= b or a == x0 and mid(w)[0] < a)]
                row.append((sum(a - 4 <= e < b - 4 for e in edges), a, b, held))
            if any(held for *_, held in row):
                cells.append(row)
        if len(cells) < 2:
            continue
        right = {}
        for row in cells:
            for _, a, b, held in row:
                right[a, b] = max([right.get((a, b), 0), *(w[2] for w in held)])
        # Shaded strips down the sides look like columns; ones that never hold text aren't.
        first = [e for e in edges if any(abs(a - e) <= 4 and held for row in cells for _, a, _, held in row)]
        used = [e for e in first if any(abs(a - e) <= 4 and held and span == 1 for row in cells for span, a, _, held in row)] or first
        blank = [e for e in edges[:-1] if e not in used and all(
            not held or span > 1 for row in cells for span, a, b, held in row if a - 4 <= e < b - 4)]
        for row in cells:  # but no cell with text may lose every edge it covers
            for _, a, b, held in row:
                covered = [e for e in edges[:-1] if a - 4 <= e < b - 4]
                if held and covered and all(e in blank for e in covered):
                    blank.remove(covered[0])
        cells = [
            [(sum(a - 4 <= e < b - 4 for e in edges[:-1] if e not in blank), a, b, held) for _, a, b, held in row]
            for row in cells
        ]
        cells = [[c for c in row if c[0]] for row in cells]
        edges = [e for e in edges if e not in blank]
        rows = []
        for row in cells:
            out = []
            top, bottom = next((t, b) for t, b, _ in bands if any(t <= mid(w)[1] < b for *_, held in row for w in held))
            for span, a, b, held in row:
                bold = bool(held) and all(len(w) > 7 and w[7] for w in held)
                text = text_of(held, right[a, b])
                out.append({"text": text, "colspan": max(1, span), "rowspan": 1, "header": bold, "band": [top, bottom],
                            "entries": styled_entries(held, right[a, b])})
                out += [None] * (span - 1)
            rows.append(out)
        tables.append({
            "area": [x0, ys[0], x1, ys[-1]],
            "table": {"rows": rows, "edges": [round(e) for e in edges[:-1]], "used": len(inside)},
        })
    return tables
