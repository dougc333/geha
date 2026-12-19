"""Typed data models for coverage_policy_kit (stdlib only)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal


ExtractionTrack = Literal["native", "ocr_spec", "ocr_llm"]


@dataclass
class PreflightPage:
    page: int
    char_count: int
    image_count: int
    max_image_area_frac: float
    drawing_count: int
    needs_ocr: bool
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PreflightReport:
    document_id: str
    source_name: str
    source_sha256: str
    page_count: int
    native_pages: list[int]
    ocr_pages: list[int]
    pages: list[PreflightPage]

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "source_name": self.source_name,
            "source_sha256": self.source_sha256,
            "page_count": self.page_count,
            "native_pages": self.native_pages,
            "ocr_pages": self.ocr_pages,
            "pages": [p.to_dict() for p in self.pages],
        }


@dataclass
class TableRecord:
    table_id: str
    page: int
    pages: list[int]
    section: str
    headers: list[str]
    rows: list[dict[str, str]]
    bbox_norm: list[int]  # [x1, y1, x2, y2] on 0..1000 top-left canvas
    bbox_pt: list[float] = field(default_factory=list)
    page_bboxes: dict[int, list[float]] = field(default_factory=dict)
    page_rows: dict[int, list[dict[str, str]]] = field(default_factory=dict)
    page_repeated: dict[int, bool] = field(default_factory=dict)
    dropped_rows: list[str] = field(default_factory=list)
    repairs: list[str] = field(default_factory=list)
    extraction_method: ExtractionTrack = "native"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CompiledPage:
    page: int
    extraction_method: ExtractionTrack
    blocks: list[dict[str, Any]]
    furniture: list[str]
    links: list[str]
    repairs: list[str]
    html: str = ""
    markdown: str = ""
    spec_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "page": self.page,
            "extraction_method": self.extraction_method,
            "block_count": len(self.blocks),
            "furniture": self.furniture,
            "links": self.links,
            "repairs": self.repairs,
            "spec_path": self.spec_path,
        }


@dataclass
class CompiledDocument:
    document_id: str
    source_name: str
    source_sha256: str
    page_count: int
    native_pages: list[int]
    ocr_pages: list[int]
    tables: list[dict[str, Any]]
    excluded: list[dict[str, Any]]
    pages: list[CompiledPage]
    llm_calls_made: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "source_name": self.source_name,
            "source_sha256": self.source_sha256,
            "page_count": self.page_count,
            "native_pages": self.native_pages,
            "ocr_pages": self.ocr_pages,
            "table_count": len(self.tables),
            "tables": self.tables,
            "excluded": self.excluded,
            "pages": [p.to_dict() for p in self.pages],
            "llm_calls_made": self.llm_calls_made,
        }


@dataclass
class VerifyResult:
    document_id: str
    passed: bool
    hard_errors: list[str] = field(default_factory=list)
    waived: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    pages_checked: int = 0
    ocr_spec_pages_used: list[int] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
