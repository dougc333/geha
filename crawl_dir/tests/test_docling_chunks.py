"""Lists and sections stay together. These parts of docling_chunks need no Docling."""

import unittest

from crawl_dir.src.pipeline.docling_chunks import keep_lists_together, keep_sections_whole

INTRO = "The review criteria include, but are not limited to:"


def chunk(page, *lines, heading="Universal Approval Criteria:"):
    return {"pages": [page], "headings": [heading], "lines": list(lines)}


def words(limit):
    return lambda headings, lines, most=None: len(" ".join([*headings, *lines]).split()) <= (most or limit)


class DoclingChunksTests(unittest.TestCase):
    def test_a_section_over_a_page_break_is_one_chunk(self):
        found = keep_sections_whole([chunk(1, INTRO), chunk(1, "- NCCN; OR"), chunk(2, "- Other uses"), chunk(2, "Billing text", heading="Billing")],
                                    lambda headings, lines, most: True)
        self.assertEqual([(item["pages"], item["lines"]) for item in found], [([1, 2], [INTRO, "- NCCN; OR", "- Other uses"]), ([2], ["Billing text"])])

    def test_a_split_table_joins_without_repeating_its_column_names(self):
        names = ["| Drug | Code |", "|---|---|"]
        found = keep_sections_whole([chunk(1, *names, "| Avastin | J9035 |"), chunk(2, *names, "| Mvasi | Q5107 |")], lambda headings, lines, most: True)
        self.assertEqual(found[0]["lines"], [*names, "| Avastin | J9035 |", "| Mvasi | Q5107 |"])

    def test_a_long_list_repeats_its_introduction(self):
        found = keep_lists_together([chunk(1, INTRO, "- First", "- One of these journals:"), chunk(2, "- o Blood; Cancer", "- Last")], words(100))
        self.assertEqual(found[0]["lines"], [INTRO, "- First"])
        self.assertEqual(found[1]["lines"], [INTRO, "- One of these journals:", "- o Blood; Cancer", "- Last"])

    def test_an_introduction_is_never_a_chunk_by_itself(self):
        found = keep_lists_together([chunk(2, INTRO), chunk(2, "- NCCN; OR")], words(100))
        self.assertEqual([item["lines"] for item in found], [[INTRO, "- NCCN; OR"]])

    def test_numbers_stay_and_another_section_gets_no_introduction(self):
        found = keep_lists_together([chunk(1, INTRO, "- a"), chunk(2, "5. Bendamustine", heading="References")], words(100))
        self.assertEqual(found[1]["lines"], ["5. Bendamustine"])

    def test_repeated_lines_are_left_out_when_they_do_not_fit(self):
        found = keep_lists_together([chunk(1, INTRO, "- a"), chunk(2, "- b c d e")], words(12))
        self.assertEqual(found[1]["lines"], ["- b c d e"])


if __name__ == "__main__":
    unittest.main()
