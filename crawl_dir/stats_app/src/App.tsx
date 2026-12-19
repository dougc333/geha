import { useCallback, useEffect, useState } from 'react'
import { ChunkTable } from './components/ChunkTable'
import { DirectoryReviewTab } from './components/DirectoryReviewTab'
import { DuplicateShingleTab } from './components/DuplicateShingleTab'
import { JsonInspectorTab } from './components/JsonInspectorTab'
import { ParetoSchedulerTab } from './components/ParetoSchedulerTab'
import { PromotionTab } from './components/PromotionTab'
import { RunSelector } from './components/RunSelector'
import { StatusBar } from './components/StatusBar'
import { SummaryCards } from './components/SummaryCards'
import { fetchRawAnalysis, saveReviewUpdates, scanRawAnalysis } from './rawApi'
import type { ReviewUpdateInput } from './rawApi'
import type { IngestionSchedule, RawAnalysisBundle } from './rawTypes'
import { StatsProvider } from './store'

type TabId = 'pareto' | 'directory' | 'duplicates' | 'json' | 'run_stats' | 'promotion'

const TABS: { id: TabId; label: string }[] = [
  { id: 'pareto', label: 'Pareto & Workflow Scheduler' },
  { id: 'directory', label: 'Directory & Download Review' },
  { id: 'duplicates', label: 'Duplicate Hashes & Shingling' },
  { id: 'json', label: 'JSON Inspector' },
  { id: 'run_stats', label: 'Run Chunk Stats' },
  { id: 'promotion', label: 'Promotion (Silver → Gold)' },
]

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>('pareto')
  const [bundle, setBundle] = useState<RawAnalysisBundle | null>(null)
  const [loading, setLoading] = useState(true)
  const [rescanning, setRescanning] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const loadRaw = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const cached = await fetchRawAnalysis()
      setBundle(cached)
    } catch (err) {
      setError(String(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadRaw()
  }, [loadRaw])

  const handleRescan = useCallback(
    async (params: { shingle_k: number; min_jaccard: number; min_containment: number }) => {
      setRescanning(true)
      setError(null)
      try {
        const fresh = await scanRawAnalysis(params)
        setBundle(fresh)
      } catch (err) {
        setError(String(err))
      } finally {
        setRescanning(false)
      }
    },
    [],
  )

  const handleSaveReviews = useCallback(async (updates: ReviewUpdateInput[]) => {
    const res = await saveReviewUpdates(updates)
    setBundle((prev) =>
      prev
        ? {
            ...prev,
            decisions: res.decisions,
            schedule: res.schedule ?? prev.schedule,
          }
        : prev,
    )
  }, [])

  const handleScheduleUpdated = useCallback((schedule: IngestionSchedule) => {
    setBundle((prev) => (prev ? { ...prev, schedule } : prev))
  }, [])

  return (
    <StatsProvider>
      <main className="mx-auto grid max-w-7xl gap-5 px-4 py-6 text-slate-900 sm:px-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">Corpus(crawl_dir) Analysis &amp; PreIngestion Planner</h1>
            <p className="mt-1 text-sm text-slate-600">
              Pareto/Zipf concentration, 5-tier whole-file deduplication &amp; shingling, directory/download review,
              JSON inspection, and LPT workflow scheduling for <code>crawl_dir/raw</code> + <code>crawl_dir/runs</code>.
            </p>
          </div>
          {activeTab !== 'run_stats' && activeTab !== 'promotion' && (
            <button
              type="button"
              disabled={rescanning}
              onClick={() => void handleRescan({ shingle_k: 5, min_jaccard: 0.25, min_containment: 0.6 })}
              className="rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {rescanning ? 'Scanning crawl_dir/raw…' : 'Rescan crawl_dir/raw'}
            </button>
          )}
        </header>

        {/* Top Navigation Tabs */}
        <nav className="flex flex-wrap gap-1.5 border-b border-slate-200 pb-2">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`rounded-lg px-3.5 py-2 text-xs font-semibold transition ${
                activeTab === t.id
                  ? 'bg-sky-600 text-white shadow-xs'
                  : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
              }`}
            >
              {t.label}
            </button>
          ))}
        </nav>

        {error && <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">{error}</div>}

        {activeTab === 'run_stats' ? (
          <>
            <section className="grid gap-4 rounded-xl border border-slate-200 bg-white p-4">
              <RunSelector />
              <StatusBar />
            </section>
            <SummaryCards />
            <ChunkTable />
          </>
        ) : activeTab === 'promotion' ? (
          <PromotionTab />
        ) : activeTab === 'json' ? (
          <JsonInspectorTab />
        ) : loading ? (
          <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500">
            Loading cached raw-corpus analysis…
          </div>
        ) : !bundle ? (
          <div className="grid place-items-center gap-3 rounded-xl border border-slate-200 bg-white p-10 text-center">
            <p className="text-sm text-slate-600">No cached raw-corpus analysis found yet.</p>
            <button
              type="button"
              disabled={rescanning}
              onClick={() => void handleRescan({ shingle_k: 5, min_jaccard: 0.25, min_containment: 0.6 })}
              className="rounded-lg bg-sky-600 px-4 py-2 text-xs font-semibold text-white hover:bg-sky-700"
            >
              {rescanning ? 'Scanning…' : 'Run 5-Tier Scan on crawl_dir/raw'}
            </button>
          </div>
        ) : activeTab === 'pareto' ? (
          <ParetoSchedulerTab bundle={bundle} onScheduleUpdated={handleScheduleUpdated} />
        ) : activeTab === 'directory' ? (
          <DirectoryReviewTab bundle={bundle} onSaveReviews={handleSaveReviews} />
        ) : (
          <DuplicateShingleTab
            bundle={bundle}
            rescanning={rescanning}
            onRescan={handleRescan}
            onSaveReviews={handleSaveReviews}
          />
        )}
      </main>
    </StatsProvider>
  )
}
