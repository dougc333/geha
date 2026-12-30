import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode, RefObject } from 'react'
import { READ_ONLY, apiJson, errorText, fileUrl } from '../http'
import { card, errorBox, field, primary, secondary } from '../ui'
import { useRoute } from '../useRoute'
import { ApprovalBadge } from './ApprovalBadge'

type Verdict = 'good' | 'problem' | null
type Doc = { id: string; title: string; family: string; chunks: number; reviewed: number; problems: number }
type Chunk = {
  id: string; pages: number[]; section: string; text: string; words: number; contents: boolean
  verdict: Verdict; note: string; reviewer: string | null
}
type Run = { id: string; title: string; chunks: Chunk[]; page_sizes: [number, number][]; sees_original: boolean; can_review: boolean; document_approved?: boolean; made: { created_at: string | null; current: boolean; file: string } }
type Side = 'pdf' | 'chunks'

const span = (pages: number[]) => (pages.length > 1 ? `Pages ${pages[0]}–${pages[pages.length - 1]}` : `Page ${pages[0] ?? '?'}`)

export function ChunkReviewTab() {
  const { item, go } = useRoute()
  const [docs, setDocs] = useState<Doc[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const reload = useCallback(() => apiJson<Doc[]>('/api/chunk-review').then(setDocs).catch((err) => setError(errorText(err))), [])
  useEffect(() => void reload(), [reload])
  if (error) return <p role="alert" className={errorBox}>{error}</p>
  if (!docs) return <section className={card}>Loading…</section>
  if (docs.length === 0) return <section className={card}>No document has been chunked yet.</section>
  const id = item ?? docs[0].id
  const families = [...new Set(docs.map((doc) => doc.family))]
  return (
    <section className={card}>
      <select aria-label="Document" className={field} value={id} onChange={(event) => go('chunks', event.target.value)}>
        {families.map((family) => (
          <optgroup key={family} label={family}>
            {docs.filter((doc) => doc.family === family).map((doc) => (
              <option key={doc.id} value={doc.id}>
                {doc.title} ({doc.reviewed} of {doc.chunks} reviewed{doc.problems > 0 && `, ${doc.problems} problems`})
              </option>
            ))}
          </optgroup>
        ))}
        {!docs.some((doc) => doc.id === id) && <option value={id}>{id}</option>}
      </select>
      <RunChunks key={id} id={id} onSaved={reload} />
    </section>
  )
}

function RunChunks({ id, onSaved }: { id: string; onSaved: () => Promise<void> }) {
  const [run, setRun] = useState<Run | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(READ_ONLY)
  const [page, setPage] = useState(1)
  const pdf = useRef<HTMLDivElement>(null)
  const chunks = useRef<HTMLDivElement>(null)
  // Only the panel the person is using moves the other one, so they don't push each other.
  const active = useRef<Side | null>(null)

  useEffect(() => {
    let stale = false
    apiJson<Run>(`/api/chunk-review/run?id=${encodeURIComponent(id)}`)
      .then((next) => { if (!stale) setRun(next) })
      .catch((err) => { if (!stale) setError(errorText(err)) })
    return () => { stale = true }
  }, [id])

  const byPage = useMemo(() => {
    const groups = new Map<number, Chunk[]>()
    for (const chunk of run?.chunks ?? []) {
      const first = chunk.pages[0] ?? 1
      groups.set(first, [...(groups.get(first) ?? []), chunk])
    }
    return groups
  }, [run])

  const follow = useCallback((side: Side) => {
    const [from, to] = side === 'pdf' ? [pdf.current, chunks.current] : [chunks.current, pdf.current]
    if (active.current !== side || !from || !to) return
    const pages = [...from.querySelectorAll<HTMLElement>('[data-page]')]
    const top = pages.findLast((element) => element.offsetTop <= from.scrollTop + 1) ?? pages[0]
    if (!top) return
    const number = Number(top.dataset.page)
    const other = to.querySelector<HTMLElement>(`[data-page="${number}"]`)
    const part = Math.max(0, (from.scrollTop - top.offsetTop) / top.offsetHeight)
    if (other) to.scrollTop = other.offsetTop + part * other.offsetHeight
    setPage(number)
  }, [])

  const goTo = (number: number) => {
    active.current = null
    for (const panel of [pdf.current, chunks.current]) {
      const target = panel?.querySelector<HTMLElement>(`[data-page="${number}"]`)
      if (panel && target) panel.scrollTop = target.offsetTop
    }
    setPage(number)
  }

  const save = async (picked: Chunk[], verdict: Verdict, note = '') => {
    setBusy(true)
    setError(null)
    try {
      const ids = picked.map((chunk) => chunk.id)
      const saved = await apiJson<{ reviewer: string; note: string }>('/api/chunk-review', { method: 'POST', body: { id, chunk_ids: ids, verdict, note } })
      setRun((current) => current && {
        ...current,
        chunks: current.chunks.map((chunk) => (ids.includes(chunk.id) ? { ...chunk, verdict, note: saved.note, reviewer: verdict && saved.reviewer } : chunk)),
      })
      void onSaved()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  if (!run) return error ? <p role="alert" className={errorBox}>{error}</p> : <p className="text-sm text-slate-600">Loading…</p>
  const total = run.page_sizes.length
  const todo = run.chunks.filter((chunk) => !chunk.verdict)
  const next = todo.find((chunk) => (chunk.pages[0] ?? 1) > page) ?? todo[0]
  const problems = run.chunks.filter((chunk) => chunk.verdict === 'problem')
  const open = (byPage.get(page) ?? []).filter((chunk) => !chunk.verdict)
  return (
    <>
      <p className="text-sm break-all text-slate-600">
        <strong className="font-semibold text-slate-900">Run {id.split('/').at(-1)}</strong>
        {run.made.created_at && `, made ${new Date(run.made.created_at).toLocaleString()}`}. <span className="text-xs">{run.made.file}</span>
      </p>
      {READ_ONLY && (
        <p className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
          <ApprovalBadge what="Document" approved={run.document_approved ?? false} />
          <ApprovalBadge what="These chunks" approved={run.chunks.length > 0 && run.chunks.every((chunk) => chunk.verdict === 'good')} />
          Approving is turned off on this website.
        </p>
      )}
      {!run.made.current && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          Older code made these chunks. It can split sections at page breaks and renumber lists.{!READ_ONLY && ' Press Docling chunk in the Pipeline tab to replace them.'}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <button type="button" className={secondary} disabled={page <= 1} onClick={() => goTo(page - 1)}>Previous</button>
        <label className="flex items-center gap-1.5">
          Page
          <input
            type="number" min={1} max={total} className={`${field} w-20`} value={page}
            onChange={(event) => { const number = event.target.valueAsNumber; if (number >= 1 && number <= total) goTo(number) }}
          />
          of {total}
        </label>
        <button type="button" className={secondary} disabled={page >= total} onClick={() => goTo(page + 1)}>Next</button>
        {next && <button type="button" className={secondary} onClick={() => goTo(next.pages[0] ?? 1)}>Next page to review</button>}
        {problems.length > 0 && (
          <button type="button" className={secondary} onClick={() => goTo((problems.find((chunk) => chunk.pages[0] > page) ?? problems[0]).pages[0])}>Next problem</button>
        )}
        <span className="text-slate-600">
          {run.chunks.length - todo.length} of {run.chunks.length} chunks reviewed, {problems.length} {problems.length === 1 ? 'problem' : 'problems'}
        </span>
        {run.can_review && (
          <button type="button" className={`${primary} ml-auto`} disabled={busy || open.length === 0} onClick={() => void save(open, 'good')}>
            Mark page {page} good
          </button>
        )}
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      <div className="grid gap-4 lg:grid-cols-2">
        <Panel side="pdf" title="PDF" panel={pdf} active={active} onScroll={follow}>
          {run.page_sizes.map(([width, height], index) => (
            <figure key={index} data-page={index + 1} className="pb-3">
              <figcaption className="px-1 py-1 text-xs text-slate-500">Page {index + 1}</figcaption>
              {run.sees_original ? (
                <img
                  loading="lazy" alt={`Page ${index + 1}`} src={fileUrl(`/api/chunk-review/image?id=${encodeURIComponent(id)}&page=${index + 1}`)}
                  style={{ aspectRatio: `${width} / ${height}` }} className="block w-full border border-slate-200 bg-white"
                />
              ) : <p className="p-4 text-sm text-slate-600">The page image can't be masked. Only an admin can see it.</p>}
            </figure>
          ))}
        </Panel>
        <Panel side="chunks" title="Chunks" panel={chunks} active={active} onScroll={follow}>
          {run.page_sizes.map((_, index) => {
            const number = index + 1
            const here = byPage.get(number) ?? []
            const carried = run.chunks.some((chunk) => chunk.pages.length > 1 && chunk.pages[0] < number && chunk.pages.includes(number))
            return (
              <section key={number} data-page={number} aria-label={`Chunks from page ${number}`} className="grid gap-2 pb-3">
                <h3 className={`px-1 pt-1 text-xs ${number === page ? 'font-bold text-slate-900' : 'text-slate-500'}`}>Page {number}: {here.length} {here.length === 1 ? 'chunk' : 'chunks'}</h3>
                {carried && <p className="px-1 text-xs text-slate-600">A chunk above also covers this page.</p>}
                {here.length === 0 && !carried && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">Nothing on this page was chunked. Check the PDF for text that's missing.</p>}
                {here.map((chunk) => <ChunkCard key={chunk.id} chunk={chunk} busy={busy} canReview={run.can_review} onSave={(verdict, note) => void save([chunk], verdict, note)} />)}
              </section>
            )
          })}
        </Panel>
      </div>
    </>
  )
}

function Panel({ side, title, panel, active, onScroll, children }: {
  side: Side; title: string; panel: RefObject<HTMLDivElement | null>; active: RefObject<Side | null>; onScroll: (side: Side) => void; children: ReactNode
}) {
  const use = () => { active.current = side }
  return (
    <div className="min-w-0">
      <h2 className="mb-1 text-sm font-bold">{title}</h2>
      <div
        ref={panel} role="region" aria-label={title} tabIndex={0} onScroll={() => onScroll(side)}
        onWheel={use} onPointerDown={use} onTouchStart={use} onKeyDown={use}
        className="relative h-[75vh] overflow-y-auto rounded-lg border border-slate-200 bg-slate-50 px-2"
      >
        {children}
        {/* Room for the last page to reach the top. */}
        <div className="h-[70vh]" />
      </div>
    </div>
  )
}

function ChunkCard({ chunk, busy, canReview, onSave }: {
  chunk: Chunk; busy: boolean; canReview: boolean; onSave: (verdict: Verdict, note?: string) => void
}) {
  const [note, setNote] = useState<string | null>(null)
  const border = chunk.verdict === 'good' ? 'border-emerald-400' : chunk.verdict === 'problem' ? 'border-rose-400' : 'border-slate-200'
  return (
    <article className={`rounded-lg border bg-white p-3 text-sm ${border}`}>
      <p className="font-semibold break-words">{chunk.section}</p>
      <p className="text-xs text-slate-500">
        {span(chunk.pages)} · {chunk.words} words · {chunk.id.split('-').slice(-2).join(' ')}
        {chunk.contents && ' · contents page, left out of BM25 Search'}
      </p>
      <p className="mt-2 break-words whitespace-pre-wrap text-slate-700">{chunk.text}</p>
      {chunk.verdict && (
        <p className={`mt-2 text-xs font-medium ${chunk.verdict === 'good' ? 'text-emerald-800' : 'text-rose-800'}`}>
          {chunk.verdict === 'good' ? '✓ Good' : '✗ Problem'}{chunk.note && `: ${chunk.note}`} ({chunk.reviewer})
        </p>
      )}
      {canReview && note === null && (
        <div className="mt-2 flex gap-1.5">
          {chunk.verdict !== 'good' && <button type="button" className={secondary} disabled={busy} onClick={() => onSave('good')}>Good</button>}
          {chunk.verdict !== 'problem' && <button type="button" className={secondary} disabled={busy} onClick={() => setNote('')}>Problem</button>}
          {chunk.verdict && <button type="button" className={secondary} disabled={busy} onClick={() => onSave(null)}>Undo</button>}
        </div>
      )}
      {note !== null && (
        <form className="mt-2 flex flex-wrap gap-1.5" onSubmit={(event) => { event.preventDefault(); onSave('problem', note); setNote(null) }}>
          <input autoFocus aria-label="What's wrong" className={`${field} min-w-0 flex-1`} placeholder="What's wrong? (optional)" value={note} onChange={(event) => setNote(event.target.value)} />
          <button type="submit" className={secondary} disabled={busy}>Save problem</button>
          <button type="button" className={secondary} onClick={() => setNote(null)}>Cancel</button>
        </form>
      )}
    </article>
  )
}
