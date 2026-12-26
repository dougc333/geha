"""Exact lookups in the reviewed tables. Each returns the brochure's rows with their page, or says plainly that nothing was found."""

from __future__ import annotations

import json
import re
import sqlite3
from functools import lru_cache

from chatbot import data

MOST = 12  # rows shown in full

# What members call a service -> the codes it means. The first match is used, so narrower wordings come first.
_EVERYDAY: list[tuple[str, str]] = [
    (r"deep clean|scaling|root plan", r"D434[126]"),
    (r"clean(?!.*denture)|prophy", r"D11[12]0"),
    (r"denture.*clean|clean.*denture", r"D993[2-5]"),
    (r"bitewing", r"D027\d"),
    (r"panoram|full mouth x", r"D0210|D0330"),
    (r"x-?\s?ray|radiograph", r"D02\d\d|D0330"),
    (r"emergency (exam|visit)|problem exam|teledent", r"D0140"),
    (r"check-?\s?up|\bexams?\b|oral eval", r"D0120|D0145|D0150|D0180"),
    (r"fluoride", r"D120[68]"),
    (r"sealant", r"D135[13]"),
    (r"space maintainer", r"D15\d\d"),
    (r"re-?do.*root canal|root canal.*(again|re-?do|retreat)|retreat", r"D334[678]"),
    (r"root canal", r"D33[123]0"),
    (r"implant", r"D60[14-9]\d|D61\d\d|D7994"),
    (r"stainless", r"D293\d"),
    (r"crown|\bcaps?\b", r"D27\d\d"),
    (r"filling|cavit", r"D2(1[46]\d|150|33\d|39\d)"),
    (r"onlay", r"D2(54|64|66)\d"),
    (r"inlay", r"D2(5[123]|6[1235])\d"),
    (r"wisdom|impacted", r"D72[234]\d"),
    (r"extract|pull(ed|ing)?\b.*t(oo|ee)th|t(oo|ee)th.*(pull|removed)", r"D7111|D7140|D7210"),
    (r"relin", r"D57[3-6]\d"),
    (r"rebas", r"D57[12]\d"),
    (r"denture.*(adjust|repair|fix|broken)|(adjust|repair|fix).*denture", r"D5[456]\d\d"),
    (r"partial", r"D52\d\d"),
    (r"denture|false teeth", r"D51[1-4]0|D52\d\d"),
    (r"bridge|pontic", r"D62\d\d"),
    (r"gum graft|tissue graft", r"D427\d|D428\d"),
    (r"gum surg|gingivectomy|osseous", r"D42[1346]\d"),
    (r"brace|orthodont|align", r"D80\d\d"),
    (r"retainer", r"D868[01]"),
    (r"(sport|athletic)", r"D9941"),
    (r"night guard|occlusal|grind|clench|bruxism|mouth ?guard", r"D994[3-6]"),
    (r"laughing gas|nitrous", r"D9230"),
    (r"sedat|anesthe|put under", r"D92[1-4]\d"),
    (r"whiten|bleach", r"D9974"),
]


def _section(conn: sqlite3.Connection, filename: str, heading: str) -> str:
    """The text of a brochure section, without its heading lines and sample questions."""
    row = conn.execute("SELECT text, page FROM pages WHERE filename = ? AND text LIKE ? LIMIT 1", (filename, heading + "%")).fetchone()
    if row is None:
        return ""
    return f"{str(row['text']).split(chr(10) * 2, 1)[1].strip()} [{filename}, p. {row['page']}]"


def find_procedures(year: str, code: str = "", service: str = "") -> str:
    conn = data.connect()
    try:
        rows = conn.execute("SELECT * FROM dental_procedures WHERE year = ? ORDER BY source_page, rowid", (year,)).fetchall()
        wanted = f"{code} {service}"
        codes = [f"D{n}" for n in re.findall(r"\bD\s?(\d{4})\b", wanted, re.I)] or [f"D{n}" for n in re.findall(r"^\s*(\d{4})\s*$", code)]
        if codes:
            found = [r for r in rows if r["code"] in codes]
            missing = [c for c in codes if c not in {r["code"] for r in found}]
        else:
            missing = []
            pattern = next((c for words, c in _EVERYDAY if re.search(words, service, re.I)), None)
            if pattern:
                found = [r for r in rows if re.fullmatch(pattern, r["code"])]
            else:  # every word of the question must be in the row's own wording
                words = [w for w in re.findall(r"[a-z]{3,}", service.lower()) if w not in ("the", "and", "for", "dental", "tooth", "teeth", "service", "procedure")]
                found = [r for r in rows if words and all(w.rstrip("s") in f"{r['description']} {r['category']}".lower() for w in words)]
        if not found:
            return (
                f"NOT FOUND in the {year} procedure list: {', '.join(missing) or service or code or 'nothing was asked for'}. Tell the member it isn't in the "
                "brochure's list. Don't say whether it is covered from general knowledge. You may search the brochure text once, or ask what they mean."
            )
        out = [f"GEHA Connection Dental Federal, {year}. {len(found)} matching procedure{'s' if len(found) != 1 else ''}."]
        if missing:
            out.append(f"NOT FOUND in the {year} list: {', '.join(missing)}.")
        for name in dict.fromkeys((r["class"], r["class_name"]) for r in found):
            pays = _section(conn, found[0]["filename"], f"Class {name[0]} {name[1]}: what you pay")
            out.append(f"\nCLASS {name[0]} {name[1].upper()}. {pays or 'What the member pays was not found; do not state it.'}")
        for rule in dict.fromkeys((r["shared_rule"], r["shared_rule_basis"]) for r in found if r["shared_rule"]):
            on = list(dict.fromkeys(r["code"] for r in found if r["shared_rule"] == rule[0]))
            sure = "names these codes" if rule[1] == "names this code" else "printed above this group of codes; use it only if it fits the service"
            out.append(f"\nRULE for {', '.join(on[:MOST])}{f' and {len(on) - MOST} more' if len(on) > MOST else ''} ({sure}): {rule[0]}")
        out.append("")
        for r in found[:MOST]:
            line = f"{r['code']} {r['description']}. Class {r['class']}, {r['category']}."
            line += f" Limit: {r['limits']}" if r["limits"] else " No limit printed beside this code."
            line += " A lower cost alternative benefit may apply." if r["alternate_benefit"] else ""
            out.append(f"{line} [{r['filename']}, p. {r['source_page']}]")
        if len(found) > MOST:
            out.append(f"Also matching, not shown: {', '.join(r['code'] for r in found[MOST:])}. Look a code up by itself for its details.")
        return "\n".join(out)
    finally:
        conn.close()


_CHANGES = {
    "not_enrolled_to_enrolled": "Enroll if not enrolled", "increase_enrollment": "Increase enrollment type (cover more people)",
    "decrease_enrollment": "Decrease enrollment type (cover fewer people)", "cancel": "Cancel enrollment", "change_plan": "Change from one plan to another",
}
_EVENT_WORDS: list[tuple[str, str]] = [  # what members say -> words in the brochure's event name
    (r"marri(ed|age)|wedding|\bwed\b|new spouse|new (husband|wife)", "Marriage"),
    (r"bab(y|ies)|birth|newborn|adopt|new child|stepchild|foster", "Acquiring an eligible family member"),
    (r"divorc|death|died|passed away|widow", "Losing a covered family member"),
    (r"(lost|losing|loss|lose).*(coverage|insurance|dental|vision|plan)", "Losing other dental"),
    (r"(mov(e|ed|ing)|relocat).*(service area|region)|regional plan", "Moving out"),  # an ordinary move isn't this event
    (r"(return|back|end).*(military|active duty|deploy)", "Returning to pay status from active military"),
    (r"active duty|deploy|called up|activated", "Going on active military"),
    (r"(return|back|end|over).*(leave without pay|lwop|unpaid leave)", "Returning to pay status from Leave without pay"),
    (r"(annuity|compensation).*(restor|reinstat)|restor", "Annuity"),
    (r"transfer|new (agency|position)|chang\w* (agency|jobs?)", "Transferring"),
]


def find_life_event(year: str, event: str = "") -> str:
    conn = data.connect()
    try:
        rows = conn.execute("SELECT * FROM qualifying_life_events WHERE year = ? ORDER BY source_page, rowid", (year,)).fetchall()
        asked = event.strip().lower()
        found = [r for r in rows if asked and r["event"].lower() == asked]
        if not found and asked:
            start = next((name for words, name in _EVENT_WORDS if re.search(words, asked)), None)
            found = [r for r in rows if start and r["event"].startswith(start)]
        if len(found) != 1:
            return (
                f"NO SINGLE MATCH for '{event}' in the {year} life events. The brochure lists only these:\n"
                + "\n".join(f"- {r['event']}" for r in rows)
                + "\nCall again with one of these exact names if it clearly fits. Otherwise ask the member, or tell them the brochure doesn't list their event."
            )
        r = found[0]
        guessed = r["event"].lower() != asked
        only = json.loads(r["condition_applies_to"] or "[]")
        out = [f"GEHA Connection Dental Federal, {year}. Life event as the brochure names it: {r['event']}"]
        if guessed:
            out.append(f"The member said '{event}'. Name the brochure's event in your answer, and ask first if it might not be the same thing.")
        for key, label in _CHANGES.items():
            out.append(f"- {label}: {r[key]}" + (f" ({r['condition']})" if key in only else ""))
        if r["footnote"]:
            out.append(f"Note: {r['footnote']}")
        out.append(f"[{r['filename']}, p. {r['source_page']}]")
        out.append(f"\nTIMING: {_section(conn, r['filename'], 'Qualifying Life Event (part 2') or 'Not found; do not state a deadline.'}")
        return "\n".join(out)
    finally:
        conn.close()


_OPTIONS = (("high", "High"), ("standard", "Standard"))
_TIERS = ((r"famil|kids|children", "Self and Family"), (r"plus|\+|spouse|two|couple", "Self Plus One"), (r"only|single|just me|self", "Self Only"))
_FREQUENCIES = ((r"month|annuit|retire", "monthly"), (r"bi-?\s?week|every two weeks|pay ?check|employee", "bi-weekly"))


@lru_cache(maxsize=1)
def _states() -> dict[str, dict[str, str]]:
    return json.loads((data.WORDS / "zip_states.json").read_text(encoding="utf-8"))


def _pick(value: str, choices) -> str:
    return next((name for words, name in choices if re.search(words, value, re.I)), "")


def find_rating_area(year: str, zip_code: str) -> tuple[sqlite3.Row | None, str]:
    """(the chart row for a ZIP code or "international", why there is none)."""
    conn = data.connect()
    try:
        find = lambda state, zip3: conn.execute(  # noqa: E731
            "SELECT * FROM premium_rating_areas WHERE year = ? AND state = ? AND zip3 IS ?", (year, state, zip3)).fetchone()
        given = zip_code.strip()
        if re.fullmatch(r"international|overseas|outside (the )?(us|usa|united states)", given, re.I):
            row = find("INTL", None)
            return row, "" if row else "The chart has no international area."
        if not (m := re.fullmatch(r"(\d{5})(-\d{4})?", given)):
            return None, "ZIP CODE NEEDED: premiums depend on where the member lives. Ask for their 5-digit home ZIP code, or whether they live outside the United States. Do not guess it."
        code = m[1]
        state = _states()["zip"].get(code) or _states()["zip3"].get(code[:3])
        if not state:
            return None, f"{code} is not a known US ZIP code. Ask the member to check it."
        row = find(state, code[:3]) or find(state, None)
        why = "a military (APO/FPO) address" if state in ("AA", "AE", "AP") else f"in {state}"
        return row, "" if row else f"NOT IN THE CHART: {code} is {why}, which the brochure's rating area chart doesn't list. Tell the member to confirm their rate with BENEFEDS at 1-877-888-3337. Do not guess."
    finally:
        conn.close()


def find_premium(year: str, zip_code: str, option: str = "", enrollment_type: str = "", pay_frequency: str = "") -> tuple[str, int | None]:
    """(answer, rating area). Anything the member hasn't said is shown for every choice."""
    area, problem = find_rating_area(year, zip_code)
    if area is None:
        return problem, None
    wanted = {"option": _pick(option, _OPTIONS), "enrollment_type": _pick(enrollment_type, _TIERS), "pay_frequency": _pick(pay_frequency, _FREQUENCIES)}
    unread = [f"{k.replace('_', ' ')} '{v}'" for k, v in (("option", option), ("enrollment_type", enrollment_type), ("pay_frequency", pay_frequency)) if v.strip() and not wanted[k]]
    conn = data.connect()
    try:
        rows = [r for r in conn.execute("SELECT * FROM premium_rates WHERE year = ? AND rating_area = ? ORDER BY rowid", (year, area["rating_area"]))
                if all(not v or r[k] == v for k, v in wanted.items())]
    finally:
        conn.close()
    if not rows:
        return f"NOT FOUND: the {year} rate chart has no premium for rating area {area['rating_area']}.", None
    where = "Outside the United States" if area["state"] == "INTL" else f"ZIP {zip_code.strip()[:5]} is in {area['state']} ({'ZIP codes starting ' + area['zip3'] if area['zip3'] else area['printed_as']})"
    out = [f"GEHA Connection Dental Federal, {year}. {where}: rating area {area['rating_area']} [{area['filename']}, p. {area['source_page']}]"]
    if unread:
        out.append(f"Not understood, so every choice is shown: {', '.join(unread)}.")
    out += [f"- {r['option']} Option, {r['enrollment_type']}, {r['pay_frequency']}: ${r['premium']:.2f}" for r in rows]
    out.append(f"[{rows[0]['filename']}, p. {rows[0]['source_page']}]")
    missing = [k.replace("_", " ") for k, v in wanted.items() if not v]
    if missing:
        out.append(f"The member hasn't said: {', '.join(missing)}. Give the prices that fit, or ask.")
    return "\n".join(out), area["rating_area"]
