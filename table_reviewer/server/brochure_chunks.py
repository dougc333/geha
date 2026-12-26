"""Write a dental brochure's text as chunks.md: one chunk per heading, long ones split between paragraphs.

python brochure_chunks.py PAGES_FOLDER OUT_FILE YEAR
Also writes chunks.json beside it for the app. Questions a member might ask are read from sample_questions.json in the
same folder: {"chunk heading": ["question", ...]}. They are for matching searches, not for answering.
Left out: the contents pages, page footers and the procedure rows, which the dental_procedures table holds.
"""

from __future__ import annotations

import html
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from compare_years import Brochure
from page_text import in_printed_order
from side_headings import snake

LONGEST = 1800
PLAN = "GEHA Connection Dental Federal (FEDVIP)"
_FOOTER = re.compile(r"^(\d{1,2}|20\d\d G\.E\.H\.A Connection Dental Federal\W*|[Ee]nroll at www\.BENEFEDS\.gov|Current Dental Terminology © .*|<!-- image -->|```)$")
_EVENT_LINE = re.compile(r"(From Not Enrolled|Increase Enrollment|Decrease Enrollment|Cancel:|Change from One Plan)")
_OFFER = re.compile(r"([A-Z][^.()]{4,60}?) (\(\d{3}\) \d{3}-\d{4}( www\.\S+)?)$")
_MARKS = ("- ", "1. ", "2. ", "3. ", "4. ", "5. ")
# Headings that start a part of the brochure without a section number.
_PARTS = ("Introduction", "FEDVIP Program Highlights", "How We Have Changed", "Non-FEDVIP Benefits", "Stop Health Care Fraud", "Summary of Benefits", "Rating Information")


def _clean(line: str) -> str:
    line = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", html.unescape(line).replace("\\_", "_"))
    return " ".join(line.split())


def _blocks(md: str) -> list[tuple[str, str, str]]:
    """(kind, heading, text) for each heading, paragraph, bullet and two-column table row of a page."""
    out: list[tuple[str, str, str]] = []
    fence = False
    for raw in md.split("\n"):
        fence ^= raw.startswith("```")
        line = _clean(raw)
        if not line or _FOOTER.match(line) or re.match(r"^\|[-| ]+\|$", line):
            continue
        if line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split(" | ")]
            out.append(("row", cells[0], " | ".join(cells[1:])))
        elif line.startswith("#") and not line.endswith(".") and len(line) < 100:
            out.append(("heading", line.lstrip("# "), ""))
        else:
            line = line.lstrip("# ")
            last = out[-1] if out else None
            if last and last[0] in ("text", "item") and line[0].islower() and not re.search(r"[.:;!?]$", last[2]) and not line.startswith("www"):
                out[-1] = (last[0], "", f"{last[2]} {line}")
            else:
                out.append(("item" if line.startswith(_MARKS) else "text", "", line))
    return out


def _letters(text: str) -> str:
    return re.sub(r"\W", "", text)


def _entries(cell: dict[str, Any]) -> list[str]:
    out = []
    for _, mark, runs in cell["entries"]:
        text = " ".join("".join(r[0] for r in runs).split())
        text = text.lstrip("•- ") if mark else text
        out.append(f"{'  - ' if mark == '-' else '- ' if mark else ''}{text}")
    return out


def _split(lines: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
    """Pieces under LONGEST characters, broken between paragraphs, before a numbered step or a worked example."""
    size = lambda part: sum(len(t) for _, t in part)  # noqa: E731
    if size(lines) <= LONGEST or any(t.startswith("| State") for _, t in lines):  # a lookup chart stays whole
        return [lines]
    groups: list[list[tuple[int, str]]] = []  # lines that stay together: a step with its bullets, "...:" with what follows
    step = False
    for n, line in lines:
        numbered = bool(re.match(r"\d\. ", line))
        if groups and (step and line.startswith("- ") or groups[-1][-1][1].endswith(":") and not numbered or line.startswith("*Position") or groups[-1][-1][1].startswith("**")):
            groups[-1].append((n, line))
        else:
            step = numbered
            groups.append([(n, line)])
    groups = [g for group in groups for g in ([group] if size(group) <= LONGEST else [[x] for x in group])]
    parts: list[list[tuple[int, str]]] = [[]]
    for group in groups:
        fresh = group[0][1].startswith(("Example:", "Standard Option Benefits: Class A"))
        fresh = fresh or bool(parts[-1]) and parts[-1][-1][1].startswith("*Position")  # the chart and its footnote end a part
        if parts[-1] and (fresh or size(parts[-1]) + size(group) > LONGEST):
            parts.append([])
        parts[-1] += group
    if len(parts) > 1 and size(parts[-1]) < 200:
        parts[-2] += parts.pop()
    return parts


def _grid(head: list[str], rows: list[list[str]]) -> str:
    return "\n".join("| " + " | ".join(r) + " |" for r in [head, ["---"] * len(head), *rows])


def _events_chart(book: Brochure) -> list[tuple[int, str]]:
    """The life events with one row each, instead of the brochure's block per event."""
    columns = {"not_enrolled_to_enrolled": "From not enrolled to enrolled", "increase_enrollment": "Increase enrollment type",
               "decrease_enrollment": "Decrease enrollment type", "cancel": "Cancel", "change_plan": "Change from one plan to another"}
    rows, notes, page = [], [], 0
    for event, row in book.life_events().items():
        page = row["page"]
        where = row.get("condition_applies_to") or [c for c in columns if row["condition"] and row[c] == "Yes"]
        rows.append([event + ("*" if row["footnote"] else "")] + [f"{row[c]} ({row['condition']})" if c in where else row[c] for c in columns])
        if row["footnote"]:
            notes.append(f"*{row['footnote']}")
    return [(page, _grid(["Qualifying life event", *columns.values()], rows)), *((page, n) for n in notes)] if rows else []


def _rate_chunks(book: Brochure, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """The two charts at the back, each with the sentence that sends the reader to it."""
    areas, page = [], 0
    for n, _, segs, tables in book.pages:
        if any(s["text"].startswith("Premium Rating Areas") for s in segs):
            for row in (r for t in tables for r in t["table"]["rows"]):
                cells = [" ".join(c["text"].split()) if c else "" for c in row]
                for i in range(0, len(cells) - 2, 3):
                    if cells[i + 2].isdigit():
                        areas.append([re.sub(r"^(Interna-\s?tional|INTL)$", "International", cells[i]), *cells[i + 1 : i + 3]])
                        page = n
    rates = book.rates()
    charts = [(page, _grid(["State", "ZIP code (first three digits)", "Rating area"], sorted(areas, key=lambda a: a[0] == "International" and "~" or a[0])))]
    premiums = []
    for option in ("High", "Standard"):
        head = ["Rating area"] + [f"{t}, {c.lower()}" for c in ("Bi-Weekly", "Monthly") for t in ("Self Only", "Self Plus One", "Self and Family")]
        rows = [[str(a)] + [rates[f"{option}, area {a}, {t}, {c}"]["premium"] for c in ("Bi-Weekly", "Monthly") for t in ("Self Only", "Self Plus One", "Self and Family")] for a in range(1, 6)]
        premiums += [(rates[f"{option}, area 1, Self Only, Monthly"]["page"], x) for x in (f"**{option} Option premiums**", _grid(head, rows))]
    first = [x for x in lines if "second chart" not in x[1]]
    second = [x for x in lines if "second chart" in x[1]]
    return [{"title": "Rating areas by state and ZIP code", "lines": first + charts}, {"title": "Premium rates by rating area", "lines": second + premiums}]


def read_chunks(folder: Path) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    book = Brochure(folder)
    contents = {n for n, _, segs, _ in book.pages if any(s["text"].count(".") > 40 for s in segs)}
    section = title = ""

    def start(name: str) -> None:
        nonlocal title
        title = name
        chunks.append({"section": section, "title": name, "lines": []})

    def add(line: str, page: int) -> None:
        chunks[-1]["lines"].append((page, line))

    # For a heading beside its text, the right-hand column as printed.
    beside = {(v["page"], re.sub(r"_page_\d+$|_continued.*$|_definition$", "", k)): v["text"] for k, v in book.sections().items()}
    in_five = False
    for n, _, segs, tables in book.pages:
        if n in contents:
            continue
        heads = [c["text"] for t in tables for r in t["table"]["rows"] for c in r if c and c["header"]]
        if any("Section 5 Dental Services" in h for h in heads):
            in_five, group = True, ""
        if any(s["text"].startswith("Section 6") for s in segs if s["bold"]):
            in_five = False
        if in_five:
            for cell in (c for t in tables for r in t["table"]["rows"] for c in r if c):
                text = " ".join(cell["text"].split())
                if cell["header"]:
                    if m := re.search(r"Class ([A-D]) (\w+)", text):
                        group = m[0]
                        section = f"Section 5 Dental Services and Supplies, {group}"
                    elif not text.startswith("Current Dental"):
                        category = re.sub(r"\s*\(cont\.\)$", "", text)
                    continue
                if re.match(r"\*?D\d{4}\b", text):
                    continue
                lines = _entries(cell)
                if text.startswith(("Important things", "You Pay")):
                    at = next((i for i, l in enumerate(lines) if l.startswith("You Pay")), len(lines))
                    for name, part in ((f"{group}: important things to keep in mind", lines[:at]), (f"{group}: what you pay", lines[at:])):
                        if part:
                            start(name)
                            [add(l, n) for l in part]
                    continue
                name = f"{group}: {category}, " + ("not covered" if text.startswith("Not covered") else "rules and limits")
                same = next((c for c in chunks if c["section"] == section and c["title"] == name), None)
                if not same:
                    start(name)
                    same = chunks[-1]
                same["lines"] += [(n, l) for l in lines]
            continue
        events = False
        whole = n == 1 or any(s["text"].startswith("How We Have Changed For") for s in segs)
        here = _letters("".join(s["text"] for s in segs))
        # The rate charts are added whole by _rate_chunks. Other pages are read from the PDF's text, not page.md, which
        # changes with the boxes drawn.
        rates = tables and any(s["text"].startswith(("Premium Rating Areas by", "High and Standard Rates")) for s in segs)
        blocks = [] if rates else _blocks(in_printed_order(segs, [], 612, 792).export_to_markdown())
        if whole:
            section = "Cover" if n == 1 else "How We Have Changed"
            start("Cover page" if n == 1 else blocks[0][1])
            for kind, head, text in blocks:
                if head != title:
                    add(f"**{head}**" if kind == "heading" else text, n)
            continue
        for kind, head, text in blocks:
            if head.startswith("Qualifying Life Event:") or events and _EVENT_LINE.match(text):
                events = True
                continue
            offer = _OFFER.match(text) if kind == "text" else None
            if offer:  # a name and its phone number printed on one line
                start(offer[1])
                add(offer[2], n)
            elif kind == "heading":
                if re.match(r"Section \d", head) or head.startswith(_PARTS):
                    section = head
                start(head)
            elif kind == "row":
                if head.startswith("Qualifying Life Event:"):
                    events = True
                # The life events and rate charts are added whole elsewhere; the other tables are heading and text.
                if events or " | " in text or not text:
                    continue
                start(head)
                printed = beside.get((n, snake(head)))
                if not printed:
                    print(f"page {n}: {head!r} read from Docling's table", file=sys.stderr)
                for line in (printed or text).split("\n"):
                    if not printed or _letters(line)[:60] in here:  # a section that runs on is read again on its next page
                        add(line, n)
            elif events and text.startswith("*"):
                continue
            else:
                add(text, n)
                if text.startswith("The following chart lists the QLEs"):
                    chunks[-1]["lines"] += _events_chart(book)
    out = []
    for c in chunks:
        charts = c["title"].startswith("How to find your rate")
        out += [{"section": c["section"], **x} for x in _rate_chunks(book, c["lines"])] if charts else [c]
    return out


def _pages(lines: list[tuple[int, str]]) -> list[int]:
    found = sorted({n for n, _ in lines})
    events = any(t.startswith("| Qualifying life event |") for _, t in lines)  # this chart fills the pages in between
    return list(range(found[0], found[-1] + 1)) if events else found


def finish(chunks: list[dict[str, Any]], names: dict[str, list[str]]) -> list[dict[str, Any]]:
    out, waiting, opening = [], "", []
    printed = Counter(c["title"] for c in chunks if c["lines"])
    seen: dict[tuple[str, str], int] = {}
    for c in chunks:
        if not c["lines"]:
            waiting = c["title"] if c["title"] != c["section"] else ""
            continue
        if len(c["lines"]) == 1 and len(c["lines"][0][1]) < 80 and c["lines"][0][1].endswith(":"):  # only introduces the next heading
            opening = c["lines"]
            continue
        c["lines"], opening = opening + c["lines"], []
        c["title"] = c["title"].rstrip(":")
        name = f"{waiting}, {c['title']}" if waiting else c["title"]
        waiting = ""
        if options := names.get(c["title"]):
            i = seen[(c["section"], c["title"])] = seen.get((c["section"], c["title"]), -1) + 1
            name = options[i]
        elif c["section"].startswith("Section 9"):
            name = f"Definition: {name}"
        elif printed[c["title"]] > 1:
            name = f"{name} ({c['section']})"
        parts = _split(c["lines"])
        for i, lines in enumerate(parts, 1):
            out.append({"section": c["section"], "title": name + (f" (part {i} of {len(parts)})" if len(parts) > 1 else ""), "pages": _pages(lines), "lines": [t for _, t in lines]})
    return out


def write(chunks: list[dict[str, Any]], year: int) -> str:
    out = [
        f"# Chunks: {year} GEHA dental plan brochure", "",
        f"Source: `{year}-geha-dental-plan-brochure.pdf`. {len(chunks)} chunks, one per heading; text over {LONGEST:,} characters is split into parts. Page numbers are PDF pages.", "",
        "Not included: the table of contents, and the procedure codes, which are in the `dental_procedures` table.", "",
    ]
    item = lambda t: t.lstrip().startswith("- ")  # noqa: E731
    for c in chunks:
        out += [
            "---", "", f"## {c['title']}", "",
            f"- chunk_id: `{c['chunk_id']}`", f"- plan: {PLAN}, {year}", f"- section: {c['section']}", f"- pages: {', '.join(map(str, c['pages']))}",
            *(["- sample_questions:", *(f"  - {q}" for q in c["questions"])] if c["questions"] else []), "",
        ]
        for j, line in enumerate(c["lines"]):
            if j and not (item(line) and item(c["lines"][j - 1])):
                out.append("")
            out.append(line)
        out.append("")
    return "\n".join(out)


# Two items printed under the same name.
SAME_NAME = {"Smile Brilliant\u00ae": ["Smile Brilliant\u00ae teeth whitening", "Smile Brilliant\u00ae electric toothbrush"]}

if __name__ == "__main__":
    folder, target, year = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    found = finish(read_chunks(folder), SAME_NAME)
    asked = target.with_name("sample_questions.json")
    questions = json.loads(asked.read_text(encoding="utf-8")) if asked.exists() else {}
    for i, c in enumerate(found, 1):
        c["chunk_id"], c["questions"] = f"dental-{year}-{i:03d}", questions.pop(c["title"], [])
    if questions:
        print("No chunk has these headings any more:", ", ".join(questions), file=sys.stderr)
    target.write_text(write(found, year), encoding="utf-8")
    listed = [{"chunk_id": c["chunk_id"], "heading": c["title"], "section": c["section"], "pages": c["pages"], "questions": c["questions"]} for c in found]
    target.with_suffix(".json").write_text(json.dumps(listed, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{len(found)} chunks written to {target}")
