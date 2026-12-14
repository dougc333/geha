export type ReviewStatus =
  | 'unreviewed'
  | 'keep_canonical'
  | 'duplicate_skip'
  | 'distinct_revision'
  | 'quarantine'
  | 'needs_redownload'

export interface ReviewDecision {
  status?: ReviewStatus
  canonical_of?: string
  download_source?: string
  note?: string
  updated_at?: string
}

export interface RawFileRecord {
  rel_path: string
  family: string
  file_name: string
  byte_size: number
  sha256: string
  sha256_short: string
  canonical_text_sha256: string
  canonical_text_short: string
  simhash64: string
  fuzzy_algo: string
  fuzzy_tlsh: string
  visual_dhashes: string[]
  page_count: number
  total_chars: number
  word_count: number
  shingle_count: number
  ocr_pages: number[]
  is_fillable_form: boolean
  open_error: string
  download_status: string
  download_url: string
  source_page: string
  last_updated: string
  is_exact_dup_non_canonical: boolean
  exact_dup_group_id: string | null
}

export interface NonPdfArtifact {
  rel_path: string
  family: string
  file_name: string
  byte_size: number
  download_status: string
}

export interface DirectorySummary {
  directory: string
  pdf_count: number
  non_pdf_count: number
  total_pages: number
  total_bytes: number
  unique_sha256: number
  exact_dup_files: number
  ocr_pdfs: number
  ocr_pages: number
  curated_verified: number
  untracked_downloads: number
}

export interface ParetoShare {
  pdf_count: number
  page_share_pct: number
  byte_share_pct: number
  min_pages_cutoff: number
}

export interface ParetoAnalytics {
  n_pdfs: number
  total_pages: number
  total_bytes: number
  median_pages: number
  mean_pages: number
  max_pages: number
  max_doc: string
  shares: Record<string, ParetoShare>
  zipf_slope: number
  zipf_r2: number
  hill_alpha: number | null
  lorenz: { pdf_pct: number; page_pct: number; byte_pct: number }[]
  zipf_points: { rank: number; pages: number; log_rank: number; log_pages: number; rel_path: string }[]
  buckets: { label: string; pdf_count: number; pdf_pct: number; page_count: number; page_pct: number }[]
  families: { family: string; pdf_count: number; page_count: number; ocr_pages: number; exact_dups: number }[]
}

export interface DuplicateCluster {
  cluster_id: string
  tier: string
  hash_key: string
  canonical: string
  members: string[]
  member_count: number
  wasted_bytes: number
  wasted_pages: number
}

export interface ShinglePair {
  pair_id: string
  file_a: string
  file_b: string
  family_a: string
  family_b: string
  pages_a: number
  pages_b: number
  tiers: string[]
  relation: string
  shingle_k: number
  jaccard: number
  containment: number
  shared_shingles: number
  simhash_hamming: number
  fuzzy_similarity: number
  fuzzy_detail: string
  visual_dhash_avg_dist: number | null
  material_diff_warning: boolean
  material_diffs: Record<string, { only_a: string[]; only_b: string[] }>
  sample_shared_shingles: string[]
  sample_only_a: string[]
  sample_only_b: string[]
}

export interface QueuePlan {
  queue: string
  harness: string
  pdf_count: number
  total_pages: number
  work_units: number
  est_cpu_sec: number
  pdfs: { rel_path: string; pages: number; shards?: number; reason?: string; ocr_page_numbers?: number[] }[]
}

export interface IngestionSchedule {
  schema_version: number
  generated_at: string
  params: {
    workers: number
    shard_size: number
    shard_threshold: number
    sec_native_page: number
    sec_ocr_page: number
  }
  makespan: {
    naive_1pdf_per_job_sec: number
    lpt_sharded_dedup_sec: number
    speedup_ratio: number
    skipped_duplicate_pages: number
    ocr_pages_isolated: number
  }
  queues: QueuePlan[]
}

export interface DownloadAudit {
  curated_manifest_count: number
  failed_catalog_downloads: {
    relative_path: string
    url: string
    status: string
    error?: string
    asset_id?: string
  }[]
  non_pdf_artifacts: NonPdfArtifact[]
  status_counts: Record<string, number>
}

export interface RawAnalysisBundle {
  analysis: {
    generated_at: string
    raw_dir: string
    params: {
      shingle_k: number
      min_jaccard: number
      min_containment: number
      tlsh_available: boolean
    }
    summary: {
      total_pdfs: number
      unique_sha256: number
      exact_dup_groups: number
      extra_exact_dup_files: number
      canonical_text_dup_groups: number
      shingle_near_dup_pairs: number
      material_diff_pairs: number
      total_pages: number
      ocr_pdfs: number
      ocr_pages: number
      non_pdf_artifacts: number
      failed_catalog_downloads: number
    }
    pareto: ParetoAnalytics
    directories: DirectorySummary[]
    files: RawFileRecord[]
    non_pdf_files: NonPdfArtifact[]
  }
  duplicate_clusters: DuplicateCluster[]
  shingle_pairs: ShinglePair[]
  download_audit: DownloadAudit
  schedule: IngestionSchedule
  decisions: Record<string, ReviewDecision>
}
