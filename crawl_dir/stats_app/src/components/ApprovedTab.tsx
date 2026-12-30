import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { apiJson, errorText, fileUrl } from '../http'
import { LABEL_TEXT, card, errorBox, field, labelStyle, primary, secondary } from '../ui'
import type { Label } from '../ui'
import { useAuth } from '../useAuth'
import { useRoute } from '../useRoute'

type Hit = {
  id: string
  family: string
  document_id: string
  version: string
  status: string
  page_count: number
  label: Label | null
  page?: number
  snippet?: string
}
type Document = Hit & {
  pages: { page: number; text: string }[]
  values_removed: number
  revealed: boolean
  pdf: boolean
  source_url: string
}

function DocumentView({ id, onBack }: { id: string; onBack: () => void }) {
  const { can } = useAuth()
  const [doc, setDoc] = useState<Document | null>(null)
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(
    (reveal: boolean) =>
      apiJson<Document>(`/api/approved/document?id=${encodeURIComponent(id)}${reveal ? '&reveal=1' : ''}`)
        .then(setDoc)
        .catch((err) => setError(errorText(err))),
    [id],
  )
  useEffect(() => void load(false), [load])

  return (
    <section className={card}>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={secondary} onClick={onBack}>← All documents</button>
        {doc && <LabelBadge label={doc.label} />}
        {doc?.pdf && (
          <a className={secondary} href={fileUrl(`/api/approved/pdf?id=${encodeURIComponent(id)}`)}>Open PDF</a>
        )}
        {doc && doc.label !== 'public' && !doc.revealed && can('pii.reveal') && (
          <button
            type="button"
            className={secondary}
            onClick={() => window.confirm('Show the original text? This is recorded in the audit log.') && void load(true)}
          >
            Show original text
          </button>
        )}
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {doc && (
        <>
          <div>
            <h2 className="text-lg font-bold break-words">{doc.document_id}</h2>
            <p className="text-sm text-slate-600">
              {doc.status === 'promoted' ? 'Whole run approved' : 'Approved page by page'} · version {doc.version}
              {doc.revealed ? ' · original text shown' : doc.label !== 'public' ? ` · ${doc.values_removed} personal values masked` : ''}
            </p>
          </div>
          {doc.pages.map((page) => (
            <article key={page.page} className="border-t border-slate-200 pt-3">
              <h3 className="text-xs font-semibold text-slate-500">Page {page.page}</h3>
              <pre className="mt-1 font-sans text-sm leading-relaxed whitespace-pre-wrap">{page.text}</pre>
            </article>
          ))}
        </>
      )}
    </section>
  )
}

function LabelBadge({ label }: { label: Label | null }) {
  return <span className={`rounded px-2 py-0.5 text-xs font-medium ${labelStyle(label)}`}>{label ? LABEL_TEXT[label] : 'Unlabeled'}</span>
}

export function ApprovedTab() {
  const { me } = useAuth()
  const [query, setQuery] = useState('')
  const [searched, setSearched] = useState('')
  const [hits, setHits] = useState<Hit[] | null>(null)
  const { item: open, go } = useRoute()
  const [error, setError] = useState<string | null>(null)

  const search = useCallback(async (text: string) => {
    setError(null)
    try {
      setHits(await apiJson<Hit[]>(`/api/approved?q=${encodeURIComponent(text)}`))
      setSearched(text)
    } catch (err) {
      setError(errorText(err))
    }
  }, [])
  useEffect(() => void search(''), [search])

  if (open) return <DocumentView key={open} id={open} onBack={() => go('approved')} />
  const submit = (event: FormEvent) => {
    event.preventDefault()
    void search(query.trim())
  }
  return (
    <section className={card}>
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <input
          type="search" aria-label="Search approved documents" className={`${field} min-w-0 flex-1`}
          placeholder="Search approved pages, such as prior authorization" value={query} onChange={(e) => setQuery(e.target.value)}
        />
        <button type="submit" className={primary}>Search</button>
      </form>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {hits && (
        <p className="text-sm text-slate-600">
          {searched ? `${hits.length}${hits.length === 100 ? '+' : ''} matching pages for “${searched}”` : `${hits.length} approved documents`}
        </p>
      )}
      {hits?.length === 0 && !searched && (me.role === 'viewer' || me.role === 'operator') && (
        <p className="text-sm text-slate-600">Documents appear here once an admin labels them public or internal.</p>
      )}
      <ul className="grid gap-1">
        {hits?.map((hit) => (
          <li key={`${hit.id}#${hit.page ?? 0}`}>
            <button type="button" onClick={() => go('approved', hit.id)} className="grid w-full gap-1 rounded-lg border border-slate-200 p-3 text-left hover:bg-slate-50">
              <span className="flex flex-wrap items-center gap-2 text-sm font-semibold">
                <span className="min-w-0 break-words">{hit.document_id}</span>
                <LabelBadge label={hit.label} />
                <span className="text-xs font-normal text-slate-500">{hit.page ? `page ${hit.page}` : `${hit.page_count} pages`}</span>
              </span>
              {hit.snippet && <span className="text-sm text-slate-600">{hit.snippet}</span>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}
