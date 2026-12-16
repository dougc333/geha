import type { IngestionSchedule, RawAnalysisBundle, ReviewDecision, ReviewStatus } from './rawTypes'

async function parseJson<T>(res: Response): Promise<T> {
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`)
  return res.json() as Promise<T>
}

export async function fetchRawAnalysis(): Promise<RawAnalysisBundle | null> {
  const res = await fetch('/api/raw-analysis')
  if (res.status === 204) return null
  return parseJson<RawAnalysisBundle>(res)
}

export function scanRawAnalysis(params: {
  shingle_k: number
  min_jaccard: number
  min_containment: number
}): Promise<RawAnalysisBundle> {
  return fetch('/api/raw-analysis/scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  }).then((r) => parseJson<RawAnalysisBundle>(r))
}

export function recomputeSchedule(params: {
  workers: number
  shard_size: number
  shard_threshold: number
  sec_native_page: number
  sec_ocr_page: number
}): Promise<IngestionSchedule> {
  return fetch('/api/raw-analysis/schedule', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  }).then((r) => parseJson<IngestionSchedule>(r))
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
  return fetch('/api/raw-analysis/review', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates }),
  }).then((r) => parseJson<{ decisions: Record<string, ReviewDecision>; schedule: IngestionSchedule | null }>(r))
}

export function fetchJsonArtifact(name: string): Promise<unknown> {
  return fetch(`/api/raw-analysis/json/${encodeURIComponent(name)}`).then((r) => parseJson<unknown>(r))
}
