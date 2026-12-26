import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError, apiJson, errorText } from '../http'
import { LABEL_TEXT, card, errorBox, field, labelStyle, okBox, secondary } from '../ui'
import type { Label } from '../ui'

type Doc = {
  sha256: string
  title: string
  family: string
  source_url: string
  label: Label | null
  labeled_by: string | null
  runs: number
  approved: number
  scanned: number
  scan_pending: number
  findings: Record<string, number>
}

export function LabelsTab() {
  const [docs, setDocs] = useState<Doc[]>([])
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [show, setShow] = useState<'unlabeled' | 'all' | Label>('unlabeled')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setDocs(await apiJson<Doc[]>('/api/documents'))
    } catch (err) {
      setError(errorText(err))
    }
  }, [])
  useEffect(() => void load(), [load])

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    return docs.filter(
      (d) =>
        (show === 'all' || (show === 'unlabeled' ? !d.label : d.label === show)) &&
        (!q || `${d.family}/${d.title} ${d.source_url}`.toLowerCase().includes(q)),
    )
  }, [docs, show, search])
  // Only rows on screen count, so a filter can't hide something that is about to be labeled.
  const chosen = visible.filter((d) => picked.has(d.sha256))

  const setLabel = async (label: Label, confirmPersonal = false) => {
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      const result = await apiJson<{ changed: number }>('/api/documents/labels', {
        method: 'PATCH',
        body: { sha256: chosen.map((d) => d.sha256), label, confirm_personal: confirmPersonal },
      })
      setMessage(`${result.changed} labeled ${LABEL_TEXT[label]}.`)
      setPicked(new Set())
      await load()
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && window.confirm(`${err.message}\n\nLabel them public anyway?`)) {
        await setLabel(label, true)
      } else setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const refresh = async () => {
    setBusy(true)
    setError(null)
    try {
      const counts = await apiJson<Record<string, number>>('/api/sync', { method: 'POST' })
      setMessage(`Loaded ${counts.documents} documents, ${counts.runs} runs and ${counts.approved_documents} approved documents.`)
      await load()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const allPicked = visible.length > 0 && chosen.length === visible.length
  return (
    <section className={card}>
      <p className="text-sm text-slate-600">
        {docs.filter((d) => !d.label).length} of {docs.length} documents are unlabeled. Unlabeled documents are treated as containing PII:
        viewers can't see them, and their text is masked for everyone else.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label="Show" className={field} value={show} onChange={(e) => setShow(e.target.value as typeof show)}>
          <option value="unlabeled">Unlabeled</option>
          <option value="public">Public</option>
          <option value="internal">Internal</option>
          <option value="contains_pii">Contains PII</option>
          <option value="all">All</option>
        </select>
        <input type="search" aria-label="Filter" className={field} placeholder="Filter by name or address" value={search} onChange={(e) => setSearch(e.target.value)} />
        <button type="button" className={secondary} disabled={busy} onClick={() => void refresh()}>{busy ? 'Working…' : 'Reload from disk'}</button>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span>Label {chosen.length} selected as:</span>
        {(Object.keys(LABEL_TEXT) as Label[]).map((label) => (
          <button key={label} type="button" className={secondary} disabled={busy || chosen.length === 0} onClick={() => void setLabel(label)}>
            {LABEL_TEXT[label]}
          </button>
        ))}
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {message && <p role="status" className={okBox}>{message}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-left text-sm">
          <thead className="border-b border-slate-200 text-xs text-slate-500">
            <tr>
              <th className="w-8 py-2">
                <input
                  type="checkbox" aria-label="Select all shown" checked={allPicked}
                  onChange={() => setPicked(allPicked ? new Set() : new Set(visible.map((d) => d.sha256)))}
                />
              </th>
              <th className="py-2 pr-3">Document</th>
              <th className="py-2 pr-3">Label</th>
              <th className="py-2 pr-3">Scan found</th>
              <th className="py-2">Downloaded from</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((d) => (
              <tr key={d.sha256} className="border-b border-slate-100 align-top">
                <td className="py-2">
                  <input
                    type="checkbox" aria-label={`Select ${d.title}`} checked={picked.has(d.sha256)}
                    onChange={() => {
                      const next = new Set(picked)
                      if (!next.delete(d.sha256)) next.add(d.sha256)
                      setPicked(next)
                    }}
                  />
                </td>
                <td className="py-2 pr-3 break-all">
                  {d.title}
                  <span className="block text-xs text-slate-500">{d.family} · {d.runs} runs{d.approved > 0 && ' · approved'}</span>
                </td>
                <td className="py-2 pr-3 whitespace-nowrap">
                  <span className={`rounded px-2 py-0.5 text-xs font-medium ${labelStyle(d.label)}`}>{d.label ? LABEL_TEXT[d.label] : 'Unlabeled'}</span>
                  {d.labeled_by && <span className="block text-xs text-slate-500">by {d.labeled_by}</span>}
                </td>
                <td className="py-2 pr-3 text-xs">
                  {d.scan_pending ? 'Waiting for the scan. Refresh in a moment' : !d.scanned ? 'Can\'t scan: no text in the PDF' : Object.entries(d.findings).map(([kind, n]) => `${n} ${kind.replaceAll('_', ' ')}`).join(', ') || 'Nothing'}
                </td>
                <td className="py-2 text-xs break-all text-slate-600">{d.source_url || 'Unknown'}</td>
              </tr>
            ))}
            {visible.length === 0 && <tr><td colSpan={5} className="py-6 text-center text-slate-500">No documents match.</td></tr>}
          </tbody>
        </table>
      </div>
    </section>
  )
}
