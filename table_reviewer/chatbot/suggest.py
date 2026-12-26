"""What the member might say next, shown as buttons above the chat. Plain rules, no AI: each one is an answer the last tool is
waiting for, or a question the agents have a tool for."""

from __future__ import annotations

import re

UNSURE = "I don't know"
GROUPS = ["I'm a current federal employee", "I'm a temporary employee", "I'm a federal retiree", "None of these"]
ANSWERS = [  # words in the tool's question -> likely answers
    ("which of these describes", GROUPS),
    ("eligible for fehb", ["Yes, I'm eligible for FEHB", "No, I'm not eligible", UNSURE]),
    ("which kind of annuity", ["An immediate annuity", "A disability annuity", "A deferred annuity", UNSURE]),
    ("already in a fedvip dental plan", ["No, I have no dental plan", "Yes, I'm enrolled", "I'm covered as a family member"]),
    ("has anything changed", ["Nothing has changed", "I started a federal job on December 1, 2026", "I got married on December 5, 2026"]),
    ("eligible through the uniformed services", ["As a federal employee", "Through the uniformed services"]),
    ("how is this person related", ["My spouse", "My child", "My stepchild"]),
    ("why do you want to cancel", ["I just don't need it", "I'm transferring to another federal job", "I became eligible for VA dental"]),
    ("before or after tax", ["Before tax", "After tax", UNSURE]),
    ("which sample member", ["Gray Sample", "Emery Sample", "Alex Sample"]),
]
CLAIMS = {
    "Paid": ["Why do I owe that amount?", "How do I appeal?"],
    "Partly paid": ["Why wasn't it paid in full?", "How do I appeal?"],
    "Denied": ["How do I appeal?", "What must an appeal include?"],
    "More information needed": ["What must my bill show?", "What happens if I don't reply?"],
    "In outside review": ["Is the reviewer's decision final?", "What is the history of this claim?"],
}
AFTER = {
    "check_enrollment": ["What does the plan cost?", "Can I cover my spouse?"],
    "check_eligibility": ["Can I enroll now?", "What does the plan cost?"],
    "check_family_member": ["What does Self Plus One cost?", "Can I enroll?"],
    "check_cancel": ["What life events let me change my plan?", "When does my coverage end?"],
    "lookup_life_event": ["How long do I have to make the change?", "Can I cover my spouse?"],
    "lookup_dental_procedure": ["Can I get an estimate before treatment?", "What does the plan cost?"],
    "lookup_dental_premium": ["What does a crown cost?", "Can I enroll?"],
    "search_brochure": ["What is the deadline to file a claim?", "How do I appeal a denied claim?", "How do I file a dental claim?"],
}
AFTER["read_brochure_page"] = AFTER["search_brochure"]
MAXIMUM = "How much of my yearly maximum is left?"


def next_steps(tool: str, result: str, about, asked: list[str], multi: bool) -> list[str]:
    """Up to four things to say next, after a reply whose last tool call was `tool`."""
    if result.startswith("ASK:"):
        question = result.split("\nRule:")[0][4:].strip().lower()
        ideas = next((answers for words, answers in ANSWERS if words in question), None)
        if ideas is None:  # yes-or-no questions get buttons; ages and dates are typed
            ideas = ["Yes", "No", UNSURE] if re.match(r"(is|are|do|does|did|has|have|will|were|was)\b", question) else []
        return ideas  # answers may repeat from one question to the next
    if result.startswith("CAN'T TELL"):
        return [*GROUPS[1:3], "None of these"]
    if tool == "remember":  # kept for this chat only, so the agent asks who they are
        return ["Gray Sample", "Emery Sample", "Alex Sample"]
    if tool == "get_claim" and about.claim and not result.startswith("NOT"):
        ideas = [*CLAIMS[about.claim["status"]], MAXIMUM]
    elif tool == "list_claims" or tool == "get_claim":
        ideas = [f"What happened with {number}?" for number in re.findall(r"CLM-\d+", result)[-4:]]
    elif tool == "get_member":
        ideas = ["What would a crown cost me?", "What does my plan cost?", "What claims do I have?"]
    else:
        ideas = list(AFTER.get(tool, ["Can I enroll?", "What does a crown cost?", "How do I file a dental claim?"]))
        if multi and tool in ("lookup_dental_procedure", "lookup_dental_premium"):
            ideas.insert(0, MAXIMUM)
        if multi and not tool:
            ideas.append("What happened with my claim?")
    said = {a.strip().lower() for a in asked}
    return [idea for idea in ideas if idea.lower() not in said][:4]
