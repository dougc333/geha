export interface HealthInfo {
  status: string;
  total_pdfs: number;
  total_pages: number;
  ocr_pdfs: number;
  ocr_pages: number;
  llm_key_configured: boolean;
}

export interface DocumentSummary {
  document_id: string;
  source_name: string;
  source_sha256: string;
  page_count: number;
  native_pages: number[];
  ocr_pages: number[];
  table_count?: number;
  has_ocr: boolean;
  approved_pages?: number[];
}

export interface PreflightPage {
  page: number;
  char_count: number;
  image_count: number;
  max_image_area_frac: number;
  drawing_count: number;
  needs_ocr: boolean;
  reason: string;
}

export interface TableSchema {
  num_header_rows: number;
  num_data_rows: number;
  num_cols: number;
  columns: { index: number; name: string }[];
}

export interface CalculatedTable {
  table_id: string;
  page: number;
  section: string;
  kind: string;
  extraction_method: "native" | "ocr_spec" | "ocr_llm";
  table_bbox: [number, number, number, number];
  zoom_crop_bbox: [number, number, number, number];
  schema: TableSchema;
  rows_preview: Record<string, string>[];
}

export interface StandaloneTableHtml {
  table_id: string;
  section: string;
  kind: string;
  html: string;
}

export interface CorrectiveLoopError {
  category?: string;
  source_evidence?: string;
  html_evidence?: string;
  correction?: string;
}

export interface CorrectiveLoopEntry {
  iteration: number;
  verdict: string;
  errors: CorrectiveLoopError[];
  note?: string;
}

export interface LlmZoomCropCheck {
  section: string;
  kind: string;
  returned_bbox_norm: [number, number, number, number];
  zoom_crop_bbox: [number, number, number, number];
  dpi: number;
  num_cols: number;
  num_data_rows: number;
  headers: string[];
  status: string;
}

export interface LlmResponsePayload {
  is_ocr_page: boolean;
  spec_file: string;
  compiled_by: string;
  compiled_model: string;
  compiled_at: string;
  source_sha256: string;
  page_png_sha256: string;
  pass1_full_page: {
    dpi?: number;
    returned_block_count?: number;
    returned_tables?: {
      section: string;
      kind: string;
      bbox_norm: [number, number, number, number];
      zoom_crop_bbox: [number, number, number, number];
      num_cols: number;
      num_data_rows: number;
      headers: string[];
      pass1_dpi: number;
      pass2_crop_dpi: number;
      verified: boolean;
    }[];
  };
  pass2_zoomed_table_crops: LlmZoomCropCheck[];
  corrective_loop_history: CorrectiveLoopEntry[];
  returned_blocks: Record<string, unknown>[];
}

export interface VerifyInfo {
  document_id: string;
  passed: boolean;
  hard_errors: string[];
  waived: string[];
  notes: string[];
  pages_checked: number;
  ocr_spec_pages_used: number[];
}

export type HarnessVerdict = "approve" | "reject" | "no_tables" | "unresolved";

export interface HarnessInfo {
  doc_verdict: "approve" | "reject" | "unresolved";
  page: { verdict: HarnessVerdict; reason: string; source: string } | null;
  pages: Record<string, HarnessVerdict>;
}

export interface PagePayload {
  harness: HarnessInfo | null;
  approved_pages: number[];
  review_dir: string;
  review_dir_exists: boolean;
  document_id: string;
  source_name: string;
  source_sha256: string;
  page: number;
  page_count: number;
  native_pages: number[];
  ocr_pages: number[];
  extraction_method: "native" | "ocr_spec" | "ocr_llm";
  preflight: PreflightPage;
  verify: VerifyInfo;
  pre_llm_spec: {
    spec_tables_expected: {
      page: number;
      section: string;
      num_cols: number;
      num_data_rows: number;
      headers: string[];
    }[];
    spec_excluded_expected: { page: number; reason: string }[];
    waivers: { match: string; reason: string }[];
    calculated_tables: CalculatedTable[];
  };
  llm_response: LlmResponsePayload | null;
  extracted_html: string;
  extracted_markdown: string;
  standalone_tables: StandaloneTableHtml[];
}

export type BoxSource = "docling";
export type BoxStatus = "pending" | "approved" | "deleted";
export type Bbox = [number, number, number, number];

export interface DetectedSchema {
  columns: string[];
  header_rows: number;
  num_data_rows: number;
  num_cols: number;
}

export interface BoxInfo {
  id: string;
  source: BoxSource;
  bbox: Bbox;
  schema: DetectedSchema;
  status: BoxStatus;
}

export interface BoxesPayload {
  document_id: string;
  page: number;
  boxes: BoxInfo[];
  docling_status: "ready" | "running" | "error";
  docling_error?: string | null;
  custom: Bbox | null;
  default_prompt: string;
  default_schema: string;
  default_model: string;
  vision_model: string;
  nous_key_configured: boolean;
}

export const BOX_COLORS = { docling: "#a855f7", custom: "#ec4899" } as const;
