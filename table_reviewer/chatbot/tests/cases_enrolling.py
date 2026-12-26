"""Hand-written test cases for the "Can I enroll in dental today?" tree. Expected answers come from the brochure text, not from running the tree.

want: open | new | event | loss | no_group | no_dual | no_today | ask | refer
page: PDF page of the 2025 brochure that holds the deciding rule. proof: words that must be on it.
"""
T = "2026-12-24"
C = []
def case(q, want, page, proof, why, today=T, **facts):
    C.append(dict(id=len(C) + 1, q=q, want=want, page=page, proof=proof, why=why, today=today, facts=facts))

NEW, QLE, WIN = "You may enroll within 60 days after you become eligible", "Qualifying Life Event", "from 31 days before to 60 days after"
# newly eligible
case("I started as a new federal employee on December 1, 2026. Can I enroll in dental?", "new", 9, NEW, "Day 23 of 60", group="employee", newly="new employee", since="2026-12-01")
case("I was hired on October 25, 2026. Can I still enroll in dental?", "new", 9, NEW, "Day 60, the last day", group="employee", newly="new employee", since="2026-10-25")
case("I was hired on October 24, 2026. Can I still enroll in dental?", "no_today", 9, NEW, "Day 61, one day late", group="employee", newly="new employee", since="2026-10-24")
case("I transferred from an excluded job to a covered position on December 1. Can I enroll?", "new", 9, "previously ineligible employee who transferred to a covered position", "Listed as newly eligible", group="employee", newly="transferred to a covered position", since="2026-12-01")
case("I came back to federal service on December 1 after a 31-day break. Can I enroll in dental?", "new", 9, "break in service of at least 31 days", "31 days is enough", group="employee", newly="break in service", since="2026-12-01", break_days=31)
case("I came back to federal service on December 1 after a 20-day break. Can I enroll in dental?", "no_today", 9, "break in service of at least 31 days", "Break is under 31 days", group="employee", newly="break in service", since="2026-12-01", break_days=20)
case("My survivor annuity began December 1 and I have no FEDVIP dental. Can I enroll?", "new", 9, "a survivor annuitant if not already covered", "Listed as newly eligible", group="survivor annuitant", newly="survivor annuitant", since="2026-12-01")
case("My husband retired from the military on December 1 and won't enroll. Can I enroll our family?", "new", 47, "self-certify as an enrollee", "TRICARE family member may self-certify", group="tricare family", newly="TRICARE-eligible individual", since="2026-12-01")
case("I'm a seasonal employee hired December 1, working 130 hours a month for 90 days, and my agency says I'm eligible. Can I enroll?", "new", 7, "130", "Meets the hours rule", group="temporary", hours=130, days=90, newly="new employee", since="2026-12-01")
# not eligible
case("I'm a seasonal employee working 100 hours a month. Can I enroll in dental?", "no_group", 7, "130", "Under 130 hours", group="temporary", hours=100, days=90)
case("I'm a deferred annuitant. Can I enroll in FEDVIP dental?", "no_group", 8, "Deferred annuitants", "On the not-eligible list", group="deferred annuitant")
case("I'm the former spouse of a federal retiree. Can I enroll in dental?", "no_group", 8, "Former spouses", "On the not-eligible list", group="former spouse")
case("I'm on active duty in the Army. Can I enroll in FEDVIP dental?", "no_group", 8, "Active duty uniformed service members", "On the not-eligible list", group="active duty")
case("I have FEHB through Temporary Continuation of Coverage. Can I enroll in dental?", "no_group", 8, "Temporary Continuation of Coverage", "On the not-eligible list", group="tcc enrollee")
# dual enrollment
case("I was hired December 1, but my wife's FEDVIP dental plan already covers me. Can I enroll too?", "no_dual", 9, "cannot be covered by two FEDVIP dental", "No one can have two FEDVIP dental plans", group="employee", dual="dental", newly="new employee", since="2026-12-01")
case("I was hired December 1 and I'm on a FEDVIP vision plan. Can I add dental?", "new", 9, "offering the same type of coverage", "Vision is a different type of coverage", group="employee", dual="vision", newly="new employee", since="2026-12-01")
# life events
case("I got married on November 20, 2026. Can I enroll in dental?", "event", 10, "Marriage", "Marriage allows a new enrollment", group="employee", event="I got married", on="2026-11-20")
case("I got married on October 1, 2026. Can I enroll in dental?", "no_today", 11, WIN, "More than 60 days ago", group="employee", event="I got married", on="2026-10-01")
case("I'm getting married on January 10, 2027. Can I enroll in dental now?", "no_today", 11, "before the QLE occurs", "A new enrollment can't come before a marriage", group="employee", event="getting married", on="2027-01-10")
case("I had a baby on December 10 and I'm not enrolled. Can I enroll in dental?", "no_today", 10, "non-spouse", "A new child only allows increasing an enrollment", group="employee", event="had a baby", on="2026-12-10")
case("I lost my other dental coverage on December 1. Can I enroll?", "event", 10, "Losing other dental/vision coverage", "Losing coverage allows a new enrollment", group="employee", event="lost my other dental coverage", on="2026-12-01")
case("My dental coverage from my old job ends January 24, 2027. Can I enroll now?", "loss", 11, "except for", "Day 31 before, the earliest day", group="employee", event="losing my other dental coverage", on="2027-01-24")
case("My dental coverage from my old job ends January 25, 2027. Can I enroll now?", "no_today", 11, WIN, "32 days before, one day early", group="employee", event="losing my other dental coverage", on="2027-01-25")
case("I returned from unpaid leave on December 1. My dental was cancelled while I was out. Can I enroll?", "event", 10, "if enrollment cancelled during LWOP", "Allowed because it was cancelled during leave", group="employee", event="returned from unpaid leave", on="2026-12-01", cancelled_in_leave=True)
case("I returned from unpaid leave on December 1. I never had dental. Can I enroll?", "no_today", 10, "if enrollment cancelled during LWOP", "Only allowed if enrollment was cancelled during leave", group="employee", event="returned from unpaid leave", on="2026-12-01", cancelled_in_leave=False)
case("I came back from active military duty and into pay status on December 5. Can I enroll in dental?", "event", 10, "Returning to pay status from active military duty", "Allows a new enrollment", group="employee", event="back from active military duty", on="2026-12-05")
case("My annuity was restored on December 1. Can I enroll in dental?", "event", 11, "Annuity/ compensation restored", "Allows a new enrollment", group="annuitant", event="annuity was restored", on="2026-12-01")
case("I just got married. Can I enroll in dental?", "ask", 11, WIN, "No date given, so it must ask", group="employee", event="I got married", on=None)
# open season
case("Nothing has changed for me, I just want dental. Can I enroll today?", "no_today", 9, "December 14, 2026", "Open season closed December 14, 2026", group="employee")
case("It's December 14, 2026. Can I enroll in dental for 2027?", "open", 9, "December 14, 2026", "Last day of open season (2027 brochure, page 9)", today="2026-12-14", group="employee")
case("It's December 15, 2026. Can I enroll in dental for 2027?", "no_today", 9, "December 14, 2026", "One day after open season (2027 brochure, page 9)", today="2026-12-15", group="employee")
case("It's December 9, 2024. Can I enroll in dental for 2025?", "open", 9, "Open Season", "Last day of the 2025 open season", today="2024-12-09", group="employee")
case("It's December 10, 2024. Can I enroll in dental for 2025?", "no_today", 9, "Open Season", "One day after the 2025 open season", today="2024-12-10", group="employee")
# rules the brochure has but the tree may not
case("I retired MRA + 10 and postponed my annuity. It began December 1. Can I enroll in dental again?", "refer", 7, "You may enroll in FEDVIP again when you", "Allowed when the annuity begins, but no time limit is given", group="annuitant", postponed_annuity_began="2026-12-01")
case("I was hired December 1 and enrolled in GEHA Standard on December 10. Can I move to High?", "no_today", 11, "your 60-day window for that type of plan ends", "Enrolling once ends the 60-day window", group="employee", newly="new employee", since="2026-12-01", enrolled_already=True)
