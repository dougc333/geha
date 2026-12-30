import { useCallback, useEffect, useMemo, useState } from 'react'
import { READ_ONLY, apiJson, errorText } from '../http'
import { LABEL_TEXT, card, errorBox, field, labelStyle, okBox, secondary } from '../ui'
import type { Label } from '../ui'
import { useAuth } from '../useAuth'
import { useRoute } from '../useRoute'
import { ApprovalBadge } from './ApprovalBadge'
import { QueueCard } from './QueueCard'
import { RunReview } from './RunReview'

type Step = 'extract' | 'working' | 'failed' | 'mask' | 'review' | 'approved'
type Item = {
  sha256: string
  title: string
  family: string
  label: Label | null
  run: string | null
  started_by: string | null
  approval: 'run' | 'pages' | null
  step: Step
  problem: string
  can_start: boolean
  queued: boolean
  old_chunks: boolean
  removed: boolean
  pages: number
  pages_approved: number
  values_masked: number | null
}
type Overview = { documents: Item[] }

const STAGES = ['PDF', 'Chunked', 'PII masked', 'Approved']
const FILTERS: { id: Step | 'all'; text: string }[] = [
  { id: 'all', text: 'All' },
  { id: 'extract', text: 'Not started' },
  { id: 'working', text: 'In queue' },
  { id: 'failed', text: 'Failed' },
  { id: 'mask', text: 'Needs masking' },
  { id: 'review', text: 'Needs review' },
  { id: 'approved', text: 'Approved' },
]

/** How many stages are done, and any that were skipped along the way. */
function progress(item: Item): boolean[] {
  if (item.removed) return STAGES.map(() => false)
  const approved = item.step === 'approved'
  const chunked = ['mask', 'review'].includes(item.step) || item.approval === 'run'
  return [true, chunked, item.values_masked !== null || item.approval === 'run', approved]
}

function status(item: Item): string {
  if (item.removed) return 'Removed. Its files are kept.'
  if (item.problem) return item.problem
  if (item.step === 'working') return item.queued ? 'Waiting in the queue' : 'Extracting, chunking and masking…'
  if (item.step === 'extract') return 'Not started'
  if (item.step === 'mask') return 'Chunked before masking was added'
  if (item.step === 'review')
    return `${item.pages_approved} of ${item.pages} pages approved · ${item.values_masked} values masked`
  return item.approval === 'pages' ? 'Approved page by page, without a pipeline run' : 'Approved'
}

export function PipelineTab() {
  const { can } = useAuth()
  const [data, setData] = useState<Overview | null>(null)
  const { item: open, go } = useRoute()
  const [show, setShow] = useState<(typeof FILTERS)[number]['id'] | 'removed'>('all')
  const [search, setSearch] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  const load = useCallback(
    () => apiJson<Overview>('/api/pipeline').then(setData).catch((err) => setError(errorText(err))),
    [],
  )
  // Also when a review closes, including with the browser's Back button.
  useEffect(() => { if (!open) void load() }, [load, open])
  const working = data?.documents.some((item) => item.step === 'working') ?? false
  useEffect(() => {
    if (!working) return
    const timer = window.setInterval(() => void load(), 3000)
    return () => window.clearInterval(timer)
  }, [working, load])

  const act = async (path: string, body: unknown, done: string) => {
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      await apiJson(path, { method: 'POST', body })
      setMessage(done)
      await load()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const matches = useCallback((item: Item, id: typeof show) => id === 'all' || (id === 'removed' ? item.removed : item.step === id), [])
  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    return (data?.documents ?? []).filter((item) => matches(item, show) && (!q || `${item.family}/${item.title}`.toLowerCase().includes(q)))
  }, [data, show, search, matches])

  if (open) return <RunReview key={open} id={open} onBack={() => go('pipeline')} />
  if (!data) return <section className={card}>{error ? <p role="alert" className={errorBox}>{error}</p> : 'Loading…'}</section>

  const oldCount = data.documents.filter((item) => item.old_chunks).length
  const removedCount = data.documents.filter((item) => item.removed).length
  return (
    <div className="grid gap-5">
      <QueueCard refresh={data} onChange={() => void load()} />
      <section className={card}>
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Show documents by step">
          {FILTERS.map(({ id, text }) => {
            const count = data.documents.filter((item) => matches(item, id) && (id === 'all' || !item.removed)).length
            return (
              <button
                key={id} type="button" aria-pressed={show === id} onClick={() => setShow(id)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium ${show === id ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}
              >
                {text} {count}
              </button>
            )
          })}
          {removedCount > 0 && (
            <button
              type="button" aria-pressed={show === 'removed'} onClick={() => setShow('removed')}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium ${show === 'removed' ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}
            >
              Removed {removedCount}
            </button>
          )}
          <input type="search" aria-label="Filter by name" className={`${field} ml-auto`} placeholder="Filter by name" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        {oldCount > 0 && can('runs.start') && (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
            <span className="min-w-0 flex-1">{oldCount} {oldCount === 1 ? 'document has' : 'documents have'} chunks made by older code.</span>
            <button type="button" className={secondary} disabled={busy} onClick={() => void act('/api/pipeline/start-older', {}, `Added ${oldCount} to the queue.`)}>Docling chunk all {oldCount}</button>
          </div>
        )}
        {error && <p role="alert" className={errorBox}>{error}</p>}
        {message && <p role="status" className={okBox}>{message}</p>}
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs text-slate-500">
              <tr>
                <th className="py-2 pr-3">Document</th>
                {STAGES.map((stage) => <th key={stage} className="px-2 py-2 text-center">{stage}</th>)}
                <th className="py-2"><span className="sr-only">Next step</span></th>
              </tr>
            </thead>
            <tbody>
              {visible.map((item) => (
                <tr key={item.sha256} className="border-b border-slate-100 align-top">
                  <td className="py-2 pr-3">
                    <span className={`break-all ${item.removed ? 'text-slate-500' : ''}`}>{item.title}</span>{' '}
                    <span className={`rounded px-2 py-0.5 text-xs font-medium ${labelStyle(item.label)}`}>{item.label ? LABEL_TEXT[item.label] : 'Unlabeled'}</span>{' '}
                    {READ_ONLY && !item.removed && <ApprovalBadge approved={item.step === 'approved'} />}
                    <span className={`block text-xs ${item.problem && !item.removed ? 'text-rose-700' : 'text-slate-500'}`}>
                      {item.family} · {status(item)}{item.started_by && ` · started by ${item.started_by}`}
                    </span>
                  </td>
                  {progress(item).map((done, i) => (
                    <td key={STAGES[i]} className="px-2 py-2 text-center">
                      <span aria-label={done ? 'Done' : 'Not done'} className={done ? 'font-bold text-emerald-700' : 'text-slate-300'}>{done ? '✓' : '–'}</span>
                    </td>
                  ))}
                  <td className="py-2 text-right whitespace-nowrap">
                    {!item.removed && item.step === 'mask' && can('runs.start') && (
                      <button type="button" className={secondary} disabled={busy} onClick={() => void act('/api/pipeline/mask', { id: item.run }, `Masked ${item.title}.`)}>Mask PII</button>
                    )}
                    {!item.removed && item.step === 'review' && item.run && (
                      <button type="button" className={secondary} onClick={() => go('pipeline', item.run)}>{can('runs.approve') ? 'Review' : 'View'}</button>
                    )}
                    {item.can_start && can('runs.start') && (
                      <button
                        type="button" className={`${secondary} ml-1`} disabled={busy}
                        onClick={() => void act('/api/pipeline/start', { sha256: item.sha256 }, `Added ${item.title} to the queue.`)}
                      >
                        Docling
                      </button>
                    )}
                    {item.step !== 'working' && can('labels.manage') && (
                      <button
                        type="button" className={`${secondary} ml-1`} disabled={busy} aria-label={`${item.removed ? 'Put back' : 'Remove'} ${item.title}`}
                        onClick={() => void act('/api/pipeline/remove', { sha256: item.sha256, removed: !item.removed }, `${item.removed ? 'Put back' : 'Removed'} ${item.title}.`)}
                      >
                        {item.removed ? 'Put back' : 'Remove'}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
              {visible.length === 0 && <tr><td colSpan={6} className="py-6 text-center text-slate-500">No documents match.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
