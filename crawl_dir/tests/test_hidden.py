"""Documents listed in hidden_in_app.json stay out of the dashboard's lists and totals."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pymupdf

from crawl_dir.src.appdb.database import Database
from crawl_dir.src.appdb.hidden import hidden_documents, hidden_patterns, is_hidden
from crawl_dir.src.appdb.sync import sync
from crawl_dir.src.pipeline.raw_analysis import run_raw_corpus_analysis, without_hidden


class HiddenTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name, text in {"medical/plan": "plan", "extra/survey": "survey", "extra/copy": "form", "forms/form": "form"}.items():
            path = self.root / "raw" / f"{name}.pdf"
            path.parent.mkdir(parents=True, exist_ok=True)
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((72, 72), f"{text} text for this page")
                pdf.save(path, no_new_id=True)
        (self.root / "raw" / "forms" / "form.pdf").write_bytes((self.root / "raw" / "extra" / "copy.pdf").read_bytes())
        self.config = self.root / "src" / "hidden_in_app.json"
        self.config.parent.mkdir()
        self.config.write_text(json.dumps({"hide": ["extra/*"]}))

    def test_analysis_is_worked_out_without_hidden_files(self) -> None:
        full = run_raw_corpus_analysis(self.root, self.root / "reports")
        same = without_hidden(full, lambda path: False)
        for part in ("duplicate_clusters", "shingle_pairs", "analysis", "download_audit"):
            self.assertEqual(same[part], full[part], part)
        patterns = hidden_patterns(self.root)
        shown = without_hidden(full, lambda path: is_hidden(path, patterns))
        self.assertNotIn("extra/", json.dumps(shown["analysis"]["files"]) + json.dumps(shown["schedule"]) + json.dumps(shown["duplicate_clusters"]))
        self.assertEqual([d["directory"] for d in shown["analysis"]["directories"]].count("extra"), 0)
        self.assertEqual((shown["analysis"]["summary"]["total_pdfs"], shown["analysis"]["summary"]["exact_dup_groups"]), (2, 0))
        form = next(f for f in shown["analysis"]["files"] if f["family"] == "forms")
        self.assertFalse(form["is_exact_dup_non_canonical"])

    def test_document_with_a_visible_copy_is_shown_under_that_name(self) -> None:
        db = Database(self.root / "app.db")
        sync(db, self.root, self.root / "runs", self.root / "reviewed")
        hidden = hidden_documents(db, self.root)
        shown = {row["title"] for row in db.rows("SELECT sha256, title FROM documents") if row["sha256"] not in hidden}
        self.assertEqual(shown, {"plan", "form"})
        self.config.unlink()
        self.assertEqual(hidden_documents(db, self.root), set())


if __name__ == "__main__":
    unittest.main()
