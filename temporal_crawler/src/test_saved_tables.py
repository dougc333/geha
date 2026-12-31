"""Check all saved table specs against the PDFs again. No Docling and no model is used."""
import unittest

import pymupdf as fitz

import table_specs
from common import source_pdf

TO_REVIEW = {"microsoft": 6, "alphabet": 5, "airbnb": 7}


def outcome(checks):
    return [(item["name"], item["status"], item["issues"]) for item in checks]


class SavedTableTests(unittest.TestCase):
    def test_every_table_gets_the_same_result_as_when_it_was_saved(self):
        total = 0
        for document, to_review in TO_REVIEW.items():
            specs = table_specs.saved(document)
            source = source_pdf(document)
            digest = table_specs.file_sha256(source)
            with fitz.open(source) as pdf:
                for spec in specs:
                    with self.subTest(table=f"{document} {spec['id']}"):
                        self.assertEqual(spec["source"]["sha256"], digest)
                        self.assertEqual(outcome(table_specs.check_spec(spec, pdf[spec["page"] - 1])), outcome(spec["checks"]))
            self.assertEqual(sum(map(table_specs.failed, specs)), to_review, document)
            total += len(specs)
        self.assertEqual(total, 210)

    def test_a_changed_number_is_found(self):
        spec = next(item for item in table_specs.saved("microsoft") if not table_specs.failed(item) and item["rows"] > 3)
        number = next(item for item in spec["cells"] if item["text"].replace(",", "").isdigit() and len(item["text"]) > 3)
        number["text"] = "987,654"
        with fitz.open(source_pdf("microsoft")) as pdf:
            checks = table_specs.check_spec(spec, pdf[spec["page"] - 1])
        self.assertTrue(any(item["status"] == "failed" for item in checks))


if __name__ == "__main__":
    unittest.main()
