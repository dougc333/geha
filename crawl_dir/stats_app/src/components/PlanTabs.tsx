import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { apiJson, errorText, fileUrl } from '../http'
import { card, errorBox, field, okBox, primary, secondary } from '../ui'
import { useAuth } from '../useAuth'
import { QueueCard } from './QueueCard'
import { useRoute } from '../useRoute'

type PlanDocument = { sha256: string; rel_path: string; pages: number; pages_without_text: number; long: boolean }
type Index = {
  key: string
  group: string
  year: number
  built_at: string | null
  built_by: string | null
  stale: boolean
  source: 'docling' | null
  total: number
  not_chunked: string[]
  passages: number
  documents: PlanDocument[]
}
type Chunking = { missing: number; waiting: number; now: string | null; failed: { rel_path: string; error: string }[] }
type Overview = { indexes: Index[]; no_year: string[]; long_pdf_pages: number; chunking: Chunking }
type Hit = {
  sha256: string; rel_path: string; pages: number; page: string | number; section: string; score: number; snippet: string; long: boolean
}

const GROUP_ORDER = ['pshb', 'fehb', 'fedvip']
const GROUP_TEXT: Record<string, string> = { pshb: 'PSHB', fehb: 'FEHB', fedvip: 'Dental (FEDVIP)' }
const groupName = (group: string) => GROUP_TEXT[group] ?? group
/** "88" or "88,89" for a chunk that runs onto the next page. */
const pageList = (page: string | number) => String(page).split(',')
const pageText = (page: string | number) => {
  const pages = pageList(page)
  return pages.length > 1 ? `pages ${pages[0]}–${pages[pages.length - 1]}` : `page ${pages[0]}`
}
const fileName = (path: string) => (path.split('/').pop() ?? path).replace(/\.pdf$/, '')

function useOverview() {
  const [data, setData] = useState<Overview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(() => apiJson<Overview>('/api/plan-indexes').then(setData).catch((err) => setError(errorText(err))), [])
  useEffect(() => void load(), [load])
  const groups = GROUP_ORDER.filter((group) => data?.indexes.some((index) => index.group === group))
  const years = [...new Set(data?.indexes.map((index) => index.year))].sort()
  return { data, error, setError, load, groups, years }
}

/** One card per plan group and year, with the documents inside. */
export function PlanIndexesTab() {
  const { can } = useAuth()
  const { data, error, setError, load, groups, years } = useOverview()
  const [building, setBuilding] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const build = async () => {
    setBuilding(true)
    setError(null)
    setMessage(null)
    try {
      const result = await apiJson<{ indexes: number; documents: number }>('/api/plan-indexes', { method: 'POST', body: {} })
      setMessage(`Built ${result.indexes} indexes from ${result.documents} documents.`)
      await load()
    } catch (err) {
      setError(errorText(err))
    } finally {
      setBuilding(false)
    }
  }
  const chunk = async () => {
    setError(null)
    setMessage(null)
    try {
      await apiJson('/api/plan-indexes/chunk', { method: 'POST', body: {} })
      await load()
    } catch (err) {
      setError(errorText(err))
    }
  }
  const waiting = (data?.chunking.waiting ?? 0) > 0
  useEffect(() => {
    if (!waiting) return
    const timer = window.setInterval(() => void load(), 4000)
    return () => window.clearInterval(timer)
  }, [waiting, load])
  const long = data?.indexes.flatMap((index) => index.documents).filter((doc) => doc.long) ?? []
  return (
    <div className="grid gap-5">
      <section className={card}>
        <div className="flex flex-wrap items-center gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="font-bold">BM25 indexes by plan year</h2>
            <p className="text-sm text-slate-600">
              Each plan group and year has its own index, so a 2026 document and its 2027 revision are never mixed.
              The text is the Docling chunks from the pipeline and <strong>hasn't been approved</strong>.
            </p>
          </div>
          {can('runs.start') && data && data.chunking.missing > 0 && (
            <button type="button" className={primary} disabled={data.chunking.waiting > 0} onClick={() => void chunk()}>
              {data.chunking.waiting > 0 ? 'Chunking…' : `Chunk ${data.chunking.missing} PDFs with Docling`}
            </button>
          )}
          {can('index.build') && (
            <button type="button" className={secondary} disabled={building || (data?.chunking.waiting ?? 0) > 0} onClick={() => void build()}>
              {building ? 'Building…' : data?.indexes.some((index) => index.built_at) ? 'Rebuild all' : 'Build all'}
            </button>
          )}
        </div>
        {error && <p role="alert" className={errorBox}>{error}</p>}
        {message && <p role="status" className={okBox}>{message}</p>}
        {data && waiting && (
          <p role="status" className={okBox}>
            {data.chunking.waiting} plan {data.chunking.waiting === 1 ? 'PDF is' : 'PDFs are'} in the queue. The indexes rebuild by themselves at the end.
            Leave the server running; you can close this page.
          </p>
        )}
        {data && data.chunking.failed.length > 0 && (
          <div role="alert" className={errorBox}>
            Docling couldn't chunk {data.chunking.failed.length === 1 ? 'this PDF' : 'these PDFs'}:
            <ul className="list-disc pl-5">{data.chunking.failed.map((job) => <li key={job.rel_path}>{fileName(job.rel_path)}: {job.error}</li>)}</ul>
          </div>
        )}
        {long.length > 0 && data && (
          <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
            <strong>Long PDFs:</strong> {long.length} documents have {data.long_pdf_pages} pages or more, up to {Math.max(...long.map((doc) => doc.pages))}.
            They're marked “long” below. Each PDF is split into small chunks that follow its headings, so a search finds the page and
            not just the PDF. A long table is split over several chunks, so check the rest of it in the PDF.
          </p>
        )}
      </section>
      {data && <QueueCard refresh={data} onChange={() => void load()} />}
      {groups.map((group) => (
        <section key={group} aria-label={groupName(group)} className="grid gap-2">
          <h3 className="font-bold">{groupName(group)}</h3>
          <div className="grid items-start gap-3 lg:grid-cols-3">
            {years.map((year) => {
              const index = data?.indexes.find((entry) => entry.group === group && entry.year === year)
              return index && <IndexCard key={year} index={index} />
            })}
          </div>
        </section>
      ))}
      {data && data.no_year.length > 0 && (
        <p className="text-sm text-slate-600">
          Not in any index, because the file name has no plan year: {data.no_year.map(fileName).join(', ')}.
        </p>
      )}
    </div>
  )
}

function IndexCard({ index }: { index: Index }) {
  return (
    <article className="rounded-xl border border-slate-200 bg-white p-4">
      <h4 className="font-semibold">{groupName(index.group)} {index.year}</h4>
      {index.built_at ? (
        <>
          <p className="text-sm text-slate-600">
            {index.documents.length} {index.documents.length === 1 ? 'document' : 'documents'}, {index.documents.reduce((sum, doc) => sum + doc.pages, 0).toLocaleString()} pages, {index.passages.toLocaleString()} chunks
          </p>
          <p className="text-xs text-slate-500">Built {new Date(index.built_at).toLocaleString()} by {index.built_by}</p>
          {index.source !== 'docling' && <p className="text-sm font-medium text-amber-800">Still split page by page. It changes to Docling chunks once its PDFs are chunked.</p>}
          {index.source === 'docling' && index.not_chunked.length > 0 && (
            <p className="text-sm font-medium text-amber-800">Left out, not chunked yet: {index.not_chunked.map(fileName).join(', ')}.</p>
          )}
          {index.stale && <p className="text-sm font-medium text-amber-800">Out of date: its documents or labels changed.</p>}
          <details className="mt-2">
            <summary className="cursor-pointer text-sm font-medium">Documents</summary>
            <ul className="mt-2 grid gap-2">
              {index.documents.map((doc) => (
                <li key={doc.sha256} className="text-xs">
                  <a className="break-words text-sky-800 underline" href={fileUrl(`/api/plan-indexes/pdf?sha256=${doc.sha256}`)}>{fileName(doc.rel_path)}</a>
                  <span className="block text-slate-500">
                    {doc.pages} pages {doc.long && <LongBadge />}
                    {doc.pages_without_text > 0 && ` · ${doc.pages_without_text} pages have no chunks and can't be searched`}
                  </span>
                </li>
              ))}
            </ul>
          </details>
        </>
      ) : (
        <p className="text-sm text-slate-600">Not built yet. {index.total - index.not_chunked.length} of {index.total} PDFs are chunked.</p>
      )}
    </article>
  )
}

const LongBadge = () => <span className="rounded bg-amber-100 px-1.5 py-0.5 font-medium text-amber-900">long</span>

/** The query, years and groups live in the address, so Back from a PDF returns to the same results. */
export function PlanSearchTab() {
  const { data, error, setError, groups, years } = useOverview()
  const { item, go } = useRoute()
  const saved = new URLSearchParams(item ?? '')
  const q = saved.get('q') ?? ''
  const latest = years.slice(-2)
  const pickedYears = saved.has('y') ? saved.get('y')!.split(',').filter(Boolean).map(Number) : latest
  const pickedGroups = saved.has('g') ? saved.get('g')!.split(',').filter(Boolean) : groups.filter((group) => group !== 'fedvip')
  const [query, setQuery] = useState(q)
  const [found, setFound] = useState<{ asked: string; hits: Record<string, Hit[] | null> } | null>(null)

  const show = (nextQuery: string, y: number[], g: string[]) =>
    go('search', new URLSearchParams({ q: nextQuery, y: [...y].sort().join(','), g: g.join(',') }).toString())
  const chosen = data?.indexes.filter((index) => pickedYears.includes(index.year) && pickedGroups.includes(index.group)) ?? []
  const keys = chosen.map((index) => index.key).join(',')
  const asked = `${q}\n${keys}`

  useEffect(() => setQuery(q), [q])
  useEffect(() => {
    if (!q || !keys) return
    let stale = false
    setError(null)
    apiJson<Record<string, Hit[] | null>>(`/api/plan-indexes/search?q=${encodeURIComponent(q)}&in=${keys}`)
      .then((hits) => { if (!stale) setFound({ asked, hits }) })
      .catch((err) => { if (!stale) setError(errorText(err)) })
    return () => { stale = true }
  }, [q, keys, asked, setError])

  const flip = <T,>(list: T[], value: T) => (list.includes(value) ? list.filter((entry) => entry !== value) : [...list, value])
  const shownYears = years.filter((year) => pickedYears.includes(year))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    show(query.trim(), pickedYears, pickedGroups)
  }
  return (
    <section className={card}>
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <input
          type="search" aria-label="Search plan documents" className={`${field} min-w-0 flex-1`}
          placeholder="Search plan documents, such as emergency room copay" value={query} onChange={(e) => setQuery(e.target.value)}
        />
        <button type="submit" className={primary}>Search</button>
      </form>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <Buttons name="Year" options={years.map((year) => [year, String(year)])} picked={pickedYears} onPick={(year) => show(q, flip(pickedYears, year), pickedGroups)} />
        <Buttons name="Group" options={groups.map((group) => [group, groupName(group)])} picked={pickedGroups} onPick={(group) => show(q, pickedYears, flip(pickedGroups, group))} />
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      <p className="text-xs text-slate-500">
        Turn on two years to compare them side by side. Scores only compare within one index. The text hasn't been approved, so check the PDF:
        each link opens it at the matching page. <LongBadge /> means {data?.long_pdf_pages ?? 100} pages or more.
      </p>
      {data && chosen.length === 0 && <p className="text-sm text-slate-600">Pick at least one year and one group.</p>}
      {q && found?.asked === asked && groups.filter((group) => pickedGroups.includes(group)).map((group) => (
        <div key={group} className="grid items-start gap-4 border-t border-slate-200 pt-4 lg:grid-flow-col lg:auto-cols-fr">
          {shownYears.map((year) => {
            const index = chosen.find((entry) => entry.group === group && entry.year === year)
            return index && <Results key={year} index={index} hits={found.hits[index.key]} />
          })}
        </div>
      ))}
    </section>
  )
}

function Buttons<T extends string | number>({ name, options, picked, onPick }: {
  name: string; options: [T, string][]; picked: T[]; onPick: (value: T) => void
}) {
  return (
    <span className="flex flex-wrap items-center gap-1.5 text-sm" role="group" aria-label={name}>
      <span className="font-medium">{name}:</span>
      {options.map(([value, text]) => (
        <button
          key={value} type="button" aria-pressed={picked.includes(value)} onClick={() => onPick(value)}
          className={`rounded-lg px-3 py-1.5 text-xs font-medium ${picked.includes(value) ? 'bg-slate-900 text-white' : 'bg-slate-200 text-slate-700 hover:bg-slate-300'}`}
        >
          {text}
        </button>
      ))}
    </span>
  )
}

function Results({ index, hits }: { index: Index; hits: Hit[] | null }) {
  return (
    <section aria-label={`${groupName(index.group)} ${index.year}`} className="grid min-w-0 grid-cols-1 gap-2">
      <h3 className="font-bold">{groupName(index.group)} {index.year}</h3>
      {hits === null && <p className="text-sm text-slate-600">This index isn't built yet. Build it in BM25 Indexes.</p>}
      {hits?.length === 0 && <p className="text-sm text-slate-600">Nothing found.</p>}
      <ol className="grid min-w-0 grid-cols-1 gap-2">
        {hits?.map((hit, i) => (
          <li key={i} className="rounded-lg border border-slate-200 p-3 text-sm">
            <a className="font-semibold break-words text-sky-800 underline" href={fileUrl(`/api/plan-indexes/pdf?sha256=${hit.sha256}#page=${pageList(hit.page)[0]}`)}>
              {fileName(hit.rel_path)}, {pageText(hit.page)}
            </a>
            <p className="text-xs text-slate-500">
              {hit.section && `${hit.section} · `}{hit.pages} pages {hit.long && <LongBadge />} · score {hit.score.toFixed(1)}
            </p>
            <p className="mt-1 break-words text-slate-700"><Marked text={hit.snippet} /></p>
          </li>
        ))}
      </ol>
    </section>
  )
}

/** The server puts the characters 2 and 3 around each matching word. */
function Marked({ text }: { text: string }) {
  return text.split('\u0002').map((part, i) => {
    const [match, rest] = part.split('\u0003')
    return i === 0 ? part : <span key={i}><mark className="bg-amber-200">{match}</mark>{rest}</span>
  })
}
