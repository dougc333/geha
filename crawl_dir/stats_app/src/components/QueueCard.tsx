import { useCallback, useEffect, useState } from 'react'
import { apiJson, errorText } from '../http'
import { card, errorBox, secondary } from '../ui'
import { useAuth } from '../useAuth'

type Job = { id: number; title: string; pages: number | null; running: boolean; estimate: number; remaining: number }

/** 95 → "1:35" */
const clock = (seconds: number) => {
  const whole = Math.max(0, Math.round(seconds))
  const [hours, minutes, rest] = [Math.floor(whole / 3600), Math.floor(whole / 60) % 60, String(whole % 60).padStart(2, '0')]
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${rest}` : `${minutes}:${rest}`
}
const pages = (job: Job) => (job.pages ? `${job.pages} ${job.pages === 1 ? 'page' : 'pages'}` : '')

/** What Docling is working on, with a countdown, and what comes next. Hidden while the queue is empty. */
export function QueueCard({ refresh, onChange }: { refresh: unknown; onChange: () => void }) {
  const { can } = useAuth()
  const [queue, setQueue] = useState<{ jobs: Job[]; learned_from: number; at: number } | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(
    () => apiJson<{ jobs: Job[]; learned_from: number }>('/api/pipeline/queue')
      .then((next) => { setNow(Date.now()); setQueue({ ...next, at: Date.now() }) })
      .catch((err) => setError(errorText(err))),
    [],
  )
  useEffect(() => void load(), [load, refresh])
  const busy = (queue?.jobs.length ?? 0) > 0
  useEffect(() => {
    if (!busy) return
    const tick = window.setInterval(() => setNow(Date.now()), 1000)
    const poll = window.setInterval(() => void load(), 3000)
    return () => { window.clearInterval(tick); window.clearInterval(poll) }
  }, [busy, load])

  const remove = async (job: Job) => {
    setError(null)
    try {
      await apiJson('/api/pipeline/unqueue', { method: 'POST', body: { id: job.id } })
    } catch (err) {
      setError(errorText(err))
    }
    await load()
    onChange()
  }

  if (!queue || !busy) return error ? <p role="alert" className={errorBox}>{error}</p> : null
  const current = queue.jobs.find((job) => job.running)
  const waiting = queue.jobs.filter((job) => !job.running)
  const left = current ? current.remaining - (now - queue.at) / 1000 : 0
  const total = Math.max(0, left) + waiting.reduce((sum, job) => sum + job.estimate, 0)
  const startsIn = waiting.map((_, i) => Math.max(0, left) + waiting.slice(0, i).reduce((sum, job) => sum + job.estimate, 0))
  return (
    <section className={`${card} sticky top-2 z-10 shadow-lg`} aria-label="Docling queue">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="font-bold">Docling queue: {queue.jobs.length} {queue.jobs.length === 1 ? 'document' : 'documents'}</h2>
        <p className="text-sm text-slate-600">
          All done in about <span className="font-semibold tabular-nums">{clock(total)}</span>, around {new Date(now + total * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' })}
        </p>
      </div>
      {error && <p role="alert" className={errorBox}>{error}</p>}
      {current && (
        <div className="rounded-lg border border-sky-200 bg-sky-50 p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <p className="min-w-0 text-sm font-semibold break-words">{current.title} <span className="font-normal text-slate-600">{pages(current)}</span></p>
            <p role="timer" className="text-lg font-bold tabular-nums">{left > 0 ? clock(left) : 'Almost done…'}</p>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-sky-100">
            <div className="h-full rounded-full bg-sky-600 transition-[width] duration-1000 ease-linear" style={{ width: `${Math.min(97, Math.max(3, 100 - (left / current.estimate) * 100))}%` }} />
          </div>
          {left <= 0 && <p className="mt-1 text-xs text-slate-600">Taking {clock(-left)} longer than estimated.</p>}
        </div>
      )}
      {waiting.length > 0 && (
        <ol className="grid max-h-44 gap-1 overflow-y-auto text-sm">
          {waiting.map((job, i) => (
            <li key={job.id} className="flex flex-wrap items-center gap-x-3 border-b border-slate-100 py-1.5">
              <span className="w-6 text-right text-slate-500 tabular-nums">{i + 1}</span>
              <span className="min-w-0 flex-1 break-words">{job.title}</span>
              <span className="text-xs text-slate-500 tabular-nums">{pages(job)} · takes about {clock(job.estimate)} · starts in {clock(startsIn[i])}</span>
              {can('runs.start') && <button type="button" className={secondary} aria-label={`Remove ${job.title} from the queue`} onClick={() => void remove(job)}>Remove</button>}
            </li>
          ))}
        </ol>
      )}
      <p className="text-xs text-slate-500">
        Documents run one at a time. {queue.learned_from > 0 ? `Times are estimated from pages and your last ${queue.learned_from === 1 ? 'run' : `${queue.learned_from} runs`}.` : 'Times are estimated from pages, and improve after the first run.'} Restarting the server clears the queue.
      </p>
    </section>
  )
}
