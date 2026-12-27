"""Paths, input validation, and atomic artifact writes."""
import json
import os
from pathlib import Path
import re
import tempfile

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output"
PDF = ROOT / "pdf"
# GEHA has a Temporal server of its own (start_temporal.sh). Port 7243 belongs to the united project.
ADDRESS = "127.0.0.1:7253"
QUEUE = "sec-document-tools"

SEC_SOURCES = {
    "alphabet": "https://www.sec.gov/Archives/edgar/data/1652044/000130817925000513/goog012714-ars.pdf",
    "microsoft": "https://www.sec.gov/Archives/edgar/data/789019/000119312526427876/d62902dars.pdf",
}
ISSUER_SOURCES = {
    "alphabet": "https://abc.xyz/assets/a3/91/6d1950c148fa84c7d699abe05284/2024q4-alphabet-earnings-release.pdf",
    "airbnb": "https://d18rn0p25nwr6d.cloudfront.net/CIK-0001559720/2395a7f3-5507-497a-971b-f3e4b606c6c7.pdf",
    "meta": "https://investor.atmeta.com/files/doc_financials/2024/q4/Earnings-Presentation-Q4-2024.pdf",
}
SOURCES = SEC_SOURCES | ISSUER_SOURCES


def active_documents():
    return [key for key in SOURCES if source_pdf(key).is_file()]



def doc_dir(document):
    if document not in SOURCES:
        raise ValueError("Unknown document")
    return OUTPUT / document


def page_dir(document, page):
    if type(page) is not int or not 1 <= page <= 1000:
        raise ValueError("Invalid page number")
    return doc_dir(document) / "pages" / f"page-{page:04}"


def extraction_dir(folder, revision, attempt=0):
    directory = folder / "extractions" / str(revision)
    return directory / f"attempt-{attempt:03}" if attempt else directory


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        tmp = Path(f.name)
        try:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def local_cache():
    cache = ROOT / "src" / ".cache"
    for key, folder in (("HF_HOME", "hf"), ("XDG_CACHE_HOME", "xdg"),
                        ("PLAYWRIGHT_BROWSERS_PATH", "browsers")):
        os.environ.setdefault(key, str(cache / folder))


def source_pdf(document):
    doc_dir(document)
    local = PDF / f"{document}.pdf"
    return local if local.exists() else PDF / "fixtures" / local.name


def document_pdf_dir(document):
    """Return the document-scoped directory for derived PDF artifacts."""
    doc_dir(document)
    return PDF / document


def document_pdf_artifact(document, suffix):
    """Return a named artifact such as microsoft-page-map.json or alphabet.md."""
    directory = document_pdf_dir(document)
    name = f"{document}.md" if suffix == "markdown" else f"{document}-{suffix}"
    return directory / name
