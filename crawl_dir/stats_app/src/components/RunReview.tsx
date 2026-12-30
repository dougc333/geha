import { useCallback, useEffect, useState } from 'react'
import { READ_ONLY, apiJson, errorText, fileUrl } from '../http'
import { LABEL_TEXT, card, errorBox, okBox, primary, secondary } from '../ui'
import type { Label } from '../ui'
import { ApprovalBadge } from './ApprovalBadge'

type Run = {
  id: string
  title: string
  label: Label | null
  cannot_approve: string
  sees_original: boolean
  pages: { page: number; approved_by: string | null }[]
  blockers: string[]
}
type Page = { text: string; values_removed: number; html: string | null }

/** The source page beside its extracted text. Every page is approved on its own, then the document. */
export function RunReview({ id, onBack }: { id: string; onBack: () => void }) {
  const [run, setRun] = useState<Run | null>(null)
  const [at, setAt] = useState(0)
  const [page, setPage] = useState<Page | null>(null)
  const [busy, setBusy] = useState(READ_ONLY)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState(false)
  const query = `id=${encodeURIComponent(id)}`

  const loadRun = useCallback(async () => {
    const next = await apiJson<Run>(`/api/pipeline/run?${query}`)
    setRun(next)
    return next
  }, [query])
  useEffect(() => {
    loadRun()
      .then((next) => setAt(Math.max(0, next.pages.findIndex((p) => !p.approved_by))))
      .catch((err) => setError(errorText(err)))
  }, [loadRun])

  const current = run?.pages[at]
  const number = current?.page
  useEffect(() => {
    if (number === undefined) return
    let stale = false
    apiJson<Page>(`/api/pipeline/page?${query}&page=${number}`)
      .then((next) => { if (!stale) setPage(next) })
      .catch((err) => { if (!stale) setError(errorText(err)) })
    return () => { stale = true }
  }, [query, number])

  const go = (index: number) => {
    setPage(null)
    setAt(index)
  }
  const send = async (work: () => Promise<void>) => {
    setBusy(true)
    setError(null)
    try {
      await work()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }
  const approvePage = () =>
    send(async () => {
      await apiJson('/api/pipeline/review', { method: 'POST', body: { id, page: number } })
      const next = await loadRun()
      const waiting = next.pages.findIndex((p) => !p.approved_by)
      if (waiting >= 0) go(waiting)
    })
  const approveDocument = () =>
    send(async () => {
      await apiJson('/api/pipeline/approve', { method: 'POST', body: { id } })
      setDone(true)
    })

  if (!run || !current)
    return (
      <section className={card}>
        <button type="button" className={`${secondary} justify-self-start`} onClick={onBack}>← All documents</button>
        {error ? <p role="alert" className={errorBox}>{error}</p> : <p className="text-sm text-slate-600">{run ? 'This run has no pages.' : 'Loading…'}</p>}
      </section>
    )
  const approved = run.pages.filter((p) => p.approved_by).length
  const allApproved = approved === run.pages.length

  return (
    <section className={card}>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={secondary} onClick={onBack}>← All documents</button>
        <h2 className="min-w-0 flex-1 font-bold break-words">{run.title}</h2>
        <span className="text-sm text-slate-600">{run.label ? LABEL_TEXT[run.label] : 'Unlabeled'} · {approved} of {run.pages.length} pages approved</span>
      </div>
      {READ_ONLY && (
        <p className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
          <ApprovalBadge what="Document" approved={false} /> Approving is turned off on this website.
        </p>
      )}
      {run.cannot_approve && <p className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{run.cannot_approve}</p>}
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {done && <p role="status" className={okBox}>Approved and copied to reviewed/. Rebuild the index to include it.</p>}
      {!done && allApproved && run.blockers.length > 0 && <p role="alert" className={errorBox}>Can't be approved: {run.blockers.join('; ')}</p>}

      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={secondary} disabled={at === 0} onClick={() => go(at - 1)}>Previous</button>
        <span className="text-sm">Page {number} of {run.pages.length}</span>
        <button type="button" className={secondary} disabled={at === run.pages.length - 1} onClick={() => go(at + 1)}>Next</button>
        {current.approved_by && <span className="text-sm text-emerald-800">✓ Approved by {current.approved_by}</span>}
        {!run.cannot_approve && !done && (
          <span className="ml-auto flex gap-2">
            {!current.approved_by && <button type="button" className={allApproved ? secondary : primary} disabled={busy || !page} onClick={() => void approvePage()}>Approve page {number}</button>}
            {(allApproved || READ_ONLY) && <button type="button" className={primary} disabled={busy || run.blockers.length > 0} onClick={() => void approveDocument()}>Approve document</button>}
          </span>
        )}
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <figure className="min-w-0">
          <figcaption className="mb-1 text-xs font-semibold text-slate-500">Source page</figcaption>
          {run.sees_original ? (
            <img key={number} src={fileUrl(`/api/pipeline/image?${query}&page=${number}`)} alt={`Source page ${number}`} className="w-full rounded-lg border border-slate-200" />
          ) : (
            <p className="rounded-lg bg-slate-100 p-6 text-sm text-slate-600">Hidden: a page image can't be masked, and this document isn't public.</p>
          )}
        </figure>
        <div className="min-w-0">
          <h3 className="mb-1 text-xs font-semibold text-slate-500">
            Extracted {page?.html ? 'page' : 'text'}{page && page.values_removed > 0 && ` · ${page.values_removed} values masked`}
          </h3>
          {page?.html && <iframe title={`Extracted page ${number}`} sandbox="" srcDoc={page.html} className="mb-3 h-[70vh] w-full rounded-lg border border-slate-200 bg-white" />}
          {page && <pre className="rounded-lg border border-slate-200 p-3 font-sans text-sm leading-relaxed whitespace-pre-wrap">{page.text || 'No text was extracted from this page.'}</pre>}
        </div>
      </div>
    </section>
  )
}
