"""Check an LLM's HTML table against the PDF, in code and without a model.

check_words      every word and number in the box is in the HTML, and the HTML adds none
check_columns    every number is in the HTML column that matches its place on the page, under the right header
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re
from statistics import median

from bs4 import BeautifulSoup
import pymupdf as fitz

NUMBER = re.compile(r"\(?[-−–]?\d[\d,.]*%?\)?%?")
TOKEN = re.compile(r"\(?[-−–]?\d[\d,.]*%?\)?%?|[^\W\d_]+")
YEAR = re.compile(r"(?:19|20)\d{2}")
VALUE_CELL = re.compile(r"(?:[$€£]\s*)?\(?[-−–]?(?:[$€£]\s*)?\d[\d,.]*\s*%?\)?\s*(?:%|pp?t)?|[—–-]", re.I)
TWO_VALUES = re.compile(r"(?:[$€£]\s*)?\(?-?\d[\d,.]*%?\)?\s*%?(?:\s+(?:[$€£]\s*)?\(?-?\d[\d,.]*%?\)?\s*%?)+")
SHOWN = 6  # issues listed before "and N more"


@dataclass
class Word:
    text: str
    x0: float
    x1: float


@dataclass
class Source:
    """The PDF's own text inside a box: every token, and the lines from top to bottom."""
    tokens: Counter
    lines: list[list[Word]]
    prose: list[bool]  # a line of running text, not of table cells
    over: list[list[tuple[float, float]]]  # for each word, the columns it is printed over: its phrase, or the rule under it


def tokens(text: str) -> list[str]:
    text = re.sub(r"[$€£]\s*", "", text.replace("\xa0", " ").replace("\xad", ""))
    text = re.sub(r"\(\s+(?=\d)", "(", re.sub(r"(?<=\d)\s+(?=[)%])", "", text))
    found = []
    for token in TOKEN.findall(text):
        token = token.casefold().replace("−", "-").replace("–", "-")
        if token[0] in "(-0123456789":
            token = token.rstrip(".,")
            if token.count("(") != token.count(")"):  # "(2026" opens a phrase, "(100)" is a negative number
                token = token.strip("()")
        found.append(token)
    return found


def is_number(token: str) -> bool:
    return any(character.isdigit() for character in token)


def _over(band: list[tuple], rules: list[tuple[float, float, float]]) -> list[tuple[float, float]]:
    """A group header covers the width of its phrase, or of the printed rule under it."""
    phrases: list[list[tuple]] = []
    for word in band:
        if not phrases or word[0] - phrases[-1][-1][2] > 6:
            phrases.append([])
        phrases[-1].append(word)
    found = []
    for phrase in phrases:
        left, right, bottom = phrase[0][0], phrase[-1][2], max(word[3] for word in phrase)
        for x0, x1, y in rules:
            if -1 <= y - bottom <= 8 and x0 - 2 <= left and right <= x1 + 2:
                left, right = min(left, x0), max(right, x1)
                break
        found += [(left, right)] * len(phrase)
    return found


def _join_percent(band: list[tuple]) -> list[tuple]:
    """"10 %" is printed as two words but is one number."""
    joined: list[tuple] = []
    for word in band:
        before = joined[-1] if joined else None
        if before and re.fullmatch(r"\)?%", word[4]) and re.search(r"\d\)?$", before[4]) and word[0] - before[2] < 8:
            joined[-1] = (before[0], before[1], word[2], word[3], before[4] + word[4], *before[5:])
        else:
            joined.append(word)
    return joined


def read_source(page: fitz.Page, bounds: fitz.Rect) -> Source:
    words = [word for word in page.get_text("words")
             if bounds.contains(fitz.Point((word[0] + word[2]) / 2, (word[1] + word[3]) / 2))]
    bands: list[list[tuple]] = []
    for word in sorted(words, key=lambda word: word[3]):
        if not bands or word[3] - bands[-1][0][3] > 3:
            bands.append([])
        bands[-1].append(word)
    rules = [(min(item[1].x, item[2].x), max(item[1].x, item[2].x), item[1].y)
             for path in page.get_drawings() for item in path["items"]
             if item[0] == "l" and abs(item[1].y - item[2].y) <= .5]
    rules = [rule for rule in rules if rule[1] - rule[0] < bounds.width * .6]
    lines, prose, over = [], [], []
    for band in bands:
        band = _join_percent(sorted(band, key=lambda word: word[0]))
        lines.append([Word(word[4], word[0], word[2]) for word in band])
        over.append(_over(band, rules))
        gaps = [right[0] - left[2] for left, right in zip(band, band[1:])]
        prose.append(band[-1][2] - band[0][0] > bounds.width * .6 and max(gaps, default=0) < 12)
    return Source(Counter(tokens(" ".join(word.text for line in lines for word in line))), lines, prose, over)


# ------------------------------------------------------------------ HTML


def body_of(markup: str) -> BeautifulSoup:
    soup = BeautifulSoup(markup, "html.parser")
    for node in soup(["style", "script", "title", "head"]):
        node.decompose()
    return soup


def table_grid(table) -> list[list[tuple[str, bool]]]:
    """The table's cells by row and column, with merged cells repeated. Each is (text, is the merged cell's start)."""
    taken: dict[tuple[int, int], tuple[str, bool]] = {}
    rows = [row for row in table.find_all("tr") if row.find_parent("table") is table]
    for y, row in enumerate(rows):
        x = 0
        for cell in row.find_all(["th", "td"], recursive=False):
            while (y, x) in taken:
                x += 1
            wide, high = (int(cell.get(name) or 1) if str(cell.get(name) or 1).isdigit() else 1 for name in ("colspan", "rowspan"))
            text = " ".join(cell.get_text(" ", strip=True).split())
            for down in range(max(1, min(high, len(rows) - y))):
                for across in range(max(1, min(wide, 50))):
                    taken[y + down, x + across] = (text, not down and not across)
            x += max(1, wide)
    width = max((x for _, x in taken), default=-1) + 1
    return [[taken.get((y, x), ("", True)) for x in range(width)] for y in range(len(rows))]


def header_rows(table, grid) -> int:
    """How many rows at the top are headers: thead, or the leading rows of th cells, or the first row.

    A later row with one cell across the table, such as "June 30, 2026", names a group of rows. It isn't a header.
    """
    rows = [row for row in table.find_all("tr") if row.find_parent("table") is table]
    count = sum(bool(row.find_parent("thead")) for row in rows)
    if not count:
        for row in rows:
            if row.find("td") or (count and len(row.find_all("th")) == 1):
                break
            count += 1
    return min(max(count, 1), max(1, len(grid) - 1))


def main_table(soup):
    return max(soup.find_all("table"), key=lambda table: len(table.find_all(["td", "th"])), default=None)


# ------------------------------------------------------------------ checks


def _result(name: str, issues: list[str], passed: str) -> dict:
    if len(issues) > SHOWN:
        issues = [*issues[:SHOWN], f"and {len(issues) - SHOWN} more"]
    return {"name": name, "status": "failed" if issues else "passed", "issues": issues, "note": "" if issues else passed}


def _skipped(name: str, note: str, status: str = "not-checked") -> dict:
    return {"name": name, "status": status, "issues": [], "note": note}


def check_words(markup: str, source: Source) -> dict:
    name = "Words and numbers"
    if not source.tokens:
        return {**_skipped(name, ""), "status": "failed", "issues": ["The PDF has no text in this box, so nothing can be compared. Check it by eye."]}
    soup = body_of(markup)
    written = Counter(tokens(soup.get_text(" ", strip=True)))
    table = main_table(soup)
    grid = table_grid(table) if table else []
    headers = header_rows(table, grid) if table else 0

    # A merged cell counts once for each column it covers: one "Total" over two columns stands for two.
    merged = Counter(token for row in grid for text, start in row if not start for token in tokens(text))
    missing = source.tokens - (written + merged)
    # Words and header numbers may repeat, as in "2026 Shares" and "2026 Amount". Numbers in the rows may not.
    in_rows = Counter(token for row in grid[headers:] for text, start in row if start for token in tokens(text))
    added = {token for token in written if token not in source.tokens}
    added |= {token for token, count in in_rows.items() if is_number(token) and count > source.tokens[token]}
    issues = [f"Missing number: {token}" for token in missing if is_number(token)]
    issues += [f"Added number: {token}" for token in written if token in added and is_number(token)]
    for text in dict.fromkeys(" ".join(text.split()) for text in soup.stripped_strings):
        words = [token for token in dict.fromkeys(tokens(text)) if token in added and not is_number(token)]
        if words:
            quote = text if len(text) <= 120 else text[:120] + "…"
            issues.append(f"Added words, not in the PDF: “{quote}” ({', '.join(words[:6])})")
    lost = [token for token in missing if not is_number(token)]
    if lost:
        issues.append(f"Missing words: {', '.join(lost[:8])}")
    total = sum(count for token, count in source.tokens.items() if is_number(token))
    return _result(name, issues, f"All {source.tokens.total() - total} words and {total} numbers match the PDF")


def _numbers(line: list[Word]) -> list[tuple[str, Word]]:
    return [(token, word) for word in line for token in tokens(word.text) if is_number(token)]


def check_columns(markup: str, source: Source) -> dict:
    name = "Columns"
    table = main_table(body_of(markup))
    if table is None:
        return {**_skipped(name, ""), "status": "failed", "issues": ["The HTML has no table."]}
    grid = table_grid(table)

    # Find each HTML row's numbers in the PDF, in order from top to bottom.
    placed: dict[int, list[tuple[str, Word, int]]] = {}  # column -> (number, its place, row)
    issues, headers, first_line, at = [], len(grid), None, 0
    # Two values in one cell means that two columns or rows were joined.
    issues += [f"Row “{row[0][0][:40]}” has two values in one cell: {text}" for row in grid
               for text, start in row if start and TWO_VALUES.fullmatch(text)]
    for y, row in enumerate(grid):
        cells = [(x, text, [token for token in tokens(text) if is_number(token)]) for x, (text, start) in enumerate(row) if start and x]
        numbers = [(x, found) for x, text, found in cells if VALUE_CELL.fullmatch(text) and len(found) == 1]
        dated = [(x, found) for x, _, found in cells if found]  # also cells such as "June 30, 2026"
        if not numbers or all(YEAR.fullmatch(found[0]) for _, found in dated):
            continue
        for values in (dated, numbers):
            wanted = [token for _, found in values for token in found]
            match = next((index for index in range(at, len(source.lines))
                          if [token for token, _ in _numbers(source.lines[index])][-len(wanted):] == wanted), None)
            if match is not None:
                break
        else:
            issues.append(f"Row “{row[0][0][:50]}” doesn't match a row in the PDF")
            continue
        line_numbers = [token for token, _ in _numbers(source.lines[match])]
        written = [token for text, start in row if start for token in tokens(text) if is_number(token)]
        if values is not dated and Counter(line_numbers) == Counter(written):
            issues.append(f"Row “{row[0][0][:50]}” has its numbers in a different order than the PDF")
        if first_line is None:
            headers, first_line = y, match
        words = iter(_numbers(source.lines[match])[-len(wanted):])
        for x, found in values:
            places = [next(words)[1] for _ in found]
            word = Word(row[x][0], places[0].x0, places[-1].x1)
            placed.setdefault(x, []).append((row[x][0], word, y))
        at = match + 1
    if not placed:
        return _result(name, issues, "") if issues else _skipped(name, "This table has no columns of numbers")

    centers = {x: median((word.x0 + word.x1) / 2 for _, word, _ in found) for x, found in placed.items()}
    order = sorted(placed)
    if any(centers[left] >= centers[right] for left, right in zip(order, order[1:])):
        issues.append("The columns are in a different order than on the page")
    for x, found in placed.items():
        for token, word, y in found:
            center = (word.x0 + word.x1) / 2
            nearest = min(centers, key=lambda column: abs(centers[column] - center))
            if nearest != x and abs(centers[nearest] - center) + 6 < abs(centers[x] - center):
                issues.append(f"{token} in row “{grid[y][0][0][:40]}” is in the wrong column")

    # Headers: each word of a header must be printed over the columns that the header covers.
    edges = {}
    for index, x in enumerate(order):
        left = (centers[order[index - 1]] + centers[x]) / 2 if index else min(word.x0 for _, word, _ in placed[x]) - 40
        right = (centers[x] + centers[order[index + 1]]) / 2 if index + 1 < len(order) else max(word.x1 for _, word, _ in placed[x]) + 40
        edges[x] = (left, right)
    top = first_line
    while top > 0 and not source.prose[top - 1]:
        top -= 1
    above = [(token, place) for line, places in zip(source.lines[top:first_line], source.over[top:first_line])
             for word, place in zip(line, places) for token in tokens(word.text)]
    for y in range(headers):
        for x, (text, start) in enumerate(grid[y]):
            if not start or not text or x == 0:
                continue
            end = x
            while end + 1 < len(grid[y]) and grid[y][end + 1] == (text, False):
                end += 1
            covered = [edges[column] for column in range(x, end + 1) if column in edges]
            if not covered:
                continue
            left, right = min(edge[0] for edge in covered), max(edge[1] for edge in covered)
            for token in tokens(text):
                places = [place for found, place in above if found == token]
                if places and not any(place[0] < right and place[1] > left for place in places):
                    under = next((number for number, _, _ in placed[next(c for c in range(x, end + 1) if c in edges)]), "")
                    issues.append(f"Header “{text[:50]}” is over the wrong column ({under})")
                    break
    return _result(name, issues, f"All {len(order)} columns of numbers and their headers match their place on the page")


def check_table(markup: str, source: Source) -> list[dict]:
    return [check_words(markup, source), check_columns(markup, source)]
