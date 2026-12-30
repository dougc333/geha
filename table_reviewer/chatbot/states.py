"""The enrollment tools as state machines, for the debugging app's graph.

Nothing here is drawn by hand. Each tool is called with every kind of answer to every question it asks, so the graph is what the
code in enrollment.py really does. Two states are one only if they say the same thing and everything after them is the same too.
Below, each question is paired with the argument that answers it; a question that isn't listed is an error, not a gap in the graph.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from typing import Any, Callable

from chatbot import enrollment
from chatbot.agent import today

_PROBE = date(2026, 6, 1)  # any date; the dates worked out from it are written as "60 days after"
OUTCOMES = ("YES", "NO", "ASK", "CAN'T TELL", "NOT IN BROCHURE")
_DATE = re.compile(r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}, \d{4}")
Answer = tuple[str, Any, dict[str, Any]]  # label, value to try, how the app recognizes it in a tool call


def _say(words: str) -> str:
    return words.replace("_", " ").capitalize().replace("tricare", "TRICARE").replace(" va ", " VA ")


def _one_of(values: Any, **labels: str) -> list[Answer]:
    return [(labels.get(v, _say(v)), v, {"is": v}) for v in values if v != "not_known"]


def _span(label: str, low: int, high: int) -> Answer:
    return label, low, {"min": low, "max": high}


YES_NO = _one_of(("yes", "no"))
OR_UNSURE = _one_of(("yes", "no", "member_unsure"), member_unsure="Doesn't know")


def _questions(r: enrollment.Rules) -> dict[str, dict[str, tuple[str, list[Answer]]]]:
    """Tool -> start of the question -> (argument, answers). "" is a tool that starts with a reason instead of a question."""
    day: list[Answer] = [("A date", _PROBE.isoformat(), {"any": True})]
    young, tricare, student, days = r.num("family", "age"), r.num("family_tricare_age", "age"), r.num("family_tricare_age", "student_age"), r.num("newly_eligible", "break_days")
    ages = [_span(f"Under {tricare}", 0, tricare - 1), _span(f"{tricare}", tricare, young - 1), _span(f"{young}", young, student - 1), _span(f"{student} or older", student, 200)]
    return {
        "check_eligibility": {
            "Which of these describes you": ("group", _one_of(enrollment.GROUPS, tcc_enrollee="On Temporary Continuation of Coverage", compensationer="Receiving OWCP compensation")),
            "Are you eligible for FEHB": ("eligible_for_health_plan", OR_UNSURE),
            "Has your agency told you": ("agency_says_eligible", OR_UNSURE),
            "Which kind of annuity": ("annuity_type", _one_of(("immediate", "disability", "deferred", "postponed_not_started", "postponed_started", "member_unsure"), member_unsure="Doesn't know")),
            "Are you receiving a survivor annuity": ("receiving_annuity", OR_UNSURE),
            "Are you receiving monthly OWCP": ("unable_to_return_to_duty", OR_UNSURE),
            "Is the service member": ("sponsor_enrolled", OR_UNSURE),
            "Are you also an eligible family member": ("also_eligible_family_member", OR_UNSURE),
        },
        "check_enrollment": {
            "Are you already in a FEDVIP dental plan": ("current_dental", _one_of(("none", "enrolled", "covered_as_family_member"), none="No")),
            "Has anything changed": ("reason", _one_of(enrollment.REASONS)),
            "How many days was your break": ("break_days", [_span(f"Under {days}", 1, days - 1), _span(f"{days} or more", days, 100000)]),
            "What date": ("event_date", day),
            "Which event was it": ("event", [(name, name, {"event": name}) for name in r.events]),
            "Were you enrolled in dental before": ("cancelled_during_leave", YES_NO),
        },
        "check_family_member": {
            "How is this person related": ("relationship", _one_of(enrollment.RELATIONS)),
            "Is the member eligible through": ("member_is_tricare", _one_of(("yes", "no"), yes="Uniformed services", no="Federal or Postal")),
            "Has the widow or widower": ("remarried", YES_NO),
            "Is this person married": ("married", YES_NO),
            "How old are they": ("age", ages),
            "Do they live with": ("lives_with_member", YES_NO),
            "Are they a full-time student": ("full_time_student", YES_NO),
            "Do they have a disability": ("incapable_of_self_support", YES_NO),
        },
        "check_cancel": {
            "": ("reason", [(label, v, {**match, "unsaid": v == "other_reason"}) for label, v, match in _one_of(
                enrollment.CANCEL_REASONS, other_reason="Another reason, or none", transfer_to_job_with_paid_dental_or_vision="Transfer to a job with paid dental or vision")]),
            "Does the new agency pay": ("agency_pays_half", YES_NO),
            "Will you enroll": ("will_enroll_there", YES_NO),
            "What date": ("event_date", day),
            "Do you pay premiums before": ("pays_premiums", _one_of(("pre_tax", "post_tax"), pre_tax="Before tax", post_tax="After tax")),
        },
    }


def _general(text: str) -> str:
    """The answer without the values that were only used to try it."""
    def words(m: re.Match[str]) -> str:
        apart = (datetime.strptime(m[0], "%B %d, %Y").date() - _PROBE).days
        return "the day itself" if apart == 0 else f"{abs(apart)} days {'after' if apart > 0 else 'before'}"
    text = _DATE.sub(words, text)
    text = re.sub(r"They are \d+, which is over", "They are over", text)
    return re.sub(r"service was \d+ days, and it must", "service must", text)


def machine(tool: str, title: str, run: Callable[..., str], questions: dict[str, tuple[str, list[Answer]]], first: dict[str, Any]) -> dict[str, Any]:
    nodes: dict[str, dict[str, Any]] = {}

    def visit(facts: dict[str, Any]) -> str:
        said = run(today(), **facts).split("\n")[0]
        outcome, _, text = said.partition(": ")
        if outcome not in OUTCOMES:
            raise ValueError(f"{tool} gave an answer that states.py doesn't know: {said}")
        edges: list[dict[str, Any]] = []
        if not facts and "" in questions:  # the member's reason comes first
            outcome, text, param, answers = "ASK", "Why do they want to cancel?", *questions[""]
        elif outcome == "ASK":
            found = next((v for start, v in questions.items() if start and text.startswith(start)), None)
            if found is None:
                raise ValueError(f"{tool} asks a question that states.py doesn't list: {text}")
            param, answers = found
            if param in facts:
                raise ValueError(f"{tool} asks again after {param}={facts[param]}: {text}")
        if outcome == "ASK":
            for label, value, match in answers:
                edges.append({"to": visit({**facts, param: value}), "label": label, "param": param, **match})
        text = _general(text)
        key = hashlib.sha1(json.dumps([outcome, text, edges]).encode()).hexdigest()[:10]
        nodes[key] = {"id": key, "outcome": outcome, "text": text[:1].upper() + text[1:], "answers": edges}
        return key

    start = visit(first)
    return {"tool": tool, "title": title, "start": start, "states": list(nodes.values())}


def machines() -> list[dict[str, Any]]:
    r, problem = enrollment.rules_for(today())
    if r is None:
        raise ValueError(problem)
    asked = _questions(r)
    eligible = {"group": "retired_uniformed_services"}  # check_enrollment only starts once someone is in an eligible group
    return [
        machine("check_eligibility", "Who can enroll", lambda now, **f: enrollment.check_eligibility(now, **{"group": "not_known", **f}), asked["check_eligibility"], {}),
        machine("check_enrollment", "Enrolling now", lambda now, **f: enrollment.check_enrollment(now, eligible, **f), asked["check_enrollment"], {}),
        machine("check_family_member", "Covering family", lambda now, **f: enrollment.check_family_member(now, **{"relationship": "not_known", **f}), asked["check_family_member"], {}),
        machine("check_cancel", "Canceling", enrollment.check_cancel, asked["check_cancel"], {}),
    ]
