import { useMemo, useState } from 'react'
import type { ReviewUpdateInput } from '../rawApi'
import type { RawAnalysisBundle, ReviewStatus } from '../rawTypes'
import { useAuth } from '../useAuth'

interface Props {
  bundle: RawAnalysisBundle
  onSaveReviews: (updates: ReviewUpdateInput[]) => Promise<void>
}

const STATUS_BADGE: Record<string, string> = {
  curated_verified: 'bg-emerald-100 text-emerald-800',
  curated_hash_drift: 'bg-rose-100 text-rose-800',
  download_run_verified: 'bg-sky-100 text-sky-800',
  duplicate_download: 'bg-amber-100 text-amber-900',
  untracked_download: 'bg-slate-100 text-slate-700',
}

const REVIEW_OPTIONS: { value: ReviewStatus; label: string }[] = [
  { value: 'unreviewed', label: 'Unreviewed' },
  { value: 'keep_canonical', label: 'Keep Canonical' },
  { value: 'duplicate_skip', label: 'Duplicate — Skip Ingest' },
  { value: 'distinct_revision', label: 'Distinct Revision' },
  { value: 'quarantine', label: 'Quarantine' },
  { value: 'needs_redownload', label: 'Needs Re-Download' },
]

export function DirectoryReviewTab({ bundle, onSaveReviews }: Props) {
  const { directories, files, non_pdf_files } = bundle.analysis
  const { download_audit, decisions } = bundle

  const [selectedDir, setSelectedDir] = useState<string>('ALL')
  const [filterMode, setFilterMode] = useState<string>('all')
  const [search, setSearch] = useState('')
  const [selectedRels, setSelectedRels] = useState<Set<string>>(new Set())
  const [editingRel, setEditingRel] = useState<string | null>(null)
  const [draftSource, setDraftSource] = useState('')
  const [draftNote, setDraftNote] = useState('')
  const [saving, setSaving] = useState(false)
  const locked = !useAuth().can('review.write') || saving

  const visibleFiles = useMemo(() => {
    const q = search.trim().toLowerCase()
    return files.filter((f) => {
      if (selectedDir !== 'ALL' && f.family !== selectedDir) return false
      const decStatus = decisions[f.rel_path]?.status ?? 'unreviewed'
      if (filterMode === 'exact_dups' && !f.exact_dup_group_id) return false
      if (filterMode === 'untracked' && f.download_status !== 'untracked_download' && f.download_status !== 'duplicate_download') return false
      if (filterMode === 'curated' && f.download_status !== 'curated_verified') return false
      if (filterMode === 'ocr' && f.ocr_pages.length === 0) return false
      if (filterMode === 'reviewed' && decStatus === 'unreviewed') return false
      if (q && !f.rel_path.toLowerCase().includes(q) && !f.sha256.includes(q)) return false
      return true
    })
  }, [files, selectedDir, filterMode, search, decisions])

  const toggleSelect = (rel: string) => {
    setSelectedRels((prev) => {
      const next = new Set(prev)
      if (next.has(rel)) next.delete(rel)
      else next.add(rel)
      return next
    })
  }

  const applyBulk = async (status: ReviewStatus) => {
    if (selectedRels.size === 0) return
    setSaving(true)
    try {
      await onSaveReviews(Array.from(selectedRels).map((rel_path) => ({ rel_path, status })))
      setSelectedRels(new Set())
    } finally {
      setSaving(false)
    }
  }

  const openEditor = (rel: string, defaultUrl: string) => {
    setEditingRel(rel)
    setDraftSource(decisions[rel]?.download_source ?? defaultUrl)
    setDraftNote(decisions[rel]?.note ?? '')
  }

  const saveEditor = async () => {
    if (!editingRel) return
    setSaving(true)
    try {
      await onSaveReviews([{ rel_path: editingRel, download_source: draftSource, note: draftNote }])
      setEditingRel(null)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
      {/* Left Directory Tree */}
      <aside className="rounded-xl border border-slate-200 bg-white p-3">
        <div className="mb-2 text-xs font-bold uppercase tracking-wide text-slate-500">
          crawl_dir/raw/ Directories ({directories.length})
        </div>
        <div className="grid gap-1">
          <button
            type="button"
            onClick={() => setSelectedDir('ALL')}
            className={`flex items-center justify-between rounded-lg px-2.5 py-2 text-left text-xs font-medium ${
              selectedDir === 'ALL' ? 'bg-sky-600 text-white' : 'hover:bg-slate-100 text-slate-700'
            }`}
          >
            <span>All raw/ directories</span>
            <span className="font-mono">{files.length}</span>
          </button>
          {directories.map((d) => (
            <button
              key={d.directory}
              type="button"
              onClick={() => setSelectedDir(d.directory)}
              className={`grid gap-0.5 rounded-lg px-2.5 py-2 text-left text-xs ${
                selectedDir === d.directory ? 'bg-sky-600 text-white' : 'hover:bg-slate-100 text-slate-700'
              }`}
            >
              <div className="flex items-center justify-between font-semibold">
                <span className="truncate">{d.directory}/</span>
                <span className="font-mono">{d.pdf_count}</span>
              </div>
              <div
                className={`flex flex-wrap gap-1.5 font-mono text-[10.5px] ${
                  selectedDir === d.directory ? 'text-sky-100' : 'text-slate-500'
                }`}
              >
                <span>{d.total_pages}p</span>
                {d.exact_dup_files > 0 && <span className="text-amber-500">· {d.exact_dup_files} dup</span>}
                {d.ocr_pages > 0 && <span>· {d.ocr_pages} ocr</span>}
                {d.non_pdf_count > 0 && <span>· {d.non_pdf_count} non-pdf</span>}
              </div>
            </button>
          ))}
        </div>
      </aside>

      {/* Main File & Download Triage Area */}
      <div className="grid content-start gap-4">
        {/* Alerts for failed downloads & non-PDF artifacts */}
        {(download_audit.failed_catalog_downloads.length > 0 || non_pdf_files.length > 0) && (
          <div className="grid gap-2 sm:grid-cols-2">
            {download_audit.failed_catalog_downloads.length > 0 && (
              <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-900">
                <div className="font-bold">
                  Failed Catalog Downloads ({download_audit.failed_catalog_downloads.length})
                </div>
                {download_audit.failed_catalog_downloads.map((item) => (
                  <div key={item.relative_path} className="mt-1 font-mono text-[11px]">
                    {item.relative_path} — {item.error}
                  </div>
                ))}
              </div>
            )}
            {non_pdf_files.length > 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                <div className="font-bold">Non-PDF Artifacts in raw/ ({non_pdf_files.length})</div>
                <div className="mt-1 font-mono text-[11px]">
                  {non_pdf_files.slice(0, 4).map((n) => n.rel_path).join(', ')}
                  {non_pdf_files.length > 4 ? ` (+${non_pdf_files.length - 4} more)` : ''}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Filter & Bulk Action Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white p-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {[
              ['all', 'All'],
              ['exact_dups', 'Exact Dups'],
              ['untracked', 'Untracked / Dup Downloads'],
              ['curated', 'Curated Verified'],
              ['ocr', 'Has OCR Pages'],
              ['reviewed', 'Marked'],
            ].map(([id, lbl]) => (
              <button
                key={id}
                type="button"
                onClick={() => setFilterMode(id)}
                className={`rounded-lg px-2.5 py-1 text-xs font-medium ${
                  filterMode === id ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter path or SHA-256…"
            className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs"
          />
        </div>

        {/* Bulk Marking Bar */}
        {selectedRels.size > 0 && (
          <div className="flex flex-wrap items-center gap-2 rounded-xl border border-sky-200 bg-sky-50 px-3 py-2 text-xs">
            <span className="font-semibold text-sky-900">{selectedRels.size} selected:</span>
            <button
              type="button"
              disabled={locked}
              onClick={() => applyBulk('keep_canonical')}
              className="rounded bg-emerald-600 px-2.5 py-1 font-semibold text-white"
            >
              Mark Keep Canonical
            </button>
            <button
              type="button"
              disabled={locked}
              onClick={() => applyBulk('duplicate_skip')}
              className="rounded bg-amber-600 px-2.5 py-1 font-semibold text-white"
            >
              Mark Duplicate — Skip
            </button>
            <button
              type="button"
              disabled={locked}
              onClick={() => applyBulk('needs_redownload')}
              className="rounded bg-rose-600 px-2.5 py-1 font-semibold text-white"
            >
              Flag Needs Re-Download
            </button>
            <button
              type="button"
              onClick={() => setSelectedRels(new Set())}
              className="ml-auto text-slate-600 underline"
            >
              Clear
            </button>
          </div>
        )}

        {/* Directory File Table */}
        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
              <tr>
                <th className="w-8 px-3 py-2" />
                <th className="px-3 py-2">File Path &amp; Download Origin</th>
                <th className="px-3 py-2">SHA-256</th>
                <th className="px-3 py-2 text-right">Pages</th>
                <th className="px-3 py-2">Download Status</th>
                <th className="px-3 py-2">Review Decision</th>
                <th className="px-3 py-2">Tag</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {visibleFiles.map((f) => {
                const dec = decisions[f.rel_path]
                const curStatus: ReviewStatus = dec?.status ?? 'unreviewed'
                return (
                  <tr key={f.rel_path} className="hover:bg-slate-50">
                    <td className="px-3 py-2">
                      <input
                        type="checkbox"
                        checked={selectedRels.has(f.rel_path)}
                        onChange={() => toggleSelect(f.rel_path)}
                      />
                    </td>
                    <td className="max-w-xs px-3 py-2">
                      <div className="truncate font-mono text-[11.5px] font-medium text-slate-800" title={f.rel_path}>
                        {f.rel_path}
                      </div>
                      {(dec?.download_source || f.download_url) && (
                        <div className="truncate text-[10.5px] text-slate-500">
                          {dec?.download_source || f.download_url}
                        </div>
                      )}
                      {dec?.note && <div className="text-[10.5px] text-indigo-700">Note: {dec.note}</div>}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-slate-600">
                      <div>{f.sha256_short}</div>
                      {f.exact_dup_group_id && (
                        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-bold text-amber-800">
                          {f.exact_dup_group_id}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-right font-mono">
                      <div>{f.page_count}</div>
                      {f.ocr_pages.length > 0 && (
                        <div className="text-[10px] text-rose-600">{f.ocr_pages.length} OCR</div>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`inline-block rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${
                          STATUS_BADGE[f.download_status] ?? 'bg-slate-100 text-slate-700'
                        }`}
                      >
                        {f.download_status}
                      </span>
                    </td>
                    <td className="px-3 py-2">
                      <select
                        value={curStatus}
                        disabled={locked}
                        onChange={(e) =>
                          void onSaveReviews([{ rel_path: f.rel_path, status: e.target.value as ReviewStatus }])
                        }
                        className="rounded border border-slate-300 bg-white px-1.5 py-1 text-[11px]"
                      >
                        {REVIEW_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>
                            {opt.label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="px-3 py-2">
                      <button
                        type="button"
                        onClick={() => openEditor(f.rel_path, f.download_url)}
                        className="text-[11px] font-medium text-sky-700 hover:underline"
                      >
                        Edit URL/Note
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {visibleFiles.length === 0 && (
            <div className="p-6 text-center text-xs text-slate-500">No files match the current directory filter.</div>
          )}
        </div>

        {/* Inline URL / Note modal */}
        {editingRel && (
          <div className="rounded-xl border border-sky-300 bg-sky-50/70 p-4 text-xs">
            <div className="font-bold text-slate-900">Tag Download Source &amp; Note — {editingRel}</div>
            <div className="mt-2 grid gap-2">
              <input
                type="text"
                value={draftSource}
                onChange={(e) => setDraftSource(e.target.value)}
                placeholder="Download source URL or origin (e.g. https://www.geha.com/...)"
                className="rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs"
              />
              <input
                type="text"
                value={draftNote}
                onChange={(e) => setDraftNote(e.target.value)}
                placeholder="Review note (e.g. 'Duplicate of 20261231 version; skip ingest')"
                className="rounded border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
              />
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={locked}
                  onClick={saveEditor}
                  className="rounded bg-sky-600 px-3 py-1 font-semibold text-white"
                >
                  Save Tag
                </button>
                <button
                  type="button"
                  onClick={() => setEditingRel(null)}
                  className="rounded border border-slate-300 bg-white px-3 py-1 text-slate-700"
                >
                  Cancel
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
