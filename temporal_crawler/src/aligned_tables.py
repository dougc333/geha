"""Recover compact financial tables whose horizontal rules don't define cells."""
from dataclasses import dataclass, field
from html import escape
import re

import pymupdf as fitz


DATED_ROW = re.compile(r"[A-Za-z]+ \d{1,2}, \d{4}")
YEAR = re.compile(r"(?:FY\s*)?(?:19|20)\d{2}", re.I)
CHANGE = re.compile(r"(?:(?:percentage|percent|%)\s+)?change", re.I)
VALUE = re.compile(r"(?:[$€£]\s*)?[(+−–-]?\d[\d,.]*\)?(?:\s*(?:%|pp(?:t)?))?|[—–-]", re.I)
CURRENCY = {"$", "€", "£"}
BULLETS = {"•", "◦", "▪", "●"}
SCALE = 1.45


@dataclass
class Line:
    box: fitz.Rect
    text: str
    size: float
    bold: bool


def positioned_text(line, bounds, iteration, hidden=False):
    x = (line.box.x0 - bounds.x0) * SCALE
    y = (line.box.y0 - bounds.y0) * SCALE + (0, .7, -.7)[iteration - 1]
    weight = "bold" if line.bold else "normal"
    accessibility = ' aria-hidden="true"' if hidden else ""
    return (
        f'<span{accessibility} style="left:{x:.2f}px;top:{y:.2f}px;'
        f'font-size:{line.size * SCALE:.2f}px;font-weight:{weight}">{escape(line.text)}</span>'
    )


@dataclass
class AlignedTable:
    title: str
    bounds: fitz.Rect
    cells: list[list[list[Line]]]
    rules: list[tuple[float, float, float]]
    group_rows: set[int]
    column_labels: list[str] | None = None
    footnotes: list[list[Line]] = field(default_factory=list)
    header_groups: list[tuple[int, int, list[Line]]] = field(default_factory=list)  # first column, last column, words
    reader: object = None  # the function that read it

    @property
    def rows(self):
        rows = [[" ".join(line.text for line in cell) for cell in row] for row in self.cells]
        if self.column_labels:
            rows[0] = self.column_labels
        return rows

    @property
    def source_text(self):
        lines = [line for row in self.cells for cell in row for line in cell]
        lines.extend(line for note in self.footnotes for line in note)
        lines.extend(line for *_, words in self.header_groups for line in words)
        return " ".join(line.text for line in lines)

    def grouped_header(self, iteration):
        """Two header rows: groups such as "Less than 12 Months" over the columns they cover."""
        def cell(lines, attributes):
            return f"<th {attributes}>" + " ".join(positioned_text(line, self.bounds, iteration) for line in lines) + "</th>"

        starts = {first: (last, words) for first, last, words in self.header_groups}
        grouped = {column for first, last, _ in self.header_groups for column in range(first, last + 1)}
        top, bottom = [], []
        for column, lines in enumerate(self.cells[0]):
            name = f'aria-label="{escape(self.column_labels[column], quote=True)}"'
            if column in starts:
                last, words = starts[column]
                top.append(cell(words, f'scope="colgroup" colspan="{last - column + 1}"'))
            if column in grouped:
                bottom.append(cell(lines, f'scope="col" {name}'))
            else:
                top.append(cell(lines, f'scope="col" rowspan="2" {name}'))
        return f"<tr>{''.join(top)}</tr><tr>{''.join(bottom)}</tr>"

    def html(self, iteration):
        bounds = self.bounds
        typography = ("Arial", "Arial", "Helvetica, Arial")[iteration - 1]
        markup = []
        for index, row in enumerate(self.cells):
            if index in self.group_rows:
                cells = [f'<th scope="rowgroup" colspan="{len(row)}">' +
                          " ".join(positioned_text(line, bounds, iteration) for cell in row for line in cell) + "</th>"]
            else:
                tag = "th" if index == 0 else "td"
                cells = []
                for column, cell in enumerate(row):
                    name = f' aria-label="{escape(self.column_labels[column], quote=True)}"' if index == 0 and self.column_labels else ""
                    text = " ".join(positioned_text(line, bounds, iteration) for line in cell)
                    cells.append(f"<{tag}{name}>{text}</{tag}>")
            markup.append("<tr>" + "".join(cells) + "</tr>")
        if self.header_groups:
            markup[0] = self.grouped_header(iteration)
        groups = []
        for index, row in enumerate(markup[1:], 1):
            if not groups or index in self.group_rows:
                groups.append([])
            groups[-1].append(row)
        body = "".join("<tbody>" + "".join(group) + "</tbody>" for group in groups)
        footer = ""
        if self.footnotes:
            notes = " ".join(positioned_text(line, bounds, iteration) for note in self.footnotes for line in note)
            footer = f'<tfoot><tr><td colspan="{len(self.cells[0])}">{notes}</td></tr></tfoot>'
        rules = [
            f"linear-gradient(#555,#555) {(x0 - bounds.x0) * SCALE:.2f}px "
            f"{(y - bounds.y0) * SCALE:.2f}px / {(x1 - x0) * SCALE:.2f}px 1px no-repeat"
            for x0, x1, y in self.rules
        ]
        background = f"background:{','.join(rules)}" if rules else ""
        title = f"<h1>{escape(self.title)}</h1>" if self.title else ""
        return (
            "<!doctype html><meta charset='utf-8'><style>"
            f"body{{margin:0;background:#fff;color:#151515;font-family:{typography}}}"
            "h1{font-size:15px;margin:0;padding:5px 2px 8px}"
            f"table{{position:relative;border-spacing:0;width:{bounds.width * SCALE:.2f}px;"
            f"height:{bounds.height * SCALE:.2f}px;{background}}}"
            "td,th{padding:0}td span,th span{position:absolute;line-height:1;white-space:pre}"
            "</style><main>" + title + "<table><thead>" + markup[0] + "</thead>"
            + body + footer + "</table></main>"
        )


def text_bands(page, clip):
    fragments = []
    for block in page.get_text("dict", clip=clip, flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
        for line in block.get("lines", []):
            spans = line["spans"]
            text = " ".join("".join(span["text"] for span in spans).split())
            if text:
                fragments.append(Line(fitz.Rect(line["bbox"]), text, spans[0]["size"],
                                      bool(spans[0]["flags"] & fitz.TEXT_FONT_BOLD)))
    return group_bands(fragments)


def group_bands(fragments):
    bands = []
    for fragment in sorted(fragments, key=lambda line: line.box.y1):
        if not bands or abs(fragment.box.y1 - bands[-1][0].box.y1) > 2:
            bands.append([])
        bands[-1].append(fragment)
    return [sorted(band, key=lambda line: line.box.x0) for band in bands]


def aligned_row(band, anchors):
    values = []
    prefix = []
    label = []
    for line in band:
        if line.text in CURRENCY:
            prefix.append(line)
        elif line.box.x1 < anchors[0].box.x0 - 35 and not values and not prefix:
            label.append(line)
        elif VALUE.fullmatch(line.text):
            values.append([*prefix, line])
            prefix = []
        else:
            return None
    if (prefix or not any(re.search(r"[A-Za-z]", item.text) for item in label)
        or len(values) != len(anchors)
        or any(abs(cell[-1].box.x1 - anchor.box.x1) > 12 for cell, anchor in zip(values, anchors))):
        return None
    return [label, *values]


def table_from_alignment(page, clip):
    """Read adjacent data bands anchored by fiscal-year headers within the box."""
    bands = text_bands(page, clip)
    for index, band in enumerate(bands):
        anchors = [line for line in band if YEAR.fullmatch(line.text)]
        obligations = (len(band) >= 4 and anchors == band[-3:-2]
                       and [line.text.casefold() for line in band[-2:]] == ["thereafter", "total"])
        if obligations:
            anchors = band[-3:]
        if len(anchors) < 2 or anchors[0] == band[0]:
            continue
        label = [line for line in band if line.box.x1 < anchors[0].box.x0 - 35]
        header = [label, *[[anchor] for anchor in anchors]]
        if not label:
            continue
        column_labels = None
        prior = bands[index - 1] if index else []
        pairs = [line for line in prior if line.text.casefold() in {"shares", "amount"}]
        if ([line.text.casefold() for line in pairs] == ["shares", "amount"] * len(anchors)
            and all(abs(pairs[2*i + 1].box.x1 - year.box.x1) <= 10 for i, year in enumerate(anchors))
            and band[0].box.y0 - pairs[0].box.y1 < 18):
            units = [line for line in prior if line.box.x1 < pairs[0].box.x0 - 55]
            header = [[*units, *label]]
            column_labels = [" ".join(line.text for line in header[0])]
            for index_in_pair, year in enumerate(anchors):
                shares, amount = pairs[2*index_in_pair:2*index_in_pair + 2]
                header.extend([[shares], [amount, year]])
                column_labels.extend([f"{year.text} {shares.text}", f"{year.text} {amount.text}"])
            anchors = pairs
        suffix = band[-1]
        comparisons = [line for line in band if line.box.x0 > anchors[-1].box.x1
                       and re.fullmatch(r"Versus (?:19|20)\d{2}", line.text, re.I)]
        if column_labels:
            pass
        elif comparisons and comparisons[-1] == suffix and index >= 2:
            comparison_headers = []
            for line in comparisons:
                prefix = [piece for group in bands[index - 2:index] for piece in group
                          if abs(piece.box.x1 - line.box.x1) <= 6
                          and re.fullmatch(r"Percentage|Change (?:19|20)\d{2}", piece.text, re.I)]
                if len(prefix) != 2 or prefix[0].text.casefold() != "percentage":
                    break
                comparison_headers.append([*prefix, line])
            if len(comparison_headers) != len(comparisons):
                continue
            if label[0].text.endswith(")"):
                units_prefix = next((piece for piece in prior
                                     if piece.text.startswith("(") and not piece.text.endswith(")")
                                     and abs(piece.box.x0 - label[0].box.x0) <= 3
                                     and 0 <= label[0].box.y0 - piece.box.y1 <= 4), None)
                if units_prefix:
                    label.insert(0, units_prefix)
            header.extend(comparison_headers)
            anchors.extend(comparisons)
        elif suffix.box.x0 > anchors[-1].box.x1 and CHANGE.fullmatch(suffix.text):
            prefix = [
                line for line in bands[index - 1] if line.text.casefold() in {"percentage", "percent"}
                and abs(line.box.x1 - suffix.box.x1) <= 6 and suffix.box.y0 - line.box.y1 <= 4
            ] if index else []
            header.append([*prefix, suffix])
            anchors.append(suffix)
        elif band[-1] != anchors[-1]:
            continue
        rows = [header]
        group_rows = set()
        last = max(line.box.y1 for line in band)
        wrapped_label = None
        for row_index, band in enumerate(bands[index + 1:], index + 1):
            if band[0].box.y0 - last > 24:
                break
            row = aligned_row(band, anchors)
            if row is None:
                heading = band[0]
                following = bands[row_index + 1] if row_index + 1 < len(bands) else []
                if (len(band) != 1 or heading.box.x1 >= anchors[0].box.x0 - 35
                    or not following or following[0].box.y0 - heading.box.y1 > 18
                    or aligned_row(following, anchors) is None):
                    break
                if heading.bold or (obligations and re.search(r":(?:\s+\([a-z]\))?$", heading.text)):
                    group_rows.add(len(rows))
                    row = [[heading], *[[] for _ in anchors]]
                elif (following[0].box.x0 > heading.box.x0 + 3
                      and following[0].box.y0 - heading.box.y1 <= 5):
                    wrapped_label = heading
                    last = heading.box.y1
                    continue
                else:
                    break
            elif wrapped_label:
                row[0].insert(0, wrapped_label)
                wrapped_label = None
            rows.append(row)
            last = max(line.box.y1 for line in band)
        if len(rows) - len(group_rows) < 3:
            continue

        header_top = min(line.box.y0 for cell in header for line in cell)
        title = next((
            group[0].text for group in reversed(bands[:index])
            if len(group) == 1 and group[0].box.y1 < header_top - 2
            and (group[0].bold or group[0].text.isupper()) and not group[0].text.startswith("(")
        ), "")
        if not title:
            title = next((
                group[0].text for group in reversed(bands[:index])
                if len(group) == 1 and group[0].text.endswith(":")
                and 0 < header_top - group[0].box.y1 < 50
            ), "")
        footnotes = obligation_notes(bands, last) if obligations else []
        table = aligned_table(page, clip, title, rows, group_rows, column_labels, footnotes)
        table.reader = table_from_alignment
        return table
    for reader in (sensitivity_table, year_statement_table, dated_dividend_table, dated_amount_table, labeled_columns_table):
        table = reader(page, clip, bands)
        if table:
            table.reader = reader
            return table
    return None


def sensitivity_table(page, clip, bands):
    """Read a sensitivity table whose numeric and impact cells share PDF spans."""
    expected = ("risk categories", "hypothetical change", "impact")
    for index, band in enumerate(bands):
        if (len(band) != 4 or band[0].text.casefold() != expected[0]
            or band[1].text.casefold() != expected[1]
            or not YEAR.fullmatch(band[2].text)
            or band[3].text.casefold() != expected[2]):
            continue

        year = band[2]
        date = next((line for prior in reversed(bands[:index]) for line in prior
                     if re.fullmatch(r"[A-Za-z]+ \d{1,2},", line.text)
                     and abs(line.box.x1 - year.box.x1) <= 4
                     and 0 <= year.box.y0 - line.box.y1 <= 4), None)
        units = next((line for prior in reversed(bands[:index]) for line in prior
                      if re.fullmatch(r"\(In (?:thousands|millions|billions)\)", line.text, re.I)
                      and 0 <= band[0].box.y0 - line.box.y1 <= 30), None)

        following = []
        last_y = band[0].box.y1
        for candidate in bands[index + 1:]:
            if candidate[0].box.y0 - last_y > 24 or len(candidate) < 3:
                break
            following.append(candidate)
            last_y = candidate[0].box.y1
        value_left = min(candidate[2].box.x0 for candidate in following) if following else band[2].box.x0
        description_right = max(candidate[1].box.x1 for candidate in following) if following else band[1].box.x1
        borders = [
            band[1].box.x0 - 3,
            (description_right + value_left) / 2,
            (band[2].box.x1 + band[3].box.x0) / 2,
        ]
        header = [
            [*([units] if units else []), band[0]],
            [band[1]],
            [*([date] if date else []), year],
            [band[3]],
        ]
        rows = [header]
        data_clip = fitz.Rect(clip.x0, max(line.box.y1 for line in band), clip.x1, clip.y1)
        for fragments in glyph_bands(page, data_clip, borders):
            cells = [[] for _ in header]
            for line in fragments:
                cells[sum(line.box.x0 > edge for edge in borders)].append(line)
            values = [" ".join(line.text for line in cell) for cell in cells]
            if (not all(cells) or not re.search(r"[A-Za-z]", values[0])
                or not re.search(r"[A-Za-z]", values[1])
                or not VALUE.fullmatch(values[2])
                or not re.fullmatch(r"[A-Za-z ]+", values[3])):
                break
            rows.append(cells)
        if len(rows) < 3:
            continue

        title = next((group[0].text for group in reversed(bands[:index])
                      if len(group) == 1 and group[0].text.casefold() == "sensitivity analysis"), "")
        date_label = " ".join(line.text for line in header[2])
        labels = ["Risk Categories" + (f" {units.text}" if units else ""),
                  "Hypothetical Change", date_label, "Impact"]
        return aligned_table(page, clip, title, rows, set(), labels)
    return None


def year_statement_table(page, clip, bands):
    """Read a ruled financial statement whose currency marks bridge year columns."""
    for index, band in enumerate(bands):
        anchors = [line for line in band if YEAR.fullmatch(line.text)]
        if (len(anchors) < 2 or anchors != band[-len(anchors):]
            or len(band) != len(anchors) + 1
            or not re.fullmatch(r"\(In .+\)", band[0].text, re.I)):
            continue

        units = band[0]
        candidates = []
        for candidate in bands[index + 1:]:
            if len(candidate) >= len(anchors) + 1:
                candidates.append(candidate)
            elif candidates and len(candidate) == 1 and not candidate[0].text.endswith(":"):
                break
        if not candidates:
            continue
        label_right = max(candidate[0].box.x1 for candidate in candidates)
        value_left = min(candidate[1].box.x0 for candidate in candidates)
        borders = [(label_right + value_left) / 2]
        # Currency marks for the next year sit just after the preceding year header's
        # right edge, so header midpoints would attach them to the wrong value.
        borders.extend(anchor.box.x1 + 4 for anchor in anchors[:-1])

        header = [[units], *[[anchor] for anchor in anchors]]
        rows = [header]
        groups = set()
        data_rows = 0
        data_clip = fitz.Rect(clip.x0, max(line.box.y1 for line in band), clip.x1, clip.y1)
        for fragments in glyph_bands(page, data_clip, borders):
            cells = [[] for _ in header]
            for line in fragments:
                cells[sum(line.box.x0 > edge for edge in borders)].append(line)
            values = [" ".join(line.text for line in cell) for cell in cells]
            if values[0].casefold() == "year ended june 30," and not any(values[1:]):
                header[0].extend(cells[0])
                continue
            if values[0].endswith(":") and not any(values[1:]):
                groups.add(len(rows))
                rows.append(cells)
                continue
            if (not values[0] or not re.search(r"[A-Za-z]", values[0])
                or not all(VALUE.fullmatch(value) for value in values[1:])):
                break
            rows.append(cells)
            data_rows += 1
        if data_rows < 2:
            continue

        title = next((group[0].text for group in reversed(bands[:index])
                      if len(group) == 1 and (group[0].bold or group[0].text.isupper())
                      and not group[0].text.startswith("(")), "")
        period = next((line.text for line in header[0] if line is not units), "")
        first_label = " ".join(part for part in (period, units.text) if part)
        return aligned_table(page, clip, title, rows, groups,
                             [first_label, *[anchor.text for anchor in anchors]])
    return None


def horizontal_rules(page):
    return [(min(item[1].x, item[2].x), max(item[1].x, item[2].x), item[1].y)
            for path in page.get_drawings() for item in path["items"]
            if item[0] == "l" and abs(item[1].y - item[2].y) <= .5]


def labeled_columns_table(page, clip, bands):
    """Read a table whose columns have worded headers, with or without group headers above them.

    The header's last line starts with units such as "(In millions)". A header line above it is a group
    when a printed rule under it covers two or more columns. Anything that fits neither a group nor one
    column rejects the table, because a wrong header is worse than none.
    """
    for index, band in enumerate(bands):
        units, *anchors = band
        if (len(anchors) < 2 or not re.fullmatch(r"\(In .+\)", units.text, re.I)
            or any(VALUE.fullmatch(line.text) or YEAR.fullmatch(line.text) for line in anchors)):
            continue

        above, top = [], units.box.y0
        for prior in reversed(bands[:index]):
            if any(line.box.x0 <= units.box.x1 for line in prior) or top - max(line.box.y1 for line in prior) > 10:
                break
            above = [*prior, *above]
            top = min(line.box.y0 for line in prior)
        rules = [rule for rule in horizontal_rules(page) if top < rule[2] < units.box.y0]
        columns = [[anchor] for anchor in anchors]
        groups, fits = [], True
        for line in reversed(above):
            rule = next((rule for rule in rules if 0 <= rule[2] - line.box.y1 <= 8
                         and rule[0] - 2 <= line.box.x0 and line.box.x1 <= rule[1] + 2), None)
            covered = [column for column, anchor in enumerate(anchors, 1)
                       if rule and rule[0] < (anchor.box.x0 + anchor.box.x1) / 2 < rule[1]]
            nearest = min(range(len(anchors)), key=lambda column: abs(anchors[column].box.x1 - line.box.x1))
            if len(covered) >= 2:
                groups.insert(0, (covered[0], covered[-1], [line]))
            elif abs(anchors[nearest].box.x1 - line.box.x1) <= 6:
                columns[nearest].insert(0, line)
            else:
                fits = False
        if not fits or any(left[1] >= right[0] for left, right in zip(groups, groups[1:])):
            continue

        rows, group_rows = [[[units], *columns]], set()
        last = units.box.y1
        complete = True
        for row_index, following in enumerate(bands[index + 1:], index + 1):
            if following[0].box.y0 - last > 24:
                break
            row = aligned_row(following, anchors)
            if row is None:
                heading = following[0]
                next_band = bands[row_index + 1] if row_index + 1 < len(bands) else []
                if (len(following) == 1 and heading.bold and heading.box.x1 < anchors[0].box.x0
                    and next_band and next_band[0].box.y0 - heading.box.y1 <= 18 and aligned_row(next_band, anchors)):
                    group_rows.add(len(rows))
                    row = [[heading], *[[] for _ in anchors]]
                else:
                    # A line of numbers that can't be placed belongs to this table, so the table isn't complete.
                    complete = not any(VALUE.fullmatch(line.text) for line in following)
                    break
            rows.append(row)
            last = max(line.box.y1 for line in following)
        if not complete or len(rows) - len(group_rows) < 3:
            continue

        names = {column: " ".join(line.text for line in words) for first, end, words in groups for column in range(first, end + 1)}
        labels = [units.text] + [" ".join([*([names[column]] if column in names else []), *(line.text for line in lines)])
                                 for column, lines in enumerate(columns, 1)]
        title = next((group[0].text for group in reversed(bands[:index])
                      if len(group) == 1 and group[0].box.y1 < top and group[0].box.x0 <= units.box.x1
                      and (group[0].bold or group[0].text.isupper()) and not group[0].text.startswith("(")), "")
        return aligned_table(page, clip, title, rows, group_rows, labels, header_groups=groups)
    return None


def obligation_notes(bands, table_bottom):
    notes = []
    for band in bands:
        first = band[0]
        if first.box.y0 <= table_bottom:
            continue
        if len(band) > 1 and re.fullmatch(r"\([a-z]\)", first.text):
            notes.append(band[:])
        elif (len(band) == 1 and notes and abs(first.box.x0 - notes[-1][1].box.x0) <= 3
              and first.box.y0 - notes[-1][-1].box.y1 <= 4):
            notes[-1].append(first)
        else:
            break
    return notes


def aligned_table(page, clip, title, rows, group_rows, column_labels=None, footnotes=(), header_groups=()):
    bounds = fitz.Rect()
    for row in rows:
        for cell in row:
            for line in cell:
                bounds |= line.box
    for note in [*footnotes, *(words for *_, words in header_groups)]:
        for line in note:
            bounds |= line.box
    bounds = (bounds + (-1.5, -1.5, 1.5, 3.5)) & clip
    rules = []
    for path in page.get_drawings():
        for item in path["items"]:
            if item[0] != "l" or abs(item[1].y - item[2].y) > .5:
                continue
            y = item[1].y
            left = max(bounds.x0, min(item[1].x, item[2].x))
            right = min(bounds.x1, max(item[1].x, item[2].x))
            if bounds.y0 <= y <= bounds.y1 and right - left >= 12:
                rules.append((left, right, y))
    return AlignedTable(title, bounds, rows, rules, group_rows, column_labels, list(footnotes), list(header_groups))


def glyph_bands(page, clip, borders):
    """Split PDF line fragments on visual column boundaries, including merged currency spans."""
    fragments = []
    for block in page.get_text("rawdict", clip=clip, flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                columns = [[] for _ in range(len(borders) + 1)]
                for char in span["chars"]:
                    center = (char["bbox"][0] + char["bbox"][2]) / 2
                    column = sum(center > border for border in borders)
                    columns[column].append(char)
                for chars in columns:
                    text = "".join(char["c"] for char in chars).strip()
                    if not text:
                        continue
                    bounds = fitz.Rect()
                    for char in chars:
                        if not char["c"].isspace():
                            bounds |= fitz.Rect(char["bbox"])
                    fragments.append(Line(bounds, text, span["size"],
                                          bool(span["flags"] & fitz.TEXT_FONT_BOLD)))
    return group_bands(fragments)


def dated_dividend_table(page, clip, bands):
    headings = ("declaration date", "record date", "payment date", "per share", "amount")
    for index, band in enumerate(bands):
        if tuple(line.text.casefold() for line in band) != headings:
            continue
        date_headers = [[line] for line in band]
        if index and len(bands[index - 1]) == 1:
            qualifier = bands[index - 1][0]
            if (qualifier.text.casefold() == "dividend"
                and abs(qualifier.box.x1 - band[3].box.x1) <= 6):
                date_headers[3].insert(0, qualifier)

        borders = [band[1].box.x0 - 3, band[2].box.x0 - 3,
                   band[3].box.x0 - 16, band[3].box.x1 + 3]
        data_clip = fitz.Rect(clip.x0, band[0].box.y1, clip.x1, clip.y1)
        rows = [date_headers]
        groups = set()
        data_rows = 0
        for fragments in glyph_bands(page, data_clip, borders):
            cells = [[] for _ in headings]
            for line in fragments:
                cells[sum(line.box.x0 > edge for edge in borders)].append(line)
            values = [" ".join(line.text for line in cell) for cell in cells]
            if re.fullmatch(r"Fiscal Year (?:19|20)\d{2}", values[0]) and not any(values[1:4]):
                groups.add(len(rows))
            elif (all(re.fullmatch(r"[A-Za-z]+ \d{1,2}, \d{4}", date) for date in values[:3])
                  or (values[0] == "Total" and not any(values[1:3]))):
                if not all(VALUE.fullmatch(number) for number in values[3:]):
                    break
                data_rows += 1
            else:
                break
            rows.append(cells)
        if data_rows >= 2:
            title = next((g[0].text for g in reversed(bands[:index])
                          if len(g) == 1 and g[0].text.casefold() == "dividends"), "Dividends")
            return aligned_table(page, clip, title, rows, groups)
    return None


def dated_amount_table(page, clip, bands):
    """Read a dated schedule with one right-aligned amount column."""
    for index, band in enumerate(bands):
        if (index < 1 or index + 1 >= len(bands) or len(band) != 1
            or band[0].text.casefold() != "three months ending"):
            continue
        prior = bands[index - 1]
        if len(prior) != 1 or not re.fullmatch(r"\(In (?:thousands|millions|billions)\)", prior[0].text, re.I):
            continue
        heading, units = band[0], prior[0]
        anchor = bands[index + 1][-1]
        if not VALUE.fullmatch(anchor.text):
            continue
        rows = [[[heading], [units]]]
        dated_rows = 0
        for following in bands[index + 1:]:
            row = aligned_row(following, [anchor])
            if not row:
                break
            label = " ".join(line.text for line in row[0])
            if DATED_ROW.fullmatch(label):
                dated_rows += 1
            elif label not in {"Thereafter", "Total"} or dated_rows < 2:
                break
            rows.append(row)
            if label == "Total":
                break
        if dated_rows >= 2:
            caption = bands[index - 2] if index >= 2 else []
            title = caption[0].text if len(caption) == 1 and caption[0].text.endswith(":") else ""
            return aligned_table(page, clip, title, rows, set(),
                                 [heading.text, f"Amount {units.text.lower()}"])
    return None


@dataclass
class BulletList:
    title: str
    bounds: fitz.Rect
    lines: list[list[Line]]

    @property
    def items(self):
        return [" ".join(line.text for line in item[1:]) for item in self.lines]

    def html(self, iteration):
        bounds = self.bounds
        font = ("Arial", "Arial", "Helvetica, Arial")[iteration - 1]
        items = []
        for marker, *text in self.lines:
            bullet = positioned_text(marker, bounds, iteration, hidden=True)
            content = " ".join(positioned_text(line, bounds, iteration) for line in text)
            items.append(f"<li>{bullet} {content}</li>")
        title = f"<p>{escape(self.title)}</p>" if self.title else ""
        return (
            "<!doctype html><meta charset='utf-8'><style>"
            f"body{{margin:0;background:white;color:#151515;font:14px {font}}}"
            "p{margin:0;padding:5px 2px 8px}"
            f"ul{{list-style:none;position:relative;margin:0;padding:0;width:{bounds.width*SCALE:.2f}px;"
            f"height:{bounds.height*SCALE:.2f}px}}"
            "li span{position:absolute;line-height:1;white-space:pre}"
            "</style><main>" + title + "<ul role='list'>" + "".join(items) + "</ul></main>"
        )


def bullet_list_from_alignment(page, clip):
    """Recognize a repeated printed bullet and attach its continuation lines."""
    bands = text_bands(page, clip)
    for index, band in enumerate(bands):
        if len(band) < 2 or band[0].text not in BULLETS:
            continue
        bullet_x = band[0].box.x0
        text_x = band[1].box.x0
        items = []
        last_y = band[0].box.y0
        for group in bands[index:]:
            if group[0].box.y0 - last_y > 26:
                break
            if (len(group) >= 2 and group[0].text in BULLETS
                and abs(group[0].box.x0 - bullet_x) <= 3 and abs(group[1].box.x0 - text_x) <= 3):
                items.append(list(group))
            elif items and abs(group[0].box.x0 - text_x) <= 3:
                items[-1].extend(group)
            else:
                break
            last_y = group[0].box.y0
        if len(items) < 2:
            continue
        title = ""
        if index and len(bands[index - 1]) == 1:
            lead = bands[index - 1][0]
            if lead.text.endswith(":") and band[0].box.y0 - lead.box.y1 <= 16:
                title = lead.text
        bounds = fitz.Rect()
        for item in items:
            for line in item:
                bounds |= line.box
        return BulletList(title, (bounds + (-1.5, -1.5, 1.5, 2)) & clip, items)
    return None
