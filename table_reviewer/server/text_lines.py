"""Printed lines from PDF words: which lines wrapped, which stand alone, and how to rejoin them.

A word is (x0, y0, x1, y1, text, block, line, bold) in points from the page's top-left. No PDF library
is needed here, so both the API server and the PyMuPDF scripts can use it.
"""

import re

_LABELLED = re.compile(r"^[A-Z][^:.;]{2,60}:\s")
BULLETS = "\u2022\u00b7\u25aa"


def lines_of(words):
    """Words grouped into printed lines, top to bottom."""
    lines = []
    for w in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        mid = (w[1] + w[3]) / 2
        if lines and abs(mid - lines[-1]["mid"]) <= 0.5 * (w[3] - w[1]):
            lines[-1]["words"].append(w)
        else:
            lines.append({"mid": mid, "words": [w]})
    return [_line(sorted(line["words"], key=lambda w: w[0])) for line in lines]


def segments_of(words):
    """The page's own text segments: like printed lines, but a side heading stays apart from its paragraph."""
    printed = {}
    for w in words:
        printed.setdefault((w[5], w[6]), []).append(w)
    marks = [ws for ws in printed.values() if len(ws) == 1 and ws[0][4] in BULLETS]
    texts = [ws for ws in printed.values() if not (len(ws) == 1 and ws[0][4] in BULLETS)]
    for ws in marks:  # some PDFs store a bullet apart from its text
        m = ws[0]
        beside = [t for t in texts if 0 < t[0][0] - m[0] < 40 and abs((t[0][1] + t[0][3]) - (m[1] + m[3])) < m[3] - m[1]]
        if beside:
            min(beside, key=lambda t: t[0][0]).insert(0, m)
        else:
            texts.append(ws)
    lines = sorted((_line(ws) for ws in texts), key=lambda s: (s["top"], s["left"]))
    for s in lines:
        if s["text"][0] in BULLETS:
            s["mark"], s["mark_left"] = s["text"][0], s["words"][0][0]
        elif _is_dash(s["words"]):
            s["mark"], s["mark_left"] = "-", s["words"][0][0]
    for s in lines:
        if s.get("mark") == "-":
            s["left"] = s["words"][1][0]
    return lines


def _is_dash(words):
    """True for a dash used as a list mark: set apart by more than a normal space, unlike one in a wrapped line."""
    if len(words) < 3 or words[0][4] not in "-\u2013":
        return False
    space = min(b[0] - a[2] for a, b in zip(words[1:], words[2:]))
    return words[1][0] - words[0][2] > 1.25 * max(space, 1)


def style_runs(text, words):
    """`text` cut into (part, bold, italic), read from the words it was printed with."""
    letters = [(ch, bool(len(w) > 7 and w[7]), bool(len(w) > 8 and w[8])) for w in words for ch in w[4]]
    wanted = "".join(text.split())
    start = "".join(ch for ch, *_ in letters).find(wanted)
    if start < 0 or not wanted:
        return [(text, False, False)]
    runs, at = [], start
    for ch in text:
        style = runs[-1][1:] if ch.isspace() and runs else letters[min(at, len(letters) - 1)][1:]
        if not ch.isspace():
            at += 1
        if runs and tuple(runs[-1][1:]) == tuple(style):
            runs[-1][0] += ch
        else:
            runs.append([ch, *style])
    return [tuple(r) for r in runs]


def gutter_of(segments, width):
    """The x between two columns of running text, or None if the page has one column."""
    best = None
    for x in range(int(0.38 * width), int(0.62 * width), 2):
        left = [s for s in segments if s["right"] <= x]
        right = [s for s in segments if s["left"] >= x]
        across = len(segments) - len(left) - len(right)
        if len(left) < 8 or len(right) < 8 or across > 0.15 * len(segments):
            continue
        # Side headings and labels are short; columns of text mostly fill their width.
        narrow = min(sorted(s["right"] - s["left"] for s in side)[len(side) // 2] for side in (left, right)) / width
        # Short lines are still columns if the two sides don't share rows, as labels and their values would.
        level = sum(any(abs(a["top"] - b["top"]) <= 2 for b in right) for a in left) / len(left)
        if narrow < 0.12 or (narrow < 0.24 and level > 0.4):
            continue
        if best is None or across < best[0]:
            best = (across, x)
    return best and best[1]


def reading_key(segments, width):
    """A sort key putting a two-column page in reading order: down the left column, then the right."""
    x = gutter_of(segments, width)
    across = sorted(s["top"] for s in segments if x and s["left"] < x < s["right"])

    def key(left, top, right):
        if not x:
            return (0, 0)
        if left < x < right:
            return (2 * sum(t < top - 1 for t in across) + 1, 0)
        return (2 * sum(t <= top for t in across), int(left >= x))

    return key


def _line(words):
    longest = max(words, key=lambda w: len(w[4]))
    level = [w for w in words if w[3] - w[1] <= 1.5 * (longest[3] - longest[1])]  # not a stray oversized mark
    return {
        "words": words,
        # Wrapped lines of a bullet line up with its text, not with the bullet.
        "left": words[1][0] if len(words) > 1 and words[0][4] in BULLETS else min(w[0] for w in words),
        "top": min(w[1] for w in level),
        "right": max(w[2] for w in words),
        "bottom": max(w[3] for w in level),
        "text": " ".join(w[4] for w in words),
        "bold": all(len(w) > 7 and w[7] for w in words),
    }


def starts_after_gap(line, previous):
    return line["top"] - previous["bottom"] > 0.25 * (line["bottom"] - line["top"])


def join(a, b):
    """Rejoin a wrapped line. A hyphen at the line's end stays, with no space: "out-of-" + "network"."""
    glue = "" if re.search(r"\w[-\u2010\u2011]$", a) and re.match(r"\w", b) else " "
    return f"{a}{glue}{b}" if a else b


def _fits_above(line, previous, right):
    """True if this line's first word would have fit on the line above, so the break was deliberate."""
    first = line["words"][0]
    if first[4][0].islower() and previous["text"][-1] not in ".:;":
        return False  # mid-sentence, however short the line above
    return previous["right"] + 3 + (first[2] - first[0]) <= right - 0.5


def runs_of(segments):
    """Segments grouped into unbroken blocks with one left edge. Marks each line that starts afresh as "hard"."""
    runs = []
    for s in segments:
        for run in reversed(runs):
            last = run[-1]
            if abs(last["left"] - s["left"]) <= 2 and s["top"] > last["top"] and not starts_after_gap(s, last):
                run.append(s)
                break
        else:
            runs.append([s])
    for run in runs:
        own = max(s["right"] for s in run)
        page = max(s["right"] for s in segments if abs(s["left"] - run[0]["left"]) <= 3)
        pairs = list(zip(run, run[1:]))
        early = [_fits_above(b, a, own) for a, b in pairs]
        # Several lines stopping early means a list of short lines. Then the page's margin decides, because
        # the block's own longest line says nothing about where text would wrap.
        is_list = bool(pairs) and sum(early) >= 0.25 * len(pairs)
        # Several lines opening with "Label:" are separate entries even when one runs to the margin.
        labelled = sum(bool(_LABELLED.match(s["text"])) for s in run)
        run[0]["hard"] = True
        bulleted = any(s.get("mark") for s in run)  # then an unmarked line continues the item above
        for (a, b), stops_early in zip(pairs, early):
            b["hard"] = (
                stops_early
                or bool(b.get("mark"))
                or (is_list and not bulleted and _fits_above(b, a, page))
                or (labelled >= 2 and bool(_LABELLED.match(b["text"])))
            )
    return runs


def entries_of(words, right=None):
    """The separate lines of a cell, wrapped ones rejoined: [{"left", "mark", "text", "words"}].

    A visible gap or a list mark starts a new one. With the column's right edge, so does a line that would have
    fit on the one above.
    """
    lines = []
    for line in lines_of(words):  # bullets printed side by side are separate entries
        starts = [i for i, w in enumerate(line["words"]) if w[4][0] in BULLETS and i] if line["text"][0] in BULLETS else []
        cuts = [0, *starts, len(line["words"])]
        lines += [_line(line["words"][a:b]) for a, b in zip(cuts, cuts[1:])]
    out, previous = [], None
    for line in lines:
        x = line["words"][0][0]
        mark = line["text"][0] if line["text"][0] in BULLETS else ""
        if _is_dash(line["words"]):
            mark = "-"
        if not previous or mark or starts_after_gap(line, previous) or (right is not None and _fits_above(line, previous, right)):
            out.append({"left": x, "mark": mark, "text": line["text"], "words": list(line["words"])})
        else:
            out[-1]["text"] = join(out[-1]["text"], line["text"])
            out[-1]["words"] += line["words"]
        previous = line
    return out


def text_of(words, right=None):
    return "\n".join(e["text"] for e in entries_of(words, right))


def styled_entries(words, right=None):
    """The same for HTML: [(left, mark, style runs)] with the marks taken off the text."""
    return [
        (e["left"], e["mark"], style_runs(e["text"][1:].strip() if e["mark"] else e["text"], e["words"]))
        for e in entries_of(words, right)
    ]


def full_lines(words, segments):
    """Lines of one column with only the wrapped ones rejoined. `segments` is the whole page, already in runs."""
    hard = {id(w) for s in segments if s.get("hard") for w in s["words"][:1]}
    out = []
    for line in lines_of(words):
        if not out or any(id(w) in hard for w in line["words"]):
            out.append(line["text"])
        else:
            out[-1] = join(out[-1], line["text"])
    return out
