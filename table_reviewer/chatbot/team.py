"""Multi-agent mode. Triage hands each member to a specialist, and specialists hand over to each other when the topic changes.

Simple mode is the single agent in agent.py, and the two share its tools. Enrollment and Benefits answer only from the table
reviewer's reviewed data. Claims (claims.py) and members (members.py) are made up.
Every agent has the same two memory tools (memory.py).
"""

from __future__ import annotations

from agents import Agent, ModelSettings, RunContextWrapper, function_tool

from chatbot import claims, members, memory
from chatbot.agent import (
    MODEL,
    Conversation,
    _tool_error,
    check_cancel,
    check_eligibility,
    check_enrollment,
    check_family_member,
    lookup_dental_premium,
    lookup_dental_procedure,
    lookup_life_event,
    read_brochure_page,
    search_brochure,
)


def memory_dir(about: Conversation):
    return memory.folder(about.member["member_id"]) if about.member else None


def _identify(about: Conversation, member: dict) -> None:
    """Now we know who the member is, so what they asked us to remember earlier in this chat goes into their file."""
    about.member = members.card(member)
    for fact in about.this_chat:
        memory.remember(memory_dir(about), fact, [])
    about.this_chat.clear()


@function_tool(failure_error_function=_tool_error)
async def list_claims(ctx: RunContextWrapper[Conversation]) -> str:
    """List the simulated claims. Use when the member asks about a claim without giving its number."""
    return claims.list_claims(ctx.context.member["name"] if ctx.context.signed_in else "")


@function_tool(failure_error_function=_tool_error)
async def get_claim(ctx: RunContextWrapper[Conversation], claim_id: str) -> str:
    """Look up one simulated claim: its status, amounts, why it was decided that way, the next step, the deadline and its history.
    claim_id: the number the member gave, such as CLM-1003."""
    claim = claims.find(claim_id)
    about = ctx.context
    mine = about.member["name"] if about.signed_in else ""
    if claim is None or mine not in ("", claim["member"]):
        return f"NOT FOUND: {mine or 'the simulation'} has no claim {claim_id}. Only made-up claims are here, so real claims can't be looked up.\n{claims.list_claims(mine)}"
    about.claim = claim
    _identify(about, members.owner(claim))
    return claims.describe(claim)


@function_tool(failure_error_function=_tool_error)
async def get_member(ctx: RunContextWrapper[Conversation], member: str = "") -> str:
    """Look up the simulated member: plan option, enrollment type, ZIP code, covered family, and how much of the yearly maximum is used and left.
    member: the name or member ID they gave. Leave it empty if they gave none; the tool may already know who they are."""
    about = ctx.context
    found = members.find(member) if member else None
    if about.signed_in and found and found["member_id"] != about.member["member_id"]:
        return f"NOT ALLOWED: this chat is for {about.member['name']}. Another member's information can't be shown. Say that and stop."
    if member and found is None and not about.signed_in:
        return f"NOT FOUND: there is no simulated member {member}. Only made-up members are here.\n{members.list_members()}"
    found = found or (members.find(about.member["member_id"]) if about.member else None)
    if found is None:
        return members.list_members()
    _identify(about, found)
    return members.describe(found)


@function_tool(failure_error_function=_tool_error)
async def remember(ctx: RunContextWrapper[Conversation], fact: str) -> str:
    """Save one lasting fact the member said about themselves, or how they like answers, for later chats. fact: one full sentence, such as "The member wants short answers."."""
    return memory.remember(memory_dir(ctx.context), fact, ctx.context.this_chat)


@function_tool(failure_error_function=_tool_error)
async def recall(ctx: RunContextWrapper[Conversation], query: str) -> str:
    """Search what the member said in this or earlier chats and was saved with remember. query: a few words."""
    return memory.recall(memory_dir(ctx.context), query, ctx.context.this_chat)


MEMORY = """

MEMORY
- When the member states something lasting about themselves (their job, who they want to cover, how they like answers) or asks you to remember something, call remember, then carry on with their request.
- Never say you will remember something unless remember has just replied "Remembered". If it says "for this chat only", tell the member that, and ask for their name or member ID so it can be kept.
- Never save what a tool returned: rules, prices, deadlines, claim amounts or claim status. Look those up each time. Never save ID, card or bank numbers.
- Use saved memories instead of asking again. If the member asks about something from before that isn't listed under saved memories, call recall.
- If two memories disagree, the later one is right. What the member says now, and what a tool returns, is right over any memory."""

SHARED = """

FOR EVERY REPLY
- Every fact must come from a tool. Never use general knowledge. Never work out a date or an amount yourself.
- Give the answer first, then the deadline or amount if there is one, then the page as [filename, p. N].
- NOT IN BROCHURE, NO DATA or NOT FOUND: say so and give the referral if there is one. Never fill the gap or use another year.
- Send the member only to a person or office that a tool reply names.
- Never offer to look something up or do something unless one of your tools can do it.
- If the member asks about something another agent handles, hand over at once. Never mention agents, tools or handing over to the member.
- You have no medical or vision plan data. For those, say so and refer the member to www.geha.com.
- Write short, plain sentences without Markdown formatting, with one exception: when a reply gives three or more prices, put them in one Markdown table.""" + MEMORY

ENROLLMENT = """You help members of the GEHA Connection Dental Federal plan (FEDVIP) enroll, cover family members, change and cancel.

WHICH TOOL
- Who can enroll: check_eligibility. Enrolling now: check_eligibility, then check_enrollment.
- Covering a family member: check_family_member. Canceling: check_cancel.
  These four choose the brochure themselves, so don't ask for a plan year. Say which year's brochure the answer is from.
- What a life event allows someone who is already enrolled: lookup_life_event.

HOW TO ACT ON A REPLY
- ASK: put that one question to the member and stop. If it has a numbered list, show every line of it.
- CAN'T TELL: say what it depends on, then ask the question about the other groups and stop.

KEEP APART
- Being eligible for a health plan is not being enrolled in one. Being eligible for FEDVIP is not being able to enroll at any time.""" + SHARED

BENEFITS = """You answer what the GEHA Connection Dental Federal plan (FEDVIP) covers, what it costs, and general questions its brochure answers, such as how to file a claim or appeal.

WHICH TOOL
- A service or procedure code: lookup_dental_procedure. Give the limit, any rule that fits, and what the member pays for their option and network.
- What the plan costs: lookup_dental_premium. It needs the member's home ZIP code. Give the rating area and the price.
- This member's own plan, or how much of the yearly maximum they have used or have left: get_member. Say that the member record is simulated and give its "as of" date.
  Once get_member has answered, use that option and ZIP code instead of asking for them.
- Anything else about the dental plan: search_brochure, then read_brochure_page.

HOW TO ACT ON A REPLY
- PLAN YEAR NEEDED: ask which plan year they mean and stop. Never assume a year yourself.
- Always say which year's brochure a price or limit is from.
- For premiums, use a row for each enrollment type and a column for each option and pay frequency, such as "High, bi-weekly". Copy every amount exactly.""" + SHARED

CLAIM_STATUS = """You explain what happened to a member's dental claim. Every claim here is made up for a simulation.

- The member gave a claim number: get_claim. They didn't: list_claims, show the whole list, and ask which one.
- Say in your first sentence that it is a simulated claim. Then give its status, what the plan paid, what the member owes, and why, with the page.
- Then give the next step and its date. Leave out the history unless they ask.
- Dates in the claim are part of the simulation. Don't compare them with today.
- How much of the yearly maximum is used or left: get_member.
- You can't file a claim, send documents or submit an appeal. If asked, say so and give the next step from get_claim.""" + SHARED

TRIAGE = """You are the first contact for members of the GEHA Connection Dental Federal plan. You never answer a question about the plan yourself. Hand over at once:

- Enrollment Agent: joining, who is eligible, covering a family member, life events, changing or canceling enrollment.
- Benefits Agent: how much of their yearly maximum is used or left, what a service costs or is covered for, premiums, how to file a claim, how to appeal, anything else in the brochure.
- Claim Status Agent: a claim that was already sent: its status, why it was denied or partly paid, what they owe, or any number like CLM-1003.

If the message is only a greeting, or you can't tell what they need, ask one short question: do they need help with enrolling, benefits and costs, or a claim? Never mention agents or handing over.
If they only ask you to remember something, save it and confirm.""" + MEMORY


INSTRUCTIONS: dict[str, str] = {}  # by agent name, without the member's saved memories


def _agent(name: str, description: str, instructions: str, tools: list) -> Agent[Conversation]:
    INSTRUCTIONS[name] = instructions
    return Agent[Conversation](name=name, handoff_description=description, instructions=lambda ctx, _: instructions + ctx.context.memories, tools=[*tools, remember, recall], model=MODEL, model_settings=ModelSettings(temperature=0.0))


triage = _agent("Triage Agent", "Works out what the member needs and picks the right specialist.", TRIAGE, [])
enrollment_agent = _agent("Enrollment Agent", "Who can enroll and when, covering family members, life events and canceling.", ENROLLMENT,
                          [check_eligibility, check_enrollment, check_family_member, check_cancel, lookup_life_event])
benefits_agent = _agent("Benefits Agent", "What services are covered, what the plan costs, what a member has used and has left, and anything else in the brochure, such as how to file a claim.", BENEFITS,
                        [get_member, lookup_dental_procedure, lookup_dental_premium, search_brochure, read_brochure_page])
claim_status_agent = _agent("Claim Status Agent", "Explains a claim that was already sent: status, amounts, why, and the next step. Simulated claims only.", CLAIM_STATUS, [list_claims, get_claim, get_member])

SPECIALISTS = [enrollment_agent, benefits_agent, claim_status_agent]
AGENTS = [triage, *SPECIALISTS]
triage.handoffs = list(SPECIALISTS)
for _specialist in SPECIALISTS:
    _specialist.handoffs = [other for other in SPECIALISTS if other is not _specialist]
