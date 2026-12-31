from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pymupdf as fitz

import documents
import review
import table_checks
import table_specs


def cell(column, text, header=False, row=0, row_span=1, column_span=1):
    return {"row": row, "column": column, "row_span": row_span, "column_span": column_span,
            "header": header, "text": text, "bbox": None}


class TableSpecTests(unittest.TestCase):
    def test_dollar_sign_goes_back_to_its_number(self):
        cells = [cell(0, "Revenue"), cell(1, "$ 73,252 $"), cell(2, "81,784")]
        self.assertEqual(table_specs.fix_currency(cells), 1)
        self.assertEqual([item["text"] for item in cells], ["Revenue", "$ 73,252", "$ 81,784"])

    def test_dollar_sign_stays_when_the_next_cell_is_not_a_number(self):
        cells = [cell(1, "4 $"), cell(2, "Total")]
        self.assertEqual(table_specs.fix_currency(cells), 0)
        self.assertEqual(cells[0]["text"], "4 $")

    def test_dollar_sign_without_a_space_moves_too(self):
        cells = [cell(1, "100 %$"), cell(2, "11,102")]
        self.assertEqual(table_specs.fix_currency(cells), 1)
        self.assertEqual([item["text"] for item in cells], ["100 %", "$ 11,102"])

    def test_box_is_measured_from_the_top_left(self):
        box = {"l": 10, "t": 700, "r": 90, "b": 650, "coord_origin": "BOTTOMLEFT"}
        self.assertEqual(table_specs.place(box, 800), [10, 100, 90, 150])
        self.assertEqual(table_specs.place({**box, "t": 100, "b": 150, "coord_origin": "TOPLEFT"}, 800), [10, 100, 90, 150])

    def test_building_does_not_read_a_saved_pdf_again(self):
        class Started(Exception):
            """Docling was asked to read the PDF."""

        with TemporaryDirectory() as folder:
            source = Path(folder) / "small.pdf"
            with fitz.open() as pdf:
                pdf.new_page()
                pdf.save(source)
            name = "pages-0001-0001.json"
            table_specs.write_json(Path(folder) / name, {})
            table_specs.write_json(Path(folder) / "read.json", {
                "source_sha256": table_specs.file_sha256(source), "settings": table_specs.SETTINGS, "pages": 1,
                "docling": "1", "files": [name]})
            with patch.object(table_specs, "converter", side_effect=Started), patch.object(table_specs, "version", return_value="1"), \
                    patch.object(table_specs, "source_pdf", return_value=source), \
                    patch.object(table_specs, "docling_folder", return_value=Path(folder)):
                self.assertEqual(table_specs.read_pdf("microsoft")["files"], [name])
                (Path(folder) / name).unlink()
                with self.assertRaises(Started):
                    table_specs.read_pdf("microsoft")

    def test_saved_specs_have_unique_names_and_cells_inside_the_table(self):
        for document in ("microsoft", "alphabet", "airbnb"):
            specs = table_specs.saved(document)
            self.assertTrue(specs, document)
            self.assertEqual(len({spec["id"] for spec in specs}), len(specs))
            for spec in specs:
                for item in spec["cells"]:
                    self.assertLessEqual(item["row"] + item["row_span"], spec["rows"], spec["id"])
                    self.assertLessEqual(item["column"] + item["column_span"], spec["columns"], spec["id"])


class CandidateTests(unittest.TestCase):
    def states(self, boxes, approved=False):
        spec = {"id": "page-0010-table-1", "page": 10, "bbox": [38, 121, 556, 317], "rows": 1, "columns": 1,
                "cells": [cell(0, "Total")],
                "table": 1, "title": "", "checks": [{"status": "failed", "issues": ["Missing words: in"]}, {"status": "passed", "issues": []}]}
        with patch.object(review, "saved_specs", return_value=[spec]), patch.object(review, "path_for"), \
                patch.object(review, "current", return_value=({"width": 594, "height": 774},
                                                              {"boxes": boxes, "approved": approved})):
            found = review.docling_candidates("microsoft")
        self.assertEqual([item["issues"] for item in found], [["Missing words: in"]])
        return [item["state"] for item in found]

    def test_table_is_a_candidate_until_a_box_covers_it(self):
        box = {"id": "a", "kind": "table", "bbox": [30, 110, 560, 320]}
        self.assertEqual(self.states([]), ["candidate"])
        self.assertEqual(self.states([{**box, "bbox": [30, 500, 560, 700]}]), ["candidate"])
        self.assertEqual(self.states([{**box, "kind": "figure"}]), ["candidate"])
        self.assertEqual(self.states([box]), ["added"])
        self.assertEqual(self.states([box], approved=True), ["approved"])


class ExtractTests(unittest.TestCase):
    spec = {"id": "page-0010-table-1", "bbox": [38, 121, 556, 317], "source": {"sha256": "same"}}

    def chosen(self, box, specs, pdf="same"):
        with patch.object(documents, "saved_specs", return_value=specs), patch.object(documents, "file_digest", return_value=pdf):
            return documents.docling_spec("microsoft", 10, documents.rect(box))

    def test_spec_is_used_only_for_a_box_around_its_one_table(self):
        self.assertEqual(self.chosen([30, 110, 560, 320], [self.spec]), self.spec)
        self.assertIsNone(self.chosen([30, 110, 560, 200], [self.spec]))  # part of the table
        self.assertIsNone(self.chosen([30, 110, 560, 700], [self.spec, {**self.spec, "bbox": [38, 400, 556, 600]}]))
        self.assertIsNone(self.chosen([30, 110, 560, 320], [self.spec], pdf="changed"))

    def test_two_values_in_one_cell_are_found(self):
        for text in ("(1,836) (4,720)", "2026 $ 10,546", "0 0", "(5,080) $ (299)"):
            self.assertTrue(table_checks.TWO_VALUES.fullmatch(text), text)
        for text in ("$ 10,546", "(5.4) %", "$ (299)", "June 30, 2026", "6 years", "10-K", "1,234.5%"):
            self.assertFalse(table_checks.TWO_VALUES.fullmatch(text), text)


if __name__ == "__main__":
    unittest.main()
