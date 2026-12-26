"""The code check of LLM tables, on Microsoft FY2026 page 56. No model is called."""
from pathlib import Path
import tempfile

import pymupdf as fitz
from PIL import Image

from code_refs import find, mark_current, read_code, reference
from common import page_dir
from figure_reconstruction import html_to_markdown, run_figure_pair
from table_checks import check_table, check_words, read_source

BOX = fitz.Rect(28.983231046098474, 69.59142001147399, 568.1250519126944, 277.9435650086055)
SOURCE = page_dir("microsoft", 56) / "source.pdf"
GOOD = """<h1>Unrealized Losses on Debt Investments</h1>
<p>Debt investments with continuous unrealized losses for less than 12 months and 12 months or greater and their related fair values were as follows:</p>
<table><thead>
<tr><th rowspan="2">(In millions)</th><th colspan="2">Less than 12 Months</th><th colspan="2">12 Months or Greater</th><th colspan="2">Total</th></tr>
<tr><th>Fair Value</th><th>Unrealized Losses</th><th>Fair Value</th><th>Unrealized Losses</th><th>Fair Value</th><th>Unrealized Losses</th></tr></thead><tbody>
<tr><th colspan="7">June 30, 2026</th></tr>
<tr><td>U.S. government and agency securities</td><td>$ 19,100</td><td>$ (100)</td><td>$ 22,042</td><td>$ (1,054)</td><td>$ 41,142</td><td>$ (1,154)</td></tr>
<tr><td>Foreign government bonds</td><td>74</td><td>(1)</td><td>30</td><td>(6)</td><td>104</td><td>(7)</td></tr>
<tr><td>Mortgage- and asset-backed securities</td><td>905</td><td>(5)</td><td>129</td><td>(18)</td><td>1,034</td><td>(23)</td></tr>
<tr><td>Corporate notes and bonds</td><td>5,066</td><td>(31)</td><td>909</td><td>(40)</td><td>5,975</td><td>(71)</td></tr>
<tr><td>Municipal securities</td><td>0</td><td>0</td><td>122</td><td>(19)</td><td>122</td><td>(19)</td></tr>
<tr><td>Total</td><td>$ 25,145</td><td>$ (137)</td><td>$ 23,232</td><td>$ (1,137)</td><td>$ 48,377</td><td>$ (1,274)</td></tr>
</tbody></table>"""
NOTE = "<p>Amounts in parentheses represent unrealized losses.</p>"


def issues(markup):
    with fitz.open(SOURCE) as pdf:
        words, columns = check_table(markup, read_source(pdf[0], BOX))
    return " ".join(words["issues"]), " ".join(columns["issues"])


def swap(first, second):
    return GOOD.replace(first, "@").replace(second, first).replace("@", second)


def test_checks():
    assert issues(GOOD) == ("", "")
    assert "Amounts in parentheses" in issues(GOOD + NOTE)[0]
    assert "Missing number: 41,142" in issues(GOOD.replace("41,142", "41,124"))[0]
    assert "Missing number: (1,054)" in issues(GOOD.replace("(1,054)", "1,054"))[0]  # a negative number lost its sign
    words, columns = issues(swap("<td>905</td>", "<td>129</td>"))
    assert not words and "Mortgage" in columns  # the words match, so only the column check can see it
    words, columns = issues(GOOD.replace("<th>Fair Value</th><th>Unrealized Losses</th><th>Fair", "<th>Unrealized Losses</th><th>Fair Value</th><th>Fair", 1))
    assert not words and "over the wrong column" in columns
    with fitz.open() as pdf:  # a scanned table: a page with no text
        assert check_words(GOOD, read_source(pdf.new_page(), BOX))["status"] == "failed"


def test_markdown_keeps_group_headers():
    lines = html_to_markdown(GOOD).split("\n")
    assert lines[2] == ("| (In millions) | Less than 12 Months Fair Value | Less than 12 Months Unrealized Losses | 12 Months or Greater Fair Value | "
                        "12 Months or Greater Unrealized Losses | Total Fair Value | Total Unrealized Losses |")
    assert lines[4] == "| June 30, 2026 |  |  |  |  |  |  |"


def test_loop_overrules_the_model():
    """The model says "match" every time. The invented note still sends the HTML back, and the clean one is kept."""
    sent = []

    def model(system, content, model="fake", schema=None):
        if schema:
            return '{"verdict":"match","error_count":0,"issues":[],"summary":"ok"}'
        sent.append(content[0]["text"])
        return GOOD if "VERIFIER ISSUES" in sent[-1] else GOOD + NOTE

    def render(html_path, png_path, width, height, device_scale_factor=2):
        Image.new("RGB", (width, height), "white").save(png_path)

    with tempfile.TemporaryDirectory() as folder, fitz.open(SOURCE) as pdf:
        printed = read_source(pdf[0], BOX)
        report = run_figure_pair(SOURCE, BOX, Path(folder), lambda _: None, model="fake", call_model=model, renderer=render,
                                 check=lambda markup: check_table(markup, printed))
        assert "Amounts" not in (Path(folder) / "figure.html").read_text()
    assert report["status"] == "passed" and report["mode_results"]["visual"]["selected_iteration"] == 2
    assert "Added words" in sent[1] and "Add no caption" in sent[0]


def test_code_references():
    item = reference(check_words)
    assert (item["file"], item["function"]) == ("src/table_checks.py", "check_words")
    code = read_code(item["file"], item["function"])
    assert code["text"].splitlines()[item["line"] - 1].startswith("def check_words(")
    provenance = {"read_by": item, "checks": [{"checked_by": {**item, "sha256": "older"}}]}
    mark_current(provenance)
    assert provenance["read_by"]["current"] and not provenance["checks"][0]["checked_by"]["current"]
    assert find("class A:\n  def b(self):\n    pass\n", "A.b") == (2, 3)
    for file in ("src/../../.env", "src/review.py", "/etc/passwd"):
        try:
            read_code(file, "x")
        except KeyError:
            continue
        raise AssertionError(file)


if __name__ == "__main__":
    for test in (test_checks, test_markdown_keeps_group_headers, test_loop_overrules_the_model, test_code_references):
        test()
    print("ok")
