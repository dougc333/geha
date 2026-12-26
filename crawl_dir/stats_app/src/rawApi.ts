import { api, apiJson } from './http'
import type { IngestionSchedule, RawAnalysisBundle, ReviewDecision, ReviewStatus } from './rawTypes'

export async function fetchRawAnalysis(): Promise<RawAnalysisBundle | null> {
  const res = await api('/api/raw-analysis')
  if (res.status === 204) return null
  return res.json() as Promise<RawAnalysisBundle>
}

export function scanRawAnalysis(params: {
  shingle_k: number
  min_jaccard: number
  min_containment: number
}): Promise<RawAnalysisBundle> {
  return apiJson<RawAnalysisBundle>('/api/raw-analysis/scan', { method: 'POST', body: params })
}

export function recomputeSchedule(params: {
  workers: number
  shard_size: number
  shard_threshold: number
  sec_native_page: number
  sec_ocr_page: number
}): Promise<IngestionSchedule> {
  return apiJson<IngestionSchedule>('/api/raw-analysis/schedule', { method: 'POST', body: params })
}

export interface ReviewUpdateInput {
  rel_path: string
  status?: ReviewStatus
  canonical_of?: string
  download_source?: string
  note?: string
}

export function saveReviewUpdates(
  updates: ReviewUpdateInput[],
): Promise<{ decisions: Record<string, ReviewDecision>; schedule: IngestionSchedule | null }> {
  return apiJson<{ decisions: Record<string, ReviewDecision>; schedule: IngestionSchedule | null }>('/api/raw-analysis/review', { method: 'PATCH', body: { updates } })
}

export function fetchJsonArtifact(name: string): Promise<unknown> {
  return apiJson<unknown>(`/api/raw-analysis/json/${encodeURIComponent(name)}`)
}
