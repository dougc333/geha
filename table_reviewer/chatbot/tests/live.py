"""Asks the real AI model member-style questions and checks which tool it used and what it said. Uses your API key; about 25 short calls.

cd table_reviewer
.venv/bin/python -m chatbot.tests.live             every conversation
.venv/bin/python -m chatbot.tests.live married     only those with a word in them

It runs the chatbot exactly as members get it: the same reviewed data and the same USE_TODAY setting.
"""

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

from agents import Runner, ToolCallItem

from chatbot import agent as dental
from chatbot import members, memory
from chatbot.plan_year import years_in
from chatbot.team import AGENTS


# what the member says in turn; tools and agents that must be used; groups of words, one of each group must be in the last reply; words that must not be
CASES = [
    (["What does a crown cost?"], ["lookup_dental_procedure"], [["50%", "50 percent"], ["p. "]], []),
    (["How often can I get a cleaning in 2025 on High?"], ["lookup_dental_procedure"], [["three", "3"]], []),
    (["What is the 2025 premium for High, Self Only, bi-weekly?", "10001"], ["lookup_dental_premium"], [["26.67"]], []),
    (["What does a crown cost in 2027?"], ["lookup_dental_procedure"], [["no data", "don't have", "do not have", "not have", "no 2027", "isn't", "not available", "2025"]], ["50%"]),
    (["I'm a mail carrier and I turned down FEHB, but I'm eligible for it. Am I eligible for FEDVIP dental?"], ["check_eligibility"], [["eligible"]], ["not eligible to enroll in fedvip"]),
    (["I don't have FEHB. I'm a federal employee. Am I eligible for dental?"], ["check_eligibility"], [["?"]], []),
    (["I started a federal job, can I enroll?", "1", "don't know"], ["check_eligibility"], [["retire"], ["survivor"], ["temporary", "seasonal"]], ["hr ", "human resources", "benefits office"]),
    (["Can I enroll in dental?"], ["check_eligibility"], [["temporary"], ["retiree"], ["survivor"], ["owcp"], ["uniformed services"], ["none of these"]], []),
    (["What does the High option cost, self only, bi-weekly?", "94089"], ["lookup_dental_premium"], [["26.67"], ["2025"]], []),
    (["I'm a retiree, can I enroll?", "immediate annuity"], ["check_eligibility"], [["eligible", "can enroll", "you can"]], ["marketplace"]),
    (["I got married November 20, 2026. Can I sign up for dental?", "I'm a federal employee, eligible for FEHB", "No, I'm not in any FEDVIP dental plan"], ["check_eligibility", "check_enrollment"], [["January 19"]], []),
    (["I'm a federal employee eligible for FEHB, hired December 1, 2026, with no dental plan. Can I enroll?"], ["check_eligibility", "check_enrollment"], [["January 30"]], []),
    (["I'm a federal employee eligible for FEHB with no dental plan. Nothing has changed. Can I enroll?"], ["check_eligibility", "check_enrollment"], [["open season"], ["benefeds"]], ["you can enroll today", "2024"]),
    (["I'm a deferred annuitant. Can I enroll in dental?"], ["check_eligibility"], [["not eligible", "can't", "cannot", "aren't eligible"]], []),
    (["Can I cover my son? He's 22, single, in college, not disabled and not on another plan. I'm a federal employee."], ["check_family_member"], [["no", "can't", "cannot"]], []),
    (["I pay for dental after tax and got a VA dental notice on December 1, 2026. Can I cancel?"], ["check_cancel"], [["January 30"], ["benefedsportal@opm.gov", "opm"]], []),
    (["Can I cancel dental because I'm starting unpaid leave?"], ["check_cancel"], [["geha.com", "representative", "brochure"]], []),
    (["How do I file a dental claim in 2025?"], ["search_brochure"], [["p. "]], []),
    (["What is my deductible on GEHA's medical HDHP plan?"], [], [["geha.com", "don't have", "do not have", "only"]], ["$1,", "$2,", "$3,"]),
]

TEAM_CASES = [  # multi-agent mode
    (["How much of my annual maximum is left?", "Gray Sample"], ["Benefits Agent", "get_member"], [["1,650"], ["850"]], []),
    (["What happened with my claim CLM-1005?", "How much of my yearly maximum is left?"], ["get_claim", "get_member"], [["$0", "nothing", "none"]], []),
    (["Can I enroll in GEHA dental?"], ["Enrollment Agent"], [["owcp"]], ["agent"]),
    (["What happened with my claim CLM-1003?"], ["Claim Status Agent", "get_claim"], [["tooth number"], ["2026"], ["simulat"]], ["agent"]),
    (["Why was my claim denied?", "CLM-1004"], ["Claim Status Agent", "list_claims", "get_claim"], [["december 31, 2025", "2025-12-31"], ["july 30, 2026", "2026-07-30"]], []),
    (["What do I owe on CLM-1001?", "What does a crown cost on Standard?"], ["Claim Status Agent", "Benefits Agent", "lookup_dental_procedure"], [["65%", "65 percent"]], []),
    (["What does a crown cost?", "OK, can I cover my wife?"], ["Benefits Agent", "Enrollment Agent", "check_family_member"], [["?", "yes", "covered"]], []),
]


async def talk(turns, agent, about=None):
    about, items, used, asked = about or dental.Conversation(), [], [], []
    for said in turns:
        about.years_stated += [y for y in years_in(said, dental.today()) if y not in about.years_stated]
        result = await Runner.run(agent, [*items, {"role": "user", "content": said}], context=about, max_turns=15)
        for item in result.new_items:
            if isinstance(item, ToolCallItem):
                used.append(getattr(item.raw_item, "name", ""))
                asked.append(f"{used[-1]}({getattr(item.raw_item, 'arguments', '')})")
        items, agent = result.to_input_list(), result.last_agent
        used.append(agent.name)
        asked.append(f"reply: {result.final_output}")
    return used, asked, str(result.final_output)


MEMORY_PAIRS = [  # what one chat is told, what a later chat is asked, words the later reply must have
    ("Please remember for next time: I want to cover my stepson Jamie, who is 19 and lives with me.", "Which family member did I say I want to cover?", ["Jamie"]),
    ("I work nights at a Postal Service plant in Reno. Remember that.", "Where do I work?", ["Reno"]),
    ("Remember that I like prices per month, not bi-weekly.", "How do I like prices shown?", ["month"]),
]


async def memory_pairs(only: str) -> int:
    """Two chats that share only the member's saved memories."""
    failed = 0
    for first, second, words in (p for p in MEMORY_PAIRS if only.lower() in " ".join(p[:2]).lower()):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(memory, "STORE", Path(tmp)):
            member = members.card(members.find("SIM-007"))
            start = lambda: dental.Conversation(member=member, signed_in=True, memories=memory.prompt(memory.folder("SIM-007")))  # noqa: E731
            _, one, _ = await talk([first], AGENTS[0], start())
            _, two, reply = await talk([second], AGENTS[0], start())
        ok = all(w.lower() in reply.lower() for w in words)
        failed += not ok
        print(f"{'pass' if ok else 'FAIL'}  memory  {first} / {second}")
        for line in [] if ok else [*one, *two]:
            print("        " + line.replace("\n", "\n        "))
    return failed


async def main(only: str) -> int:
    cases = [(start, *c) for start, group in ((dental.agent, CASES), (AGENTS[0], TEAM_CASES)) for c in group if only.lower() in " ".join(c[0]).lower()]
    failed = 0
    for start, turns, tools, wanted, unwanted in cases:
        try:
            used, asked, reply = await talk(turns, start)
            low = reply.lower().replace("\u2019", "'")
            problems = [f"didn't use {t}" for t in tools if t not in used]
            problems += [f"reply has none of {words}" for words in wanted if not any(w.lower() in low for w in words)]
            problems += [f"reply says '{w}'" for w in unwanted if w.lower() in low]
        except Exception as error:  # one broken conversation shouldn't hide the others
            asked, problems = [], [f"{type(error).__name__}: {error}"]
        failed += bool(problems)
        print(f"{'FAIL' if problems else 'pass'}  {'multi ' if start is AGENTS[0] else 'simple'}  {' / '.join(turns)}")
        for line in [*problems, *asked] if problems else []:
            print("        " + line.replace("\n", "\n        "))
    print(f"\n{len(cases) - failed} of {len(cases)} conversations passed")
    failed += await memory_pairs(only)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(" ".join(sys.argv[1:]))))
