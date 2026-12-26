"""Shrink a PDF by keeping only the font characters it uses: python shrink_pdf.py in.pdf out.pdf

Run with the repo's main .venv, which has PyMuPDF; the API server's own environment does not.
"""

import sys

import pymupdf

with pymupdf.open(sys.argv[1], filetype="pdf") as doc:
    doc.subset_fonts()
    doc.save(sys.argv[2], garbage=4, deflate=True, use_objstms=1)
