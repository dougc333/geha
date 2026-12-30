import { useCallback, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { READ_ONLY, apiJson, errorText, fileUrl } from '../http'
import { card, errorBox, field, okBox, primary, secondary } from '../ui'
import type { Label } from '../ui'
import { useAuth } from '../useAuth'
import { ApprovalBadge } from './ApprovalBadge'
import { DoclingTables, PageBoxes } from './PageBoxes'
import type { Box, DoclingTable } from './PageBoxes'

type What = 'html' | 'boxes' | 'docling'
type Doc = { id: string; label: Label | null; pages: number; approved: What[]; problems: number | null }
type File = { file: string; sha256: string }
type PageRecord = {
  page: number
  method: 'harness' | 'llm'
  html: File | null
  llm?: { tool: string; run: string; review_rounds: number; remaining_differences: number }
  reproduced: boolean | null
  needs_ocr: boolean
  spec: File | null
  spec_status: string | null
  check: 'passed' | 'failed' | null
  errors: string[]
  fidelity?: { recall: number; precision: number; order: number }
}
type Provenance = {
  tuned: boolean
  harness_model_calls: number
  pymupdf: string
  recorded_at: string
  source: File & { matches_raw: boolean }
  harness: File[]
  table_spec: (File & { check: string; expected_from: string; messages: string[] }) | null
  pages: PageRecord[]
}
type Approval = { approved_by: string; approved_at: string; current: boolean }
type Detail = {
  id: string
  provenance: Provenance | null
  cannot_approve: string
  approvals: Record<What, Approval | null>
  box_pages: { boxes: number; docling: number }
  docling: { docling: string; ocr_used: boolean; made_at: string } | null
}
type Page = { html: string; sha256: string; spec: { page_size?: [number, number]; boxes?: Box[] } | null; docling: { size: [number, number]; boxes: Box[]; tables: DoclingTable[] } | null }

type DoclingJob = { running: boolean; progress: string; summary: string; error: string }

const shortName = (id: string) => id.replace('geha-coverage-policy-', '')
const percent = (value: number) => `${(value * 100).toFixed(1)}%`

/** Each coverage policy's generated HTML beside its PDF, with provenance and an approve button. */
export function HarnessTab() {
  const { can } = useAuth()
  const [docs, setDocs] = useState<Doc[] | null>(null)
  const [id, setId] = useState<string | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [at, setAt] = useState(1)
  const [page, setPage] = useState<Page | null>(null)
  const [checks, setChecks] = useState(0)
  const [layer, setLayer] = useState<'boxes' | 'docling'>('docling')
  const [showBoxes, setShowBoxes] = useState(true)
  const [job, setJob] = useState<DoclingJob | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    apiJson<Doc[]>('/api/harness')
      .then((next) => {
        setDocs(next)
        setId((current) => current ?? next[0]?.id ?? null)
      })
      .catch((err) => setError(errorText(err)))
  }, [checks])

  useEffect(() => {
    if (!id) return
    let stale = false
    apiJson<Detail>(`/api/harness/document?id=${id}`)
      .then((next) => { if (!stale) setDetail(next) })
      .catch((err) => { if (!stale) setError(errorText(err)) })
    return () => { stale = true }
  }, [id, checks])

  useEffect(() => {
    if (!id) return
    let stale = false
    apiJson<Page>(`/api/harness/page?id=${id}&page=${at}`)
      .then((next) => { if (!stale) setPage(next) })
      .catch((err) => { if (!stale) setError(errorText(err)) })
    return () => { stale = true }
  }, [id, at, checks])

  // Ask how Docling is doing until it finishes, also after a page refresh.
  const running = job?.running ?? false
  useEffect(() => {
    const ask = () => apiJson<DoclingJob>('/api/harness/docling').then((next) => {
      setJob(next)
      // Each PDF's tables appear as soon as Docling finishes with it.
      if (running && (!next.running || next.progress !== job?.progress)) setChecks((count) => count + 1)
    }).catch((err) => setError(errorText(err)))
    if (!running) {
      void ask()
      return
    }
    const timer = window.setInterval(() => void ask(), 3000)
    return () => window.clearInterval(timer)
  }, [running, job?.progress])

  const open = useCallback((nextId: string, nextPage: number) => {
    if (nextId === id && nextPage === at) return
    setError(null)
    setPage(null)
    if (nextId !== id) setDetail(null)
    setId(nextId)
    setAt(nextPage)
  }, [id, at])

  const check = async () => {
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      setMessage((await apiJson<{ summary: string }>('/api/harness/check', { method: 'POST', body: {} })).summary)
      setChecks((count) => count + 1)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const startDocling = async () => {
    setError(null)
    try {
      await apiJson('/api/harness/docling', { method: 'POST', body: {} })
      setJob({ running: true, progress: '', summary: '', error: '' })
    } catch (err) {
      setError(errorText(err))
    }
  }

  const setApproved = async (what: What, approved: boolean) => {
    const problems = detail?.provenance?.pages.filter((entry) => entry.check === 'failed').map((entry) => entry.page) ?? []
    if (what === 'html' && approved && problems.length > 0 && !window.confirm(`Page ${problems.join(', ')} failed the table check. Approve this PDF anyway?`)) return
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      await apiJson('/api/harness/approve', { method: 'POST', body: { id, what, approved } })
      setChecks((count) => count + 1)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  if (!docs || !id)
    return (
      <section className={card}>
        {error ? <p role="alert" className={errorBox}>{error}</p> : <p className="text-sm text-slate-600">{docs ? 'No harness HTML was found in coverage_tables/out-fullpage.' : 'Loading…'}</p>}
      </section>
    )

  const total = docs.find((doc) => doc.id === id)?.pages ?? 1
  const provenance = detail?.provenance ?? null
  const record = provenance?.pages.find((entry) => entry.page === at)
  const approvedCount = (what: What) => docs.filter((doc) => doc.approved.includes(what)).length
  const boxPages = detail?.box_pages[layer] ?? 0
  const shownSpec = layer === 'boxes' ? page?.spec : page?.docling
  const image = <img key={`${id}${at}`} src={fileUrl(`/api/harness/image?id=${id}&page=${at}`)} alt={`Source page ${at}`} className="block w-full border border-slate-200" />
  const changed = Boolean(page && record?.html && record.html.sha256 !== page.sha256)

  return (
    <div className="grid gap-5">
      <section className={card}>
        <div className="flex flex-wrap items-center gap-3">
          <p className="min-w-0 flex-1 text-sm text-slate-600">
            {docs.length} coverage policies: {approvedCount('html')} with approved HTML, {approvedCount('boxes')} with approved PyMuPDF boxes, {approvedCount('docling')} with approved Docling tables, {docs.reduce((sum, doc) => sum + doc.pages, 0)} pages. The harness
            code builds the HTML from the text in each PDF, without an LLM. Image-only pages were made by an LLM and are marked.
          </p>
          {can('runs.start') && (
            <button type="button" className={secondary} disabled={busy} onClick={() => void check()}>
              {busy ? 'Working…' : 'Rebuild and check'}
            </button>
          )}
        </div>
        {error && <p role="alert" className={errorBox}>{error}</p>}
        {message && <p role="status" className={okBox}>{message}</p>}
        {job && !running && job.error && <p role="alert" className={errorBox}>{job.error}</p>}
        {job && !running && !job.error && job.summary && <p role="status" className={okBox}>{job.summary}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label="Document" className={field} value={id} onChange={(event) => open(event.target.value, 1)}>
            {docs.map((doc) => (
              <option key={doc.id} value={doc.id}>
                {doc.approved.includes('html') ? '✓ ' : ''}{shortName(doc.id)}{doc.problems ? ` (${doc.problems} to check)` : ''}
              </option>
            ))}
          </select>
          <button type="button" className={secondary} disabled={at === 1} onClick={() => open(id, at - 1)}>Previous</button>
          <span className="text-sm">Page {at} of {total}</span>
          <button type="button" className={secondary} disabled={at === total} onClick={() => open(id, at + 1)}>Next</button>
          {record && !changed && <Result record={record} />}
        </div>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3 rounded-lg bg-slate-50 p-3 text-sm">
          {detail && (
            <ApprovalButton
              name="this PDF" approval={detail.approvals.html} busy={busy} allowed={can('runs.approve')} blocked={detail.cannot_approve}
              note={`Covers all ${total} pages.`} onSet={(approved) => void setApproved('html', approved)}
            />
          )}
          <span className="flex items-center gap-1.5" role="group" aria-label="Spec">
            <span className="font-medium">Spec:</span>
            {([['docling', 'Docling'], ['boxes', 'PyMuPDF']] as const).map(([value, name]) => (
              <button
                key={value} type="button" aria-pressed={layer === value} onClick={() => setLayer(value)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium ${layer === value ? 'bg-slate-900 text-white' : 'bg-slate-200 text-slate-700 hover:bg-slate-300'}`}
              >
                {name}
              </button>
            ))}
          </span>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={showBoxes} onChange={(event) => setShowBoxes(event.target.checked)} />
            Show boxes on the PDF
          </label>
          {layer === 'docling' && can('runs.start') && (
            <button type="button" className={detail?.docling ? secondary : primary} disabled={running} onClick={() => void startDocling()}>
              {running ? `Docling is running… ${job?.progress ?? ''}` : detail?.docling ? 'Find tables again' : 'Find tables with Docling'}
            </button>
          )}
          {detail && (layer === 'boxes' || detail.docling) && (
            <ApprovalButton
              name={layer === 'boxes' ? 'PyMuPDF boxes' : 'Docling tables'} approval={detail.approvals[layer]} busy={busy} allowed={can('runs.approve')}
              blocked={boxPages > 0 ? '' : layer === 'boxes' ? 'PyMuPDF found no boxes in this PDF.' : 'Docling found no tables in this PDF.'}
              note={boxPages === total ? `Covers all ${total} pages.` : `Covers the ${boxPages} of ${total} pages that have boxes.`}
              onSet={(approved) => void setApproved(layer, approved)}
            />
          )}
        </div>
        {provenance && !provenance.tuned && (
          <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">The harness wasn't written for this policy's layout, so check its lists and tables closely.</p>
        )}
        {record && record.errors.length > 0 && (
          <ul className="list-disc pl-5 text-xs break-words text-rose-800">{record.errors.map((text) => <li key={text}>{text}</li>)}</ul>
        )}

        <div className="grid gap-4 lg:grid-cols-2">
          <figure className="min-w-0">
            <figcaption className="mb-1 text-xs font-semibold text-slate-500">Source PDF</figcaption>
            {!showBoxes ? image : (
              <PageBoxes
                image={image} size={layer === 'boxes' ? page?.spec?.page_size : page?.docling?.size}
                boxes={(layer === 'boxes' ? page?.spec?.boxes : page?.docling?.boxes) ?? []}
                tables={layer === 'docling' ? page?.docling?.tables ?? [] : []}
                empty={!page ? 'Loading…' : layer === 'boxes' ? 'No boxes: this page is an image, so PyMuPDF has no text to read.' : !detail?.docling ? 'Docling hasn’t read this PDF yet.' : 'Docling found no tables on this page.'}
              />
            )}
            {layer === 'docling' && page?.docling && <DoclingTables tables={page.docling.tables} />}
          </figure>
          <div className="flex min-w-0 flex-col">
            <h3 className="mb-1 text-xs font-semibold text-slate-500">{record?.method === 'llm' ? 'LLM-made HTML' : 'Harness HTML'}</h3>
            {record?.needs_ocr && record.method !== 'llm' ? (
              <p className="rounded-lg bg-slate-100 p-6 text-sm text-slate-600">This PDF page is an image with no text, so the harness can't build it. It needs OCR first.</p>
            ) : page && (
              <iframe title={`Harness page ${at}`} sandbox="" srcDoc={page.html} className="min-h-[75vh] w-full flex-1 rounded-lg border border-slate-200 bg-white" />
            )}
          </div>
        </div>
      </section>

      <section className={card}>
        <h2 className="font-bold">{layer === 'boxes' ? 'PyMuPDF' : 'Docling'} spec, page {at}</h2>
        <p className="text-xs break-all text-slate-500">
          coverage_tables/specs/{layer === 'boxes' ? `fullpage/${id}/page-${String(at).padStart(3, '0')}-fullpage.json` : `docling/${id}.json`}
        </p>
        {!page ? <p className="text-sm text-slate-600">Loading…</p> : shownSpec ? (
          <pre className="max-h-96 overflow-auto rounded-lg bg-slate-50 p-3 text-xs">{JSON.stringify(shownSpec, null, 2)}</pre>
        ) : (
          <p className="text-sm text-slate-600">{layer === 'boxes' ? 'This page is an image, so it has no PyMuPDF spec.' : 'Docling hasn’t read this PDF yet.'}</p>
        )}
      </section>

      <section className={card}>
        <h2 className="font-bold">Provenance</h2>
        {changed && <p className={errorBox}>This page's HTML changed after it was recorded. Run “Rebuild and check” again.</p>}
        {!detail ? null : !provenance ? (
          <p className="text-sm text-slate-600">Nothing is recorded for this document yet. “Rebuild and check” makes the record.</p>
        ) : (
          <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[10rem_1fr]">
            <Row name="Made by">
              {record?.llm
                ? <>An LLM, because this page is an image. Its review loop ended with {record.llm.remaining_differences} differences after {record.llm.review_rounds} {record.llm.review_rounds === 1 ? 'review' : 'reviews'}. The run didn't record which model.</>
                : `Harness code, ${provenance.harness_model_calls} LLM calls`}
            </Row>
            {record?.llm && <Row name="Pipeline run">{record.llm.run}, tool {record.llm.tool}</Row>}
            <Row name="Source PDF"><Hash file={provenance.source} />{!provenance.source.matches_raw && ' Different from the PDF now in raw/.'}</Row>
            <Row name="Harness code">{provenance.harness.map((file) => <Hash key={file.file} file={file} />)}</Row>
            <Row name="PyMuPDF version">{provenance.pymupdf}</Row>
            {record?.html && <Row name="This page's HTML"><Hash file={record.html} /></Row>}
            {record?.fidelity && (
              <Row name="Text match">{percent(record.fidelity.recall)} of the PDF's words are in the HTML. {percent(record.fidelity.precision)} of the HTML's words are in the PDF.</Row>
            )}
            {detail?.docling && <Row name="Docling spec">specs/docling/{id}.json, Docling {detail.docling.docling}{detail.docling.ocr_used && ', with OCR'}, made {new Date(detail.docling.made_at).toLocaleString()}</Row>}
            <Row name="Recorded">{new Date(provenance.recorded_at).toLocaleString()}</Row>
          </dl>
        )}
      </section>
    </div>
  )
}

function ApprovalButton({ name, approval, busy, allowed, blocked, note, onSet }: {
  name: string
  approval: Approval | null
  busy: boolean
  allowed: boolean
  blocked: string
  note: string
  onSet: (approved: boolean) => void
}) {
  if (approval?.current)
    return (
      <span className="flex flex-wrap items-center gap-3">
        <span className="font-medium text-emerald-800">✓ Approved {name}: {approval.approved_by}, {new Date(approval.approved_at).toLocaleString()}</span>
        {allowed && <button type="button" className={secondary} disabled={busy} onClick={() => onSet(false)}>Unapprove {name}</button>}
      </span>
    )
  if (READ_ONLY)
    return (
      <span className="flex flex-wrap items-center gap-3">
        <ApprovalBadge what={name} approved={false} />
        <button type="button" className={primary} disabled>Approve {name}</button>
      </span>
    )
  if (!allowed) return <span className="text-slate-600">Not approved: {name}</span>
  return (
    <span className="flex flex-wrap items-center gap-3">
      <button type="button" className={primary} disabled={busy || blocked !== ''} onClick={() => onSet(true)}>Approve {name}</button>
      <span className="text-slate-600">{blocked || (approval ? 'An earlier approval no longer counts, because something changed.' : note)}</span>
    </span>
  )
}

function Result({ record }: { record: PageRecord }) {
  if (record.method === 'llm') return <span className="rounded bg-violet-100 px-2 py-0.5 text-xs font-medium text-violet-800">Made by an LLM</span>
  if (record.needs_ocr) return <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">Needs OCR</span>
  const good = 'bg-emerald-100 text-emerald-800'
  const bad = 'bg-rose-100 text-rose-800'
  return (
    <>
      <span className={`rounded px-2 py-0.5 text-xs font-medium ${record.reproduced ? good : bad}`}>{record.reproduced ? 'Rebuilt identically' : 'Rebuilt differently'}</span>
      <span className={`rounded px-2 py-0.5 text-xs font-medium ${record.check === 'passed' ? good : bad}`}>{record.check ? `Table check ${record.check}` : 'No table check'}</span>
    </>
  )
}

function Row({ name, children }: { name: string; children: ReactNode }) {
  return (
    <>
      <dt className="font-medium text-slate-500">{name}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}

function Hash({ file }: { file: File }) {
  return <span className="block break-all">{file.file} <code className="text-xs text-slate-500" title={file.sha256}>{file.sha256.slice(0, 12)}</code></span>
}
