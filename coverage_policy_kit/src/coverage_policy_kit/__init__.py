"""Self-contained reproducible PDF-to-HTML/JSON library for GEHA coverage policies."""

from .llm_compiler import HttpVisionClient, LLMConfig, VisionClient, compile_ocr_specs_for_pdf
from .models import (
    CompiledDocument,
    CompiledPage,
    PreflightPage,
    PreflightReport,
    TableRecord,
    VerifyResult,
)
from .pipeline import CoveragePolicyPipeline, default_specs_dir
from .preflight import preflight_pdf, render_page_png, sha256_file

__all__ = [
    "CompiledDocument",
    "CompiledPage",
    "CoveragePolicyPipeline",
    "HttpVisionClient",
    "LLMConfig",
    "PreflightPage",
    "PreflightReport",
    "TableRecord",
    "VerifyResult",
    "VisionClient",
    "compile_ocr_specs_for_pdf",
    "default_specs_dir",
    "preflight_pdf",
    "render_page_png",
    "sha256_file",
]
