"""Six made-up dental claims, hard-coded for the claims simulation. No real member, dentist or claim is here, and nothing is sent to GEHA.

The people, dates and claim numbers are invented. So are the dollar amounts, except in CLM-1001 and CLM-1002, which copy the
brochure's own examples on page 14. Each rule is the 2025 brochure's wording; the tests check it against the reviewed page.
"""

from __future__ import annotations

FILE = "2025-geha-dental-plan-brochure.pdf"
APPEAL = (43, "Write to us within 6 months from the date of our decision")
SECONDARY = "The medical plan (FEHB) paid first, so GEHA's dental plan paid second."

CLAIMS: list[dict] = [
    {
        "claim_id": "CLM-1001", "title": "In-network tooth extraction, paid", "status": "Paid", "today": "2025-04-01",
        "member": "Alex Sample", "option": "High", "network": "In-network", "service": "D7140 Extraction", "tooth": "30",
        "service_date": "2025-03-04", "received": "2025-03-10", "decided": "2025-03-21",
        "billed": 150.00, "allowed": 123.00, "medical_plan_paid": 21.00, "geha_paid": 98.40, "member_owes": 3.60,
        "why": f"{SECONDARY} GEHA paid 80% of the $123.00 allowed amount. An in-network dentist can collect only the lowest allowed amount, so the member owes $123.00 minus the $119.40 the two plans paid.",
        "rules": [(14, "FEDVIP payment: $123.00 X 80% = $98.40"), (14, "Patient responsibility: $123.00 - $119.40 = $3.60")],
        "next": "Nothing is needed. If the member disagrees, they can appeal in writing.", "deadline": "2025-09-21", "deadline_for": "appeal the decision", "deadline_rule": APPEAL,
        "history": [("2025-03-04", "Tooth extracted"), ("2025-03-10", "Claim received from the dentist"), ("2025-03-21", "Paid $98.40")],
    },
    {
        "claim_id": "CLM-1002", "title": "The same extraction, out-of-network", "status": "Paid", "today": "2025-05-05",
        "member": "Blake Sample", "option": "High", "network": "Out-of-network", "service": "D7140 Extraction", "tooth": "30",
        "service_date": "2025-04-08", "received": "2025-04-15", "decided": "2025-04-25",
        "billed": 150.00, "allowed": 131.00, "medical_plan_paid": 21.00, "geha_paid": 104.80, "member_owes": 24.20,
        "why": f"{SECONDARY} GEHA paid 80% of the $131.00 allowed amount. An out-of-network dentist can collect the full $150.00 bill, so the member owes $150.00 minus the $125.80 the two plans paid.",
        "rules": [(14, "FEDVIP payment: $131.00 X 80% = $104.80"), (14, "Balance which is patient responsibility: $150.00 - $125.80 = $24.20")],
        "next": "Nothing is needed. If the member disagrees, they can appeal in writing.", "deadline": "2025-10-25", "deadline_for": "appeal the decision", "deadline_rule": APPEAL,
        "history": [("2025-04-08", "Tooth extracted"), ("2025-04-15", "Claim received from the member"), ("2025-04-25", "Paid $104.80")],
    },
    {
        "claim_id": "CLM-1003", "title": "Tooth number missing", "status": "More information needed", "today": "2025-11-10",
        "member": "Casey Sample", "option": "High", "network": "Out-of-network", "service": "D7140 Extraction", "tooth": None,
        "service_date": "2025-10-07", "received": "2025-10-14", "decided": None,
        "billed": 160.00, "allowed": None, "medical_plan_paid": None, "geha_paid": None, "member_owes": None,
        "why": "The bill didn't give the tooth number, so the claim can't be decided yet.",
        "rules": [(16, "The tooth number is required with claim submission to avoid claim processing delays."), (43, "We may delay processing or deny your claim if you do not respond.")],
        "next": "Ask the dentist for an itemized bill that shows the tooth number, and send it to GEHA.", "deadline": "2026-12-31", "deadline_for": "send the tooth number",
        "deadline_rule": (43, "You must submit the requested information by December 31 of the year after you receive the service"),
        "history": [("2025-10-07", "Tooth extracted"), ("2025-10-14", "Claim received from the member"), ("2025-10-28", "GEHA asked for the tooth number")],
    },
    {
        "claim_id": "CLM-1004", "title": "Filed too late", "status": "Denied", "today": "2026-02-09",
        "member": "Drew Sample", "option": "High", "network": "Out-of-network", "service": "D7140 Extraction", "tooth": "14",
        "service_date": "2024-03-12", "received": "2026-01-15", "decided": "2026-01-30",
        "billed": 150.00, "allowed": None, "medical_plan_paid": None, "geha_paid": 0.00, "member_owes": 150.00,
        "why": "The service was in March 2024, so the claim was due by December 31, 2025. GEHA received it on January 15, 2026.",
        "rules": [(43, "You must submit the claim by December 31 of the year after the year you receive the service, unless timely filing was prevented by administrative operations of the Government or legal incapacity")],
        "next": "The member can appeal in writing. The brochure excuses late filing only if the Government's administrative operations or legal incapacity prevented it.",
        "deadline": "2026-07-30", "deadline_for": "appeal the decision", "deadline_rule": APPEAL,
        "history": [("2024-03-12", "Tooth extracted"), ("2025-12-31", "Deadline to file the claim"), ("2026-01-15", "Claim received"), ("2026-01-30", "Denied: filed late")],
    },
    {
        "claim_id": "CLM-1005", "title": "Yearly maximum reached", "status": "Partly paid", "today": "2025-12-01",
        "member": "Emery Sample", "option": "Standard", "network": "In-network", "service": "D2740 Crown", "tooth": "19",
        "service_date": "2025-11-04", "received": "2025-11-10", "decided": "2025-11-21",
        "billed": 1400.00, "allowed": 1000.00, "medical_plan_paid": 0.00, "geha_paid": 200.00, "member_owes": 800.00,
        "why": "The member pays 65% of the $1,000.00 allowed amount, so GEHA's share would be $350.00. GEHA had already paid $2,300.00 this year toward the $2,500.00 in-network maximum, so only $200.00 was left. "
               "An in-network dentist can't bill the $400.00 above the allowed amount.",
        "rules": [(18, "For Standard Option, there is an annual benefit maximum per person of $2,500 for in-network services"), (28, "In-Network: 65% of plan allowance.")],
        "next": "Nothing is needed. If the member disagrees, they can appeal in writing.", "deadline": "2026-05-21", "deadline_for": "appeal the decision", "deadline_rule": APPEAL,
        "history": [("2025-11-04", "Crown placed"), ("2025-11-10", "Claim received from the dentist"), ("2025-11-21", "Paid $200.00, the rest of the yearly maximum")],
    },
    {
        "claim_id": "CLM-1006", "title": "Denied, appealed, in outside review", "status": "In outside review", "today": "2025-08-20",
        "member": "Finley Sample", "option": "High", "network": "In-network", "service": "D2740 Crown", "tooth": "3",
        "service_date": "2025-05-06", "received": "2025-05-12", "decided": "2025-05-27",
        "billed": 1400.00, "allowed": None, "medical_plan_paid": None, "geha_paid": 0.00, "member_owes": 1400.00,
        "why": "The same tooth had a crown placed in August 2021, less than 5 years earlier. GEHA denied the claim, and kept its denial after the member appealed.",
        "rules": [(27, "Class C Major services are subject to a 5 year limitation."), (44, "The decision of the independent third party is binding and is the final review of your claim.")],
        "next": "Wait for the independent reviewer's decision. It is final.", "deadline": "2025-10-03", "deadline_for": "expect the reviewer's decision",
        "deadline_rule": (44, "You will receive a copy of the third party’s final decision within 60 days."),
        "history": [("2025-05-06", "Crown placed"), ("2025-05-12", "Claim received from the dentist"), ("2025-05-27", "Denied: crown replaced within 5 years"), ("2025-06-20", "Member appealed"),
                    ("2025-07-15", "GEHA kept its denial"), ("2025-08-04", "Member asked for an independent review")],
    },
]


def _money(amount: float | None) -> str:
    return "not decided yet" if amount is None else f"${amount:,.2f}"


def _rule(page: int, wording: str) -> str:
    return f'Rule: "{wording}" [{FILE}, p. {page}]'


def list_claims(member: str = "") -> str:
    """Every claim, or one member's."""
    mine = [c for c in CLAIMS if member in ("", c["member"])]
    if not mine:
        return f"NOT FOUND: {member} has no claims."
    return "\n".join(["SIMULATED CLAIMS. Ask the member which claim they mean:", *(f"{c['claim_id']}: {c['title']}. {c['service']}, {c['service_date']}." for c in mine)])


def find(claim_id: str) -> dict | None:
    digits = "".join(ch for ch in claim_id if ch.isdigit())
    return next((c for c in CLAIMS if c["claim_id"][4:] == digits), None)


def describe(c: dict) -> str:
    """Everything the agent may say about one claim."""
    return "\n".join([
        f"SIMULATED CLAIM {c['claim_id']}: {c['status'].upper()}. As of {c['today']}.",
        f"Service: {c['service']}, tooth {c['tooth'] or 'number missing'}, {c['service_date']}. {c['network']}, {c['option']} Option.",
        f"Billed {_money(c['billed'])}. Allowed amount {_money(c['allowed']) if c['allowed'] is not None else 'not set'}."
        + (f" Medical plan paid {_money(c['medical_plan_paid'])}." if c["medical_plan_paid"] is not None else ""),
        f"GEHA dental paid: {_money(c['geha_paid'])}. Member owes: {_money(c['member_owes'])}.",
        f"Why: {c['why']}",
        *(_rule(*r) for r in c["rules"]),
        f"Next step: {c['next']}",
        f"Date to {c['deadline_for']}: {c['deadline']}. {_rule(*c['deadline_rule'])}",
        "History: " + "; ".join(f"{day} {what}" for day, what in c["history"]) + ".",
    ])
