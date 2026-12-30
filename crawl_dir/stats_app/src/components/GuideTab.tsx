import { useEffect, useState } from 'react'
import { READ_ONLY, apiJson, errorText, fileUrl } from '../http'
import { card, errorBox, field, okBox, primary, secondary } from '../ui'
import { useAuth } from '../useAuth'
import { ApprovalBadge } from './ApprovalBadge'

type BBox = [number, number, number, number]
type Run = { text?: string; mark?: string; page?: string }
type Cell = { runs: Run[]; bbox: BBox } | null
type Note = { mark: string; page: number; text: string; bbox: BBox }
type Table = { table: number; bbox: BBox; rows: Cell[][]; footnotes: (Note & { applies_to: [number, number][] })[] }
type Fixed = { table: number | null; row: number | null; column: number | null; reads_as: string; is: string; mark: string }
type Page = {
  page: number
  size: [number, number]
  tables: Table[]
  text_marks: { runs: Run[]; bbox: BBox; notes: [number, string][] }[]
  notes: (Note & { used: boolean })[]
  amounts_fixed: Fixed[]
  problems: string[]
}
type Guide = { id: string; approved: boolean; problems: number; tables: number; with_footnotes: number; amounts_fixed: number }
type Detail = {
  id: string
  source: { file: string; sha256: string }
  made_by: { harness: string; pymupdf: string; model_calls: number }
  pages: Page[]
  spec_sha256: string
  stale: boolean
  approval: { approved_by: string; approved_at: string; current: boolean } | null
}

const TABLE = '#c2410c'
const NOTE = '#7c3aed'
const guideName = (id: string) => id.replace('-geha', '').replace('-benefits-guide', '').replaceAll('-', ' ').replace('fehb', 'FEHB').replace('pshb', 'PSHB')
const worthShowing = (page: Page) => page.tables.length + page.notes.length + page.text_marks.length + page.problems.length > 0
const count = (number: number, one: string, many = `${one}s`) => `${number} ${number === 1 ? one : many}`

/** The tables of each GEHA benefits guide with their footnotes, beside the PDF page they came from. */
export function GuideTab() {
  const { can } = useAuth()
  const [guides, setGuides] = useState<Guide[] | null>(null)
  const [id, setId] = useState<string | null>(null)
  const [detail, setDetail] = useState<Detail | null>(null)
  const [at, setAt] = useState<number | null>(null)
  const [mark, setMark] = useState<string | null>(null)
  const [showBoxes, setShowBoxes] = useState(true)
  const [version, setVersion] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    apiJson<Guide[]>('/api/guides')
      .then((next) => {
        setGuides(next)
        setId((current) => current ?? next[0]?.id ?? null)
      })
      .catch((err) => setError(errorText(err)))
  }, [version])

  useEffect(() => {
    if (!id) return
    let stale = false
    apiJson<Detail>(`/api/guides/document?id=${id}`)
      .then((next) => {
        if (stale) return
        setDetail(next)
        setAt((current) => current ?? next.pages.find((page) => page.tables.some((table) => table.footnotes.length > 0))?.page ?? 1)
      })
      .catch((err) => { if (!stale) setError(errorText(err)) })
    return () => { stale = true }
  }, [id, version])

  const act = async (path: string, body: unknown) => {
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      setMessage((await apiJson<{ summary?: string }>(path, { method: 'POST', body })).summary ?? null)
      setVersion((number) => number + 1)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  if (!guides || !id)
    return (
      <section className={card}>
        {error ? <p role="alert" className={errorBox}>{error}</p> : <p className="text-sm text-slate-600">{guides ? 'No specs were found in guide_tables/specs.' : 'Loading…'}</p>}
      </section>
    )

  const guide = guides.find((entry) => entry.id === id)
  const page = detail?.pages.find((entry) => entry.page === at)
  const goTo = (next: number) => {
    setAt(next)
    setMark(null)
  }
  const underTables = new Set(page?.tables.flatMap((table) => table.footnotes.filter((note) => note.page === page.page).map((note) => note.mark)))
  const otherNotes = page?.notes.filter((note) => !underTables.has(note.mark)) ?? []
  const unused = page?.notes.filter((note) => !note.used) ?? []

  return (
    <section className={card}>
      <div className="flex flex-wrap items-center gap-3">
        <p className="min-w-0 flex-1 text-sm text-slate-600">
          {count(guides.length, 'benefits guide')}, {guides.filter((entry) => entry.approved).length} approved. Each small raised number is separated from the text it sits on and
          linked to its footnote. Python code does this, without an LLM.
        </p>
        {can('runs.start') && (
          <button type="button" className={secondary} disabled={busy} onClick={() => void act('/api/guides/build', {})}>{busy ? 'Working…' : 'Rebuild'}</button>
        )}
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {message && <p role="status" className={okBox}>{message}</p>}

      <div className="flex flex-wrap items-center gap-3">
        <select
          aria-label="Guide" className={field} value={id}
          onChange={(event) => {
            setId(event.target.value)
            setDetail(null)
            setAt(null)
            setMark(null)
            setError(null)
            setMessage(null)
          }}
        >
          {guides.map((entry) => <option key={entry.id} value={entry.id}>{entry.approved ? '✓ ' : ''}{guideName(entry.id)}{entry.problems ? ` (${entry.problems} to check)` : ''}</option>)}
        </select>
        {guide && (
          <span className="text-sm text-slate-600">
            {count(guide.tables, 'table')}, {guide.with_footnotes} with footnotes, {count(guide.amounts_fixed, 'amount')} fixed, {count(guide.problems, 'problem')}
          </span>
        )}
        <label className="ml-auto flex items-center gap-1.5 text-sm">
          <input type="checkbox" checked={showBoxes} onChange={(event) => setShowBoxes(event.target.checked)} />
          Show boxes on the PDF
        </label>
      </div>

      {detail && (
        <>
          <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Page">
            <span className="mr-1 text-sm font-medium">Page</span>
            {detail.pages.filter(worthShowing).map((entry) => (
              <button
                key={entry.page} type="button" aria-pressed={entry.page === at} onClick={() => goTo(entry.page)}
                className={`min-w-9 rounded-lg px-2.5 py-1.5 text-xs font-medium ${entry.page === at ? 'bg-slate-900 text-white' : 'bg-slate-200 text-slate-700 hover:bg-slate-300'}`}
              >
                {entry.page}
              </button>
            ))}
            <span className="ml-1 text-xs text-slate-500">Pages without tables or footnotes aren’t listed.</span>
          </div>
          <div className="flex flex-wrap items-center gap-3 rounded-lg bg-slate-50 p-3 text-sm">
            {detail.approval?.current ? (
              <>
                <span className="font-medium text-emerald-800">✓ Approved: {detail.approval.approved_by}, {new Date(detail.approval.approved_at).toLocaleString()}</span>
                {can('runs.approve') && <button type="button" className={secondary} disabled={busy} onClick={() => void act('/api/guides/approve', { id, approved: false })}>Unapprove this guide</button>}
              </>
            ) : can('runs.approve') ? (
              <>
                <button type="button" className={primary} disabled={busy || detail.stale} onClick={() => void act('/api/guides/approve', { id, approved: true, spec_sha256: detail.spec_sha256 })}>Approve this guide</button>
                <span className="text-slate-600">
                  {detail.stale ? 'The PDF changed after this was made. Press Rebuild first.' : detail.approval ? 'An earlier approval no longer counts, because something changed.' : 'Covers all its tables and footnotes.'}
                </span>
              </>
            ) : READ_ONLY ? (
              <>
                <ApprovalBadge what="This guide" approved={false} />
                <button type="button" className={primary} disabled>Approve this guide</button>
              </>
            ) : <span className="text-slate-600">Not approved</span>}
          </div>
        </>
      )}

      {!detail || !page ? !error && <p className="text-sm text-slate-600">Loading…</p> : (
        <div className="grid items-start gap-5 lg:grid-cols-2">
          <figure className="min-w-0 lg:sticky lg:top-4">
            <figcaption className="mb-1 flex flex-wrap items-center gap-x-4 text-xs text-slate-600">
              <span className="font-semibold">PDF page {page.page}</span>
              {showBoxes && <><Key color={TABLE} name="table" /><Key color={NOTE} name="footnote, and cells that use one" /></>}
            </figcaption>
            <div className="relative">
              <img key={`${id}${page.page}`} src={fileUrl(`/api/guides/image?id=${id}&page=${page.page}`)} alt={`Source page ${page.page}`} className="block w-full border border-slate-200" />
              {showBoxes && <Overlay page={page} chosen={mark} />}
            </div>
          </figure>

          <div className="grid min-w-0 gap-5">
            {[...page.problems, ...unused.map((note) => `Nothing on the page points to note ${note.mark}: “${note.text.slice(0, 70)}…”`)].map((text) => (
              <p key={text} className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{text}</p>
            ))}
            {page.amounts_fixed.length > 0 && (
              <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-900">
                <h3 className="font-semibold">Amounts fixed on this page</h3>
                <ul>
                  {page.amounts_fixed.map((item, index) => (
                    <li key={index}><s>{item.reads_as}</s> is {item.is}, note {item.mark}{item.table && ` (table ${item.table}, row ${item.row})`}</li>
                  ))}
                </ul>
              </div>
            )}
            {page.tables.map((table) => <TableView key={table.table} table={table} page={page} chosen={mark} onChoose={setMark} />)}
            {page.text_marks.length > 0 && (
              <div>
                <h3 className="mb-1 text-xs font-semibold text-slate-500">Footnotes in the text around the tables</h3>
                <ul className="grid gap-1 text-sm">
                  {page.text_marks.map((line, index) => <li key={index}><Runs runs={line.runs} chosen={mark} onChoose={setMark} /></li>)}
                </ul>
              </div>
            )}
            {otherNotes.length > 0 && (
              <div>
                <h3 className="mb-1 text-xs font-semibold text-slate-500">{page.tables.some((table) => table.footnotes.length > 0) ? 'Other footnotes' : 'Footnotes'} printed on page {page.page}</h3>
                <Notes notes={otherNotes} here={page.page} chosen={mark} />
              </div>
            )}
          </div>
        </div>
      )}
      {detail && (
        <p className="text-xs break-all text-slate-500">
          guide_tables/specs/{detail.id}.json, made from {detail.source.file} by {detail.made_by.harness} with PyMuPDF {detail.made_by.pymupdf}
        </p>
      )}
    </section>
  )
}

function Key({ color, name }: { color: string; name: string }) {
  return <span className="flex items-center gap-1.5"><span aria-hidden className="inline-block size-3 border-2" style={{ borderColor: color }} />{name}</span>
}

function Overlay({ page, chosen }: { page: Page; chosen: string | null }) {
  const cells = page.tables.flatMap((table) => table.rows.flat()).filter((cell) => cell?.runs.some((run) => run.mark && (!chosen || run.mark === chosen)))
  const box = ([x0, y0, x1, y1]: BBox) => ({ x: x0, y: y0, width: x1 - x0, height: y1 - y0 })
  return (
    <svg viewBox={`0 0 ${page.size[0]} ${page.size[1]}`} preserveAspectRatio="none" className="absolute inset-0 h-full w-full" role="img" aria-label="Boxes around the tables and footnotes">
      {page.tables.map((table) => <rect key={table.table} {...box(table.bbox)} fill="none" stroke={TABLE} strokeWidth={2} />)}
      {cells.map((cell, index) => cell && <rect key={index} {...box(cell.bbox)} fill={NOTE} fillOpacity={0.12} />)}
      {page.notes.map((note, index) => (
        <rect key={index} {...box(note.bbox)} fill={NOTE} fillOpacity={chosen === note.mark ? 0.25 : 0.06} stroke={NOTE} strokeWidth={1}><title>{`Note ${note.mark}: ${note.text}`}</title></rect>
      ))}
    </svg>
  )
}

function Runs({ runs, chosen, onChoose }: { runs: Run[]; chosen: string | null; onChoose: (mark: string | null) => void }) {
  return runs.map((run, index) => run.mark ? (
    <sup key={index} className="ml-0.5">
      <button
        type="button" aria-label={`Footnote ${run.mark}`} aria-pressed={chosen === run.mark} onClick={() => onChoose(chosen === run.mark ? null : run.mark ?? null)}
        className={`rounded px-1 leading-4 font-semibold ${chosen === run.mark ? 'bg-violet-700 text-white' : 'bg-violet-100 text-violet-800 hover:bg-violet-200'}`}
      >
        {run.mark}
      </button>
    </sup>
  ) : <span key={index}>{run.text}</span>)
}

function TableView({ table, page, chosen, onChoose }: { table: Table; page: Page; chosen: string | null; onChoose: (mark: string | null) => void }) {
  const fixed = (row: number, column: number) => page.amounts_fixed.some((item) => item.table === table.table && item.row === row + 1 && item.column === column + 1)
  return (
    <div>
      <h3 className="mb-1 text-xs font-semibold text-slate-500">Table {table.table}</h3>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse text-sm">
          <tbody>
            {table.rows.map((row, at) => (
              <tr key={at} className={at === 0 ? 'bg-slate-100 font-semibold' : ''}>
                {row.map((cell, column) => {
                  if (!cell && row.slice(0, column).some(Boolean)) return null // joined to the cell on its left
                  let span = 1
                  while (cell && column + span < row.length && !row[column + span]) span += 1
                  return (
                    <td key={column} colSpan={span} className={`border border-slate-300 px-2 py-1 text-left align-top ${fixed(at, column) ? 'bg-emerald-50' : ''}`}>
                      {cell && <Runs runs={cell.runs} chosen={chosen} onChoose={onChoose} />}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {table.footnotes.length > 0 ? <Notes notes={table.footnotes} here={page.page} chosen={chosen} /> : <p className="mt-1 text-xs text-slate-500">No footnotes in this table.</p>}
    </div>
  )
}

function Notes({ notes, here, chosen }: { notes: Note[]; here: number; chosen: string | null }) {
  return (
    <ul className="mt-2 grid gap-1 border-l-2 border-violet-300 pl-3 text-xs text-slate-700">
      {notes.map((note, index) => (
        <li key={index} className={`rounded px-1 ${chosen === note.mark ? 'bg-violet-100' : ''}`}>
          <strong>{note.mark}</strong> {note.text}{note.page !== here && <span className="text-slate-500"> (printed on page {note.page})</span>}
        </li>
      ))}
    </ul>
  )
}
