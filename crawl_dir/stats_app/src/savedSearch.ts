/** Both searches, run in the browser on the app's own SQLite FTS5 files, so the ranking is the server's. */
import sqlite3InitModule from '@sqlite.org/sqlite-wasm'
import type { Database } from '@sqlite.org/sqlite-wasm'

type Row = Record<string, string | number>

const engine = sqlite3InitModule()
const opened = new Map<string, Promise<Database>>()

function open(address: string): Promise<Database> {
  const known = opened.get(address)
  if (known) return known
  const opening = (async () => {
    const [sqlite3, response] = await Promise.all([engine, fetch(address)])
    if (!response.ok) throw new Error(`The search index could not be loaded (${response.status}).`)
    const bytes = new Uint8Array(await response.arrayBuffer())
    const database = new sqlite3.oo1.DB()
    const status = sqlite3.capi.sqlite3_deserialize(
      database, 'main', sqlite3.wasm.allocFromTypedArray(bytes), bytes.byteLength, bytes.byteLength,
      sqlite3.capi.SQLITE_DESERIALIZE_FREEONCLOSE | sqlite3.capi.SQLITE_DESERIALIZE_READONLY,
    )
    database.checkRc(status)
    return database
  })()
  opened.set(address, opening)
  opening.catch(() => opened.delete(address))
  return opening
}

const rows = (database: Database, sql: string, bind: string) =>
  database.exec({ sql, bind: [bind], rowMode: 'object', returnValue: 'resultRows' }) as unknown as Row[]

/** Each word is quoted, so nothing typed is read as FTS syntax. */
const words = (query: string, join: string) =>
  query.split(/\s+/).filter(Boolean).slice(0, 20).map((word) => `"${word.replaceAll('"', '""')}"`).join(join)

// The same statement as plan_indexes.search.
const PLANS = `SELECT d.sha256, d.rel_path, d.label, d.pages, p.page, p.section, -bm25(passages, 0, 0, 1, 1) AS score,
  snippet(passages, 3, char(2), char(3), ' … ', 40) AS snippet
  FROM passages p JOIN documents d USING (sha256) WHERE passages MATCH ? ORDER BY bm25(passages, 0, 0, 1, 1) LIMIT 10`

export async function searchPlans(root: string, overview: { indexes: { key: string; built_at: string | null }[]; long_pdf_pages: number }, query: string, keys: string[]) {
  const built = new Set(overview.indexes.filter((index) => index.built_at).map((index) => index.key))
  const match = words(query, ' OR ')
  return Object.fromEntries(await Promise.all(keys.map(async (key) => {
    if (!built.has(key)) return [key, null]
    const found = match ? rows(await open(`${root}index/${key}.sqlite`), PLANS, match) : []
    return [key, found.map((row) => ({ ...row, long: Number(row.pages) >= overview.long_pdf_pages }))]
  })))
}

// The same statement as the approved-documents route; its other columns are in the saved list.
const APPROVED = `SELECT approved_id, page, snippet(page_search, 2, '', '', ' … ', 24) AS snippet
  FROM page_search WHERE page_search MATCH ? ORDER BY rank LIMIT 100`

export async function searchApproved(root: string, documents: { id: string }[], query: string) {
  const byId = new Map(documents.map((document) => [document.id, document]))
  return rows(await open(`${root}index/approved.sqlite`), APPROVED, words(query, ' '))
    .map(({ approved_id, page, snippet }) => ({ ...byId.get(String(approved_id)), page: Number(page), snippet }))
}
