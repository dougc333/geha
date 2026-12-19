"""Deterministic semantic HTML and Markdown renderer shared by native & OCR-spec pages."""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pymupdf

URL_RE = re.compile(r"https?://[^\s<>\"]+")

PAGE_CSS = """body{font:15px/1.5 Calibri,-apple-system,"Segoe UI",sans-serif;color:#071f36;margin:0;background:#edf2f6}
article.page{max-width:860px;margin:24px auto;padding:40px 56px;background:#fff;box-shadow:0 4px 18px rgba(7,31,54,.12)}
h1{font:700 1.9rem/1.15 Georgia,serif;margin:0 0 .6em}h2{font-size:1.35rem;margin:1.2em 0 .4em}h3{font-size:1.05rem;margin:1em 0 .3em}
p{margin:.5em 0}ul,ol{margin:.4em 0;padding-left:1.4em}li{margin:.25em 0}img{max-width:100%}
table{border-collapse:collapse;width:100%;margin:.8em 0;font-size:.92em}th{background:#06233d;color:#fff;text-align:left}
th,td{padding:7px 11px;border-bottom:1px solid #d6dee6;vertical-align:top}tbody tr:nth-child(even){background:#f4f7f9}
.cont{font-size:.8em;color:#5f6f7f}.badge{display:inline-block;font-size:.72em;padding:2px 8px;border-radius:10px;background:#e2e8f0;color:#334155;margin-bottom:12px}
footer{margin-top:2em;padding-top:.6em;border-top:1px solid #d6dee6;color:#5f6f7f;font-size:.8em}"""

TABLE_CSS = """:root{--ink:#071f36;--line:#d6dee6;--header:#06233d;--stripe:#f4f7f9}
body{font-family:-apple-system,"Segoe UI",sans-serif;color:var(--ink);margin:32px auto;max-width:1100px;line-height:1.45}
.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
table{border-collapse:collapse;width:100%}th{background:var(--header);color:#fff;text-align:left}
th,td{padding:10px 14px;border-bottom:1px solid var(--line)}tbody tr:nth-child(even){background:var(--stripe)}"""


def _linkify(raw: str, links: list[str]) -> str:
    url = re.sub(r"</?(strong|em)>.*$", "", raw)
    tail = ""
    while url and url[-1] in ".,;)":
        tail, url = url[-1] + tail, url[:-1]
    raw_url = html.unescape(url)
    href = next(
        (u for u in links if u == raw_url or unquote(u) == unquote(raw_url)),
        raw_url,
    )
    return f'<a href="{html.escape(href, quote=True)}">{url}</a>{tail}{raw[len(url) + len(tail):]}'


def _render_inline(block: dict[str, Any], links: list[str]) -> str:
    if "runs" in block and block["runs"]:
        out = []
        for text, bold, italic in block["runs"]:
            t = html.escape(text)
            if bold and t.strip():
                t = f"<strong>{t}</strong>"
            if italic and t.strip():
                t = f"<em>{t}</em>"
            out.append(t)
        rendered = "".join(out)
    else:
        rendered = html.escape(str(block.get("text", "")))
    return URL_RE.sub(lambda m: _linkify(m.group(0), links), rendered)


def _render_table_fragment(b: dict[str, Any]) -> str:
    headers = b.get("headers", [])
    rows = b.get("rows", [])
    th = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(r.get(h, '')))}</td>" for h in headers) + "</tr>"
        for r in rows
    )
    continued = bool(b.get("continued", False))
    repeated = bool(b.get("repeated", False))
    kind = html.escape(str(b.get("kind", "data")))
    cap = '<p class="cont">(table continued from previous page)</p>' if continued else ""
    syn = ' data-synthetic="1"' if continued and not repeated else ""
    return f'{cap}<table class="{kind}"><thead{syn}><tr>{th}</tr></thead><tbody>{body}</tbody></table>'


def render_standalone_table_html(tbl: dict[str, Any], source: str) -> str:
    th = "".join(f"<th>{html.escape(h)}</th>" for h in tbl["headers"])
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(r.get(h, '')))}</td>" for h in tbl["headers"]) + "</tr>"
        for r in tbl["rows"]
    )
    title = html.escape(tbl.get("section") or tbl.get("table_id") or "Policy Table")
    method = html.escape(str(tbl.get("extraction_method", "native")))
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
        f"<style>{TABLE_CSS}</style></head><body><h1>{title}</h1>"
        f'<p>Source: {html.escape(source)} &middot; Page {tbl["page"]} &middot; Track: {method}</p>'
        f'<div class="table-wrap"><table class="policy-table"><thead><tr>{th}</tr></thead>'
        f"<tbody>{body}</tbody></table></div></body></html>"
    )


def render_page_html(
    pno: int,
    blocks: list[dict[str, Any]],
    furniture: list[str],
    links: list[str],
    *,
    extraction_method: str = "native",
    page: pymupdf.Page | None = None,
    asset_dir: Path | None = None,
) -> str:
    """Render either native PyMuPDF blocks or compiled OCR-spec blocks into identical HTML."""
    out: list[str] = []
    stack: list[tuple[str, int]] = []

    def close(to: int = 0) -> None:
        while len(stack) > to:
            out.append(f"</{stack.pop()[0]}>")

    for n, b in enumerate(blocks):
        t = b["type"]
        if t == "item":
            tag = "ol" if b.get("ordered") else "ul"
            lvl = int(b.get("level", 1))
            while stack and (stack[-1][1] > lvl or (stack[-1][1] == lvl and stack[-1][0] != tag)):
                out.append(f"</{stack.pop()[0]}>")
            if not stack or stack[-1][1] < lvl:
                out.append(f"<{tag}>")
                stack.append((tag, lvl))
            marker = str(b.get("marker", ""))
            start = (
                f' value="{marker.rstrip(".)")}"'
                if b.get("ordered") and marker[:-1].isdigit()
                else ""
            )
            out.append(f"<li{start}>{_render_inline(b, links)}</li>")
            continue

        close()
        if t == "heading":
            lvl = max(1, min(6, int(b.get("level", 2))))
            out.append(f"<h{lvl}>{_render_inline(b, links)}</h{lvl}>")
        elif t == "paragraph":
            out.append(f"<p>{_render_inline(b, links)}</p>")
        elif t == "table":
            out.append(_render_table_fragment(b))
        elif t == "image":
            if page is not None and asset_dir is not None and b.get("bbox"):
                asset_dir.mkdir(parents=True, exist_ok=True)
                name = f"page-{pno:03d}-img-{n}.png"
                page.get_pixmap(
                    clip=pymupdf.Rect(b["bbox"]),
                    matrix=pymupdf.Matrix(2, 2),
                    alpha=False,
                ).save(asset_dir / name)
                out.append(f'<p><img alt="" src="{asset_dir.name}/{name}"></p>')
            else:
                out.append("<p><!-- image --></p>")

    close()
    body_html = "".join(out)
    existing_hrefs = set(re.findall(r'href="([^"]+)"', body_html))
    extra_links = [
        uri for uri in links
        if html.escape(uri, quote=True) not in existing_hrefs and uri not in existing_hrefs
    ]
    links_html = ""
    if extra_links:
        items = "".join(
            f'<li><a href="{html.escape(u, quote=True)}">{html.escape(u)}</a></li>'
            for u in extra_links
        )
        links_html = f'<nav class="pdf-links" aria-label="PDF annotations"><ul>{items}</ul></nav>'
    foot = " &middot; ".join(html.escape(f) for f in furniture)
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>page {pno}</title>'
        f"<style>{PAGE_CSS}</style></head><body>"
        f'<article class="page" data-page="{pno}" data-track="{html.escape(extraction_method)}">'
        f"{body_html}{links_html}<footer>{foot}</footer></article></body></html>"
    )


def render_page_markdown(blocks: list[dict[str, Any]]) -> str:
    """Render page blocks deterministically to clean Markdown."""
    lines: list[str] = []
    for b in blocks:
        t = b["type"]
        if t == "heading":
            lvl = max(1, min(6, int(b.get("level", 2))))
            lines.append(f"{'#' * lvl} {b.get('text', '').strip()}\n")
        elif t == "paragraph":
            lines.append(f"{b.get('text', '').strip()}\n")
        elif t == "item":
            indent = "  " * max(0, int(b.get("level", 1)) - 1)
            prefix = f"{b.get('marker', '1.')} " if b.get("ordered") else "- "
            lines.append(f"{indent}{prefix}{b.get('text', '').strip()}")
        elif t == "table":
            headers = b.get("headers", [])
            rows = b.get("rows", [])
            if headers:
                lines.append("")
                lines.append("| " + " | ".join(headers) + " |")
                lines.append("| " + " | ".join("---" for _ in headers) + " |")
                for r in rows:
                    lines.append("| " + " | ".join(str(r.get(h, "")).replace("|", "\\|") for h in headers) + " |")
                lines.append("")
    return "\n".join(lines).strip() + "\n"
