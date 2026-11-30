"""Exercise figure extraction and the approval gate on a labeled synthetic PDF."""
from unittest.mock import patch

import pymupdf as fitz
from temporalio.exceptions import ApplicationError

import documents
from common import OUTPUT, PDF, write_json
from fixtures import build


def run():
    build()
    folder = OUTPUT / "qa" / "fixture-page-3"
    folder.mkdir(parents=True, exist_ok=True)
    with fitz.open(PDF / "fixtures" / "financial-statements.pdf") as source, fitz.open() as single:
        single.insert_pdf(source, from_page=2, to_page=2)
        single.save(folder / "source.pdf")
    with fitz.open(folder / "source.pdf") as pdf:
        page = pdf[0]
        table = documents.tables_on(page)[0][0]
    boxes = [
        {"id": "table-01", "kind": "table", "bbox": list(table)},
        {"id": "figure-01", "kind": "figure", "bbox": [50, 417, 222, 565]},
    ]
    with patch.object(documents, "page_dir", return_value=folder):
        try:
            documents.extract_region("synthetic", 3, 999, "table-01")
        except ApplicationError as error:
            assert "Approve" in str(error)
        else:
            raise AssertionError("Extraction bypassed the approval gate")
        write_json(folder / "approvals" / "2.json", {"boxes": boxes, "approved": True, "revision": 2})
        results = {box["id"]: documents.extract_region("synthetic", 3, 2, box["id"]) for box in boxes}
    for box, report in results.items():
        target = OUTPUT / report["path"]
        assert 1 <= len(report["iterations"]) <= 3
        assert all((target / f"table.{suffix}").is_file() for suffix in ("html", "png", "md"))
        assert "45" in (target / "table.md").read_text()
    write_json(OUTPUT / "qa" / "visual-smoke.json", {"dataset":"synthetic", "approval_gate":"passed", "results":results})
    with fitz.open(PDF / "microsoft.pdf") as pdf:
        matrix = documents.figure_data(pdf[10], fitz.Rect(30, 120, 565, 530))
    assert results["table-01"]["status"] == "passed" and len(results["table-01"]["iterations"]) < 3
    assert results["figure-01"]["status"] == "needs-review"
    assert matrix[0][-1] == "6/26"
    assert matrix[-1][0] == "NASDAQ Computer" and matrix[-1][-1] == "240.79"
    print({box: (result["status"], len(result["iterations"]), result["seconds"]) for box, result in results.items()})


if __name__ == "__main__":
    run()
