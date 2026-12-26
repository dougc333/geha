"""The four enrollment tools: eligibility, enrolling, family members and canceling.

Plain decisions, no AI. Each call returns one outcome on the first line, then the rule, its page and what to do next:
  YES | NO | ASK (put this question to the member) | CAN'T TELL (the member doesn't know the deciding fact) | NOT IN BROCHURE (refer them; never fill the gap)
Every limit and sentence comes from the approved boxes in the table reviewer (see load/rules.py).

With `today` as None the date is ignored: the newest reviewed brochure is used, and answers give the dates without saying whether they have passed.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path

from chatbot import data
from chatbot.lookups import _EVENT_WORDS

BENEFEDS = "www.BENEFEDS.gov or 1-877-888-3337"
REFER = "Tell them to talk with a GEHA representative: www.geha.com."


class Rules:
    """One brochure's enrollment rules."""

    def __init__(self, rows: list[sqlite3.Row]):
        self.filename, self.year = rows[0]["filename"], rows[0]["year"]
        self._rules = {r["name"]: r for r in rows if r["kind"] == "rule"}
        self.events = {r["name"]: {**json.loads(r["vals"]), "page": r["source_page"]} for r in rows if r["kind"] == "event"}

    def num(self, name: str, value: str) -> int:
        return int(json.loads(self._rules[name]["vals"])[value])

    def day(self, name: str, value: str) -> date:
        return datetime.strptime(json.loads(self._rules[name]["vals"])[value], "%B %d, %Y").date()

    def says(self, *names: str) -> str:
        return "\n".join(f'Rule: "{self._rules[n]["wording"]}" [{self.filename}, p. {self._rules[n]["source_page"]}]' for n in names)


PRACTICE_RULES: ContextVar[bool] = ContextVar("practice_rules", default=False)  # switched on only from the debugging app
_PRACTICE_FILE = Path(__file__).parent / "tests" / "rules_2027_for_tests.json"


def practice_book() -> Rules:
    """The 2027 rules as read from its PDF. Nobody has reviewed them, so they are for tests and debugging only."""
    keys = ("filename", "year", "source_page", "kind", "name", "vals", "wording")
    return Rules([dict(zip(keys, r)) for r in json.loads(_PRACTICE_FILE.read_text(encoding="utf-8"))["rows"]])


def books() -> list[Rules]:
    conn = data.connect()
    try:
        rows = conn.execute("SELECT * FROM enrollment_rules ORDER BY year").fetchall()
    finally:
        conn.close()
    reviewed = [Rules([r for r in rows if r["filename"] == f]) for f in dict.fromkeys(r["filename"] for r in rows)]
    if PRACTICE_RULES.get() and not any(b.year == "2027" for b in reviewed):
        reviewed.append(practice_book())
    return reviewed


def rules_for(today: date | None) -> tuple[Rules | None, str]:
    """The brochure in force today: from the start of its open season until the next one could begin. Without a date, the newest one."""
    reviewed = books()
    if today is None and reviewed:
        return max(reviewed, key=lambda book: book.year), ""
    for book in reviewed:
        if book.day("open_season", "start") <= today < date(int(book.year), 11, 1):  # the next season's dates are in the next brochure
            return book, ""
    return None, (f"NO DATA: the enrollment rules{f' in force on {_nice(today)}' if today else ''} haven't been reviewed yet (reviewed brochures: {', '.join(b.year for b in reviewed) or 'none'}). "
                  f"Tell the member that. Do not use another year's rules. {REFER}")


def _say(outcome: str, text: str, *rest: str) -> str:
    return "\n".join([f"{outcome}: {text}", *(r for r in rest if r)])


def _is(value: str) -> bool | None:
    """yes -> True, no -> False, anything else -> not known yet."""
    return {"yes": True, "no": False}.get(value.strip().lower())


def _day(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _nice(d: date) -> str:
    return f"{d:%B} {d.day}, {d.year}"


def _open(r: Rules, today: date | None) -> bool:
    return today is not None and r.day("open_season", "start") <= today <= r.day("open_season", "end")


def _as_of(r: Rules, today: date | None) -> str:
    if today is None:
        return (f"This is from the {r.year} brochure. Tell the member that. Today's date was not checked, so give the dates and don't say whether they have passed. "
                f"If the member asked about another plan year, say its rules haven't been reviewed.")
    return f"This is for today, {_nice(today)}, from the {r.year} brochure."


_SEASON = f"the annual open season (BENEFEDS can give this year's dates: {BENEFEDS})"  # the brochure's own dates are for one year only


def _wait(r: Rules, today: date | None) -> str:
    if today is None:
        return f"They can do this during {_SEASON}."
    return (f"Open season ran {_nice(r.day('open_season', 'start'))} to {_nice(r.day('open_season', 'end'))}, so it has closed. They can do this in the next open season. "
            f"The brochure doesn't give its dates.")


# ---------------------------------------------------------------- 1. eligibility

UNSURE = "member_unsure"  # the member was asked and doesn't know
GROUPS = ("employee", "temporary_or_seasonal_employee", "annuitant", "survivor_annuitant", "compensationer", "retired_uniformed_services",
          "family_of_retired_uniformed_services", "active_duty", "family_of_active_duty", "former_spouse", "tcc_enrollee", "insurable_interest_annuitant", "none_of_these", "not_known")

ELIGIBLE_GROUPS = {  # every group page 7 of the brochure lets enroll
    "employee": "a current federal or Postal employee",
    "temporary_or_seasonal_employee": "a temporary, intermittent or seasonal federal or Postal employee",
    "annuitant": "a federal retiree with an annuity",
    "survivor_annuitant": "receiving an annuity as the survivor of a federal or Postal employee or retiree",
    "compensationer": "receiving monthly OWCP workers' compensation",
    "retired_uniformed_services": "retired from the uniformed services, National Guard or Reserve",
    "family_of_retired_uniformed_services": "a family member of someone retired from the uniformed services",
}


def _other_groups(group: str) -> str:
    others = "; ".join(words for name, words in ELIGIBLE_GROUPS.items() if name != group)
    return f"They may qualify through another group. Ask whether any of these also describes them: {others}. If one does, call check_eligibility again with that group."


def check_eligibility(today: date | None, group: str, eligible_for_health_plan: str = "", position_excluded: str = "", agency_says_eligible: str = "", annuity_type: str = "",
                      receiving_annuity: str = "", unable_to_return_to_duty: str = "", sponsor_enrolled: str = "", also_eligible_family_member: str = "") -> str:
    r, problem = rules_for(today)
    if r is None:
        return problem
    ok = lambda text, *rules: _say("YES", f"in an eligible group. {text}".strip(), r.says(*rules), "Being eligible doesn't mean they can enroll at any time. Use check_enrollment for that.", "" if today else _as_of(r, today))  # noqa: E731
    no = lambda text, *rules: _say("NO", f"not eligible to enroll in FEDVIP dental. {text}".strip(), r.says(*rules))  # noqa: E731
    ask = lambda text, *rules: _say("ASK", text, r.says(*rules))  # noqa: E731
    not_this_way = lambda text, *rules: "\n".join([no(text, *rules), _other_groups(group)])  # noqa: E731

    deciding = {  # group: (the fact that decides it, what it depends on, its rules)
        "employee": (eligible_for_health_plan, "whether they are eligible for FEHB, PSHB or a Marketplace plan. If they are, they are in an eligible group. If not, they aren't, as an employee.", ("employee", "employee_enrollment")),
        "temporary_or_seasonal_employee": (agency_says_eligible, "what their employing agency decided. The agency must determine whether they qualify and notify them, so they should ask it.", ("temporary",)),
        "annuitant": (annuity_type, "the kind of annuity. Immediate and disability annuities qualify, and so does a postponed MRA + 10 annuity once it begins. A deferred annuity doesn't.", ("annuitant", "postponed", "not_eligible")),
        "survivor_annuitant": (receiving_annuity, "whether they are receiving a survivor annuity. If they are, they are in an eligible group.", ("survivor",)),
        "compensationer": (unable_to_return_to_duty, "whether the Secretary of Labor has determined that they can't return to duty. If so, they are in an eligible group.", ("compensationer",)),
        "family_of_retired_uniformed_services": (sponsor_enrolled, "whether the sponsor is enrolled in FEDVIP dental. If so, they can be covered on that enrollment. If not, a family member may self-certify and enroll the family.", ("tricare", "self_certify")),
        "insurable_interest_annuitant": (also_eligible_family_member, "whether they are also an eligible family member. If they aren't, they can't enroll.", ("not_eligible",)),
    }
    fact, depends, rules = deciding.get(group, ("", "", ()))
    if fact == UNSURE and not _is(position_excluded):
        others = _other_groups(group) if group in ELIGIBLE_GROUPS else ""
        return _say("CAN'T TELL", f"it depends on {depends}", r.says(*rules), others, f"If no other group fits: {REFER}", _as_of(r, today))

    if group == "employee":
        if _is(position_excluded):
            return not_this_way("Their position is excluded by law or regulation.", "employee")
        if (health := _is(eligible_for_health_plan)) is None:
            return ask("Are you eligible for FEHB, PSHB or a Health Insurance Marketplace plan? You don't have to be enrolled in one.", "employee", "employee_enrollment")
        if not health:
            return not_this_way("Employees must be eligible for FEHB, PSHB or a Marketplace plan.", "employee")
        return ok("They don't have to be enrolled in FEHB, PSHB or a Marketplace plan." + ("" if _is(position_excluded) is False else
                  " This holds unless their position is excluded by law or regulation. The brochure doesn't list the excluded positions; their agency can confirm."), "employee", "employee_enrollment")
    if group == "temporary_or_seasonal_employee":
        said = _is(agency_says_eligible)
        if said is None:
            return ask("Has your agency told you that you're eligible for FEDVIP? If they don't know, tell them the agency decides, and to ask their agency.", "temporary")
        return ok("Their agency has decided they qualify.", "temporary") if said else not_this_way("The agency decides, and it says they don't qualify.", "temporary")
    if group == "annuitant":
        kind = annuity_type.strip().lower()
        if kind in ("immediate", "disability"):
            return ok("If they were already enrolled as an employee, that enrollment continues into retirement.", "annuitant", "retire")
        if kind == "postponed_not_started":
            return not_this_way("MRA + 10 retirees who postpone their annuity can enroll again when it begins.", "postponed")
        if kind == "postponed_started":
            return ok("Their postponed annuity has begun.", "postponed")
        if kind == "deferred":
            return no("Deferred annuitants are on the not-eligible list.", "not_eligible")
        return ask("Which kind of annuity do you have: immediate, disability, deferred, or an MRA + 10 annuity you postponed? If postponed, has it begun?", "annuitant", "postponed")
    if group == "survivor_annuitant":
        if (paid := _is(receiving_annuity)) is None:
            return ask("Are you receiving a survivor annuity?", "survivor")
        return ok("", "survivor") if paid else not_this_way("Survivors must be receiving an annuity.", "survivor")
    if group == "compensationer":
        if (unable := _is(unable_to_return_to_duty)) is None:
            return ask("Are you receiving monthly OWCP compensation, and has the Department of Labor determined that you can't return to duty?", "compensationer")
        return ok("", "compensationer") if unable else not_this_way("The Secretary of Labor must have determined that they can't return to duty.", "compensationer")
    if group == "retired_uniformed_services":
        return ok("", "tricare")
    if group == "family_of_retired_uniformed_services":
        if (enrolled := _is(sponsor_enrolled)) is None:
            return ask("Is the service member (the sponsor) enrolled in FEDVIP dental?", "tricare", "self_certify")
        if enrolled:
            return _say("NO", "they can't enroll separately while the sponsor is the enrollee, but they can be covered on the sponsor's enrollment. Use check_family_member.", r.says("self_certify"))
        return ok("Because the sponsor isn't enrolled, a family member may self-certify and enroll the family. The brochure doesn't say how, or whether a minor can.", "tricare", "self_certify")
    if group == "active_duty":
        return no("Active duty members get dental through TRICARE.", "not_eligible")
    if group == "family_of_active_duty":
        return no("The brochure lists active duty family members for FEDVIP vision only, and points them to the TRICARE Dental Plan.", "active_duty_family", "not_eligible")
    if group == "former_spouse":
        return no("Former spouses are on the not-eligible list. A TRICARE member's former spouse may enroll in a FEDVIP vision plan.", "not_eligible")
    if group == "tcc_enrollee":
        return no("People on Temporary Continuation of Coverage are on the not-eligible list.", "not_eligible")
    if group == "insurable_interest_annuitant":
        if (family := _is(also_eligible_family_member)) is None:
            return ask("Are you also an eligible family member of a federal employee or annuitant?", "not_eligible")
        if family:
            return _say("NOT IN BROCHURE", "the not-eligible list leaves out people who are also an eligible family member, but it doesn't say how they enroll.", r.says("not_eligible"), REFER)
        return no("Anyone receiving an insurable interest annuity who isn't also an eligible family member is on the not-eligible list.", "not_eligible")
    if group == "none_of_these":
        return _say("NO", f"the {r.year} brochure lets only these seven groups enroll [{r.filename}, p. 7].", REFER, _as_of(r, today))
    lines = [f"{i}. {words[0].upper()}{words[1:]}" for i, words in enumerate(ELIGIBLE_GROUPS.values(), 1)]
    return "\n".join(["ASK: Which of these describes you? More than one may fit.", *lines, f"{len(lines) + 1}. None of these",
                      "Show the member the whole numbered list. If they pick more than one, check each group until one is a YES."])


# ---------------------------------------------------------------- 2. enrolling

NEWLY = {"new_employee": "a new employee", "transferred_to_covered_position": "an employee who transferred to a covered position", "new_survivor_annuitant": "a survivor annuitant",
         "returned_after_break": "an employee returning after a break in service", "newly_tricare_eligible": "a TRICARE-eligible individual"}
REASONS = (*NEWLY, "postponed_annuity_began", "life_event", "nothing_changed", "not_known")


def _event(r: Rules, said: str) -> str:
    """The brochure's name for a life event, or "" if it isn't clear."""
    asked = said.strip().lower()
    if exact := next((n for n in r.events if n.lower() == asked), ""):
        return exact
    start = next((name for words, name in _EVENT_WORDS if re.search(words, asked)), "")
    return next((n for n in r.events if start and n.startswith(start)), "")


def check_enrollment(today: date | None, person: dict[str, str] | None, current_dental: str = "", reason: str = "not_known", event: str = "", event_date: str = "",
                     break_days: int = 0, cancelled_during_leave: str = "") -> str:
    """`person` holds the facts for check_eligibility, which is always run first. Without a clear yes, its answer is returned instead."""
    r, problem = rules_for(today)
    if r is None:
        return problem
    if not person:
        return "CHECK ELIGIBILITY FIRST: call check_eligibility for this person, then call check_enrollment again. Do not tell the member they can enroll."
    eligibility = check_eligibility(today, **person)
    if not eligibility.startswith("YES"):
        return eligibility
    as_of = _as_of(r, today)
    how = f"Enroll at {BENEFEDS}. {as_of}"

    if current_dental == "covered_as_family_member":
        return _say("NO", "they are already covered by a FEDVIP dental plan, and no one can be covered by two. FEDVIP vision doesn't count.", r.says("dual"), as_of)
    if current_dental == "enrolled" and today is None:
        return _say("YES", f"they can change plans or enrollment type during {_SEASON}. At any other time, a change needs a life event that allows it: use lookup_life_event.",
                    r.says("annual_open_season", "window_ends"), how)
    if current_dental == "enrolled":
        if _open(r, today):
            return _say("YES", f"it is open season until {_nice(r.day('open_season', 'end'))}, so they can change plans or enrollment type.", r.says("open_season"), how)
        return _say("NO", "they are already enrolled, so this would be a change, not a new enrollment. Enrolling once ends the 60-day window. Outside open season, a change needs a life event "
                    "that allows it: use lookup_life_event.", r.says("window_ends"), _wait(r, today), as_of)
    if current_dental != "none":
        return _say("ASK", "Are you already in a FEDVIP dental plan, either enrolled yourself or covered as someone's family member? (A FEDVIP vision plan doesn't count.)", r.says("dual"))
    if _open(r, today):
        return _say("YES", f"it is open season until midnight EST on {_nice(r.day('open_season', 'end'))}. Coverage starts {_nice(r.day('open_season', 'effective'))}.", r.says("open_season"), how)

    if today is None and reason == "nothing_changed":
        return _say("YES", f"but only during {_SEASON}. OPM sets the date coverage starts. They could enroll at another time after a life event, such as marriage or losing other dental coverage.",
                    r.says("annual_open_season"), as_of)

    on = _day(event_date)
    if reason in NEWLY:
        if reason == "returned_after_break":
            need = r.num("newly_eligible", "break_days")
            if break_days <= 0:
                return _say("ASK", "How many days was your break in service?", r.says("newly_eligible"))
            if break_days < need:
                return _say("NO", f"the break in service was {break_days} days, and it must be at least {need}.", r.says("newly_eligible"), _wait(r, today), as_of)
        if on is None:
            return _say("ASK", "What date did you become eligible (for example, your start date)?", r.says("newly_eligible"))
        last = on + timedelta(days=r.num("newly_eligible", "days"))
        if today and on > today:
            return _say("NO", f"not yet. They can enroll once they become eligible on {_nice(on)}, until {_nice(last)}.", r.says("newly_eligible"), as_of)
        if today is None or today <= last:
            return _say("YES", f"they are newly eligible as {NEWLY[reason]}. The last day to enroll is {_nice(last)}. The brochure doesn't say when coverage starts; BENEFEDS can confirm.", r.says("newly_eligible"), how)
        return _say("NO", f"the 60 days for new eligibility ended on {_nice(last)}.", r.says("newly_eligible"), _wait(r, today), "Ask whether they've had a life event since, such as marriage or losing other dental coverage.", as_of)
    if reason == "postponed_annuity_began":
        return _say("NOT IN BROCHURE", "they may enroll again now that the annuity has begun, but the brochure gives no deadline or start date.", r.says("postponed"), REFER, as_of)
    if reason == "life_event":
        name = _event(r, event)
        if not name:
            return _say("ASK", f"Which event was it? The brochure lists only: {'; '.join(r.events)}. If none fits, it isn't a qualifying life event.")
        row = r.events[name]
        cite = f"Rule: life event \"{name}\", not enrolled to enrolled: {row['enroll']} [{r.filename}, p. {row['page']}]"
        if row["enroll"] == "No":
            return _say("NO", f"\"{name}\" doesn't allow a new enrollment.", cite, _wait(r, today), as_of)
        if "(" in row["enroll"]:
            if (cancelled := _is(cancelled_during_leave)) is None:
                return _say("ASK", "Were you enrolled in dental before, and was it cancelled during your unpaid leave?", cite)
            if not cancelled:
                return _say("NO", "returning from unpaid leave only allows enrolling if the enrollment was cancelled during the leave.", cite, _wait(r, today), as_of)
        if on is None:
            return _say("ASK", f"What date did it happen, or will it happen? ({name})", cite, r.says("qle_window"))
        first, last = on - timedelta(days=r.num("qle_window", "before")), on + timedelta(days=r.num("qle_window", "after"))
        if not name.startswith("Losing other"):
            first = on  # only a loss of coverage can be used before it happens
        if today and today < first:
            return _say("NO", f"not yet. They can enroll from {_nice(first)} to {_nice(last)}.", cite, r.says("qle_window", "qle_exceptions"), as_of)
        if today is None or today <= last:
            return _say("YES", f"\"{name}\" allows a new enrollment. The first day to enroll is {_nice(first)}. The last day to enroll is {_nice(last)}. Coverage starts the first day of the pay period after the one in which BENEFEDS receives it.",
                        cite, r.says("qle_window", "qle_effective"), how)
        return _say("NO", f"the time limit for this event ended on {_nice(last)}.", cite, r.says("qle_window"), _wait(r, today), as_of)
    if reason == "nothing_changed":
        return _say("NO", "not today.", r.says("open_season"), _wait(r, today), "They could enroll sooner after a life event, such as marriage or losing other dental coverage.", as_of)
    return _say("ASK", "Has anything changed recently: a new federal job, a transfer to a covered position, a return after a break in service, a new survivor annuity, new TRICARE eligibility, "
                "a postponed annuity starting, or a life event such as marriage or losing other dental coverage? If so, on what date?", r.says("newly_eligible"))


# ---------------------------------------------------------------- 3. family members

RELATIONS = ("spouse", "former_spouse", "widow_or_widower", "child", "adopted_child", "pre_adoptive_child", "stepchild", "foster_child", "in_legal_custody", "other", "not_known")


def check_family_member(today: date | None, relationship: str, member_is_tricare: str = "", age: int = -1, married: str = "", full_time_student: str = "", incapable_of_self_support: str = "",
                        lives_with_member: str = "", remarried: str = "", on_another_fedvip_dental_plan: str = "") -> str:
    r, problem = rules_for(today)
    if r is None:
        return problem
    tricare = _is(member_is_tricare)
    rule = ("family_tricare", "family_tricare_age") if tricare else ("family", "family_disabled")
    ask = lambda text: _say("ASK", text, r.says(*rule))  # noqa: E731
    no = lambda text, *rules: _say("NO", f"can't be covered. {text}", r.says(*(rules or rule)))  # noqa: E731
    unsaid = lambda text: _say("NOT IN BROCHURE", text, r.says(*rule), REFER)  # noqa: E731

    if _is(on_another_fedvip_dental_plan):
        return no("They are already in another FEDVIP dental plan, and no one can be covered by two.", "dual")
    if relationship == "not_known":
        return _say("ASK", "How is this person related to the member: spouse, child, stepchild, foster child, or someone else?")
    if tricare is None:
        return _say("ASK", "Is the member eligible through the uniformed services (TRICARE), or as a federal or Postal employee, annuitant or compensationer? The family rules differ.")

    def yes(text: str = "") -> str:
        return _say("YES", f"can be covered as a family member. {text}".strip(), r.says(*rule, "types", "dual"),
                    "This holds unless they are already in another FEDVIP dental plan. They need a Self Plus One or Self and Family enrollment. "
                    "Whether the member can enroll or add them now is a separate question: use check_enrollment, or lookup_life_event if already enrolled.", "" if today else _as_of(r, today))

    if relationship == "spouse":
        return yes()
    if relationship == "former_spouse":
        return no("The family list has the member's spouse, not a former spouse. The brochure doesn't say on what date a former spouse's coverage ends.", rule[0], "not_eligible")
    if relationship == "widow_or_widower":
        if not tricare:
            return no("Widows and widowers aren't on the family list for federal members. If they receive a survivor annuity, they may be able to enroll on their own: use check_eligibility.", "family", "survivor")
        if (again := _is(remarried)) is None:
            return ask("Has the widow or widower remarried?")
        return no("Only an unremarried widow or widower counts.") if again else yes()
    if relationship == "other" or (relationship in ("pre_adoptive_child", "in_legal_custody") and not tricare):
        return no("The brochure's family list for this member doesn't include this relationship.")
    if relationship == "foster_child" and tricare:
        return unsaid("the TRICARE family list doesn't mention foster children. It does include certain unmarried people placed in the member's legal custody by a court.")

    if (wed := _is(married)) is None:
        return ask("Is this person married?")
    if wed:
        return no("Children and dependents must be unmarried.")
    if age < 0:
        return ask("How old are they?")
    if relationship in ("stepchild", "foster_child") and not tricare:
        if (home := _is(lives_with_member)) is None:
            return ask("Do they live with the member in a regular parent-child relationship?")
        if not home:
            return no("Stepchildren and foster children must live with the member in a regular parent-child relationship.")
    custody = " The brochure covers only \"certain\" people in court-ordered custody and doesn't say which, so confirm with a GEHA representative: www.geha.com." if relationship == "in_legal_custody" else ""
    limit = r.num(rule[-1] if tricare else "family", "age")
    end = " The brochure doesn't say whether coverage ends on that birthday or later."
    if age < limit:
        depends = " They must also be a dependent." if not tricare else ""
        if relationship == "child" and not tricare:
            depends += " A recognized natural child must meet certain dependency requirements, which the brochure doesn't list."
        return yes(f"They are unmarried and under {limit}.{depends}{custody}{end}")
    if tricare and age < r.num("family_tricare_age", "student_age"):
        if (student := _is(full_time_student)) is None:
            return ask("Are they a full-time student?")
        if student:
            return yes(f"They are an unmarried full-time student under {r.num('family_tricare_age', 'student_age')}. The brochure doesn't say what counts as full-time.{custody}{end}")
    if (unable := _is(incapable_of_self_support)) is None:
        return ask("Do they have a disability that makes them incapable of self-support?")
    if not unable:
        return no(f"They are {age}, which is over the age limit, and are able to support themselves.")
    if tricare:
        return yes(f"They are unmarried and incapable of self-support because of a mental or physical incapacity. The brochure doesn't say what proof is needed.{custody}")
    return unsaid("coverage of a disabled child past the age limit may continue \"under certain circumstances\", but the brochure doesn't say which, or what proof is needed.")


# ---------------------------------------------------------------- 4. canceling

CANCEL_REASONS = ("active_duty_without_pay", "transfer_to_job_with_paid_dental_or_vision", "new_va_eligibility", "unpaid_leave", "other_reason", "not_known")


def check_cancel(today: date | None, reason: str = "not_known", event_date: str = "", pays_premiums: str = "", agency_pays_half: str = "", will_enroll_there: str = "") -> str:
    r, problem = rules_for(today)
    if r is None:
        return problem
    as_of = _as_of(r, today)
    family = "Canceling ends family members' coverage too. There is no 31-day extension."
    no_end = "The brochure doesn't say on what date coverage ends after this kind of cancellation, or whether premiums are refunded. BENEFEDS can confirm."
    how = f"Cancel at {BENEFEDS}. {family} {as_of}"
    if _open(r, today):
        return _say("YES", f"it is open season until {_nice(r.day('open_season', 'end'))}. Coverage ends the day before {_nice(r.day('open_season', 'effective'))}.", r.says("cancel_effective", "no_extension"), how)
    if today is None and reason in ("other_reason", "not_known"):
        return _say("YES", f"they can cancel during {_SEASON}. Coverage then ends the day before the date OPM sets for that open season. At any other time, only going on active duty without pay, "
                    "transferring to a federal job with paid dental or vision, or new VA eligibility allows canceling. If the member mentions one, call check_cancel again with it.",
                    r.says("annual_open_season", "cancel_effective", "no_extension"), how)
    on = _day(event_date)
    if reason in ("active_duty_without_pay", "transfer_to_job_with_paid_dental_or_vision"):
        name = next(n for n in r.events if n.startswith("Going on active" if reason.startswith("active") else "Transferring"))
        cite = f"Rule: life event \"{name}\", cancel: {r.events[name]['cancel']} [{r.filename}, p. {r.events[name]['page']}]"
        if reason.startswith("transfer"):
            for answer, question, needed in ((_is(agency_pays_half), "Does the new agency pay 50 percent or more of the dental or vision premium?", "the new agency must pay 50 percent or more of the premium"),
                                             (_is(will_enroll_there), "Will you enroll in the new agency's coverage?", "they must enroll in the new agency's coverage")):
                if answer is None:
                    return _say("ASK", question, cite, r.says("transfer_note"))
                if not answer:
                    return _say("NO", f"{needed}.", cite, r.says("transfer_note"), _wait(r, today), as_of)
        if on is None:
            return _say("ASK", "What date does it start, or did it start?", cite, r.says("qle_window"))
        first, last = on - timedelta(days=r.num("qle_window", "before")), on + timedelta(days=r.num("qle_window", "after"))
        if today and today < first:
            return _say("NO", f"not yet. They can cancel from {_nice(first)} to {_nice(last)}.", cite, r.says("qle_window"), as_of)
        if today and today > last:
            return _say("NO", f"the time limit for this event ended on {_nice(last)}.", cite, r.says("qle_window"), _wait(r, today), as_of)
        return _say("YES", f"\"{name}\" allows canceling. The first day is {_nice(first)}. The last day is {_nice(last)}.", cite, r.says("qle_window"), no_end, how)
    if reason == "new_va_eligibility":
        basis = pays_premiums.strip().lower()
        if basis == "pre_tax":
            return _say("NO", "members who pay premiums before tax can't use the VA exception.", r.says("va_pre_tax"), _wait(r, today), as_of)
        if basis != "post_tax":
            return _say("ASK", "Do you pay premiums before or after tax? Employees automatically pay before tax; annuitants and TRICARE enrollees pay after tax. BENEFEDS can confirm: 1-877-888-3337.", r.says("tax_basis"))
        if on is None:
            return _say("ASK", "What date did you or your family member get the notice of VA dental or vision eligibility?", r.says("va"))
        last = on + timedelta(days=r.num("va", "days"))
        if today and on > today:
            return _say("NO", "not yet. The 60 days start when they receive the VA notice.", r.says("va"), as_of)
        if today and today > last:
            return _say("NO", f"the 60 days after the VA notice ended on {_nice(last)}.", r.says("va"), _wait(r, today), as_of)
        return _say("YES", f"the VA exception allows canceling or changing enrollment type until {_nice(last)}. The VA paperwork must also reach OPM at benefedsportal@opm.gov by then.", r.says("va"), no_end, how)
    if reason == "unpaid_leave":
        return _say("NOT IN BROCHURE", "the brochure mentions enrollment cancelled during leave without pay, but doesn't list going on unpaid leave as an event that allows canceling. "
                    "Coverage ends if premiums can't be withheld and they don't pay BENEFEDS directly.", "" if today else _wait(r, today), REFER, as_of)
    if reason == "other_reason":
        return _say("NO", "not today. Outside open season, only going on active duty without pay, transferring to a federal job with paid dental or vision, or new VA eligibility allows canceling.",
                    _wait(r, today), r.says("stop_paying"), "Stopping direct payments ends coverage. It isn't the same as canceling, so don't suggest it.", as_of)
    return _say("ASK", "Why do you want to cancel? Are you or your spouse going on active military duty without pay, are you transferring to a federal job that pays for dental or vision, or did you or a family member "
                "become eligible for VA dental or vision? If so, on what date?")
