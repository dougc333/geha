"""Chunk a whole Docling document, so a page break never cuts a section off from its heading or its list.

Docling's HybridChunker does the splitting. This module adds what it leaves out:

- A section of up to 700 tokens stays in one chunk. Only a longer one is split.
- A list that needs more than one chunk repeats the line that introduces it ("… include, but is not limited to:"),
  and a sub-list repeats the item it belongs to.
- Tables are Markdown with their header row, repeated when a table needs more than one chunk.
- A table that continues on the next page is one table, so its second half keeps the column names.
- A web address that is already in the text isn't written twice.
"""

from __future__ import annotations

import re
from typing import Any, Callable

CHUNKER = "docling-sections-1"  # saved with each run, so Chunk Review can tell which code made the chunks
ITEM = re.compile(r"^\s*(?:[-•*]|\d{1,3}[.)])\s")
SUB_ITEM = re.compile(r"^\s*[-•*]\s+(?:o|▪|◦|–)\s")
SYMBOLS = re.compile(r"[\ue000-\uf8ff\ufffd] ?")  # bullets from symbol fonts, which show as boxes
PIECE = 510  # tokens in a piece of a split section: what bge-small reads, without its own two
SECTION = 700  # tokens in a section that is kept whole. BM25 search has no limit. bge-small would cut the end off.


def _provider() -> Any:
    from docling_core.transforms.chunker.hierarchical_chunker import ChunkingDocSerializer, ChunkingSerializerProvider
    from docling_core.transforms.serializer.markdown import MarkdownTableSerializer

    class MarkdownTables(ChunkingSerializerProvider):
        def get_serializer(self, doc: Any) -> Any:
            return ChunkingDocSerializer(doc=doc, table_serializer=MarkdownTableSerializer())

    return MarkdownTables()


def _plain_links(document: Any) -> None:
    for item in document.texts:
        link = getattr(item, "hyperlink", None)
        if link and str(link).rstrip("/") in item.text:
            item.hyperlink = None


def keep_empty_headings(document: Any) -> None:
    """A heading straight above another heading has no text of its own. Put it over the next one, so it isn't lost."""
    before = None
    for item, _ in document.iterate_items():
        label = getattr(item.label, "value", item.label)
        if label in ("picture", "page_header", "page_footer"):
            continue
        if label == "section_header":
            if before is not None and item.level <= before.level:
                item.level = before.level + 1
            before = item
        else:
            before = None


def join_split_tables(document: Any) -> None:
    """Join a table with the one before it when only a page break is between them and they have the same columns."""
    before, joined = None, []
    for item, _ in document.iterate_items():
        label = getattr(item.label, "value", item.label)
        if label in ("picture", "page_header", "page_footer"):
            continue
        if label != "table" or not item.prov:
            before = None
            continue
        page = item.prov[0].page_no
        if before is None or page != before.prov[-1].page_no + 1 or item.data.num_cols != before.data.num_cols:
            before = item
            continue
        titles = [[" ".join(cell.text.split()) for cell in table.data.grid[0]] for table in (before, item)]
        skip = 1 if titles[0] == titles[1] else 0  # the column names are printed again on the new page
        for cell in item.data.table_cells:
            if cell.start_row_offset_idx >= skip:
                shift = before.data.num_rows - skip
                before.data.table_cells.append(cell.model_copy(update={
                    "start_row_offset_idx": cell.start_row_offset_idx + shift, "end_row_offset_idx": cell.end_row_offset_idx + shift,
                    "column_header": False,
                }))
        before.data.num_rows += item.data.num_rows - skip
        before.prov.extend(item.prov)
        joined.append(item)
    if joined:
        document.delete_items(node_items=joined)


def keep_sections_whole(chunks: list[dict[str, Any]], fits: Callable[..., bool]) -> list[dict[str, Any]]:
    """Join the pieces of a section when the whole section fits in one chunk."""
    sections: list[list[dict[str, Any]]] = []
    for chunk in chunks:
        if not sections or sections[-1][-1]["headings"] != chunk["headings"]:
            sections.append([])
        sections[-1].append(chunk)
    result = []
    for pieces in sections:
        lines: list[str] = []
        for piece in pieces:
            rows = piece["lines"]
            if len(rows) > 2 and rows[1].startswith("|-") and rows[0] in lines:  # a table's repeated column names
                rows = rows[2:]
            lines += rows
        lines = [line for line in lines if line.strip()]
        if len(pieces) > 1 and fits(pieces[0]["headings"], lines, SECTION):
            pages = sorted({page for piece in pieces for page in piece["pages"]})
            pieces = [{"pages": pages, "headings": pieces[0]["headings"], "lines": lines}]
        result += pieces
    return result


def keep_lists_together(chunks: list[dict[str, Any]], fits: Callable[..., bool]) -> list[dict[str, Any]]:
    """Give each chunk that starts inside a list the lines the list depends on, as long as they fit."""
    introduction = parent = None
    section: list[str] | None = None
    previous: list[str] | None = None  # the lines of the chunk before, which a later chunk may take one from
    for chunk in chunks:
        lines = chunk["lines"]
        if chunk["headings"] != section:
            section, introduction, parent, previous = chunk["headings"], None, None, None
        added = []
        if lines and ITEM.match(lines[0]):
            if introduction:
                added.append(introduction)
            if parent and SUB_ITEM.match(lines[0]):
                added.append(parent)
            # An introduction left alone at the end of the chunk before belongs here only.
            while previous and previous[-1] in added:
                previous.pop()
        while added and not fits(chunk["headings"], [*added, *lines]):
            added.pop(0)
        for line in lines:
            if SUB_ITEM.match(line):
                continue
            if ITEM.match(line):
                parent = line if line.rstrip().endswith(":") else None
            elif line.strip():
                introduction, parent = (line if line.rstrip().endswith(":") else None), None
        chunk["lines"] = [*added, *lines]
        previous = chunk["lines"]
    return [chunk for chunk in chunks if any(line.strip() for line in chunk["lines"])]


def chunk_document(document: Any, tokenizer: Any, document_id: str) -> list[dict[str, Any]]:
    """The document's chunks in reading order: pages, headings and text that starts with the headings."""
    from docling.chunking import HybridChunker

    keep_empty_headings(document)
    join_split_tables(document)
    _plain_links(document)
    chunker = HybridChunker(tokenizer=tokenizer, merge_peers=True, repeat_table_header=True, serializer_provider=_provider())
    found = []
    for chunk in chunker.chunk(document):
        pages = {int(place.page_no) for item in chunk.meta.doc_items or [] for place in item.prov or [] if place.page_no}
        found.append({"pages": sorted(pages), "headings": list(chunk.meta.headings or []), "lines": SYMBOLS.sub("", chunk.text).split("\n")})

    def fits(headings: list[str], lines: list[str], limit: int = PIECE) -> bool:
        # build_chunk_records puts the document's name, the pages and the section above the text.
        label = f"{document_id} | pages 000,000 | {headings[-1] if headings else 'Unsectioned'}"
        return tokenizer.count_tokens("\n".join([label, *headings, *lines])) <= limit

    return [{"pages": chunk["pages"], "headings": chunk["headings"], "text": "\n".join([*chunk["headings"], *chunk["lines"]])}
            for chunk in keep_lists_together(keep_sections_whole(found, fits), fits)]
