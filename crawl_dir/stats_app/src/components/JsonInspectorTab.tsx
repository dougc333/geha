import { useEffect, useMemo, useState } from 'react'
import { fetchJsonArtifact } from '../rawApi'

const ARTIFACTS = [
  { id: 'duplicate_clusters', label: 'duplicate_clusters.json (Exact & Text Hashes)' },
  { id: 'shingle_pairs', label: 'shingle_pairs.json (MinHash / Jaccard / Containment)' },
  { id: 'ingestion_schedule', label: 'ingestion_schedule.json (6-Queue LPT Plan)' },
  { id: 'review_decisions', label: 'review_decisions.json (Your Markings & Tags)' },
  { id: 'download_audit', label: 'download_audit.json (Provenance & 404s)' },
  { id: 'corpus_analysis', label: 'corpus_analysis.json (Full Pareto + File Hashes)' },
  { id: 'documents_manifest', label: 'src/documents.json (54 Curated Manifest)' },
  { id: 'download_run', label: 'download_run.json (Atomic Download Audit)' },
  { id: 'download_catalog_run', label: 'download_catalog_run.json (141-Asset Catalog)' },
]

export function JsonInspectorTab() {
  const [selected, setSelected] = useState(ARTIFACTS[0].id)
  const [data, setData] = useState<unknown>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    fetchJsonArtifact(selected)
      .then((res) => active && setData(res))
      .catch((err) => active && setError(String(err)))
      .finally(() => active && setLoading(false))
    return () => {
      active = false
    }
  }, [selected])

  const formatted = useMemo(() => (data == null ? '' : JSON.stringify(data, null, 2)), [data])

  const displayed = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return formatted.slice(0, 120000)
    const lines = formatted.split('\n')
    const matched: string[] = []
    for (let i = 0; i < lines.length; i++) {
      if (lines[i].toLowerCase().includes(q)) {
        const start = Math.max(0, i - 1)
        const end = Math.min(lines.length, i + 3)
        matched.push(`--- line ${i + 1} ---`)
        matched.push(...lines.slice(start, end))
        if (matched.length > 500) break
      }
    }
    return matched.length ? matched.join('\n') : '(No matching JSON lines)'
  }, [formatted, query])

  const handleCopy = async () => {
    await navigator.clipboard.writeText(formatted)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const handleDownload = () => {
    const blob = new Blob([formatted], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${selected}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <section className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={selected}
            onChange={(e) => setSelected(e.target.value)}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs"
          >
            {ARTIFACTS.map((a) => (
              <option key={a.id} value={a.id}>
                {a.label}
              </option>
            ))}
          </select>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search keys, hashes, URLs…"
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
          />
        </div>
        <div className="flex items-center gap-2 text-xs">
          <button
            type="button"
            onClick={() => void handleCopy()}
            className="rounded-lg border border-slate-300 px-3 py-1.5 font-medium hover:bg-slate-50"
          >
            {copied ? 'Copied!' : 'Copy JSON'}
          </button>
          <button
            type="button"
            onClick={handleDownload}
            className="rounded-lg bg-slate-900 px-3 py-1.5 font-semibold text-white hover:bg-slate-800"
          >
            Download .json
          </button>
        </div>
      </div>

      {error && <div className="rounded-lg bg-rose-50 p-3 text-xs text-rose-800">{error}</div>}
      {loading ? (
        <div className="p-6 text-center text-xs text-slate-500">Loading JSON artifact…</div>
      ) : (
        <pre className="max-h-[620px] overflow-auto rounded-lg bg-slate-950 p-4 font-mono text-[11.5px] leading-relaxed text-slate-100">
          {displayed}
        </pre>
      )}
    </section>
  )
}
