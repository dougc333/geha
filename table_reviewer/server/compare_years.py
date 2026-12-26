"""Read the same tables from several years of the dental brochure and list what changed.

python compare_years.py OUT_DIR YEAR=FOLDER [YEAR=FOLDER ...]
Each folder is a brochure's split pages. Everything printed is read, approved in the app or not.
"""

from __future__ import annotations

import html
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from box_tables import fields_table
from dental_procedures import read_procedures
from drawn_lines import drawn_tables
from life_events import life_event_row
from page_text import page_segments
from side_headings import side_heading_boxes
from text_lines import join, text_of

_QUIET = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u00ae": " "})


def plain(value: Any) -> str:
    """Text without the differences that don't change meaning: case, dash style, spacing, end punctuation."""
    text = "" if value is None else str(value)
    text = re.sub(r"G\.\s*E\.\s*H\.\s*A", "GEHA", text.translate(_QUIET).replace("-", " ").replace("\u00be", "3/4"))
    return " ".join(re.sub(r"[.,;:]+(?=\s|$)", "", text.lower()).split())


def _numbers(text: str) -> list[str]:
    words = r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve|once|twice)\b"
    return sorted(re.findall(rf"\$?\d[\d,.]*\d%?|\d%?|{words}", plain(text)))


def kind(old: str, new: str) -> str | None:
    """None if unchanged, else what sort of change it is."""
    if (old or "") == (new or ""):
        return None
    a, b = plain(old), plain(new)
    if a == b:
        return "format"
    rolled = lambda t: re.sub(r"\b20\d\d\b", "YEAR", t)  # noqa: E731
    if rolled(a) == rolled(b):
        return "year"
    return "amount" if _numbers(old) != _numbers(new) else "wording"


# ---- reading -------------------------------------------------------------------------------------------------------


class Brochure:
    def __init__(self, folder: Path) -> None:
        self.pages: list[tuple[int, list[Any], list[dict], list[dict[str, Any]]]] = []
        for page in sorted(folder.glob("page-*")):
            words = json.loads((page / "words.json").read_text(encoding="utf-8"))
            rules = json.loads((page / "rules.json").read_text(encoding="utf-8"))
            self.pages.append((int(page.name[5:]), words, page_segments(words), drawn_tables(rules, words, 612)))

    def life_events(self) -> dict[str, dict[str, Any]]:
        out = {}
        for n, _, segments, _ in self.pages:
            starts = [i for i, s in enumerate(segments) if s["text"].startswith("Qualifying Life Event:")]
            note = ""
            for s in segments:
                if note and s["hard"]:
                    break
                if note or (starts and s["text"].startswith("*")):
                    note = join(note, s["text"])
            for i in starts:
                table = fields_table(segments[i : i + 6])
                row = life_event_row({**table, "label": "life event", "page": n}, dict.fromkeys(
                    ("document_id", "document", "program", "plan", "plan_year")), None, note.lstrip("* "))
                keep = ("not_enrolled_to_enrolled", "increase_enrollment", "decrease_enrollment", "cancel", "change_plan", "condition", "footnote")
                out[row["event"]] = {**{k: row[k] for k in keep}, "page": n}
        return out

    def procedures(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        found, rules = read_procedures((n, tables) for n, _, _, tables in self.pages)
        out: dict[str, dict[str, Any]] = {}
        for p in found:
            key = p["code"] if p["code"] not in out else f"{p['code']} (second listing)"
            out[key] = {
                "class": p["group"][0], "category": _category(p["group"][2]), "description": p["description"],
                "limits": p["limits"], "alternate_benefit": "Yes" if p["alternate_benefit"] else "No", "page": p["page"],
            }
        shared = []
        for r in rules:
            text = re.sub(r"^Class [A-D] .{0,60}?Notes:\s*", "", " ".join(r["text"].split()))
            for part in _sentences(text):
                if part.strip():
                    shared.append({"class": r["group"][0], "category": _category(r["group"][2]), "rule": part.strip(), "page": r["page"]})
        return out, shared

    def benefit_rules(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
        """(what the member pays, the "Important things" bullets) for each class."""
        pays: dict[str, dict[str, Any]] = {}
        notes: list[dict[str, Any]] = []
        group = ""
        for n, _, _, tables in self.pages:
            for table in tables:
                for row in table["table"]["rows"]:
                    for cell in filter(None, row):
                        if cell["header"] and (named := re.search(r"Class ([A-D]) (\w+)", cell["text"])):
                            group = named[1]
                        if not group or not re.match(r"(Important things|You Pay)", cell["text"]) or len(cell["entries"]) < 3:
                            continue
                        paying, option = False, ""
                        for _, mark, runs in cell["entries"]:
                            text = "".join(r[0] for r in runs).strip()
                            if text.startswith("You Pay"):
                                paying = True
                            elif paying and mark != "-":
                                option = text.replace(" Option", "")
                            elif paying:
                                network, _, amount = text.partition(":")
                                pays[f"Class {group}, {option}, {network}"] = {"member_pays": amount.strip(), "page": n}
                            elif mark:
                                notes += [{"class": group, "category": "", "rule": t, "page": n} for t in _sentences(text)]
        return pays, notes

    def own_changes(self) -> str:
        """The brochure's own "How We Have Changed" page."""
        for _, _, segments, _ in self.pages:
            if any(s["text"].startswith("How We Have Changed For") and s["bold"] and s["left"] > 150 for s in segments):
                return " ".join(s["text"] for s in segments)
        return ""

    def rates(self) -> dict[str, dict[str, Any]]:
        out = {}
        for n, _, segments, tables in self.pages:
            if not any(s["text"] == "High and Standard Rates" for s in segments):
                continue
            words = [w for _, ws, _, _ in [p for p in self.pages if p[0] == n] for w in ws]
            lines: dict[int, list[Any]] = {}
            for w in words:
                lines.setdefault(round((w[1] + w[3]) / 4), []).append(w)
            option = ""
            for _, line in sorted(lines.items()):
                cells = [w[4] for w in sorted(line)]
                if "Bi-Weekly" in cells:
                    option = cells[0]
                if len(cells) == 7 and cells[0].isdigit() and all(c.startswith("$") for c in cells[1:]):
                    for i, amount in enumerate(cells[1:]):
                        tier = ("Self Only", "Self Plus One", "Self and Family")[i % 3]
                        out[f"{option}, area {cells[0]}, {tier}, {('Bi-Weekly', 'Monthly')[i // 3]}"] = {"premium": amount, "page": n}
        return out

    def rating_areas(self) -> dict[str, dict[str, Any]]:
        out = {}
        for n, _, segments, tables in self.pages:
            if not any(s["text"].startswith("Premium Rating Areas") for s in segments):
                continue
            for table in tables:
                for row in table["table"]["rows"]:
                    cells = [c["text"].replace("\n", " ").strip() if c else "" for c in row]
                    for i in range(0, len(cells) - 2, 3):
                        state, area, region = cells[i : i + 3]
                        if region.isdigit():
                            out[f"{state.replace('Interna- tional', 'International').replace('Interna-tional', 'International').replace('INTL', 'International')}, {plain(area)}"] = {"region": region, "page": n}
        return out

    def sections(self) -> dict[str, dict[str, Any]]:
        sizes = [(n, segments, (612.0, 792.0), [t["area"] for t in tables]) for n, _, segments, tables in self.pages]
        by_page = {n: (words, segments) for n, words, segments, _ in self.pages}
        out: dict[str, dict[str, Any]] = {}
        for b in side_heading_boxes(sizes):
            words = by_page[b["page"]][0]
            inside = [w for w in words if b["y0"] * 792 <= (w[1] + w[3]) / 2 <= b["y1"] * 792 and b["x0"] * 612 <= w[0]]
            column = min((w[0] for w in inside if w[0] > 150), default=0)
            text = text_of([w for w in inside if w[0] >= column - 2], max(w[2] for w in inside))
            name = re.sub(r"_page_\d+$", "", b["label"])
            name = re.sub(r"_continued.*$", "_continued", name)
            if name.endswith("_continued") and (first := name.removesuffix("_continued")) in out:
                out[first]["text"] += "\n" + text
            else:
                out[name if name not in out else b["label"]] = {"text": text, "page": b["page"]}
        return out


def _sentences(text: str) -> list[str]:
    """A rule's sentences, so text that only moved between bullets and paragraphs still lines up."""
    parts = re.split(r"\s*\u2022\s*|(?<=[a-z0-9)]\.)\s+(?=[A-Z])|\s+- (?=[A-Z])", " ".join(text.split()))
    return [p.strip() for p in parts if p.strip()]


def _category(name: str) -> str:
    return re.sub(r"^Diagnostic (and treatment )?services$", "Diagnostic services", name, flags=re.I)


# ---- comparing -----------------------------------------------------------------------------------------------------


def by_key(old: dict[str, dict[str, Any]], new: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    changes = []
    for key in [*old, *(k for k in new if k not in old)]:
        a, b = old.get(key), new.get(key)
        if not a or not b:
            row = a or b
            text = " | ".join(str(v) for k, v in row.items() if k != "page" and v)
            changes.append({"key": key, "field": "", "kind": "added" if b else "removed", "old": "" if b else text, "new": text if b else "",
                            "old_page": a and a["page"], "new_page": b and b["page"]})
            continue
        for field in a:
            if field != "page" and (k := kind(a[field], b[field])):
                changes.append({"key": key, "field": field, "kind": k, "old": a[field] or "", "new": b[field] or "", "old_page": a["page"], "new_page": b["page"]})
    return changes


def by_text(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rules have no key, so pair each with the most similar one in the same class and category."""
    pairs = sorted(
        ((SequenceMatcher(None, plain(a["rule"]), plain(b["rule"]), autojunk=False).ratio(), i, j)
         for i, a in enumerate(old) for j, b in enumerate(new) if (a["class"], a["category"]) == (b["class"], b["category"])),
        reverse=True,
    )
    left, right, match = set(range(len(old))), set(range(len(new))), {}
    for score, i, j in pairs:
        if score >= 0.55 and i in left and j in right:
            left.discard(i)
            right.discard(j)
            match[i] = j
    name = lambda r: f"Class {r['class']}" + (f", {r['category']}" if r["category"] else "")  # noqa: E731
    # A sentence found word for word elsewhere in the same class only moved.
    everything = lambda rows, c: " ".join(plain(r["rule"]) for r in rows if r["class"] == c)  # noqa: E731
    left = {i for i in left if plain(old[i]["rule"]) not in everything(new, old[i]["class"])}
    right = {j for j in right if plain(new[j]["rule"]) not in everything(old, new[j]["class"])}
    changes = []
    for i, a in enumerate(old):
        if i not in match and i not in left:
            continue
        b = new[match[i]] if i in match else None
        k = kind(a["rule"], b["rule"]) if b else "removed"
        if k:
            changes.append({"key": name(a), "field": "rule", "kind": k, "old": a["rule"], "new": b["rule"] if b else "", "old_page": a["page"], "new_page": b and b["page"]})
    changes += [{"key": name(new[j]), "field": "rule", "kind": "added", "old": "", "new": new[j]["rule"], "old_page": None, "new_page": new[j]["page"]} for j in sorted(right)]
    return changes


def read(brochure: Brochure) -> dict[str, Any]:
    procedures, category_rules = brochure.procedures()
    pays, notes = brochure.benefit_rules()
    return {
        "qualifying_life_events": brochure.life_events(), "dental_procedures": procedures, "dental_cost_share": pays,
        "premium_rates": brochure.rates(), "rating_areas": brochure.rating_areas(),
        "dental_class_rules": notes, "dental_category_rules": category_rules, "plan_sections": brochure.sections(),
    }


def _printed(data: dict[str, Any], group: str) -> set[str]:
    """Every sentence printed for a class, whether beside a procedure or in shared notes."""
    texts = [r["rule"] for r in data["dental_category_rules"] + data["dental_class_rules"] if r["class"] == group]
    texts += [s for p in data["dental_procedures"].values() if p["class"] == group and p["limits"] for s in _sentences(p["limits"])]
    return {plain(t) for t in texts}


def _named(data: dict[str, Any]) -> list[str]:
    names = {plain(f"{code.split()[0]} {p['description']}") for code, p in data["dental_procedures"].items()}
    return sorted(names, key=len, reverse=True)


def mark_moved(changes: dict[str, list[dict[str, Any]]], old: dict[str, Any], new: dict[str, Any]) -> None:
    """2027 prints many limits in a notes block instead of beside the code. Text that only moved isn't a change."""
    names = _named(old) + _named(new)

    def bare(sentence: str) -> str:
        text = plain(sentence)
        for name in names:
            text = text.replace(name, "")
        return " ".join(text.replace("for the following codes", "").split())

    def gone(text: str, year: dict[str, Any], group: str) -> list[str]:
        there = {bare(t) for t in _printed(year, group)}
        whole = " | ".join(sorted(there))
        lost = []
        for s in _sentences(text):
            b = bare(s)
            if b and b not in whole and not any(
                _numbers(b) == _numbers(t) and SequenceMatcher(None, b, t, autojunk=False).ratio() > 0.95 for t in there
            ):
                lost.append(s)
        return lost

    for change in changes["dental_procedures"]:
        if change["field"] == "limits" and change["kind"] in ("amount", "wording"):
            group = (new["dental_procedures"].get(change["key"]) or old["dental_procedures"][change["key"]])["class"]
            lost, gained = gone(change["old"], new, group), gone(change["new"], old, group)
            if not lost and not gained:
                change["kind"] = "moved"
            else:
                change["lost"], change["gained"] = lost, gained
    for change in changes["dental_category_rules"]:
        group = change["key"][6]
        if change["kind"] == "added" and not gone(change["new"], old, group) or change["kind"] == "removed" and not gone(change["old"], new, group):
            change["kind"] = "moved"


def compare(old: dict[str, Any], new: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    changes = {name: (by_text if isinstance(old[name], list) else by_key)(old[name], new[name]) for name in old}
    mark_moved(changes, old, new)
    return changes


# ---- report --------------------------------------------------------------------------------------------------------

_REAL = ("removed", "added", "amount", "wording")
_CSS = """body { font: 15px/1.5 -apple-system, "Segoe UI", Roboto, sans-serif; color: #1e293b; background: #fff; max-width: 1120px; margin: 0 auto; padding: 24px; }
h1 { font-size: 24px; margin: 0 0 4px; } h2 { font-size: 19px; margin: 36px 0 8px; } h3 { font-size: 15px; margin: 20px 0 6px; }
p { margin: 0 0 10px; } .note { color: #64748b; font-size: 13px; }
.wide { overflow-x: auto; } table { border-collapse: collapse; width: 100%; margin: 0 0 14px; font-size: 14px; }
th, td { border: 1px solid #cbd5e1; padding: 6px 9px; text-align: left; vertical-align: top; } th { background: #e2e8f0; }
td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
del { background: #fee2e2; color: #991b1b; } ins { background: #dcfce7; color: #166534; text-decoration: none; }
.tag { white-space: nowrap; font-size: 12px; font-weight: 600; } .no { color: #b45309; font-weight: 600; }
details { margin: 0 0 12px; } summary { cursor: pointer; font-weight: 600; }"""
_TAGS = {"removed": "Removed", "added": "Added", "amount": "Number or limit", "wording": "Wording"}


def _marked(old: str, new: str) -> str:
    """New text with removed words struck out and added words highlighted; long unchanged stretches are shortened."""
    a, b = old.split(), new.split()
    out = []
    ops = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    for n, (op, i, j, k, m) in enumerate(ops):
        if op == "equal":
            words = a[i:j]
            if len(words) > 24:
                head, tail = ([] if n == 0 else words[:10]), ([] if n == len(ops) - 1 else words[-10:])
                words = [*head, "\u2026", *tail]
            out.append(html.escape(" ".join(words)))
            continue
        if j > i:
            out.append(f"<del>{html.escape(' '.join(a[i:j]))}</del>")
        if m > k:
            out.append(f"<ins>{html.escape(' '.join(b[k:m]))}</ins>")
    return " ".join(out)


def _rows(changes: list[dict[str, Any]], own: str, listed: bool) -> str:
    out = []
    for c in sorted(changes, key=lambda c: (_REAL.index(c["kind"]), c["key"])):
        pages = " / ".join(str(p) if p else "\u2013" for p in (c["old_page"], c["new_page"]))
        field = f" ({c['field']})" if c["field"] not in ("", "rule", "text") else ""
        code = re.match(r"D\d{4}", c["key"])
        told = f"<td>{'Yes' if code and code[0] in own else '<span class=no>No</span>'}</td>" if listed else ""
        out.append(
            f"<tr><td><span class=tag>{_TAGS[c['kind']]}</span></td><td>{html.escape(c['key'].replace('_', ' ') if ' ' not in c['key'] else c['key'])}{field}</td>"
            f"<td>{_marked(c['old'], c['new'])}</td><td>{pages}</td>{told}</tr>"
        )
    return "\n".join(out)


def report(data: dict[str, Any], result: dict[str, Any], own: dict[str, str]) -> str:
    years = list(data)
    parts = [f"<h1>GEHA dental brochure: what changed, {years[0]} to {years[-1]}</h1>",
             '<p class="note">Read directly from the brochure PDFs. The 2026 and 2027 tables have not been approved in the reviewer yet. '
             "Page numbers are PDF pages.</p>", "<h2>Summary</h2>"]
    head = "".join(f"<th>Rows {y}</th>" for y in years) + "".join(f"<th>{p}</th>" for p in result)
    body = []
    for name in data[years[0]]:
        cells = "".join(f"<td class=num>{len(data[y][name])}</td>" for y in years)
        for period in result:
            real = [c["kind"] for c in result[period][name] if c["kind"] in _REAL]
            found = ", ".join(f"{real.count(k)} {_TAGS[k].lower()}" for k in _REAL if k in real)
            cells += f"<td>{found or 'No change'}</td>"
        body.append(f"<tr><td><strong>{name}</strong></td>{cells}</tr>")
    parts.append(f'<div class="wide"><table><tr><th>Table</th>{head}</tr>{"".join(body)}</table></div>')
    parts.append('<p class="note">Not counted: capital letters, dashes and punctuation, plan-year dates rolling forward, and limits that only moved '
                 "from beside a code to the notes block (2027 changed that layout).</p>")

    parts.append("<h2>Premium rates</h2>")
    rates = [data[y]["premium_rates"] for y in years]
    for cycle in ("Bi-Weekly", "Monthly"):
        rows = []
        for key in rates[0]:
            if not key.endswith(cycle):
                continue
            amounts = [r.get(key, {}).get("premium", "") for r in rates]
            value = [float(a.strip("$").replace(",", "")) if a else None for a in amounts]
            steps = "".join(f"<td class=num>{'%+.1f%%' % ((b / a - 1) * 100) if a and b and a != b else 'Same'}</td>" for a, b in zip(value, value[1:]))
            rows.append("<tr>" + "".join(f"<td>{p}</td>" for p in key.split(", ")[:3]) + "".join(f"<td class=num>{a}</td>" for a in amounts) + steps + "</tr>")
        titles = "".join(f"<th>{y}</th>" for y in years) + "".join(f"<th>{p}</th>" for p in result)
        parts.append(f"<details{' open' if cycle == 'Bi-Weekly' else ''}><summary>{cycle}</summary><div class=wide><table><tr><th>Option</th><th>Area</th><th>Tier</th>{titles}</tr>{''.join(rows)}</table></div></details>")

    for period, tables in result.items():
        later = period.split(" to ")[1]
        parts.append(f"<h2>{period}</h2>")
        for name, changes in tables.items():
            real = [c for c in changes if c["kind"] in _REAL]
            if not real or name == "premium_rates":
                continue
            listed = name == "dental_procedures"
            told = f"<th>In {later}'s own change list?</th>" if listed else ""
            parts.append(f"<h3>{name}</h3><div class=wide><table><tr><th>Change</th><th>Where</th><th>Text (<del>removed</del> <ins>added</ins>)</th>"
                         f"<th>Pages</th>{told}</tr>{_rows(real, own[later], listed)}</table></div>")
        same = [n for n, c in tables.items() if not any(x["kind"] in _REAL for x in c)]
        parts.append(f"<p><strong>No change:</strong> {', '.join(same)}</p>")
    body_html = "\n".join(parts)
    return (f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width">\n'
            f"<title>GEHA dental brochure changes</title>\n<style>\n{_CSS}\n</style>\n</head>\n<body>\n{body_html}\n</body>\n</html>\n")


if __name__ == "__main__":
    out, folders = Path(sys.argv[1]), dict(a.split("=", 1) for a in sys.argv[2:])
    brochures = {year: Brochure(Path(folder)) for year, folder in folders.items()}
    data = {year: read(b) for year, b in brochures.items()}
    names = list(data)
    result = {f"{a} to {b}": compare(data[a], data[b]) for a, b in zip(names, names[1:])}
    out.mkdir(parents=True, exist_ok=True)
    for year in names:
        (out / f"tables-{year}.json").write_text(json.dumps(data[year], indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "changes.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (out / "changes.html").write_text(report(data, result, {y: b.own_changes() for y, b in brochures.items()}), encoding="utf-8")
