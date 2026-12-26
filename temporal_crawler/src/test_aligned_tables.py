"""Check short, horizontally ruled tables using Microsoft FY2026 PDF page 30."""
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pymupdf as fitz

from aligned_tables import bullet_list_from_alignment, table_from_alignment
from common import OUTPUT, page_dir, write_json
import documents

BOX = [21, 282, 574, 480]
EXPECTED = [
    ["(In millions, except percentages)", "2026", "2025", "Percentage Change"],
    ["General and administrative", "$ 7,956", "$ 7,223", "10%"],
    ["As a percent of revenue", "2%", "3%", "(1)ppt"],
]


def run():
    original = page_dir("microsoft", 30) / "source.pdf"
    with fitz.open(original) as pdf:
        result = table_from_alignment(pdf[0], fitz.Rect(BOX))
        assert result.title == "General and Administrative", result.title
        assert result.rows == EXPECTED, result.rows
        assert result.bounds.y1 < 360
        assert table_from_alignment(pdf[0], fitz.Rect(21, 362, 574, 480)) is None
    with TemporaryDirectory(dir=OUTPUT) as folder:
        target = Path(folder)
        copyfile(original, target / "source.pdf")
        box = {"id": "test-table", "kind": "table", "bbox": BOX}
        write_json(target / "approvals" / "1.json", {"revision": 1, "approved": True, "boxes": [box]})
        with patch.object(documents, "page_dir", return_value=target), patch.object(documents, "docling_spec", return_value=None):
            report = documents.extract_region("microsoft", 30, 1, box["id"])
        assert report["rows"] == 2 and report["title"] == "General and Administrative", report
        assert report["method"] == "pymupdf-aligned-text"
        expected_md = documents.markdown_table(EXPECTED)
        out = OUTPUT / report["path"]
        assert (out / "table.md").read_text() == "## General and Administrative\n\n" + expected_md
        assert all((out / file).is_file() for file in ("table.html", "table.png", "table-source.png", "source.png"))
        assert report["status"] == "passed", report
        print(report)


def check_groups_and_bullets():
    with fitz.open(page_dir("microsoft", 27) / "source.pdf") as pdf:
        segments = table_from_alignment(pdf[0], fitz.Rect(8, 370, 579, 750))
        assert len(segments.rows) - 1 - len(segments.group_rows) == 16
        assert [segments.rows[i][0] for i in sorted(segments.group_rows)] == [
            "Productivity and Business Processes", "Intelligent Cloud", "More Personal Computing", "Total",
        ]
        assert segments.rows[-1] == ["Operating income", "$ 155,237", "$ 128,528", "21%"]
    with fitz.open(page_dir("microsoft", 23) / "source.pdf") as pdf:
        region = fitz.Rect(29, 353, 580, 568)
        assert table_from_alignment(pdf[0], region) is None
        highlights = bullet_list_from_alignment(pdf[0], region)
        assert len(highlights.items) == 10
        assert highlights.items[-1].endswith("traffic acquisition costs increased 12%.")


def check_repurchase_and_dividends():
    with fitz.open(page_dir("microsoft", 9) / "source.pdf") as pdf:
        table = table_from_alignment(pdf[0], fitz.Rect(29, 300, 588, 471))
        assert table.rows[0][1:] == [
            "2026 Shares", "2026 Amount", "2025 Shares", "2025 Amount", "2024 Shares", "2024 Amount",
        ]
        assert table.rows[-1] == ["Total", "36", "$ 16,719", "31", "$ 13,000", "32", "$ 11,960"]
    with fitz.open(page_dir("microsoft", 10) / "source.pdf") as pdf:
        table = table_from_alignment(pdf[0], fitz.Rect(24, 65, 581, 356))
        assert len(table.group_rows) == 2 and len(table.rows) == 13
        assert table.rows[2] == [
            "September 15, 2025", "November 20, 2025", "December 11, 2025", "$ 0.91", "$ 6,762",
        ]
        assert table.rows[6][-2:] == ["$ 3.64", "$ 27,035"]
        assert table.rows[-1][-2:] == ["$ 3.32", "$ 24,676"]


def check_unearned_revenue_schedule():
    with fitz.open(page_dir("microsoft", 33) / "source.pdf") as pdf:
        result = table_from_alignment(pdf[0], fitz.Rect(19, 527, 573, 748))
        assert result.rows == [
            ["Three Months Ending", "Amount (in millions)"],
            ["September 30, 2026", "$ 28,589"],
            ["December 31, 2026", "22,556"],
            ["March 31, 2027", "15,457"],
            ["June 30, 2027", "6,363"],
            ["Thereafter", "2,747"],
            ["Total", "$ 75,712"],
        ]
        assert result.bounds.y1 < 680


def check_contractual_obligations():
    with fitz.open(page_dir("microsoft", 34) / "source.pdf") as pdf:
        result = table_from_alignment(pdf[0], fitz.Rect(21, 63, 582, 345))
        assert result.title == "Contractual Obligations"
        assert result.rows[0] == ["(In millions)", "2027", "Thereafter", "Total"]
        assert result.rows[2] == ["Principal payments", "$ 9,250", "$ 36,886", "$ 46,136"]
        assert result.rows[-1] == ["Total", "$ 241,922", "$ 501,899", "$ 743,821"]
        assert result.group_rows == {1}
        assert [note[0].text for note in result.footnotes] == ["(a)", "(b)", "(c)", "(d)"]
        assert result.footnotes[-1][-1].text == "that are not presented as construction commitments above."


def check_sensitivity_analysis():
    with fitz.open(page_dir("microsoft", 39) / "source.pdf") as pdf:
        result = table_from_alignment(pdf[0], fitz.Rect(10, 439, 575, 619))
        assert result.title == "SENSITIVITY ANALYSIS"
        assert result.rows[0] == [
            "Risk Categories (In millions)", "Hypothetical Change", "June 30, 2026", "Impact",
        ]
        assert result.rows[1] == [
            "Foreign currency – Revenue", "10% decrease in foreign exchange rates", "$ (13,653)", "Earnings",
        ]
        assert result.rows[-1] == [
            "Equity", "10% decrease in equity market prices", "(2,654)", "Earnings",
        ]
        assert len(result.rows) == 6


def check_income_statement_and_previous_fallback():
    with fitz.open(page_dir("microsoft", 40) / "source.pdf") as pdf:
        result = table_from_alignment(pdf[0], fitz.Rect(19, 55, 585, 529))
        assert result.title == "INCOME STATEMENTS"
        assert result.rows[0] == [
            "Year Ended June 30, (In millions, except per share amounts)", "2026", "2025", "2024",
        ]
        assert result.rows[1] == ["Revenue:", "", "", ""]
        assert result.rows[2] == ["Product", "$ 64,696", "$ 63,946", "$ 64,773"]
        assert result.rows[4] == ["Total revenue", "331,839", "281,724", "245,122"]
        assert result.rows[-1] == ["Diluted", "7,453", "7,465", "7,469"]
        assert len(result.group_rows) == 4

    with fitz.open(page_dir("microsoft", 39) / "source.pdf") as pdf:
        previous = table_from_alignment(pdf[0], fitz.Rect(27, 436, 570, 624))
        assert previous.title == "SENSITIVITY ANALYSIS"
        assert len(previous.rows) == 6


DEBT_BOX = [28.983231046098474, 69.59142001147399, 568.1250519126944, 277.9435650086055]


def check_group_headers():
    source = page_dir("microsoft", 56) / "source.pdf"
    with fitz.open(source) as pdf:
        page = pdf[0]
        result = table_from_alignment(page, fitz.Rect(DEBT_BOX))
        assert result.title == "Unrealized Losses on Debt Investments"
        assert result.rows[0] == [
            "(In millions)", "Less than 12 Months Fair Value", "Less than 12 Months Unrealized Losses",
            "12 Months or Greater Fair Value", "12 Months or Greater Unrealized Losses",
            "Total Fair Value", "Total Unrealized Losses",
        ]
        assert result.group_rows == {1} and result.rows[1][0] == "June 30, 2026"
        assert result.rows[2] == [
            "U.S. government and agency securities", "$ 19,100", "$ (100)", "$ 22,042", "$ (1,054)", "$ 41,142", "$ (1,154)",
        ]
        assert result.rows[-1] == ["Total", "$ 25,145", "$ (137)", "$ 23,232", "$ (1,137)", "$ 48,377", "$ (1,274)"]
        assert [(first, last) for first, last, _ in result.header_groups] == [(1, 2), (3, 4)]
        assert result.html(1).count('colspan="2"') == 2 and result.html(1).count('rowspan="2"') == 3

        prior = table_from_alignment(page, fitz.Rect(37, 280, 560, 430))
        assert prior.rows[-1] == ["Total", "$ 4,560", "$ (65)", "$ 38,176", "$ (1,560)", "$ 42,736", "$ (1,625)"]
        maturities = table_from_alignment(page, fitz.Rect(30, 480, 568, 645))
        assert maturities.rows[0] == ["(In millions)", "Adjusted Cost Basis", "Estimated Fair Value"]
        assert maturities.rows[-1] == ["Total", "$ 72,170", "$ 71,084"] and not maturities.header_groups

        # One number missing from a row: reject the table, so it can't lose the rows below without a warning.
        page.add_redact_annot(fitz.Rect(370, 212, 392, 220))
        page.apply_redactions()
        assert table_from_alignment(page, fitz.Rect(DEBT_BOX)) is None

    with TemporaryDirectory(dir=OUTPUT) as folder:
        target = Path(folder)
        copyfile(source, target / "source.pdf")
        box = {"id": "group-headers", "kind": "table", "bbox": DEBT_BOX}
        write_json(target / "approvals" / "1.json", {"revision": 1, "approved": True, "boxes": [box]})
        with patch.object(documents, "page_dir", return_value=target), patch.object(documents, "docling_spec", return_value=None):
            report = documents.extract_region("microsoft", 56, 1, box["id"])
        assert report["status"] == "passed" and report["method"] == "pymupdf-aligned-text", report
        print(report)


if __name__ == "__main__":
    check_group_headers()
    check_groups_and_bullets()
    check_repurchase_and_dividends()
    check_unearned_revenue_schedule()
    check_contractual_obligations()
    check_sensitivity_analysis()
    check_income_statement_and_previous_fallback()
    run()
