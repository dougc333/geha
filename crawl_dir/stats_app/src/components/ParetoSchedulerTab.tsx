import { useState } from 'react'
import { recomputeSchedule } from '../rawApi'
import { useAuth } from '../useAuth'
import type { IngestionSchedule, RawAnalysisBundle } from '../rawTypes'

interface Props {
  bundle: RawAnalysisBundle
  onScheduleUpdated: (schedule: IngestionSchedule) => void
}

export function ParetoSchedulerTab({ bundle, onScheduleUpdated }: Props) {
  const { summary, pareto } = bundle.analysis
  const schedule = bundle.schedule

  const [workers, setWorkers] = useState(schedule.params.workers)
  const [shardSize, setShardSize] = useState(schedule.params.shard_size)
  const [shardThreshold, setShardThreshold] = useState(schedule.params.shard_threshold)
  const [secNative, setSecNative] = useState(schedule.params.sec_native_page)
  const [secOcr, setSecOcr] = useState(schedule.params.sec_ocr_page)
  const [busy, setBusy] = useState(false)
  const canScan = useAuth().can('corpus.scan')

  const top20 = pareto.shares.top_20pct
  const top10 = pareto.shares.top_10pct
  const top5 = pareto.shares.top_5pct

  const handleRecalc = async () => {
    setBusy(true)
    try {
      const next = await recomputeSchedule({
        workers,
        shard_size: shardSize,
        shard_threshold: shardThreshold,
        sec_native_page: secNative,
        sec_ocr_page: secOcr,
      })
      onScheduleUpdated(next)
    } finally {
      setBusy(false)
    }
  }

  const handleExportSchedule = () => {
    const blob = new Blob([JSON.stringify(schedule, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'ingestion_schedule.json'
    a.click()
    URL.revokeObjectURL(url)
  }

  // SVG Lorenz curve points (viewBox 0..420 x 0..220)
  const lorenzPath = pareto.lorenz
    .map((pt, i) => `${i === 0 ? 'M' : 'L'} ${(40 + pt.pdf_pct * 3.5).toFixed(1)} ${(190 - pt.page_pct * 1.65).toFixed(1)}`)
    .join(' ')
  const bytePath = pareto.lorenz
    .map((pt, i) => `${i === 0 ? 'M' : 'L'} ${(40 + pt.pdf_pct * 3.5).toFixed(1)} ${(190 - pt.byte_pct * 1.65).toFixed(1)}`)
    .join(' ')

  // SVG Zipf log-log bounds
  const maxLogR = Math.max(1, ...pareto.zipf_points.map((p) => p.log_rank))
  const maxLogP = Math.max(1, ...pareto.zipf_points.map((p) => p.log_pages))

  const maxBucketPages = Math.max(1, ...pareto.buckets.map((b) => b.page_count))

  return (
    <div className="grid gap-5">
      {/* KPI Cards */}
      <section className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-6">
        <div className="rounded-xl border border-slate-200 bg-white p-3.5">
          <div className="text-xs font-medium text-slate-500">Raw PDFs</div>
          <div className="mt-1 text-2xl font-bold">{summary.total_pdfs}</div>
          <div className="text-xs text-slate-500">{summary.unique_sha256} unique SHA-256</div>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-3.5">
          <div className="text-xs font-medium text-slate-500">Total Pages</div>
          <div className="mt-1 text-2xl font-bold">{summary.total_pages.toLocaleString()}</div>
          <div className="text-xs text-slate-500">
            med {pareto.median_pages} · mean {pareto.mean_pages}
          </div>
        </div>
        <div className="rounded-xl border border-sky-200 bg-sky-50/60 p-3.5">
          <div className="text-xs font-medium text-sky-700">Pareto Top 20%</div>
          <div className="mt-1 text-2xl font-bold text-sky-900">{top20?.page_share_pct ?? 0}%</div>
          <div className="text-xs text-sky-700">
            {top20?.pdf_count ?? 0} PDFs (≥{top20?.min_pages_cutoff ?? 0}p)
          </div>
        </div>
        <div className="rounded-xl border border-indigo-200 bg-indigo-50/60 p-3.5">
          <div className="text-xs font-medium text-indigo-700">Power-Law Tail</div>
          <div className="mt-1 text-2xl font-bold text-indigo-900">
            α = {pareto.hill_alpha ?? '—'}
          </div>
          <div className="text-xs text-indigo-700">
            Zipf {pareto.zipf_slope} (R²={pareto.zipf_r2})
          </div>
        </div>
        <div className="rounded-xl border border-amber-200 bg-amber-50/60 p-3.5">
          <div className="text-xs font-medium text-amber-800">Exact / Shingle Dups</div>
          <div className="mt-1 text-2xl font-bold text-amber-900">
            {summary.exact_dup_groups} / {summary.shingle_near_dup_pairs}
          </div>
          <div className="text-xs text-amber-800">{summary.material_diff_pairs} material-diff pairs</div>
        </div>
        <div className="rounded-xl border border-rose-200 bg-rose-50/60 p-3.5">
          <div className="text-xs font-medium text-rose-700">Flagged OCR Pages</div>
          <div className="mt-1 text-2xl font-bold text-rose-900">{summary.ocr_pages}</div>
          <div className="text-xs text-rose-700">across {summary.ocr_pdfs} PDFs</div>
        </div>
      </section>

      {/* Pareto Lorenz Curve + Zipf Log-Log Plot */}
      <section className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-800">Pareto / Lorenz Concentration Curve</h2>
            <span className="text-xs text-slate-500">
              Top 5%: <strong>{top5?.page_share_pct}%</strong> · Top 10%: <strong>{top10?.page_share_pct}%</strong> ·
              Top 20%: <strong>{top20?.page_share_pct}%</strong>
            </span>
          </div>
          <svg viewBox="0 0 420 220" className="mt-3 w-full">
            {/* Axes */}
            <line x1="40" y1="25" x2="40" y2="190" stroke="#cbd5e1" strokeWidth="1" />
            <line x1="40" y1="190" x2="390" y2="190" stroke="#cbd5e1" strokeWidth="1" />
            {/* Uniform diagonal */}
            <line x1="40" y1="190" x2="390" y2="25" stroke="#94a3b8" strokeWidth="1" strokeDasharray="4 4" />
            {/* 20% vertical marker */}
            <line x1="110" y1="25" x2="110" y2="190" stroke="#0284c7" strokeWidth="1" strokeDasharray="3 3" />
            <text x="114" y="38" fontSize="10" fill="#0284c7" fontWeight="600">
              Top 20% → {top20?.page_share_pct}% pages
            </text>
            {/* Bytes curve */}
            <path d={bytePath} fill="none" stroke="#94a3b8" strokeWidth="2" />
            {/* Pages curve */}
            <path d={lorenzPath} fill="none" stroke="#0284c7" strokeWidth="2.8" />
            <text x="180" y="212" fontSize="10" fill="#475569">
              Cumulative % of PDFs (sorted largest first)
            </text>
            <text x="6" y="110" fontSize="10" fill="#475569" transform="rotate(-90 12 110)">
              % of Pages
            </text>
            <text x="310" y="182" fontSize="9.5" fill="#0284c7">
              — Pages
            </text>
            <text x="352" y="182" fontSize="9.5" fill="#64748b">
              — Bytes
            </text>
          </svg>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-800">Zipf Log-Log Rank vs. Page Count</h2>
            <span className="text-xs text-slate-500">
              slope = <strong>{pareto.zipf_slope}</strong> · R² = <strong>{pareto.zipf_r2}</strong> · Hill α ={' '}
              <strong>{pareto.hill_alpha}</strong>
            </span>
          </div>
          <svg viewBox="0 0 420 220" className="mt-3 w-full">
            <line x1="40" y1="25" x2="40" y2="190" stroke="#cbd5e1" strokeWidth="1" />
            <line x1="40" y1="190" x2="390" y2="190" stroke="#cbd5e1" strokeWidth="1" />
            {pareto.zipf_points.map((pt) => {
              const cx = 40 + (pt.log_rank / maxLogR) * 345
              const cy = 190 - (pt.log_pages / maxLogP) * 160
              return (
                <circle key={pt.rank} cx={cx} cy={cy} r="3.2" fill="#4f46e5" opacity="0.8">
                  <title>
                    Rank #{pt.rank}: {pt.rel_path} ({pt.pages} pages)
                  </title>
                </circle>
              )
            })}
            <text x="175" y="212" fontSize="10" fill="#475569">
              log10(Rank) · Max: {pareto.max_pages}p
            </text>
            <text x="6" y="110" fontSize="10" fill="#475569" transform="rotate(-90 12 110)">
              log10(Pages)
            </text>
          </svg>
        </div>
      </section>

      {/* Length Buckets */}
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <h2 className="text-sm font-semibold text-slate-800">Document Length Buckets (Why Page Sharding Is Required)</h2>
        <div className="mt-3 grid gap-2">
          {pareto.buckets.map((b) => (
            <div key={b.label} className="grid grid-cols-[75px_1fr_140px] items-center gap-3 text-xs">
              <span className="font-mono font-semibold text-slate-700">{b.label} p</span>
              <div className="h-5 overflow-hidden rounded bg-slate-100">
                <div
                  className="h-full rounded bg-sky-600"
                  style={{ width: `${Math.max(1, (b.page_count / maxBucketPages) * 100)}%` }}
                />
              </div>
              <span className="text-right font-mono text-slate-600">
                {b.pdf_count} PDFs · {b.page_count.toLocaleString()}p ({b.page_pct}%)
              </span>
            </div>
          ))}
        </div>
      </section>

      {/* Interactive 6-Queue LPT Workflow Scheduler */}
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-bold text-slate-900">Next-Step Ingestion Workflow Scheduler (LPT + Sharding)</h2>
            <p className="text-xs text-slate-500">
              Automatically routes every PDF to its specialized <code>crawl_dir</code> harness, skips marked duplicates,
              shards heavy-tail PDFs via <code>cache/page-splits/</code>, and isolates OCR pages.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleRecalc}
              disabled={busy || !canScan}
              className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
            >
              {busy ? 'Scheduling…' : 'Recalculate Schedule'}
            </button>
            <button
              type="button"
              onClick={handleExportSchedule}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              Export ingestion_schedule.json
            </button>
          </div>
        </div>

        {/* Sliders / Inputs */}
        <div className="mt-4 grid grid-cols-2 gap-3 rounded-lg bg-slate-50 p-3 text-xs sm:grid-cols-5">
          <label className="grid gap-1">
            <span className="font-medium text-slate-600">Workers: {workers}</span>
            <input type="range" min={1} max={16} value={workers} onChange={(e) => setWorkers(Number(e.target.value))} />
          </label>
          <label className="grid gap-1">
            <span className="font-medium text-slate-600">Shard size: {shardSize}p</span>
            <input
              type="range"
              min={5}
              max={60}
              step={5}
              value={shardSize}
              onChange={(e) => setShardSize(Number(e.target.value))}
            />
          </label>
          <label className="grid gap-1">
            <span className="font-medium text-slate-600">Shard threshold: ≥{shardThreshold}p</span>
            <input
              type="range"
              min={15}
              max={100}
              step={5}
              value={shardThreshold}
              onChange={(e) => setShardThreshold(Number(e.target.value))}
            />
          </label>
          <label className="grid gap-1">
            <span className="font-medium text-slate-600">Native sec/page</span>
            <input
              type="number"
              step="0.05"
              min="0.05"
              value={secNative}
              onChange={(e) => setSecNative(Number(e.target.value))}
              className="rounded border border-slate-300 bg-white px-2 py-1 font-mono"
            />
          </label>
          <label className="grid gap-1">
            <span className="font-medium text-slate-600">OCR sec/page</span>
            <input
              type="number"
              step="0.5"
              min="0.5"
              value={secOcr}
              onChange={(e) => setSecOcr(Number(e.target.value))}
              className="rounded border border-slate-300 bg-white px-2 py-1 font-mono"
            />
          </label>
        </div>

        {/* Makespan Summary */}
        <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-lg border border-slate-200 p-3">
            <div className="text-xs text-slate-500">Naive 1-PDF/Job Makespan</div>
            <div className="font-mono text-lg font-bold text-slate-700">
              {schedule.makespan.naive_1pdf_per_job_sec}s
            </div>
          </div>
          <div className="rounded-lg border border-emerald-200 bg-emerald-50/60 p-3">
            <div className="text-xs text-emerald-700">LPT Sharded + Dedup Makespan</div>
            <div className="font-mono text-lg font-bold text-emerald-900">
              {schedule.makespan.lpt_sharded_dedup_sec}s ({schedule.makespan.speedup_ratio}×)
            </div>
          </div>
          <div className="rounded-lg border border-sky-200 bg-sky-50/60 p-3">
            <div className="text-xs text-sky-700">Skipped Duplicate Pages ($0)</div>
            <div className="font-mono text-lg font-bold text-sky-900">
              {schedule.makespan.skipped_duplicate_pages} pages
            </div>
          </div>
          <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3">
            <div className="text-xs text-amber-800">Isolated OCR Pages</div>
            <div className="font-mono text-lg font-bold text-amber-900">
              {schedule.makespan.ocr_pages_isolated} pages
            </div>
          </div>
        </div>

        {/* Queue Table */}
        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
              <tr>
                <th className="px-3 py-2">Queue</th>
                <th className="px-3 py-2">Target Harness / Pipeline</th>
                <th className="px-3 py-2 text-right">PDFs</th>
                <th className="px-3 py-2 text-right">Pages</th>
                <th className="px-3 py-2 text-right">Work Units</th>
                <th className="px-3 py-2 text-right">Est. CPU (s)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {schedule.queues.map((q) => (
                <tr key={q.queue} className="hover:bg-slate-50">
                  <td className="px-3 py-2 font-mono font-semibold text-slate-800">{q.queue}</td>
                  <td className="px-3 py-2 text-slate-600">{q.harness}</td>
                  <td className="px-3 py-2 text-right font-mono">{q.pdf_count}</td>
                  <td className="px-3 py-2 text-right font-mono">{q.total_pages.toLocaleString()}</td>
                  <td className="px-3 py-2 text-right font-mono">{q.work_units}</td>
                  <td className="px-3 py-2 text-right font-mono">{q.est_cpu_sec}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}
