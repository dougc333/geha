export type OcrEngine = "tesseract" | "rapidocr";

export interface OcrEngineInfo {
  available: boolean;
  label: string;
  detail: string;
}

export interface RunSummary {
  run_id: string;
  generated_at: string;
  ocr_engine?: OcrEngine;
  ocr_dpi?: number;
  tier2_vlm_enabled: boolean;
  tier2_provider: string | null;
  tier2_model: string | null;
  tier2_cells_escalated: number;
  tier2_cells_updated: number;
  duration_s: number | null;
  pdf_count: number;
  critical_matched: number;
  critical_total: number;
  critical_accuracy: number;
  core_scalar_matched: number;
  core_scalar_total: number;
}

export interface VlmProviderInfo {
  available: boolean;
  provider: string | null;
  env_var: string;
  base_url: string | null;
  model: string | null;
}

export interface CompareRunRow {
  run_id: string;
  label: string;
  uses_regexes: boolean;
  generated_at: string | null;
  ocr_engine: string;
  ocr_dpi: number;
  tier2_vlm_enabled: boolean;
  tier2_provider: string | null;
  tier2_model: string | null;
  tier2_cells_escalated: number;
  tier2_cells_updated: number;
  flagged_cells: number;
  total_cells: number;
  duration_s: number | null;
  pdf_count: number;
  perfect_critical_pdfs: number;
  perfect_all_pdfs: number;
  critical_matched: number;
  critical_total: number;
  critical_accuracy: number;
  core_scalar_matched: number;
  core_scalar_total: number;
  core_scalar_accuracy: number;
  container_fields_matched: number;
  container_fields_total: number;
  documents: Array<DocSummary & { latency_s?: number }>;
}

export interface CompareRunsResponse {
  run_count: number;
  runs: CompareRunRow[];
}

export interface RunsIndex {
  updated_at: string;
  runs_dir: string;
  run_count: number;
  latest_run_id: string | null;
  runs: RunSummary[];
  vlm_provider: VlmProviderInfo;
  ocr_engines?: Record<OcrEngine, OcrEngineInfo>;
}

export interface RerunJob {
  job_id: string;
  status: "running" | "done" | "error";
  ocr_engine?: OcrEngine;
  ocr_dpi?: number;
  tier2_vlm: boolean;
  done: number;
  total: number;
  message: string;
  run_id: string | null;
  error: string | null;
}

export interface DocSummary {
  stem: string;
  pdf_name: string;
  source_pdf: string;
  carrier_name: string;
  bl_number: string | null;
  template_fingerprint: string;
  canvas: { width: number; height: number };
  block_count: number;
  cell_count: number;
  critical_matched: number;
  critical_total: number;
  critical_accuracy: number;
  core_scalar_matched: number;
  core_scalar_total: number;
  core_scalar_accuracy: number;
  container_count_actual: number;
  container_count_expected: number;
  container_fields_matched: number;
  container_fields_total: number;
  all_invariants_passed: boolean;
  lint_score: string;
  lint_passed: boolean;
  escalate_to_vlm_count: number;
  tier2_cells_escalated?: number;
  tier2_cells_updated?: number;
}

export interface DocsIndex {
  run_id: string | null;
  generated_at: string;
  ocr_engine?: OcrEngine;
  tier2_vlm_enabled?: boolean;
  tier2_provider?: string | null;
  tier2_model?: string | null;
  tier2_cells_escalated?: number;
  tier2_cells_updated?: number;
  pdf_count: number;
  overall: {
    critical_matched: number;
    critical_total: number;
    critical_accuracy: number;
    core_scalar_matched: number;
    core_scalar_total: number;
    core_scalar_accuracy: number;
    container_fields_matched: number;
    container_fields_total: number;
  };
  documents: DocSummary[];
}

export interface CriticalFileRef {
  index: number;
  filename: string;
  field: string;
  matched: boolean;
  source_cell_id: string | null;
  box_px: number[] | null;
  tier2_updated?: boolean;
}

export interface CellFileRef {
  index: number;
  filename: string;
  cell_id: string;
  box_px: number[];
  word_count: number;
  min_conf: number;
  mapped_fields: string[];
  escalate_to_vlm: boolean;
  tier2_updated?: boolean;
}

export interface Tier2CellResult {
  provider: string | null;
  model: string | null;
  text: string | null;
  lines: string[];
  latency_ms: number;
  changed: boolean;
  error: string | null;
}

export interface DocResult {
  run_id?: string;
  ocr_engine?: OcrEngine;
  source_pdf: string;
  canvas: { width: number; height: number };
  template_fingerprint: string;
  block_count: number;
  cell_count: number;
  lint_report: {
    score: string;
    passed: boolean;
    error_count: number;
    warning_count: number;
    findings: Array<Record<string, unknown>>;
  };
  tier2_vlm?: {
    enabled: boolean;
    provider: string | null;
    model: string | null;
    cells_escalated: number;
    cells_updated: number;
    total_latency_ms: number;
    errors: string[];
  };
  fields: Record<string, unknown>;
  field_sources: Record<string, string>;
  containers: Array<Record<string, unknown>>;
  invariants: Record<string, boolean>;
  all_invariants_passed: boolean;
  confidence_gate: {
    threshold: number;
    non_empty_cells: number;
    high_conf_cells: number;
    escalate_to_vlm_count: number;
  };
  verification: {
    critical_matched: number;
    critical_total: number;
    critical_accuracy: number;
    core_scalar_matched: number;
    core_scalar_total: number;
    core_scalar_accuracy: number;
    container_count_actual: number;
    container_count_expected: number;
    container_fields_matched: number;
    container_fields_total: number;
    missed_critical: Array<{ field: string; expected: unknown; actual: unknown }>;
  };
  critical_files: CriticalFileRef[];
  cell_files: CellFileRef[];
}

export interface CriticalJsonPayload {
  run_id?: string;
  index: number;
  total: number;
  document: string;
  field: string;
  kind: "scalar" | "container";
  matched: boolean;
  expected: unknown;
  actual: unknown;
  source_cell_id: string | null;
  box_px: number[] | null;
  box_xywh: number[] | null;
  ocr_min_conf: number | null;
  ocr_mean_conf: number | null;
  tier1_ocr_text?: string | null;
  tier2_vlm?: Tier2CellResult | null;
  ocr_raw_text: string | null;
  escalate_to_vlm: boolean;
}

export interface CellJsonPayload {
  run_id?: string;
  index: number;
  total: number;
  document: string;
  cell_id: string;
  col: number;
  subrow: number;
  reading_order: number;
  box_px: number[];
  box_xywh: number[];
  mapped_fields: string[];
  escalate_to_vlm: boolean;
  tier1_ocr?: {
    text: string;
    lines: string[];
    word_count: number;
    min_conf: number;
    mean_conf: number;
  };
  tier2_vlm?: Tier2CellResult | null;
  ocr: {
    text: string;
    lines: string[];
    word_count: number;
    min_conf: number;
    mean_conf: number;
  };
}
