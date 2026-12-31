import unittest

from enrollment_graph import DentalEnrollmentGraph, QLE_EVENTS, format_qle_action_table
from guide_tables import GuideTables


class GuideTableTests(unittest.TestCase):
    def setUp(self):
        self.tables = GuideTables()

    def test_rate_codes(self):
        self.assertEqual(self.tables.rate_code("CA", "90210"), "5")
        self.assertEqual(self.tables.rate_code("CA", "95350"), "4")
        self.assertEqual(self.tables.rate_code("TX", "78701"), "3")
        self.assertEqual(self.tables.rate_code("MO", "72601"), "1")
        self.assertEqual(self.tables.rate_code("MO", "64063"), "2")

    def test_rows_that_wrap_or_follow_a_wrapped_row(self):
        for state, zip_code, code in [("TX", "75201", "2"), ("TX", "77002", "2"), ("OH", "44113", "2"), ("OH", "43701", "2"),
                                      ("MD", "20814", "4"), ("MD", "21201", "4"), ("MD", "21801", "2"), ("MA", "02108", "4"),
                                      ("KY", "40202", "1"), ("MN", "55901", "2"), ("MN", "56301", "3")]:
            with self.subTest(state=state, zip_code=zip_code):
                self.assertEqual(self.tables.rate_code(state, zip_code), code)

    def test_every_prefix_has_at_most_one_listed_row(self):
        for state in {row["state"] for row in self.tables.rate_rows}:
            rows = [row for row in self.tables.rate_rows if row["state"] == state]
            self.assertLessEqual(sum(row["rest"] for row in rows), 1, state)
            for prefix in range(1000):
                self.assertLessEqual(sum(low <= prefix <= high for row in rows for low, high in row["prefixes"]), 1, (state, prefix))

    def test_every_premium_exists(self):
        self.assertEqual(len(self.tables.premiums), 60)

    def test_premiums(self):
        self.assertEqual(self.tables.premium("High", "Retired", "Self Plus One", "4"), "$112.84")
        self.assertEqual(self.tables.premium("Standard", "Employed", "Self Only", "1"), "$10.82")


class EnrollmentFlowTests(unittest.TestCase):
    def test_start_over_forgets_every_answer(self):
        fresh = DentalEnrollmentGraph(jev=lambda *_: None).reply("", "fresh")[1]
        for messages in (["1", "I was just hired"], ["1", "2", "2"], ["1", "1", "3", "TX", "75201", "1", "2"]):
            for word in ("start over", "Restart", "reset"):
                with self.subTest(messages=messages, word=word):
                    bot = DentalEnrollmentGraph(jev=lambda *_: None)
                    for message in ["", *messages]:
                        bot.reply(message, "t")
                    state = bot.reply(word, "t")[1]
                    self.assertEqual({**state, "message": ""}, {**fresh, "message": ""})
                    self.assertEqual([bot.reply(m, "t")[1]["stage"] for m in ("1", "2", "2")][-1], "qle_event")

    def test_standard_flow(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        thread = "standard"
        bot.reply("", thread)
        messages = ["1", "1", "1", "CA", "95350", "routine cleanings and lowest premium", "2"]
        replies = [bot.reply(message, thread)[0] for message in messages]
        self.assertIn("Recommended plan: Standard", replies[-2])
        self.assertIn("$14.81 biweekly", replies[-1])
        self.assertIn("BENEFEDS.gov", replies[-1])

    def test_high_flow_after_newly_eligible_verification(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        thread = "high"
        bot.reply("", thread)
        messages = ["2", "2", "1", "3", "TX", "78701", "I need a crown", "High"]
        replies = [bot.reply(message, thread)[0] for message in messages]
        self.assertIn("Which applies to you", replies[1])
        self.assertIn("New-hire/newly-eligible route selected", replies[2])
        self.assertIn("Recommended plan: High", replies[-2])
        self.assertIn("$151.21 monthly", replies[-1])
        self.assertIn("requires BENEFEDS verification", replies[-1])

    def test_option_two_pauses_at_newly_eligible_or_qle_node(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        thread = "opportunity-detail"
        bot.reply("", thread)
        bot.reply("1", thread)
        prompt, state = bot.reply("2", thread)
        self.assertEqual(state["stage"], "opportunity_detail")
        self.assertIn("1. New hire or newly eligible", prompt)
        self.assertIn("2. Qualifying life event", prompt)
        response, state = bot.reply("1", thread)
        self.assertEqual(state["enrollment_reason"], "newly_eligible")
        self.assertIn("within 60 days", response)

    def test_qle_option_three_is_terminal_and_shows_its_page_10_row(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        thread = "qle-option-three"
        bot.reply("", thread)
        for message in ["1", "2", "2"]:
            bot.reply(message, thread)
        reply, state = bot.reply("3", thread)
        self.assertEqual(state["stage"], "complete")
        self.assertTrue(state["complete"])
        self.assertIn("QLE policy lookup complete", reply)
        self.assertIn("QLE policy table for **Losing a covered family member**", reply)
        self.assertIn("| From Not Enrolled to Enrolled | No |", reply)
        self.assertIn("| Increase Enrollment Type | No |", reply)
        self.assertIn("| Decrease Enrollment Type | Yes |", reply)
        self.assertIn("| Cancel | No |", reply)
        self.assertIn("| Change from One Plan to Another | No |", reply)
        self.assertNotIn("What enrollment action", reply)
        self.assertNotIn("First, which describes", reply)
        self.assertIn("This QLE session is complete", reply)

    def test_all_ten_qle_options_are_terminal_without_returning_to_start(self):
        for number, (event, label) in QLE_EVENTS.items():
            with self.subTest(number=number, event=event):
                bot = DentalEnrollmentGraph(jev=lambda *_: None)
                thread = f"qle-terminal-{number}"
                bot.reply("", thread)
                for message in ["1", "2", "2"]:
                    bot.reply(message, thread)
                reply, state = bot.reply(number, thread)
                self.assertEqual(state["stage"], "complete")
                self.assertTrue(state["complete"])
                self.assertIn(f"QLE policy table for **{label}**", reply)
                self.assertNotIn("First, which describes", reply)
                self.assertNotIn("What enrollment action", reply)

    def test_every_qle_terminal_table_has_all_five_actions(self):
        for event, label in QLE_EVENTS.values():
            with self.subTest(event=event):
                table = format_qle_action_table(event)
                self.assertIn(label, table)
                self.assertEqual(table.count("\n|"), 7)  # blank/header/separator plus five data rows
                for action in (
                    "From Not Enrolled to Enrolled", "Increase Enrollment Type",
                    "Decrease Enrollment Type", "Cancel", "Change from One Plan to Another",
                ):
                    self.assertIn(f"| {action} |", table)

        lwop = format_qle_action_table("return_lwop")
        self.assertIn("Yes, if enrollment was cancelled during LWOP", lwop)

    def test_qle_event_uses_jev_when_local_parser_is_ambiguous(self):
        calls = []

        def fake_jev(message, field):
            calls.append((message, field))
            if field == "qle_event":
                return {"value": "marriage", "confidence": 0.94, "model": "test-jev"}
            return None

        bot = DentalEnrollmentGraph(jev=fake_jev)
        thread = "qle-jev"
        bot.reply("", thread)
        for message in ["1", "2", "2"]:
            bot.reply(message, thread)
        reply, state = bot.reply("my situation changed recently", thread)
        self.assertEqual(calls[-1], ("my situation changed recently", "qle_event"))
        self.assertEqual(state["stage"], "complete")
        self.assertTrue(state["complete"])
        self.assertIn("QLE policy table for **Marriage**", reply)

    def test_uncertain_member_does_not_get_plan_assignment(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        bot.reply("", "unclear")
        reply, state = bot.reply("5", "unclear")
        self.assertTrue(state["complete"])
        self.assertIn("cannot confirm eligibility", reply)

    def test_jev_is_only_fallback_normalization(self):
        calls = []

        def fake_jev(message, field):
            calls.append((message, field))
            return {"value": "active_employee", "confidence": 0.9, "model": "test"}

        bot = DentalEnrollmentGraph(jev=fake_jev)
        bot.reply("", "jev")
        reply, state = bot.reply("I work for an agency", "jev")
        self.assertEqual(calls, [("I work for an agency", "member_type")])
        self.assertEqual(state["status"], "Employed")
        self.assertIn("enrollment opportunity", reply.lower())

    def test_new_job_fact_corrects_mistaken_qle_route(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        thread = "rambling-new-hire"
        bot.reply("", thread)
        bot.reply(
            "I am an active federal employee, and I just started my federal job last week.",
            thread,
        )
        bot.reply("Newly eligible or a qualifying life event", thread)
        reply, state = bot.reply(
            "Qualifying life event, because I just started my job and need to cover my child.",
            thread,
        )

        self.assertEqual(state["enrollment_reason"], "newly_eligible")
        self.assertEqual(state["stage"], "enrollment")
        self.assertIn("takes priority over the QLE selection", reply)

    def test_explicit_new_hire_takes_priority_when_jev_selects_qle(self):
        def extractor(question, options, message):
            self.assertIn("qle", options)
            return {"decision": "one", "label": "qle", "candidates": []}

        bot = DentalEnrollmentGraph(jev=lambda *_: None, extractor=extractor)
        thread = "new-hire-priority"
        bot.reply("", thread)
        bot.reply("1", thread)
        bot.reply("2", thread)
        reply, state = bot.reply(
            "Qualifying life event, that's me! New hire and need coverage ASAP.",
            thread,
        )

        self.assertEqual(state["enrollment_reason"], "newly_eligible")
        self.assertEqual(state["stage"], "enrollment")
        self.assertIn("takes priority over the QLE selection", reply)

    def test_combined_opportunity_label_does_not_claim_member_is_new_hire(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        thread = "generic-opportunity-is-not-new-hire"
        bot.reply("", thread)
        bot.reply("1", thread)
        bot.reply("Newly eligible or a qualifying life event", thread)
        reply, state = bot.reply("Qualifying life event", thread)

        self.assertEqual(state["enrollment_reason"], "qle")
        self.assertEqual(state["stage"], "qle_event")
        self.assertIn("Which qualifying life event applies?", reply)

    def test_state_and_zip_are_extracted_from_rambling_answers(self):
        bot = DentalEnrollmentGraph(jev=lambda *_: None)
        thread = "rambling-location"
        bot.reply("", thread)
        for message in ["1", "1", "2"]:
            bot.reply(message, thread)

        _, state = bot.reply(
            "CA, for California. We live in Modesto, ZIP 95350.",
            thread,
        )
        self.assertEqual(state["state_code"], "CA")
        self.assertEqual(state["stage"], "zip")

        _, state = bot.reply(
            "Our ZIP is 95350, close to my child's orthodontist.",
            thread,
        )
        self.assertEqual(state["zip_code"], "95350")
        self.assertEqual(state["stage"], "need")

    def test_free_form_state_uses_configured_extractor(self):
        calls = []

        def extractor(question, options, message):
            calls.append((question, options, message))
            return {"decision": "one", "label": "CA", "candidates": []}

        bot = DentalEnrollmentGraph(jev=lambda *_: None, extractor=extractor)
        thread = "jev-state"
        bot.reply("", thread)
        for message in ["1", "1", "2"]:
            bot.reply(message, thread)

        _, state = bot.reply("I live near Modesto in California.", thread)

        self.assertEqual(state["state_code"], "CA")
        self.assertEqual(state["stage"], "zip")
        self.assertEqual(calls[-1][2], "I live near Modesto in California.")
        self.assertEqual(calls[-1][1]["CA"], "California")

    def test_exact_state_code_does_not_call_extractor(self):
        def extractor(*_):
            self.fail("Exact state codes should be normalized locally")

        bot = DentalEnrollmentGraph(jev=lambda *_: None, extractor=extractor)
        thread = "local-state-code"
        bot.reply("", thread)
        for message in ["1", "1", "2"]:
            bot.reply(message, thread)

        _, state = bot.reply("ca", thread)

        self.assertEqual(state["state_code"], "CA")
        self.assertEqual(state["stage"], "zip")


if __name__ == "__main__":
    unittest.main()
