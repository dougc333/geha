"""Make explicitly synthetic fixtures for offline pipeline verification."""
from pathlib import Path

import pymupdf as fitz

from common import PDF, OUTPUT, write_json

GROUPS = {
    "financial-statements": [
        ("Fixture financial statements", "Quarterly balance sheet", "Cash and equivalents reached $128 million in the second quarter.",
         [["Metric", "Q1", "Q2"], ["Cash and equivalents", "110", "128"], ["Accounts receivable", "75", "83"], ["Total current assets", "256", "291"]]),
        ("Filing taxonomy", "Reporting identifiers", "An accession number identifies a submission. The ticker identifies a listed security.",
         [["Field", "Definition"], ["Accession", "Submission identifier"], ["Ticker", "Security symbol"], ["CIK", "Issuer identifier"]]),
        ("Revenue year over year", "Regional revenue", "Western regional revenue was $45 million.",
         [["Region", "Revenue"], ["West", "45"], ["East", "38"], ["Central", "17"]]),
    ],
    "small-business": [
        ("Fixture small business statistics", "Capital sources", "The largest capital source was bank lending at 61 percent.",
         [["Source", "Share"], ["Bank lending", "61%"], ["Equity", "24%"], ["Grants", "15%"]]),
        ("Founder outreach", "Education program", "The education program hosted 32 workshops for 820 founders.",
         [["Activity", "Count"], ["Workshops", "32"], ["Founders", "820"], ["Partner organizations", "19"]]),
        ("Sales by quarter", "Quarterly sales", "Quarter four had the highest sales at $92 million.",
         [["Quarter", "Sales"], ["Q2", "67"], ["Q3", "73"], ["Q4", "92"]]),
    ],
}

GOLD = [
    {"id": "cash", "question": "What were cash and equivalents in the second quarter?", "references": ["financial-statements:1"]},
    {"id": "identifier", "question": "Which filing identifier uniquely identifies a submission?", "references": ["financial-statements:2"]},
    {"id": "western", "question": "What was Western regional revenue?", "references": ["financial-statements:3"]},
    {"id": "bank", "question": "What share of capital was bank lending?", "references": ["small-business:1"]},
    {"id": "workshops", "question": "How many education workshops were hosted for founders?", "references": ["small-business:2"]},
    {"id": "sales", "question": "Which quarter had the highest sales and how much was it?", "references": ["small-business:3"]},
    {"id": "multiple", "question": "What is an accession number and how many founder workshops were held?", "references": ["financial-statements:2", "small-business:2"]},
    {"id": "broad", "question": "Compare bank lending with Western regional revenue", "references": ["small-business:1", "financial-statements:3"]},
]


def build():
    folder = PDF / "fixtures"
    folder.mkdir(parents=True, exist_ok=True)
    for name, pages in GROUPS.items():
        with fitz.open() as pdf:
            for number, (title, heading, text, rows) in enumerate(pages, 1):
                page = pdf.new_page(width=612, height=792)
                page.insert_text((54, 67), title, fontsize=23)
                page.insert_text((54, 109), heading, fontsize=16)
                page.insert_textbox(fitz.Rect(54, 133, 560, 195), text, fontsize=12)
                for r, row in enumerate(rows):
                    for c, value in enumerate(row):
                        box = fitz.Rect(54 + 160*c, 220 + 32*r, 214 + 160*c, 252 + 32*r)
                        page.draw_rect(box, color=(.3,.4,.5), width=.7, fill=(.9,.94,.98) if r == 0 else None)
                        page.insert_text((box.x0+7,box.y0+21), value, fontsize=11)
                if number == 3:
                    page.insert_text((54, 409), "Figure 1. " + heading, fontsize=15)
                    for i, (label, val) in enumerate(rows[1:]):
                        y = 433 + i*47
                        page.draw_rect(fitz.Rect(55,y,115+2*int(val),y+36), color=(.1,.34,.47), fill=(.65,.85,.91))
                        page.insert_text((63,y+24), f"{label}: {val}", fontsize=11)
                page.insert_text((55,745), f"SYNTHETIC TEST DOCUMENT | Page {number}", fontsize=9, color=(.2,.3,.45))
            pdf.save(folder / f"{name}.pdf")
    write_json(OUTPUT / "fixture-gold.json", GOLD)


if __name__ == "__main__":
    build()
