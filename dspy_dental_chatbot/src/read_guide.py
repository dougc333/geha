"""Reads the ZIP and premium tables of a GEHA dental benefits guide straight from the PDF's own table lines, into rates_<year>.json.

    python3 read_guide.py 2026-geha-dental-benefits-guide.pdf 2026        needs: pip install pymupdf
"""
import json
import re
import sys
from pathlib import Path

import pymupdf

COVERS = ("Self Only", "Self Plus One", "Self and Family")


def numbers(spec: str) -> list[list[int]]:
    """'205-212, 214' -> [[205, 212], [214, 214]]"""
    parts = [part.strip() for part in spec.replace("\n", " ").split(",") if part.strip()]
    assert all(re.fullmatch(r"\d{3}(-\d{3})?", part) for part in parts), spec
    return [[int(part[:3]), int(part[-3:])] for part in parts]


def zip_rows(page) -> list[dict]:
    """The state and code are printed at the middle height of their row, so a row's ZIP lines are the ones whose average height is the state's."""
    words = [((w[1] + w[3]) / 2, w[0], w[4]) for w in page.get_text("words")]
    top = max(y for y, _, text in words if text in ("code", "region") and y < page.rect.height / 3)
    body = sorted(w for w in words if w[0] > top + 4)
    states = [w for w in body if re.fullmatch(r"[A-Z]{2}|INTL", w[2])]
    lefts = []
    for x in sorted(x for _, x, _ in states):
        if not lefts or x - lefts[-1] > 60:
            lefts.append(x)
    rows = []
    for index, left in enumerate(lefts):
        right = lefts[index + 1] - 15 if index + 1 < len(lefts) else page.rect.width
        inside = [w for w in body if left - 15 <= w[1] < right]
        names = [w for w in inside if w in states]
        codes = [w for w in inside if re.fullmatch(r"[1-5]", w[2])]
        lines = []
        for y, x, text in (w for w in inside if w not in names and w not in codes):
            if lines and abs(lines[-1][0] - y) < 3:
                lines[-1][1].append((x, text))
            elif names[0][0] - 40 < y < names[-1][0] + 40:
                lines.append((y, [(x, text)]))
        lines = [(y, " ".join(text for _, text in sorted(parts))) for y, parts in lines]
        for y, _, state in names:
            count = next(n for n in range(1, len(lines) + 1) if abs(sum(line[0] for line in lines[:n]) / n - y) < 2.5)
            spec, lines = " ".join(line[1] for line in lines[:count]).replace("- ", "-"), lines[count:]
            code, = [int(c[2]) for c in codes if abs(c[0] - y) < 3]
            rest = bool(re.fullmatch(r"(Rest of|Entire) (state|area)|International", spec))
            rows.append({"state": state, "prefixes": [] if rest else numbers(spec), "rest": rest, "code": code})
        assert not [line for line in lines if re.match(r"\d{3}\b(?!\d)|Rest|Entire", line[1])], lines          # only the page footer may be left over
    return rows


def read(path: str) -> dict:
    zips, premiums, pages = [], {}, {}
    for page in pymupdf.open(path):
        text = page.get_text()
        if "First 3 digits" in text:
            pages["zip"] = page.number + 1
            zips = zip_rows(page)
        elif "Self Plus One" in text and len(re.findall(r"\$\d+\.\d\d", text)) >= 60:
            pages["premium"] = page.number + 1
            plan = status = ""
            for block in re.split(r"(?=Self Only|Self Plus One|Self and Family)", text):          # in reading order: headings, then rows of five amounts
                cover, money = next((name for name in COVERS if block.startswith(name)), ""), re.findall(r"\$(\d+\.\d\d)", block)
                if cover and len(money) == 5:
                    for code, amount in enumerate(money, 1):
                        key = f"{plan}|{status}|{cover}|{code}"
                        assert plan and status and key not in premiums, key
                        premiums[key] = round(float(amount) * 100)
                after = re.sub(r"Biweekly rates are only[^\n]*", "", block.rpartition("$")[2] if money else block)
                plan = (re.findall(r"\b(high|standard)\b", after, re.I) or [plan])[-1].title()
                status = {"e": "Employed", "r": "Retired"}[found[-1][0].lower()] if (found := re.findall(r"\b(employed|retired)\b", after, re.I)) else status
    return {"source": Path(path).name, "pages": pages, "zips": zips, "premiums_in_cents": premiums}


if __name__ == "__main__":
    data = read(sys.argv[1])
    out = Path(__file__).parent / f"rates_{sys.argv[2]}.json"
    out.write_text(json.dumps(data, indent=None, separators=(",", ":")).replace('{"state"', '\n{"state"'))
    print(f"{out.name}: {len(data['zips'])} ZIP rows, {len(data['premiums_in_cents'])} premiums, PDF pages {data['pages']}")
