"""Export Eligibility.lean, all 5,987 exhaustive test cases, verbatim PDF rules,
and sentence-highlighted PDF pages for the Lean 4 Verification Simulator UI.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pymupdf

TABLE_REVIEWER = Path("/Users/dc/geha/table_reviewer")
LEAN_DIR = TABLE_REVIEWER / "chatbot" / "lean"
RULES_JSON = TABLE_REVIEWER / "chatbot" / "tests" / "rules_2027_for_tests.json"
PAGES_DIR = TABLE_REVIEWER / "pages" / "2027-geha-dental-plan-brochure"
OUT = Path(__file__).resolve().parent / "public" / "data"


# Search phrases used to locate and highlight the exact verified sentence on the PDF page.
RULE_HIGHLIGHT_SNIPPETS: dict[str, list[str]] = {
    "employee": [
        "If you are a Federal or U.S. Postal Service employee, you are eligible to enroll in FEDVIP",
        "position is not excluded by law or regulation",
    ],
    "employee_enrollment": [
        "Enrollment in the FEHB Program, PSHB Program or a Health Insurance Marketplace",
    ],
    "temporary": [
        "Certain temporary, intermittent, and seasonal Federal and U.S. Postal Service employees",
        "expected to work 130 hours per calendar month for at least 90 days",
    ],
    "annuitant": [
        "retired on an immediate annuity under the Civil Service Retirement System",
        "retired for disability under CSRS, FERS",
    ],
    "postponed": [
        "Your FEDVIP coverage will end if you retire on a Minimum Retirement Age (MRA) + 10",
        "You may enroll in FEDVIP again when you begin to receive your annuity",
    ],
    "survivor": [
        "If you are a survivor of a deceased Federal/U.S. Postal Service employee or annuitant",
    ],
    "compensationer": [
        "A compensationer is someone receiving monthly compensation from the Department of Labor",
    ],
    "tricare": [
        "Retired members of the uniformed services and National Guard/Reserve components",
    ],
    "active_duty_family": [
        "uniformed services active duty family members who are enrolled in a TRICARE health plan",
    ],
    "self_certify": [
        "Under circumstances where a sponsor is not an enrollee, a TEI family member may accept responsibility to self-certify",
    ],
    "not_eligible": [
        "The following persons are not eligible to enroll in FEDVIP",
        "Deferred annuitants",
        "Former spouses of employees or annuitants",
        "Temporary Continuation of Coverage (TCC) enrollees",
        "Anyone receiving an insurable interest annuity",
        "Active duty uniformed service members",
    ],
    "family": [
        "family members include your spouse and unmarried dependent children under age 22",
        "stepchildren and foster children who live with you",
    ],
    "family_disabled": [
        "Under certain circumstances, you may also continue coverage for a disabled child 22 years of age or older",
    ],
    "family_tricare": [
        "With respect to TRICARE-eligible individuals, family members include your spouse",
        "Children include legally adopted children, stepchildren, and pre-adoptive children",
    ],
    "family_tricare_age": [
        "Children and dependent unmarried persons must be under age 21 if they are not a student",
        "under age 23 if they are a full-time student, or incapable of self-support",
    ],
}


def load_rules() -> dict[str, dict[str, Any]]:
    raw = json.loads(RULES_JSON.read_text(encoding="utf-8"))
    rules: dict[str, dict[str, Any]] = {}
    for row in raw["rows"]:
        filename, year, page, kind, name, vals, wording = row
        if kind != "rule":
            continue
        rules[name] = {
            "id": name,
            "filename": filename,
            "year": year,
            "page": int(page),
            "wording": wording,
            "pdf": f"/data/pdfs/rule-{name}-p{int(page):03d}.pdf",
        }
    return rules


def generate_highlighted_pdfs(rules: dict[str, dict[str, Any]]) -> None:
    pdf_out = OUT / "pdfs"
    pdf_out.mkdir(parents=True, exist_ok=True)
    needed_pages = {7, 8, 50}
    for page_num in needed_pages:
        src = PAGES_DIR / f"page-{page_num:03d}" / "page.pdf"
        if src.is_file():
            shutil.copy2(src, pdf_out / f"page-{page_num:03d}.pdf")

    for rule_id, meta in rules.items():
        page_num = meta["page"]
        if page_num not in needed_pages:
            continue
        src = PAGES_DIR / f"page-{page_num:03d}" / "page.pdf"
        if not src.is_file():
            continue
        doc = pymupdf.open(str(src))
        page = doc[0]
        snippets = RULE_HIGHLIGHT_SNIPPETS.get(rule_id) or [meta["wording"][:80]]
        matched = 0
        for snippet in snippets:
            quads = page.search_for(snippet, quads=True)
            if not quads:
                # Fallback to a shorter clean prefix if line wrapping splits punctuation
                words = re.sub(r"\s+", " ", snippet).split()
                for n in (8, 6, 4):
                    if len(words) >= n:
                        quads = page.search_for(" ".join(words[:n]), quads=True)
                        if quads:
                            break
            for q in quads:
                annot = page.add_highlight_annot(q)
                annot.set_colors(stroke=(1.0, 0.92, 0.23))
                annot.set_opacity(0.45)
                annot.update()
                matched += 1
        dst = pdf_out / f"rule-{rule_id}-p{page_num:03d}.pdf"
        doc.save(str(dst), deflate=True)
        doc.close()
        meta["highlight_matches"] = matched


def map_applicant_case(parts: list[str]) -> tuple[str, str, str, str]:
    """Return (rule_id, theorem, lean_expr, summary)."""
    kind = parts[0]
    verdict = parts[-1]
    opt = lambda v: "some true" if v == "yes" else "some false" if v == "no" else "none"
    ann_map = {
        "immediate": "some .immediate",
        "disability": "some .disability",
        "deferred": "some .deferred",
        "postponed_not_started": "some .postponedNotStarted",
        "postponed_started": "some .postponedStarted",
        "not_known": "none",
    }

    if kind == "employee":
        plan, excl = parts[1], parts[2]
        expr = f"check (.employee ({opt(plan)}) none ({opt(excl)}))"
        if verdict == "YES":
            thm = "yes_is_right · employee_iff · enrollment_does_not_matter"
        elif verdict == "YES IF NOT EXCLUDED":
            thm = "conditional_yes_is_right · enrollment_does_not_matter"
        elif verdict == "ASK":
            thm = "asks_only_when_needed"
        else:
            thm = "no_is_right · excluded_position_never_eligible" if excl == "yes" else "no_is_right · never_both"
        return "employee", thm, expr, f"Employee (health_plan_eligible={plan}, position_excluded={excl})"

    if kind == "temporary_or_seasonal_employee":
        ag = parts[1]
        expr = f"check (.temporary ({opt(ag)}))"
        rule_id = "not_eligible" if verdict == "NO" else "temporary"
        thm = "yes_is_right" if verdict == "YES" else "no_is_right" if verdict == "NO" else "asks_only_when_needed"
        return rule_id, thm, expr, f"Temp/Seasonal employee (agency_eligible={ag})"

    if kind == "annuitant":
        k = parts[1]
        expr = f"check (.annuitant ({ann_map[k]}))"
        if k == "deferred":
            rule_id = "not_eligible"
        elif k in ("postponed_not_started", "postponed_started"):
            rule_id = "postponed"
        else:
            rule_id = "annuitant"
        thm = "yes_is_right" if verdict == "YES" else "no_is_right" if verdict == "NO" else "asks_only_when_needed"
        return rule_id, thm, expr, f"Annuitant (kind={k})"

    if kind == "survivor_annuitant":
        a = parts[1]
        expr = f"check (.survivor ({opt(a)}))"
        thm = "yes_is_right" if verdict == "YES" else "no_is_right" if verdict == "NO" else "asks_only_when_needed"
        return "survivor", thm, expr, f"Survivor annuitant (receiving_annuity={a})"

    if kind == "compensationer":
        a = parts[1]
        expr = f"check (.compensationer ({opt(a)}))"
        thm = "yes_is_right" if verdict == "YES" else "no_is_right" if verdict == "NO" else "asks_only_when_needed"
        return "compensationer", thm, expr, f"OWCP Compensationer (unable_to_return={a})"

    if kind == "retired_uniformed_services":
        return "tricare", "yes_is_right · never_both", "check .retiredUniformed", "Retired uniformed services member"

    if kind == "family_of_retired_uniformed_services":
        s = parts[1]
        expr = f"check (.familyOfRetiredUniformed ({opt(s)}))"
        thm = "yes_is_right" if verdict == "YES" else "no_is_right" if verdict == "NO" else "asks_only_when_needed"
        return "self_certify", thm, expr, f"Family of retired uniformed (sponsor_enrolled={s})"

    if kind == "active_duty":
        return "not_eligible", "no_is_right · never_both", "check .activeDuty", "Active duty uniformed service member"

    if kind == "family_of_active_duty":
        return "active_duty_family", "no_is_right · never_both", "check .familyOfActiveDuty", "Family of active duty (vision only, not dental)"

    if kind == "former_spouse":
        return "not_eligible", "no_is_right · never_both", "check .formerSpouse", "Former spouse"

    if kind == "tcc_enrollee":
        return "not_eligible", "no_is_right · never_both", "check .tccEnrollee", "FEHB/PSHB TCC enrollee"

    if kind == "insurable_interest_annuitant":
        f = parts[1]
        expr = f"check (.insurableInterest ({opt(f)}))"
        thm = "silent_is_right" if verdict == "NOT IN BROCHURE" else "no_is_right" if verdict == "NO" else "asks_only_when_needed"
        return "not_eligible", thm, expr, f"Insurable interest annuitant (also_eligible_family={f})"

    return "employee", "yes_is_right", "check ...", "|".join(parts)


def map_dependent_case(parts: list[str]) -> tuple[str, str, str, str]:
    tricare_s, rel, age_s, married_s, student_s, incapable_s, lives_s, verdict = parts
    tricare = tricare_s == "yes"
    age = int(age_s)
    married = married_s == "yes"
    student = student_s == "yes"
    incapable = incapable_s == "yes"
    lives = lives_s == "yes"

    rel_lean = {
        "child": ".child",
        "adopted_child": ".adoptedChild",
        "pre_adoptive_child": ".preAdoptiveChild",
        "stepchild": ".stepchild",
        "foster_child": ".fosterChild",
        "in_legal_custody": ".inLegalCustody",
    }[rel]
    b = lambda x: "true" if x else "false"
    expr = f"checkDependent ⟨{b(tricare)}, {rel_lean}, {age}, {b(married)}, {b(student)}, {b(incapable)}, {b(lives)}⟩"
    summary = f"{'TRICARE' if tricare else 'Federal'} · {rel} · age {age} · married={married_s} · student={student_s} · incapable={incapable_s} · lives_with={lives_s}"

    if not tricare and rel in ("pre_adoptive_child", "in_legal_custody"):
        return "family", "student_never_matters_for_federal", expr, summary
    if tricare and rel == "foster_child":
        return "family_tricare", "checkDependent (brochure silent on TRICARE foster child)", expr, summary
    if married:
        return ("family_tricare" if tricare else "family"), "married_never_covered", expr, summary
    if not tricare and rel in ("stepchild", "foster_child") and not lives:
        return "family", "student_never_matters_for_federal", expr, summary
    if tricare:
        thm = "tricare_23_and_over" if age >= 23 else "checkDependent (TRICARE age/student/incapable)"
        return "family_tricare_age", thm, expr, summary
    if age < 22:
        return "family", "federal_yes_means_under_22 · student_never_matters_for_federal", expr, summary
    if incapable:
        return "family_disabled", "federal_yes_means_under_22 · student_never_matters_for_federal", expr, summary
    return "family", "federal_yes_means_under_22 · student_never_matters_for_federal", expr, summary


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)

    rules = load_rules()
    generate_highlighted_pdfs(rules)

    raw_lines = [l.strip() for l in (LEAN_DIR / "eligibility_cases.txt").read_text(encoding="utf-8").splitlines() if l.strip()]
    applicant_cases: list[dict[str, Any]] = []
    dependent_cases: list[dict[str, Any]] = []

    for idx, line in enumerate(raw_lines, 1):
        parts = line.split("|")
        if parts[0] in ("yes", "no"):
            rule_id, thm, expr, summary = map_dependent_case(parts)
            dependent_cases.append({
                "id": idx,
                "kind": "dependent",
                "raw": line,
                "tricare": parts[0] == "yes",
                "relation": parts[1],
                "age": int(parts[2]),
                "married": parts[3] == "yes",
                "student": parts[4] == "yes",
                "incapable": parts[5] == "yes",
                "livesWithMember": parts[6] == "yes",
                "verdict": parts[7],
                "rule_id": rule_id,
                "theorem": thm,
                "lean_expr": expr,
                "summary": summary,
            })
        else:
            rule_id, thm, expr, summary = map_applicant_case(parts)
            applicant_cases.append({
                "id": idx,
                "kind": "applicant",
                "raw": line,
                "applicant_type": parts[0],
                "args": parts[1:-1],
                "verdict": parts[-1],
                "rule_id": rule_id,
                "theorem": thm,
                "lean_expr": expr,
                "summary": summary,
            })

    lean_source = (LEAN_DIR / "Eligibility.lean").read_text(encoding="utf-8")
    theorems = [
        {"name": "never_both", "line": 131, "statement": "No applicant is ever both Eligible and Barred."},
        {"name": "enrollment_does_not_matter", "line": 135, "statement": "Whether an employee is enrolled in FEHB/PSHB/Marketplace never changes the verdict."},
        {"name": "turned_down_plan_still_eligible", "line": 140, "statement": "An employee eligible for a health plan who turned it down is still Eligible."},
        {"name": "excluded_position_never_eligible", "line": 143, "statement": "Being enrolled never rescues an employee whose position is excluded."},
        {"name": "employee_iff", "line": 148, "statement": "An employee is Eligible iff health-plan-eligible = true and position-excluded = false."},
        {"name": "yes_is_right", "line": 155, "statement": "Whenever check returns YES, every completion of unknown facts is Eligible."},
        {"name": "no_is_right", "line": 180, "statement": "Whenever check returns NO, every completion of unknown facts is Barred."},
        {"name": "conditional_yes_is_right", "line": 205, "statement": "YES IF NOT EXCLUDED means Eligible iff excluded = false."},
        {"name": "silent_is_right", "line": 214, "statement": "NOT IN BROCHURE is returned only when the rules are genuinely silent."},
        {"name": "asks_only_when_needed", "line": 227, "statement": "ASK is returned only when one unknown answer bars the person and another does not."},
        {"name": "married_never_covered", "line": 283, "statement": "A married dependent child is never covered (verdict != YES)."},
        {"name": "federal_yes_means_under_22", "line": 287, "statement": "For Federal/Postal members, a plain YES always means age < 22."},
        {"name": "student_never_matters_for_federal", "line": 293, "statement": "Full-time student status never changes eligibility for Federal/Postal dependents."},
        {"name": "tricare_23_and_over", "line": 298, "statement": "For TRICARE dependents age >= 23, YES requires incapable of self-support."},
    ]

    (OUT / "rules.json").write_text(json.dumps(rules, indent=2), encoding="utf-8")
    (OUT / "applicant_cases.json").write_text(json.dumps(applicant_cases), encoding="utf-8")
    (OUT / "dependent_cases.json").write_text(json.dumps(dependent_cases), encoding="utf-8")
    (OUT / "lean_meta.json").write_text(json.dumps({
        "source_file": "table_reviewer/chatbot/lean/Eligibility.lean",
        "brochure": "2027-geha-dental-plan-brochure.pdf",
        "total_cases": len(applicant_cases) + len(dependent_cases),
        "applicant_count": len(applicant_cases),
        "dependent_count": len(dependent_cases),
        "theorems": theorems,
        "lean_source": lean_source,
    }), encoding="utf-8")

    total_mb = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file()) / (1024 * 1024)
    print(f"EXPORTED {len(applicant_cases)} applicant cases + {len(dependent_cases)} dependent cases = {len(applicant_cases)+len(dependent_cases)} total")
    print(f"EXPORTED {len(rules)} rules with highlighted PDFs ({total_mb:.2f} MB total)")


if __name__ == "__main__":
    main()
