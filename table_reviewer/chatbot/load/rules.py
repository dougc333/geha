"""A dental brochure's enrollment rules, read from the table reviewer's approved boxes.

Each rule is stored with its printed sentence and page. If any rule's wording isn't found, nothing is loaded, so a reworded
brochure or a missing box stops with an error and never leaves an old rule in place.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

DAY = r"\w+ \d{1,2}, \d{4}"
# key -> the printed sentence. Named groups are the values the tools calculate with.
RULES: dict[str, str] = {
    "employee": r"If you are a Federal or U\.S\. Postal Service employee, you are eligible to enroll in FEDVIP, if you are eligible for .*?not excluded by law or regulation",
    "employee_enrollment": r"Enrollment in the FEHB Program, PSHB Program or a Health Insurance Marketplace \(Exchange\) plan is not required\.",
    "temporary": r"Certain temporary, intermittent, and seasonal Federal and U\.S\. Postal Service employees are now eligible.*?work (?P<hours>\d+) hours per calendar month for at least (?P<days>\d+) days\. In addition, certain firefighters.*?The employing agency must determine and notify these employees of their eligibility\.",
    "annuitant": r"retired on an immediate annuity under the Civil Service.*?retired for disability under CSRS, FERS",
    "retire": r"Your FEDVIP enrollment will continue into retirement if you retire on an immediate annuity or for disability",
    "postponed": r"Your FEDVIP coverage will end if you retire on a Minimum Retirement Age \(MRA\) \+ 10 retirement and postpone receipt of your annuity\. You may enroll in FEDVIP again when you begin to receive your annuity\.",
    "survivor": r"If you are a survivor of a deceased Federal/U\.S\. Postal Service employee or annuitant and you are receiving an annuity, you may enroll or continue the existing enrollment\.",
    "compensationer": r"A compensationer is someone receiving monthly compensation.*?unable to return to duty\.",
    "tricare": r"Retired members of the uniformed services and National Guard/Reserve components.*?and their families are eligible for FEDVIP dental coverage\.",
    "active_duty_family": r"uniformed services active duty family members who are enrolled in a TRICARE health plan are eligible for FEDVIP vision coverage\.",
    "self_certify": r"Under circumstances where a sponsor is not an enrollee, a TEI family member may accept responsibility to self-certify as an enrollee and enroll TEI family members\.",
    "family": r"family members include your spouse and unmarried dependent children under age (?P<age>\d+)\..*?live with you in a regular parent-child relationship\.",
    "family_disabled": r"Under certain circumstances, you may also continue coverage for a disabled child \d+ years of age or older who is incapable of self-support\.",
    "family_tricare": r"With respect to TRICARE-eligible individuals, family members include your spouse, unremarried widow, unremarried widower, unmarried child, and certain unmarried persons placed in your legal custody by a court\. Children include .*?pre-adoptive children\.",
    "family_tricare_age": r"Children and dependent unmarried persons must be under age (?P<age>\d+) if they are not a student, under age (?P<student_age>\d+) if they are a full-time student, or incapable of self-support because of a mental or physical incapacity\.",
    "not_eligible": r"The following persons are not eligible to enroll in FEDVIP.*?TRICARE Dental Plan \(TDP\)\.(?: • Temporary/seasonal employees who do not meet .*?days\.)?",
    "benefeds": r"You must use BENEFEDS to enroll or change enrollment in a FEDVIP plan\.",
    "types": r"Self Plus One: .*?Self and Family: .*?all of your eligible family members\.",
    "dual": r"If you or one of your family members is enrolled in or covered by one FEDVIP plan.*?two FEDVIP dental plans or two FEDVIP vision plans\.",
    "open_season": rf"during the (?P<start>{DAY}),? through midnight EST (?P<end>{DAY}),? Open Season\. Coverage is effective (?P<effective>{DAY})\.",
    "annual_open_season": r"During future annual open seasons, you may enroll in a plan,? or change or cancel your dental and/ ?or vision coverage\. The effective date of these open season enrollments and changes will be set by OPM\.",
    "newly_eligible": r"You may enroll within (?P<days>\d+) days after you become eligible as:.*?break in service of at least (?P<break_days>\d+) days; or • a TRICARE-eligible individual\.",
    "qle_window": r"The timeframe for requesting a QLE change is from (?P<before>\d+) days before to (?P<after>\d+) days after the event\.",
    "qle_exceptions": r"There is no time limit for a change based on moving from a regional plan.s service area; and • You cannot request a new enrollment based on a QLE before the QLE occurs, except for enrollment because of a loss of dental or vision insurance\.",
    "qle_effective": r"Enrollments and enrollment changes made based on a QLE are effective on the first day of the pay period following the one in which BENEFEDS receives the enrollment or change\.",
    "window_ends": r"Once you enroll in a plan, your 60-day window for that type of plan ends.*?unless you experience a QLE that allows such a change or cancellation\.",
    "transfer_note": r"\*Position must be in a Federal agency that provides dental and/or vision coverage with (?P<percent>\d+) percent or more employer-paid premium and you elect to enroll\.",
    "va": r"if you are a FEDVIP enrollee paying premiums on a post-tax basis.*?within (?P<days>\d+) days of receiving notification of VA dental or vision eligibility\..*?to support the FEDVIP enrollment change or cancellation\.",
    "va_pre_tax": r"If you are a FEDVIP enrollee paying premiums on a pre-tax basis.*?until the next open season\.",
    "cancel_effective": r"Your cancellation is effective at the end of the day before the date OPM sets as the open season effective date\. An eligible family member.s coverage also ends upon the effective date of the cancellation\.",
    "stop_paying": r"are making direct premium payments to BENEFEDS and you stop making the payments",
    "no_extension": r"Under FEDVIP, there is no 31-day extension of coverage\.",
    "tax_basis": r"Employees automatically pay premiums through payroll deductions using pre-tax dollars\. Annuitants .*?using post-tax dollars\. TRICARE enrollees .*?using post-tax dollars\.",
}
EVENT = re.compile(
    r"Qualifying Life Event: (?P<event>.+?) From Not Enrolled to Enrolled: (?P<enroll>.+?) Increase Enrollment Type: (?P<increase>.+?) "
    r"Decrease Enrollment Type: (?P<decrease>.+?) Cancel: (?P<cancel>Yes|No) Change from One Plan to Another: (?P<change_plan>(?:Yes|No)(?: \([^)]*\))?)"
)
EVENTS = 10
SECTION_1 = 7  # PDF page where Section 1 Eligibility starts


def read(extracted: Path) -> list[tuple]:
    """The rules in one brochure's approved boxes, as the table reviewer extracted them."""
    data = json.loads(extracted.read_text(encoding="utf-8"))
    document, year = data["source"]["document"], str(data["source"]["plan_year"])
    pages: dict[int, str] = {}
    for t in sorted(data["tables"], key=lambda t: (t["page"], t["y0"])):
        text = " ".join(c["text"] for row in t["rows"] for c in row if c)
        pages[t["page"]] = re.sub(r"\s+", " ", f"{pages.get(t['page'], '')} {text}").strip()
    rows, missing = [], []
    for key, wording in RULES.items():
        found = [(n, hit) for n, text in pages.items() if (hit := re.search(wording, text))]
        found = [f for f in found if f[0] >= SECTION_1][:1] or found  # Section 1 or 2 rather than the highlights or definitions
        if len(found) != 1:
            missing.append(key)
            continue
        n, hit = found[0]
        rows.append((document, year, n, "rule", key, json.dumps(hit.groupdict()), hit[0].strip()))
    events = [(n, hit) for n, text in pages.items() for hit in EVENT.finditer(text)]
    if len(events) != EVENTS:
        missing.append(f"life events (found {len(events)}, expected {EVENTS})")
    rows += [(document, year, n, "event", h["event"].rstrip("*").strip(), json.dumps({k: v for k, v in h.groupdict().items() if k != "event"}), h[0].strip()) for n, h in events]
    if missing:
        raise ValueError(f"{document}: these rules aren't in the approved boxes as worded, so nothing was loaded: {', '.join(missing)}")
    return rows


def load(extracted: list[Path], db_path: Path) -> dict[str, int]:
    data = {rows[0][0]: rows for rows in map(read, extracted)}  # read every brochure before changing anything
    conn = sqlite3.connect(str(db_path))
    try:
        with conn:
            conn.execute("CREATE TABLE IF NOT EXISTS enrollment_rules (filename TEXT NOT NULL, year TEXT NOT NULL, source_page INTEGER NOT NULL, "
                         "kind TEXT NOT NULL, name TEXT NOT NULL, vals TEXT NOT NULL, wording TEXT NOT NULL, PRIMARY KEY (filename, kind, name))")
            for name, rows in data.items():
                conn.execute("DELETE FROM enrollment_rules WHERE filename = ?", (name,))
                conn.executemany("INSERT INTO enrollment_rules VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    finally:
        conn.close()
    return {name: len(rows) for name, rows in data.items()}

