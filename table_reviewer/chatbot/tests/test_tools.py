"""One test per case for the four enrollment tools, plus the reviewed data and the lookups. No AI and no API key needed.

cd table_reviewer
.venv/bin/python -m unittest chatbot.tests.test_tools                          every test
.venv/bin/python -m unittest -v chatbot.tests.test_tools.TestCheckCancel       one group, with each question
.venv/bin/python -m unittest -v -k married chatbot.tests.test_tools            tests with a word in the name

Add cases in cases_tools.py (eligibility, family, cancel) or cases_enrolling.py (enrolling).
Most cases are dated December 2026, when the 2027 brochure applies. Until its boxes are approved, those use rules_2027_for_tests.json.
"""

import json
import re
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from chatbot import claims, data, enrollment, lookups, members, memory, states, suggest
from chatbot.plan_year import choose_year, years_in
from chatbot.suggest import next_steps
from chatbot.tests.cases_enrolling import C as TREE
from chatbot.tests.cases_tools import C as TOOLS

TODAY = date(2026, 12, 24)
HERE = Path(__file__).parent
KEYS = ("filename", "year", "source_page", "kind", "name", "vals", "wording")
SAMPLE_2027 = [dict(zip(KEYS, r)) for r in json.loads((HERE / "rules_2027_for_tests.json").read_text(encoding="utf-8"))["rows"]]
REVIEWED = enrollment.books()
TEST_BOOKS = REVIEWED if any(b.year == "2027" for b in REVIEWED) else [*REVIEWED, enrollment.practice_book()]
EMPLOYEE = dict(group="employee", eligible_for_health_plan="yes")
WANT = {"open": "YES", "new": "YES", "event": "YES", "loss": "YES", "no_group": "NO", "no_dual": "NO", "no_today": "NO", "ask": "ASK", "refer": "NOT IN BROCHURE"}
CONTAINS = {"open": "it is open season", "new": "newly eligible", "event": "allows a new enrollment", "loss": "allows a new enrollment", "no_dual": "covered by two", "no_group": "eligible"}
ANNUITY = {"deferred annuitant": dict(group="annuitant", annuity_type="deferred")}
GROUP = {"employee": dict(group="employee", eligible_for_health_plan="yes"), "annuitant": dict(group="annuitant", annuity_type="immediate"),
         "survivor annuitant": dict(group="survivor_annuitant", receiving_annuity="yes"), "tricare family": dict(group="family_of_retired_uniformed_services", sponsor_enrolled="no"),
         "former spouse": dict(group="former_spouse"), "active duty": dict(group="active_duty"), "tcc enrollee": dict(group="tcc_enrollee"), **ANNUITY}
NEWLY = {"new employee": "new_employee", "transferred to a covered position": "transferred_to_covered_position", "break in service": "returned_after_break",
         "survivor annuitant": "new_survivor_annuitant", "TRICARE-eligible individual": "newly_tricare_eligible"}

def tree(c):
    """check_enrollment runs the eligibility check itself, from the same facts."""
    f, today = c["facts"], date.fromisoformat(c["today"])
    who = dict(GROUP[f["group"]]) if f["group"] != "temporary" else dict(group="temporary_or_seasonal_employee", agency_says_eligible="yes" if f["hours"] >= 130 else "no")
    if "postponed_annuity_began" in f: who = dict(group="annuitant", annuity_type="postponed_started")
    a = dict(current_dental="covered_as_family_member" if f.get("dual") == "dental" else "enrolled" if f.get("enrolled_already") else "none", reason="nothing_changed")
    if f.get("newly"): a.update(reason=NEWLY[f["newly"]], event_date=f["since"], break_days=f.get("break_days", 0))
    if f.get("event"): a.update(reason="life_event", event=f["event"], event_date=f["on"] or "")
    if "cancelled_in_leave" in f: a.update(cancelled_during_leave="yes" if f["cancelled_in_leave"] else "no")
    if "postponed_annuity_began" in f: a.update(reason="postponed_annuity_began", event_date=f["postponed_annuity_began"])
    return enrollment.check_enrollment(today, who, **a)



class WithTestBooks(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(enrollment, "books", lambda: TEST_BOOKS)
        patch.start()
        self.addCleanup(patch.stop)


class TestCheckEligibility(WithTestBooks): ...
class TestCheckEnrollment(WithTestBooks): ...
class TestCheckFamilyMember(WithTestBooks): ...
class TestCheckCancel(WithTestBooks): ...


_CLASSES = {"check_eligibility": TestCheckEligibility, "check_enrollment": TestCheckEnrollment, "check_family_member": TestCheckFamilyMember, "check_cancel": TestCheckCancel}


def _add(number, tool, question, as_of, want, words, ask):
    def test(self):
        answer = ask()
        got = answer.split(":", 1)[0]
        self.assertEqual(got, want, f"\nQuestion: {question} (as of {as_of})\nAnswer:   {answer}")
        self.assertIn(words.lower(), answer.lower(), f"\nQuestion: {question}")
        if got in ("YES", "NO") or got == "NOT IN BROCHURE" and tool != "check_cancel":
            self.assertRegex(answer, r"\[20\d\d-.*, p\. \d+\]", "The answer must give its page")

    test.__doc__ = f"{question} -> {want}"
    setattr(_CLASSES[tool], f"test_{number:03d}_{re.sub(r'[^a-z0-9]+', '_', question.lower()).strip('_')[:60]}", test)


for _i, _c in enumerate(TREE, 1):
    _add(_i, "check_enrollment", _c["q"], _c["today"], WANT[_c["want"]], CONTAINS.get(_c["want"], ""), lambda c=_c: tree(c))
for _i, (_tool, _q, _args, _want, _has, _today) in enumerate(TOOLS, len(TREE) + 1):
    _add(_i, _tool, _q, _today, _want, _has, lambda t=_tool, a=_args, d=_today: getattr(enrollment, t)(date.fromisoformat(d), **a))


class TestSafeguards(WithTestBooks):
    def test_enrollment_runs_the_eligibility_check(self):
        """someone who isn't eligible is refused by check_enrollment itself, and a missing fact is asked for"""
        hired = dict(current_dental="none", reason="new_employee", event_date="2026-12-01")
        self.assertTrue(enrollment.check_enrollment(TODAY, {}, **hired).startswith("CHECK ELIGIBILITY FIRST"))
        self.assertTrue(enrollment.check_enrollment(TODAY, EMPLOYEE, **hired).startswith("YES"))
        for person in (dict(group="active_duty"), dict(group="employee", eligible_for_health_plan="yes", position_excluded="yes"), dict(group="employee")):
            self.assertEqual(enrollment.check_enrollment(TODAY, person, **hired), enrollment.check_eligibility(TODAY, **person))

    def test_python_agrees_with_lean(self):
        """every case printed by the proved Lean rules gives the same answer here"""
        field = {"temporary_or_seasonal_employee": "agency_says_eligible", "annuitant": "annuity_type", "survivor_annuitant": "receiving_annuity", "compensationer": "unable_to_return_to_duty",
                 "family_of_retired_uniformed_services": "sponsor_enrolled", "insurable_interest_annuitant": "also_eligible_family_member"}
        lines = (HERE.parent / "lean" / "eligibility_cases.txt").read_text().splitlines()
        self.assertGreater(len(lines), 5000)
        different = []
        for line in lines:
            *f, want = line.split("|")
            if len(f) == 7:
                answer = enrollment.check_family_member(TODAY, f[1], f[0], int(f[2]), *f[3:])
            elif f[0] == "employee":
                answer = enrollment.check_eligibility(TODAY, "employee", eligible_for_health_plan=f[1], position_excluded=f[2])
            else:
                answer = enrollment.check_eligibility(TODAY, f[0], **({field[f[0]]: f[1]} if len(f) > 1 else {}))
            got = answer.split(":", 1)[0]
            got = "YES IF NOT EXCLUDED" if got == "YES" and "This holds unless their position is excluded" in answer else got
            if got != want:
                different.append(f"{line} | Python says {got}")
        self.assertEqual(different[:10], [])


class TestIgnoringTheDate(unittest.TestCase):
    """What the chatbot does while USE_TODAY is off: real reviewed data, newest brochure, no comparison with today."""

    def setUp(self):
        book = max(REVIEWED, key=lambda b: b.year)
        self.year, self.old = book.year, [str(book.day("open_season", part).year) for part in ("start", "end")]

    def check(self, answer, outcome, *words):
        self.assertTrue(answer.startswith(outcome + ":"), answer)
        for word in (*words, f"{self.year}-geha"):
            self.assertIn(word, answer)
        for wrong in (*(f", {y}" for y in self.old), "NO DATA", "has closed", "NO: not yet", "for today,", "ended on"):
            self.assertNotIn(wrong, answer)

    def test_eligibility(self):
        self.check(enrollment.check_eligibility(None, **EMPLOYEE), "YES", f"{self.year} brochure", "was not checked")
        self.check(enrollment.check_eligibility(None, "annuitant"), "ASK", "Which kind of annuity")
        self.check(enrollment.check_eligibility(None, "active_duty"), "NO")

    def test_the_seven_groups_come_first(self):
        answer = enrollment.check_eligibility(None, "not_known")
        self.assertTrue(answer.startswith("ASK:"))
        for i, words in enumerate(enrollment.ELIGIBLE_GROUPS.values(), 1):
            self.assertIn(f"{i}. {words}".lower(), answer.lower())
        self.assertIn("8. None of these", answer)
        self.check(enrollment.check_eligibility(None, "none_of_these"), "NO", "seven groups", "www.geha.com")

    def test_every_group_has_a_next_step_when_the_member_is_unsure(self):
        """a member who doesn't know is told what it depends on and asked about the other six groups"""
        fact = {"employee": "eligible_for_health_plan", "temporary_or_seasonal_employee": "agency_says_eligible", "annuitant": "annuity_type", "survivor_annuitant": "receiving_annuity",
                "compensationer": "unable_to_return_to_duty", "family_of_retired_uniformed_services": "sponsor_enrolled"}
        for group, name in fact.items():
            person = {"group": group, name: "member_unsure"}
            answer = enrollment.check_eligibility(None, **person)
            self.check(answer, "CAN'T TELL", "it depends on", "www.geha.com")
            for other, words in enrollment.ELIGIBLE_GROUPS.items():
                (self.assertNotIn if other == group else self.assertIn)(words, answer.split("Ask whether")[1], group)
            self.assertEqual(enrollment.check_enrollment(None, person, "none"), answer)
        self.check(enrollment.check_eligibility(None, "insurable_interest_annuitant", also_eligible_family_member="member_unsure"), "CAN'T TELL")
        self.check(enrollment.check_eligibility(None, "employee", "no"), "NO", "another group", "a federal retiree with an annuity")
        self.assertNotIn("another group", enrollment.check_eligibility(None, "annuitant", annuity_type="deferred"))

    def test_enrollment_gives_the_dates(self):
        self.assertTrue(enrollment.check_enrollment(None, EMPLOYEE, "none", "not_known").startswith("ASK: Has anything changed recently"))
        self.check(enrollment.check_enrollment(None, EMPLOYEE, "none", "nothing_changed"), "YES", "only during the annual open season", "BENEFEDS", "life event")
        self.check(enrollment.check_enrollment(None, EMPLOYEE, "enrolled"), "YES", "during the annual open season", "lookup_life_event")
        self.check(enrollment.check_enrollment(None, EMPLOYEE, "none", "new_employee", event_date="2026-12-01"), "YES", "January 30, 2027")
        self.check(enrollment.check_enrollment(None, EMPLOYEE, "none", "new_employee", event_date="2020-01-01"), "YES", "March 1, 2020")
        self.check(enrollment.check_enrollment(None, EMPLOYEE, "none", "life_event", "I got married", "2026-11-20"), "YES", "first day to enroll is November 20, 2026", "January 19, 2027")
        self.check(enrollment.check_enrollment(None, EMPLOYEE, "none", "returned_after_break", event_date="2026-12-01", break_days=20), "NO", "at least 31", "during the annual open season")
        self.check(enrollment.check_enrollment(None, EMPLOYEE, "covered_as_family_member"), "NO", "covered by two")
        self.check(enrollment.check_enrollment(None, dict(group="active_duty"), "none"), "NO", "not eligible")

    def test_family_and_cancel(self):
        self.check(enrollment.check_family_member(None, "spouse", "no"), "YES", "was not checked")
        for reason in ("other_reason", "not_known"):
            self.check(enrollment.check_cancel(None, reason), "YES", "during the annual open season", "VA eligibility")
        self.check(enrollment.check_cancel(None, "new_va_eligibility", "2026-12-01", "post_tax"), "YES", "January 30, 2027")
        self.check(enrollment.check_cancel(None, "active_duty_without_pay", "2026-12-01"), "YES", "January 30, 2027")

    def test_plan_year(self):
        """without a stated year the newest reviewed brochure is used; a stated year is still respected"""
        self.assertEqual(choose_year("", [], ["2025"], newest_if_unstated=True), ("2025", ""))
        self.assertIn("NO DATA FOR 2027", choose_year("", ["2027"], ["2025"], newest_if_unstated=True)[1])
        self.assertIn("PLAN YEAR NEEDED", choose_year("", [], ["2025"])[1])
        for said in ("I was hired December 1, 2026", "I got married on 11/20/2026", "My job started Dec 2026"):
            self.assertEqual(years_in(said), [], said)
        self.assertEqual(years_in("What did it cost in 2025?"), ["2025"])

    def test_words_like_next_year_need_a_date(self):
        self.assertEqual(years_in("What does a crown cost next year?"), [])
        self.assertEqual(years_in("What does a crown cost next year?", TODAY), ["2027"])


class TestReviewedData(unittest.TestCase):
    """The chatbot uses the table reviewer's approved data, and nothing else."""

    def test_no_answer_without_a_reviewed_brochure(self):
        """for a date whose brochure isn't reviewed, every tool says so"""
        known = {b.year for b in REVIEWED}
        for day, year in ((TODAY, "2027"), (date(2027, 11, 15), "2028")):
            if year in known:
                continue
            for answer in (enrollment.check_eligibility(day, **EMPLOYEE), enrollment.check_enrollment(day, EMPLOYEE, "none", "nothing_changed"),
                           enrollment.check_family_member(day, "spouse", "no"), enrollment.check_cancel(day, "other_reason")):
                self.assertTrue(answer.startswith("NO DATA"), answer)

    def test_practice_rules_are_off_unless_asked_for(self):
        """the unreviewed 2027 copy is used only while the debugging switch is on"""
        self.assertEqual([b.year for b in enrollment.books()], [b.year for b in REVIEWED])
        token = enrollment.PRACTICE_RULES.set(True)
        self.addCleanup(enrollment.PRACTICE_RULES.reset, token)
        self.assertIn("2027", [b.year for b in enrollment.books()])

    def test_reviewed_2027_rules_match_the_test_rules(self):
        """once the 2027 boxes are approved, they must say what the tests were written against"""
        book = next((b for b in REVIEWED if b.year == "2027"), None)
        if book is None:
            self.skipTest("The 2027 brochure isn't reviewed yet")
        for row in SAMPLE_2027:
            if row["kind"] == "rule":
                self.assertEqual(json.loads(book._rules[row["name"]]["vals"]), json.loads(row["vals"]), row["name"])

    def test_everything_extracted_is_loaded(self):
        """row counts match the reviewer's files"""
        folder, conn = data.EXTRACTED / "2025-geha-dental-plan-brochure", data.connect()
        self.addCleanup(conn.close)
        for table in ("dental_procedures", "qualifying_life_events"):
            rows = json.loads((folder / f"{table}.json").read_text(encoding="utf-8"))
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table} WHERE year = '2025'").fetchone()[0], len(rows))

    def _copy(self):
        """the reviewer's files in a temporary folder, so changing them is safe"""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory())) if hasattr(self, "enterContext") else Path(tempfile.mkdtemp())
        shutil.copytree(data.EXTRACTED, tmp / "extracted")
        for name, value in dict(REVIEWER=tmp, EXTRACTED=tmp / "extracted", DB_PATH=tmp / "build" / "data.sqlite3").items():
            patch = mock.patch.object(data, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        (tmp / "server").symlink_to(HERE.parents[1] / "server")
        (tmp / "chatbot").symlink_to(HERE.parent)
        patches = [mock.patch.object(data, "_signature", lambda: json.dumps(sorted((f.name, f.stat().st_mtime_ns, f.stat().st_size) for f in (tmp / "extracted").rglob("*.json"))))]
        [p.start() for p in patches]
        [self.addCleanup(p.stop) for p in patches]
        return tmp / "extracted" / "2025-geha-dental-plan-brochure"

    def test_a_new_extraction_is_used_at_once(self):
        """changing an extracted file changes the next answer, with no command and no restart"""
        folder = self._copy()
        self.assertIn("Prophylaxis", lookups.find_procedures("2025", "D1110"))
        path = folder / "dental_procedures.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        next(r for r in rows if r["code"] == "D1110")["description"] = "CHANGED IN THE REVIEWER"
        path.write_text(json.dumps(rows), encoding="utf-8")
        self.assertIn("CHANGED IN THE REVIEWER", lookups.find_procedures("2025", "D1110"))

    def test_missing_data_is_an_error_not_old_data(self):
        """if a reviewed file goes missing or a rule's box is gone, lookups stop"""
        folder = self._copy()
        self.assertIn("Prophylaxis", lookups.find_procedures("2025", "D1110"))
        (folder / "qualifying_life_events.json").unlink()
        with self.assertRaises(data.DataError):
            lookups.find_procedures("2025", "D1110")

    def test_a_missing_rule_is_an_error(self):
        folder = self._copy()
        path = folder.parent / "5e5a2e3fe45e.json"
        done = json.loads(path.read_text(encoding="utf-8"))
        done["tables"] = [t for t in done["tables"] if t["page"] != 9]
        path.write_text(json.dumps(done), encoding="utf-8")
        with self.assertRaisesRegex(data.DataError, "open_season"):
            enrollment.check_eligibility(TODAY, **EMPLOYEE)


class TestSimulatedClaims(unittest.TestCase):
    """the six hard-coded claims agree with the brochure and with themselves"""

    def test_every_rule_is_the_brochures_wording(self):
        for c in claims.CLAIMS:
            for page, wording in [*c["rules"], c["deadline_rule"]]:
                self.assertIn(re.sub(r"\s+", " ", wording), re.sub(r"\s+", " ", data.read_page("2025", page)), c["claim_id"])

    def test_amounts(self):
        paid = {c["claim_id"][4:]: c for c in claims.CLAIMS}
        self.assertEqual((round(123 * .8, 2), round(123 - 21 - 98.40, 2)), (paid["1001"]["geha_paid"], paid["1001"]["member_owes"]))
        self.assertEqual((round(131 * .8, 2), round(150 - 21 - 104.80, 2)), (paid["1002"]["geha_paid"], paid["1002"]["member_owes"]))
        self.assertEqual(min(1000 * .35, 2500 - 2300), paid["1005"]["geha_paid"])
        self.assertEqual(1000 - 200, paid["1005"]["member_owes"])

    def test_dates(self):
        day = date.fromisoformat
        for c in claims.CLAIMS:
            self.assertEqual(c["history"], sorted(c["history"]), c["claim_id"])
            self.assertLessEqual(c["history"][-1][0], c["today"], c["claim_id"])
            if c["deadline_for"] == "appeal the decision":
                decided, last = day(c["decided"]), day(c["deadline"])
                self.assertEqual((last.year * 12 + last.month - decided.year * 12 - decided.month, last.day), (6, decided.day), c["claim_id"])
        review = dict((what, day(d)) for d, what in claims.find("1006")["history"])
        self.assertLessEqual((review["GEHA kept its denial"] - review["Member appealed"]).days, 30)
        self.assertLessEqual((review["Member asked for an independent review"] - review["GEHA kept its denial"]).days, 90)
        self.assertEqual((day(claims.find("1006")["deadline"]) - review["Member asked for an independent review"]).days, 60)

    def test_members(self):
        """members own the claims, use the brochure's limits, and their usage includes what the claims paid"""
        for page, wording in (*members.MAXIMUM.values(), members.DEDUCTIBLE):
            self.assertIn(wording, re.sub(r"\s+", " ", data.read_page("2025", page)))
        self.assertEqual(sum(len(members.claims_of(m)) for m in members.MEMBERS), len(claims.CLAIMS))
        for c in claims.CLAIMS:
            m = members.owner(c)
            self.assertEqual(m["option"], c["option"], c["claim_id"])
            self.assertGreaterEqual(m["in_network" if c["network"] == "In-network" else "out_of_network"], c["geha_paid"] or 0, c["claim_id"])
        for name, used, left in (("Emery Sample", "$2,500.00", "Left: $0.00"), ("Gray", "$850.00", "Left: $1,650.00")):
            self.assertIn(used, members.describe(members.find(name)))
            self.assertIn(left, members.describe(members.find(name)))
        self.assertIn("none on High Option", members.describe(members.find("SIM-001")))
        self.assertEqual(members.find("sim 5")["name"], "Emery Sample")
        self.assertIsNone(members.find(""))
        self.assertIsNone(members.find("SIM-099"))

    def test_finding_a_claim(self):
        for said in ("CLM-1003", "clm 1003", "1003", "#1003"):
            self.assertEqual(claims.find(said)["title"], "Tooth number missing")
        self.assertIsNone(claims.find("12345"))
        self.assertIsNone(claims.find(""))
        for c in claims.CLAIMS:
            self.assertTrue(claims.describe(c).startswith("SIMULATED CLAIM"))


class TestMemory(unittest.TestCase):
    """the same checks as test_memory.py in assignment1-harness"""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base)
        self.mine, self.other = self.base / "SIM-007", self.base / "SIM-005"

    def test_a_new_chat_recalls_what_an_earlier_one_saved(self):
        memory.remember(self.mine, "The member works for the Postal Service.", [])
        memory.remember(self.mine, "The member wants answers in one sentence.", [])
        self.assertIn("Postal", (self.mine / "memories.json").read_text())
        self.assertIn("Postal", memory.recall(self.mine, "which agency does the member work for", []).split("\n")[1])
        self.assertIn("one sentence", memory.recall(self.mine, "answers", []))
        self.assertIn("one sentence", memory.prompt(self.mine))

    def test_another_member_never_sees_it(self):
        memory.remember(self.mine, "The member works for the Postal Service.", [])
        self.assertEqual(memory.recall(self.other, "Postal Service", []), "No memories stored yet.")
        self.assertEqual(memory.prompt(self.other), "")
        self.assertFalse(self.other.exists())

    def test_without_a_member_it_lasts_one_chat(self):
        chat: list[str] = []
        self.assertIn("this chat only", memory.remember(None, "The member likes tables.", chat))
        self.assertIn("tables", memory.recall(None, "tables", chat))
        self.assertEqual(list(self.base.iterdir()), [])

    def test_what_is_not_saved(self):
        for fact in ("", "My SSN is 123-45-6789", "Card 4111 1111 1111 1111", "Routing 123456789"):
            self.assertTrue(memory.remember(self.mine, fact, []).startswith("NOT SAVED"), fact)
        self.assertFalse(self.mine.exists())
        self.assertTrue(memory.remember(self.mine, "The member's ZIP code is 94089 and phone is 415-555-0100.", []).startswith("Remembered"))

    def test_saying_it_again_makes_it_the_latest(self):
        for fact in ("A", "B", "A"):
            memory.remember(self.mine, fact, [])
        self.assertEqual(memory.load_facts(self.mine), ["B", "A"])
        memory.clear(self.mine)
        self.assertEqual(memory.load_facts(self.mine), [])


class TestSuggestions(unittest.TestCase):
    """the buttons above the chat"""

    def test_every_question_a_tool_asks(self):
        """a question from a list gets its answers, a yes-or-no question gets yes and no, and dates and ages get none"""
        ask = lambda answer: next_steps("tool", answer, None, [], False)  # noqa: E731
        self.assertIn("None of these", ask(enrollment.check_eligibility(None, "not_known")))
        self.assertIn("I don't know", ask(enrollment.check_eligibility(None, "employee")))
        self.assertIn("A deferred annuity", ask(enrollment.check_eligibility(None, "annuitant")))
        self.assertIn("I'm a federal retiree", ask(enrollment.check_eligibility(None, "employee", "member_unsure")))
        self.assertIn("No, I have no dental plan", ask(enrollment.check_enrollment(None, EMPLOYEE)))
        self.assertIn("Nothing has changed", ask(enrollment.check_enrollment(None, EMPLOYEE, "none")))
        self.assertEqual([], ask(enrollment.check_enrollment(None, EMPLOYEE, "none", "new_employee")))
        self.assertIn("My spouse", ask(enrollment.check_family_member(None, "not_known")))
        self.assertEqual(["Yes", "No", "I don't know"], ask(enrollment.check_family_member(None, "child", "no")))
        self.assertEqual([], ask(enrollment.check_family_member(None, "child", "no", married="no")))
        self.assertIn("After tax", ask(enrollment.check_cancel(None, "new_va_eligibility")))
        self.assertIn("Gray Sample", ask(members.list_members()))

    def test_after_an_answer(self):
        for c in claims.CLAIMS:
            about = mock.Mock(claim=c)
            self.assertIn("How much of my yearly maximum is left?", next_steps("get_claim", claims.describe(c), about, [], True))
        self.assertNotIn("Can I enroll?", next_steps("lookup_dental_premium", "x", None, ["can i enroll?"], True))
        self.assertFalse([s for t in suggest.AFTER for s in next_steps(t, "x", None, [], False) if "yearly maximum" in s])  # Simple mode has no member records
        self.assertIn("What happened with CLM-1006?", next_steps("list_claims", claims.list_claims(), None, [], True))


class TestLookups(unittest.TestCase):
    def test_every_premium(self):
        """every printed premium comes back for a ZIP code in its rating area"""
        rates = json.loads(json.dumps([dict(r) for r in self._rows("SELECT * FROM premium_rates")]))
        zips = {1: "35203", 2: "75201", 3: "60601", 4: "20001", 5: "10001"}
        self.assertEqual(len(rates), 60)
        for r in rates:
            answer, area = lookups.find_premium("2025", zips[r["rating_area"]], r["option"], r["enrollment_type"], r["pay_frequency"])
            self.assertEqual(area, r["rating_area"])
            self.assertIn(f"${r['premium']:.2f}", answer)

    def test_every_procedure_code(self):
        for r in self._rows("SELECT DISTINCT code FROM dental_procedures"):
            self.assertIn(r["code"], lookups.find_procedures("2025", r["code"]))

    def test_words_members_use(self):
        for said, code in (("cleaning", "D1110"), ("crown", "D2740"), ("wisdom tooth", "D7240"), ("braces", "D8080"), ("night guard", "D9944")):
            self.assertIn(code, lookups.find_procedures("2025", "", said), said)

    def test_life_events(self):
        self.assertIn("Enroll if not enrolled: Yes", lookups.find_life_event("2025", "I got married"))
        self.assertIn("NO SINGLE MATCH", lookups.find_life_event("2025", "I bought a boat"))

    def test_search_finds_the_page(self):
        for asked, page in (("How do I file a claim?", 42), ("When does my dental coverage end?", 11), ("What is a pre-determination?", 13), ("How do I appeal a denied claim?", 43)):
            self.assertIn(page, [h["page"] for h in data.search(asked, "2025")], asked)

    def _rows(self, sql):
        conn = data.connect()
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()


class TestStates(unittest.TestCase):
    """The graph in the debugging app: states.machines() itself fails if a tool asks a question it doesn't list."""

    def test_every_state_is_reached_and_ends(self):
        for m in states.machines():
            with self.subTest(m["title"]):
                by_id, seen, waiting = {s["id"]: s for s in m["states"]}, set(), [m["start"]]
                while waiting:
                    if (at := waiting.pop()) not in seen:
                        seen.add(at)
                        waiting += [a["to"] for a in by_id[at]["answers"]]
                self.assertEqual(seen, set(by_id))
                for s in m["states"]:
                    self.assertEqual(bool(s["answers"]), s["outcome"] == "ASK", s["text"])
                    self.assertNotIn("2026", s["text"])  # the date used to try the tools must not show


if __name__ == "__main__":
    unittest.main()
