import unittest

import bench
import score


class RoutingTests(unittest.TestCase):
    def test_shipped_config_follows_the_rule(self):
        cfg = bench.load_config()
        for m in cfg["models"]:
            vendor = m["model"].split("/")[0]
            self.assertEqual(m["provider"], "nous" if vendor in ("anthropic", "openai") else "fireworks", m)

    def test_wrong_routing_is_rejected(self):
        base = {"providers": {"nous": {}, "fireworks": {}}}
        for model, provider in (("anthropic/claude-x", "fireworks"), ("openai/gpt-x", "fireworks"),
                                ("accounts/fireworks/models/x", "nous")):
            with self.assertRaises(ValueError):
                bench.check_routing({**base, "models": [{"id": "x", "model": model, "provider": provider}]})


class ScoreTests(unittest.TestCase):
    REF = "Total members 1,234 grew 12.5% in 2024. Plan A costs $25."

    def test_perfect_and_degraded_html(self):
        good = "<html><body><p>Total members 1,234 grew 12.5% in 2024. Plan A costs $25.</p></body></html>"
        m = score.reference_metrics(self.REF, good)
        self.assertEqual((m["word_recall"], m["num_recall"], m["num_precision"]), (1.0, 1.0, 1.0))
        bad = "<html><body><p>Total members 1,243 grew 21.5% in 2024.</p></body></html>"
        m = score.reference_metrics(self.REF, bad)
        self.assertLess(m["num_recall"], 1.0)
        self.assertLess(m["num_precision"], 1.0)      # transposed digits count as errors both ways

    def test_repeating_a_correct_value_is_not_penalised(self):
        # the prompt asks for a chart data table, so numbers legitimately appear twice
        twice = "<html><body><p>Total members 1,234 grew 12.5% in 2024. Plan A costs $25.</p><table><tr><td>1,234</td><td>12.5%</td></tr></table></body></html>"
        m = score.reference_metrics(self.REF, twice)
        self.assertEqual((m["num_recall"], m["num_precision"]), (1.0, 1.0))

    def test_extract_html_strips_fences_and_thinking(self):
        raw = "<think>hmm</think>\n```html\n<!DOCTYPE html><html><body>x</body></html>\n```"
        out = score.extract_html(raw)
        self.assertTrue(out.startswith("<!DOCTYPE html>"))
        self.assertTrue(score.html_complete(out))
        self.assertFalse(score.html_complete("<html><body>cut off"))

    def test_unsafe_content_flagged(self):
        self.assertTrue(score.UNSAFE.search("<html><script>x</script></html>"))
        self.assertTrue(score.UNSAFE.search('<p onclick="x">'))
        self.assertFalse(score.UNSAFE.search("<p>on the one hand = fine</p>"))

    def test_consensus_needs_three_models_and_majority(self):
        sets = {"a": {"1", "2", "3"}, "b": {"1", "2"}, "c": {"1", "9"}}
        self.assertEqual(score.consensus_sets(sets), {"1", "2"})
        self.assertEqual(score.consensus_sets({"a": {"1"}, "b": {"1"}}), set())
        m = score.consensus_metrics({"1", "9"}, {"1", "2"})
        self.assertEqual((m["consensus_recall"], m["consensus_precision"]), (0.5, 0.5))

    def test_table_stats(self):
        t = score.table_stats("<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table>")
        self.assertEqual(t, {"tables": 1, "rows": 2, "cells": 4})


class TableStructureTests(unittest.TestCase):
    REF = [["service", "copay", "limit"], ["office visit", "$25", "10"], ["specialist", "$50", "12"], ["urgent care", "$75", "4"]]

    @staticmethod
    def html(rows, **attrs):
        body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
        return f"<html><body><table>{body}</table></body></html>"

    def test_parse_expands_colspan_and_rowspan(self):
        h = ("<table><tr><th rowspan='2'>Plan</th><th colspan='2'>Cost</th></tr>"
             "<tr><th>Copay</th><th>Limit</th></tr><tr><td>A</td><td>$25</td><td>10</td></tr></table>")
        grid = score.parse_tables(h)[0]
        self.assertEqual(grid, [["plan", "cost", ""], ["", "copay", "limit"], ["a", "$25", "10"]])

    def test_perfect_table_scores_one(self):
        m = score.table_structure([self.REF], score.parse_tables(self.html(self.REF)))
        self.assertEqual(m["tbl_structure"], 1.0)
        self.assertEqual(m["tbl_cell_f1"], 1.0)

    def test_header_shift_is_tolerated(self):
        shifted = [["plan summary", "", ""]] + self.REF           # extra title row on top
        m = score.table_structure([self.REF], score.parse_tables(self.html(shifted)))
        self.assertEqual(m["tbl_position"], 1.0)
        self.assertEqual(m["tbl_row"], 1.0)

    def test_values_moved_to_wrong_rows_are_caught(self):
        wrong = [self.REF[0], ["office visit", "$50", "12"], ["specialist", "$25", "10"], self.REF[3]]
        m = score.table_structure([self.REF], score.parse_tables(self.html(wrong)))
        self.assertEqual(m["tbl_cell_f1"], 1.0)                   # same cells ...
        self.assertLess(m["tbl_row"], 1.0)                        # ... but rows no longer hold together
        self.assertLess(m["tbl_position"], 1.0)

    def test_flattened_or_missing_table_scores_zero(self):
        m = score.table_structure([self.REF], score.parse_tables("<html><p>service copay limit</p></html>"))
        self.assertEqual(m["tbl_structure"], 0.0)

    def test_columns_split_across_two_tables_hurts_shape(self):
        left = [r[:2] for r in self.REF]
        m = score.table_structure([self.REF], score.parse_tables(self.html(left)))
        self.assertLess(m["tbl_shape"], 1.0)
        self.assertLess(m["tbl_col"], 1.0)


class AveragingTests(unittest.TestCase):
    def test_failed_or_missing_pages_count_as_zero(self):
        rows = [{"model": "m", "page": "a", "ok": True, "quality": 1.0},
                {"model": "m", "page": "b", "ok": False, "quality": None}]
        self.assertEqual(score.mean_all(rows, "m", "quality", ["a", "b"]), 0.5)
        self.assertEqual(score.mean_all(rows, "m", "quality", ["a", "b", "c"]), 0.333)   # never ran page c

    def test_agreement_score_rewards_consistency(self):
        a = [["x", "1"], ["y", "2"], ["z", "3"]]
        broken = [["x", "2"], ["y", "3"], ["z", "1"]]
        same = score.table_structure([a], [a])["tbl_structure"]
        off = score.table_structure([a], [broken])["tbl_structure"]
        self.assertEqual(same, 1.0)
        self.assertLess(off, same)


class CostTests(unittest.TestCase):
    def test_cost_per_1000_is_not_rounded_early(self):
        rows = [{"model": "m", "cost_usd": 0.0018}, {"model": "m", "cost_usd": 0.0019}, {"model": "x", "cost_usd": 5.0}]
        self.assertAlmostEqual(score.cost_per_1000(rows, "m"), 1.85)
        self.assertIsNone(score.cost_per_1000(rows, "none"))


class EstimateTests(unittest.TestCase):
    def test_estimate_uses_both_prices(self):
        self.assertAlmostEqual(score.estimate_per_1000([3.0, 15.0], 2768, 4646), 77.994)
        self.assertIsNone(score.estimate_per_1000(None, 1, 1))


if __name__ == "__main__":
    unittest.main()
