import { useCallback, useEffect, useMemo, useState } from 'react'

interface PromotionRow {
  id: string
  family: string
  document_id: string
  run_id: string
  created_at: string
  blockers: string[]
  promoted: boolean
  destination: string | null
}

async function parse<T>(res: Response): Promise<T> {
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`)
  return res.json() as Promise<T>
}

export function PromotionTab() {
  const [rows, setRows] = useState<PromotionRow[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [onlyReady, setOnlyReady] = useState(true)

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setRows(await parse<PromotionRow[]>(await fetch('/api/promotion')))
    } catch (err) {
      setError(String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const promote = async (row: PromotionRow) => {
    const ok = window.confirm(
      `Promote ${row.id} into reviewed/ (production)?\n\nThis copies the run into the gold layer and cannot be undone from this UI.`,
    )
    if (!ok) return
    setBusy(row.id)
    setError(null)
    setMessage(null)
    try {
      const res = await parse<{ destination: string }>(
        await fetch('/api/promotion', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ run: row.id }),
        }),
      )
      setMessage(`Promoted to reviewed/${res.destination}`)
      await load()
    } catch (err) {
      setError(String(err))
    } finally {
      setBusy(null)
    }
  }

  const visible = useMemo(() => {
    const q = search.trim().toLowerCase()
    return rows.filter((r) => {
      if (onlyReady && (r.promoted || r.blockers.length > 0)) return false
      return !q || r.id.toLowerCase().includes(q)
    })
  }, [rows, search, onlyReady])

  const ready = rows.filter((r) => !r.promoted && r.blockers.length === 0).length

  return (
    <section className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm text-slate-600">
          {rows.length} runs · {ready} ready to promote · {rows.filter((r) => r.promoted).length} promoted. Promotion
          re-runs the full gate server-side; the status shown here is only a pre-check.
        </p>
        <div className="flex items-center gap-3 text-xs">
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={onlyReady} onChange={(e) => setOnlyReady(e.target.checked)} />
            Only ready
          </label>
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter runs…"
            className="rounded-lg border border-slate-300 px-2.5 py-1.5"
          />
          <button
            type="button"
            onClick={() => void load()}
            className="rounded-lg bg-slate-900 px-3 py-1.5 font-semibold text-white hover:bg-slate-800"
          >
            Refresh
          </button>
        </div>
      </div>

      {error && <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">{error}</div>}
      {message && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">{message}</div>
      )}

      {loading ? (
        <p className="p-6 text-center text-sm text-slate-500">Loading runs…</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 text-slate-500">
              <tr>
                <th className="py-2 pr-3">Run</th>
                <th className="py-2 pr-3">Created</th>
                <th className="py-2 pr-3">Gate</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody>
              {visible.map((r) => (
                <tr key={r.id} className="border-b border-slate-100 align-top">
                  <td className="py-2 pr-3 font-mono break-all">{r.id}</td>
                  <td className="py-2 pr-3 whitespace-nowrap">{r.created_at.slice(0, 19)}</td>
                  <td className="py-2 pr-3">
                    {r.promoted ? (
                      <span className="rounded bg-sky-100 px-2 py-0.5 text-sky-800">Promoted → {r.destination}</span>
                    ) : r.blockers.length === 0 ? (
                      <span className="rounded bg-emerald-100 px-2 py-0.5 text-emerald-800">Ready</span>
                    ) : (
                      <span className="text-rose-700">{r.blockers.join('; ')}</span>
                    )}
                  </td>
                  <td className="py-2 text-right">
                    <button
                      type="button"
                      disabled={r.promoted || r.blockers.length > 0 || busy !== null}
                      onClick={() => void promote(r)}
                      className="rounded-lg bg-sky-600 px-3 py-1.5 font-semibold text-white hover:bg-sky-700 disabled:opacity-40"
                    >
                      {busy === r.id ? 'Promoting…' : 'Promote'}
                    </button>
                  </td>
                </tr>
              ))}
              {visible.length === 0 && (
                <tr>
                  <td colSpan={4} className="py-6 text-center text-slate-500">
                    No runs match.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
