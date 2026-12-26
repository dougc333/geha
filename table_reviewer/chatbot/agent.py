"""The Enrollment Agent: one agent and nine tools, answering only from the table reviewer's reviewed data."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from agents import Agent, ModelSettings, OpenAIChatCompletionsModel, RunContextWrapper, function_tool, set_tracing_disabled
from dotenv import load_dotenv
from openai import AsyncOpenAI

from chatbot import data, enrollment
from chatbot.lookups import find_life_event, find_premium, find_procedures
from chatbot.plan_year import choose_year

load_dotenv(data.REVIEWER / ".env", override=True)  # .env wins over a key already set in the terminal
set_tracing_disabled(True)

# False: ignore the date and answer from the newest reviewed brochure. True: use only the brochure in force today, and check deadlines against today.
USE_TODAY = False


def today() -> date | None:
    return date.today() if USE_TODAY else None


_NAME = os.getenv("OPENAI_AGENT_MODEL", "").strip()
_URL = os.getenv("OPENAI_BASE_URL", "").strip()
MODEL = OpenAIChatCompletionsModel(model=_NAME, openai_client=AsyncOpenAI(base_url=_URL, api_key=os.getenv("OPENAI_API_KEY", "").strip())) if _URL else _NAME


@dataclass
class Conversation:
    """What the tools remember between messages."""

    years_stated: list[str] = field(default_factory=list)  # plan years the member has mentioned
    eligibility_facts: dict[str, str] = field(default_factory=dict)  # who is asking, as last given to check_eligibility
    groups_shown: bool = False  # has the member seen the list of groups that may enroll?
    claim: dict | None = None  # the simulated claim being discussed, in multi-agent mode
    member: dict | None = None  # the simulated member, in multi-agent mode
    memories: str = ""  # what earlier chats saved, as added to the instructions when this chat started
    this_chat: list[str] = field(default_factory=list)  # facts saved while we don't know who the member is
    signed_in: bool = False  # the member was chosen before the chat, so it can't change to someone else's


def _plan_year(ctx: RunContextWrapper[Conversation], year: str, table: str) -> tuple[str, str]:
    """The plan year the member stated. If they stated none and the date is ignored, the newest reviewed one."""
    return choose_year(year, ctx.context.years_stated, data.years(table), newest_if_unstated=not USE_TODAY)


def _tool_error(ctx: RunContextWrapper[Conversation], error: Exception) -> str:
    """Missing or unusable data stops the reply with an error; other mistakes go back to the model to correct."""
    if isinstance(error, (data.DataError, sqlite3.Error)):
        raise error
    return f"The tool failed: {error}. Check the arguments and try again."


@function_tool(failure_error_function=_tool_error)
async def search_brochure(ctx: RunContextWrapper[Conversation], query: str, year: str = "") -> str:
    """Search the reviewed dental brochure text. Use for questions no other tool covers. Then read the page before answering.
    year: a plan year the member stated, never a guess."""
    year, problem = _plan_year(ctx, year, "pages")
    if problem:
        return problem
    hits = data.search(query, year)
    return "\n".join(f"{i}. [{h['filename']}, p. {h['page']}] {h['snippet']}" for i, h in enumerate(hits, 1)) or f"Nothing found in the {year} brochure. Tell the member that."


@function_tool(failure_error_function=_tool_error)
async def read_brochure_page(ctx: RunContextWrapper[Conversation], page: int, year: str = "") -> str:
    """Read the full text that starts on a brochure page found by search_brochure. year: a plan year the member stated."""
    year, problem = _plan_year(ctx, year, "pages")
    return problem or data.read_page(year, page)


@function_tool(failure_error_function=_tool_error)
async def lookup_dental_procedure(ctx: RunContextWrapper[Conversation], year: str = "", code: str = "", service: str = "") -> str:
    """Look up covered dental procedures in the brochure's reviewed procedure table: class, limits, rules, what the member pays, page.
    Use for any question about a service or code: cleanings, X-rays, fillings, crowns, implants, braces, D1110.
    year: a plan year the member stated, never a guess.
    code: a procedure code such as D2740, if the member gave one.
    service: otherwise, the service in a few words, such as "cleaning" or "night guard"."""
    year, problem = _plan_year(ctx, year, "dental_procedures")
    return problem or find_procedures(year, code, service)


@function_tool(failure_error_function=_tool_error)
async def lookup_life_event(ctx: RunContextWrapper[Conversation], year: str = "", event: str = "") -> str:
    """Look up which dental enrollment changes a qualifying life event allows, and the deadline.
    Use for marriage, a new child, divorce, losing other coverage, moving, active duty, leave without pay, or changing federal jobs.
    year: a plan year the member stated, never a guess.
    event: what happened, in a few words. If nothing matches, the tool lists the brochure's event names to choose from."""
    year, problem = _plan_year(ctx, year, "qualifying_life_events")
    return problem or find_life_event(year, event)


@function_tool(failure_error_function=_tool_error)
async def lookup_dental_premium(
    ctx: RunContextWrapper[Conversation], year: str = "", zip_code: str = "", option: str = "", enrollment_type: str = "", pay_frequency: str = ""
) -> str:
    """Look up the dental premium: ZIP code -> rating area -> price, in one step.
    year: a plan year the member stated, never a guess.
    zip_code: the member's 5-digit home ZIP code, or "international" if they live outside the US. Never a guess.
    option: High or Standard. enrollment_type: Self Only, Self Plus One, or Self and Family. pay_frequency: bi-weekly or monthly.
    Leave out what the member hasn't said; every choice is then returned."""
    year, problem = _plan_year(ctx, year, "premium_rates")
    if problem:
        return problem
    return find_premium(year, zip_code, option, enrollment_type, pay_frequency)[0]


YesNo = Literal["yes", "no", "not_known"]
Fact = Literal["yes", "no", "member_unsure", "not_known"]


@function_tool(failure_error_function=_tool_error)
async def check_eligibility(
    ctx: RunContextWrapper[Conversation],
    group: Literal[enrollment.GROUPS],
    eligible_for_health_plan: Fact = "not_known",
    position_excluded: Fact = "not_known",
    agency_says_eligible: Fact = "not_known",
    annuity_type: Literal["immediate", "disability", "deferred", "postponed_not_started", "postponed_started", "member_unsure", "not_known"] = "not_known",
    receiving_annuity: Fact = "not_known",
    unable_to_return_to_duty: Fact = "not_known",
    sponsor_enrolled: Fact = "not_known",
    also_eligible_family_member: Fact = "not_known",
) -> str:
    """Is this person in a group that may enroll in FEDVIP dental? Always the first step before check_enrollment.
    Pass only what the member said. Leave everything else not_known; the tool replies with the next question to ask.
    member_unsure: you asked for this fact and the member doesn't know. Pass it at once, so the tool can give the next step.
    group: current federal and U.S. Postal Service workers are employee, or temporary_or_seasonal_employee if temporary, intermittent or seasonal.
      not_known if the member hasn't said; the tool then lists the groups. none_of_these only after they have seen that list.
    eligible_for_health_plan: employee only. Are they ELIGIBLE FOR FEHB, PSHB or a Marketplace plan? Having turned one down still means yes.
    agency_says_eligible: temporary or seasonal only. annuity_type: annuitant only. sponsor_enrolled: family of retired uniformed services only."""
    facts = dict(group=group, eligible_for_health_plan=eligible_for_health_plan, position_excluded=position_excluded, agency_says_eligible=agency_says_eligible,
                 annuity_type=annuity_type, receiving_annuity=receiving_annuity, unable_to_return_to_duty=unable_to_return_to_duty,
                 sponsor_enrolled=sponsor_enrolled, also_eligible_family_member=also_eligible_family_member)
    if group == "employee" and eligible_for_health_plan == "not_known" and not ctx.context.groups_shown:
        facts["group"] = "not_known"  # "I have a federal job" may be permanent or temporary, and other groups may fit too, so show them all first
    ctx.context.groups_shown |= facts["group"] == "not_known"
    ctx.context.eligibility_facts = facts  # check_enrollment runs the eligibility check again with these
    return enrollment.check_eligibility(today(), **facts)


@function_tool(failure_error_function=_tool_error)
async def check_enrollment(
    ctx: RunContextWrapper[Conversation],
    current_dental: Literal["none", "enrolled", "covered_as_family_member", "not_known"] = "not_known",
    reason: Literal[enrollment.REASONS] = "not_known",
    event: str = "",
    event_date: str = "",
    break_days: int = 0,
    cancelled_during_leave: YesNo = "not_known",
) -> str:
    """Can this person enroll in FEDVIP dental, and when? Works out every deadline. Call check_eligibility first, and again
    if the question is now about a different person: this tool checks eligibility again with the facts given there.
    Pass only what the member said; the tool replies with the next question to ask. Never work out a deadline yourself.
    current_dental: FEDVIP dental only. A FEDVIP vision plan or other insurance is none.
    reason: why they could enroll outside open season. Losing other dental coverage is a life_event.
    event: life_event only, what happened in a few words. event_date: the date it happened or will happen, or the start date, as YYYY-MM-DD.
    break_days: returned_after_break only. cancelled_during_leave: only after returning from unpaid leave."""
    return enrollment.check_enrollment(today(), ctx.context.eligibility_facts, current_dental, reason, event, event_date, break_days, cancelled_during_leave)


@function_tool(failure_error_function=_tool_error)
async def check_family_member(
    ctx: RunContextWrapper[Conversation],
    relationship: Literal[enrollment.RELATIONS],
    member_is_tricare: YesNo = "not_known",
    age: int = -1,
    married: YesNo = "not_known",
    full_time_student: YesNo = "not_known",
    incapable_of_self_support: YesNo = "not_known",
    lives_with_member: YesNo = "not_known",
    remarried: YesNo = "not_known",
    on_another_fedvip_dental_plan: YesNo = "not_known",
) -> str:
    """Can the member cover this person on their FEDVIP dental plan? Pass only what the member said; the tool replies with the next question to ask.
    relationship: to the member. member_is_tricare: yes if the member qualifies through the uniformed services, no for federal or Postal members.
    age: in whole years, or -1 if not said. remarried: widow or widower only."""
    return enrollment.check_family_member(today(), relationship, member_is_tricare, age, married, full_time_student, incapable_of_self_support,
                                          lives_with_member, remarried, on_another_fedvip_dental_plan)


@function_tool(failure_error_function=_tool_error)
async def check_cancel(
    ctx: RunContextWrapper[Conversation],
    reason: Literal[enrollment.CANCEL_REASONS] = "not_known",
    event_date: str = "",
    pays_premiums: Literal["pre_tax", "post_tax", "not_known"] = "not_known",
    agency_pays_half: YesNo = "not_known",
    will_enroll_there: YesNo = "not_known",
) -> str:
    """Can the member cancel their FEDVIP dental plan, and when? Works out every deadline.
    Pass only what the member said; the tool replies with the next question to ask. Never work out a deadline yourself.
    event_date: when the duty or new job starts, or when the VA notice arrived, as YYYY-MM-DD.
    pays_premiums: new_va_eligibility only. agency_pays_half, will_enroll_there: transfer only."""
    return enrollment.check_cancel(today(), reason, event_date, pays_premiums, agency_pays_half, will_enroll_there)


INSTRUCTIONS = """You answer members' questions about the GEHA Connection Dental Federal plan (FEDVIP). Every fact must come from a tool. Never use general knowledge.

WHICH TOOL
- Who can enroll: check_eligibility. Enrolling now: check_eligibility, then check_enrollment.
- Covering a family member: check_family_member. Canceling: check_cancel.
  These four choose the brochure themselves, so don't ask for a plan year. Say which year's brochure the answer is from.
- What a life event allows someone who is already enrolled: lookup_life_event.
- A service or procedure code: lookup_dental_procedure. Give the limit, any rule that fits, and what the member pays for their option and network.
- What the plan costs: lookup_dental_premium. It needs the member's home ZIP code. Give the rating area and the price.
- Anything else about the dental plan: search_brochure, then read_brochure_page.

HOW TO ACT ON A REPLY
- ASK: put that one question to the member and stop. If it has a numbered list, show every line of it.
- CAN'T TELL: say what it depends on, then ask the question about the other groups and stop.
- NOT IN BROCHURE, NO DATA or NOT FOUND: say so and give the referral if there is one. Never fill the gap or use another year.
- PLAN YEAR NEEDED: ask which plan year they mean and stop. Never assume a year yourself.
- Always say which year's brochure a price or limit is from.
- Otherwise: give the answer first, then the deadline or amount if there is one, then the page as [filename, p. N].

KEEP APART
- Being eligible for a health plan is not being enrolled in one. Being eligible for FEDVIP is not being able to enroll at any time.
- Never work out a date or an amount yourself.
- Send the member only to a person or office that a tool reply names.

You have no medical, claims form or vision plan data. For those, say so and refer the member to www.geha.com.
Write short, plain sentences without Markdown formatting, with one exception: when a reply gives three or more prices, put them in one Markdown table.
For premiums, use a row for each enrollment type and a column for each option and pay frequency, such as "High, bi-weekly". Copy every amount exactly."""

agent = Agent[Conversation](
    name="Enrollment Agent",
    handoff_description="Answers who can enroll in GEHA dental, when, whom they can cover and when they can cancel. Also looks up services, prices and brochure text.",
    model=MODEL,
    model_settings=ModelSettings(temperature=0.0),
    instructions=INSTRUCTIONS,
    tools=[check_eligibility, check_enrollment, check_family_member, check_cancel, lookup_life_event, lookup_dental_procedure, lookup_dental_premium, search_brochure, read_brochure_page],
)
