"""Seven made-up members for the simulation. No real person, ID or enrollment is here.

Six own the claims in claims.py. Usage includes what GEHA paid on those claims. The yearly maximum and deductible are the
2025 brochure's; the tests check the wording against the reviewed page.
"""

from __future__ import annotations

from chatbot.claims import CLAIMS, FILE

MAXIMUM = {
    "Standard": (18, "For Standard Option, there is an annual benefit maximum per person of $2,500 for in-network services and $2,000 for out-of-network services"),
    "High": (18, "For High Option, there is an unlimited annual benefit maximum per person for combined Class A, Class B and Class C covered services."),
}
DEDUCTIBLE = (20, "There is no calendar year deductible for High Option or Standard Option in-network.")

# in_network and out_of_network: what GEHA has paid for this person in 2025
MEMBERS: list[dict] = [
    {"member_id": "SIM-001", "name": "Alex Sample", "born": "1984-02-11", "zip": "10001", "group": "Federal employee", "option": "High", "enrollment": "Self Only", "covered_since": "2023-01-01",
     "medical_plan": "FEHB plan (not GEHA)", "family": [], "as_of": "2025-04-01", "in_network": 98.40, "out_of_network": 0.00},
    {"member_id": "SIM-002", "name": "Blake Sample", "born": "1979-07-30", "zip": "60601", "group": "Postal Service employee", "option": "High", "enrollment": "Self Plus One", "covered_since": "2024-01-01",
     "medical_plan": "PSHB plan (not GEHA)", "family": ["Robin Sample, spouse"], "as_of": "2025-05-05", "in_network": 112.00, "out_of_network": 104.80},
    {"member_id": "SIM-003", "name": "Casey Sample", "born": "1991-11-05", "zip": "75201", "group": "Federal employee", "option": "High", "enrollment": "Self Only", "covered_since": "2025-01-01",
     "medical_plan": "GEHA medical plan", "family": [], "as_of": "2025-11-10", "in_network": 236.00, "out_of_network": 0.00},
    {"member_id": "SIM-004", "name": "Drew Sample", "born": "1956-04-18", "zip": "35203", "group": "Federal retiree", "option": "High", "enrollment": "Self Only", "covered_since": "2022-01-01",
     "medical_plan": "GEHA medical plan", "family": [], "as_of": "2025-12-31", "in_network": 180.00, "out_of_network": 0.00},
    {"member_id": "SIM-005", "name": "Emery Sample", "born": "1973-09-02", "zip": "94089", "group": "Federal employee", "option": "Standard", "enrollment": "Self and Family", "covered_since": "2021-01-01",
     "medical_plan": "FEHB plan (not GEHA)", "family": ["Jordan Sample, spouse", "Riley Sample, child, age 12"], "as_of": "2025-12-01", "in_network": 2500.00, "out_of_network": 0.00},
    {"member_id": "SIM-006", "name": "Finley Sample", "born": "1968-01-23", "zip": "20001", "group": "Retired from the uniformed services", "option": "High", "enrollment": "Self Plus One", "covered_since": "2020-01-01",
     "medical_plan": "TRICARE", "family": ["Morgan Sample, spouse"], "as_of": "2025-08-20", "in_network": 420.00, "out_of_network": 0.00},
    {"member_id": "SIM-007", "name": "Gray Sample", "born": "1995-06-14", "zip": "94089", "group": "Federal employee", "option": "Standard", "enrollment": "Self Only", "covered_since": "2025-01-01",
     "medical_plan": "GEHA medical plan", "family": [], "as_of": "2025-09-15", "in_network": 850.00, "out_of_network": 0.00},
]
_LIMIT = 2500.00  # Standard Option, in-network


def find(said: str) -> dict | None:
    """By member ID or name."""
    asked = said.strip().lower()
    digits = "".join(ch for ch in asked if ch.isdigit())
    if digits:
        return next((m for m in MEMBERS if int(m["member_id"][4:]) == int(digits)), None)
    return next((m for m in MEMBERS if asked and asked in (m["name"].lower(), m["name"].split()[0].lower())), None)


def owner(claim: dict) -> dict:
    return next(m for m in MEMBERS if m["name"] == claim["member"])


def claims_of(member: dict) -> list[dict]:
    return [c for c in CLAIMS if c["member"] == member["name"]]


def usage(member: dict) -> dict:
    """What has been used of the yearly maximum. High Option has none, so nothing is left to count down."""
    limit = _LIMIT if member["option"] == "Standard" else None
    return {"limit": limit, "used": member["in_network"], "left": None if limit is None else limit - member["in_network"]}


def card(member: dict) -> dict:
    """The member as the debugging app shows them."""
    return {**member, **usage(member), "claims": [c["claim_id"] for c in claims_of(member)]}


def list_members() -> str:
    return "\n".join(["ASK: Which sample member are you? Give the name or member ID.", *(f"{m['member_id']}: {m['name']}" for m in MEMBERS)])


def describe(m: dict) -> str:
    u = usage(m)
    if u["limit"] is None:
        maximum = f"Yearly maximum: none on High Option. GEHA has paid ${m['in_network'] + m['out_of_network']:,.2f} for this member in 2025."
    else:
        maximum = f"Yearly maximum, in-network: ${u['limit']:,.2f}. Used: ${u['used']:,.2f}. Left: ${u['left']:,.2f}. Nothing has been paid out-of-network."
    page, wording = MAXIMUM[m["option"]]
    return "\n".join([
        f"SIMULATED MEMBER {m['member_id']}: {m['name']}. As of {m['as_of']}.",
        f"Plan: {m['option']} Option, {m['enrollment']}, covered since {m['covered_since']}. {m['group']}. Home ZIP code {m['zip']}. Medical coverage: {m['medical_plan']}.",
        f"Covered family: {'; '.join(m['family']) or 'none'}. The amounts below are for {m['name']} only.",
        maximum,
        f'Rule: "{wording}" [{FILE}, p. {page}]',
        f'Rule: "{DEDUCTIBLE[1]}" [{FILE}, p. {DEDUCTIBLE[0]}]',
        "Claims: " + ("; ".join(f"{c['claim_id']} ({c['status']})" for c in claims_of(m)) or "none") + ".",
    ])
