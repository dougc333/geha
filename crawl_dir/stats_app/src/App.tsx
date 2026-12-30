import { useCallback, useEffect, useState } from 'react'
import { AuditTab, UsersTab } from './components/AdminTabs'
import { ChunkReviewTab } from './components/ChunkReviewTab'
import { ApprovedTab } from './components/ApprovedTab'
import { ChangePassword } from './components/AuthGate'
import { DirectoryReviewTab } from './components/DirectoryReviewTab'
import { DuplicateShingleTab } from './components/DuplicateShingleTab'
import { PlanIndexesTab, PlanSearchTab } from './components/PlanTabs'
import { GuideTab } from './components/GuideTab'
import { HarnessTab } from './components/HarnessTab'
import { JsonInspectorTab } from './components/JsonInspectorTab'
import { LabelsTab } from './components/LabelsTab'
import { ParetoSchedulerTab } from './components/ParetoSchedulerTab'
import { PipelineTab } from './components/PipelineTab'
import { READ_ONLY, errorText } from './http'
import { recordedAt } from './saved'
import { fetchRawAnalysis, saveReviewUpdates, scanRawAnalysis } from './rawApi'
import type { ReviewUpdateInput } from './rawApi'
import type { IngestionSchedule, RawAnalysisBundle } from './rawTypes'
import { secondary } from './ui'
import { useAuth } from './useAuth'
import { useRoute } from './useRoute'

type TabId =
  | 'pipeline' | 'harness' | 'guides' | 'chunks' | 'indexes' | 'search' | 'state-machine' | 'approved' | 'pareto' | 'directory' | 'duplicates' | 'json' | 'labels' | 'users' | 'audit'
const RAW_TABS: TabId[] = ['pareto', 'directory', 'duplicates', 'json']

const TABS: { id: TabId; label: string; needs: string }[] = [
  { id: 'pipeline', label: 'Pipeline', needs: 'runs.read' },
  { id: 'harness', label: 'Harness / Spec', needs: 'runs.read' },
  { id: 'guides', label: 'Guide Footnotes', needs: 'runs.read' },
  { id: 'chunks', label: 'Chunk Review', needs: 'runs.read' },
  { id: 'indexes', label: 'BM25 Indexes', needs: 'runs.read' },
  { id: 'search', label: 'BM25 Search', needs: 'runs.read' },
  { id: 'state-machine', label: 'State Machine RAG', needs: 'runs.read' },
  { id: 'approved', label: 'Approved Documents', needs: 'approved.read' },
  { id: 'pareto', label: 'Pareto & Workflow Scheduler', needs: 'runs.read' },
  { id: 'directory', label: 'Directory & Download Review', needs: 'runs.read' },
  { id: 'duplicates', label: 'Duplicate Hashes & Shingling', needs: 'runs.read' },
  { id: 'json', label: 'JSON Inspector', needs: 'runs.read' },
  { id: 'labels', label: 'Labels', needs: 'labels.manage' },
  { id: 'users', label: 'Users', needs: 'users.manage' },
  { id: 'audit', label: 'Audit Log', needs: 'audit.read' },
]

export default function App() {
  const { me, can, signOut } = useAuth()
  const [changingPassword, setChangingPassword] = useState(false)
  const route = useRoute()
  // The State Machine RAG tab is empty for now, so the website leaves it out.
  const tabs = TABS.filter((t) => can(t.needs) && !(READ_ONLY && t.id === 'state-machine'))
  const activeTab = tabs.find((t) => t.id === route.tab)?.id ?? tabs[0].id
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
      setError(errorText(err))
    } finally {
      setLoading(false)
    }
  }, [])

  const readsRuns = can('runs.read')
  useEffect(() => {
    if (readsRuns) void loadRaw()
  }, [loadRaw, readsRuns])

  const handleRescan = useCallback(
    async (params: { shingle_k: number; min_jaccard: number; min_containment: number }) => {
      setRescanning(true)
      setError(null)
      try {
        const fresh = await scanRawAnalysis(params)
        setBundle(fresh)
      } catch (err) {
        setError(errorText(err))
      } finally {
        setRescanning(false)
      }
    },
    [],
  )

  const handleSaveReviews = useCallback(async (updates: ReviewUpdateInput[]) => {
    setError(null)
    try {
      const res = await saveReviewUpdates(updates)
      setBundle((prev) =>
        prev ? { ...prev, decisions: res.decisions, schedule: res.schedule ?? prev.schedule } : prev,
      )
    } catch (err) {
      setError(errorText(err))
    }
  }, [])

  const handleScheduleUpdated = useCallback((schedule: IngestionSchedule) => {
    setBundle((prev) => (prev ? { ...prev, schedule } : prev))
  }, [])

  if (changingPassword)
    return (
      <ChangePassword required={false} onDone={() => void signOut()} onCancel={() => setChangingPassword(false)} />
    )

  return (
      <main className="mx-auto grid max-w-7xl gap-5 px-4 py-6 text-slate-900 sm:px-6">
        <header className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight">GEHA Corpus(crawl_dir) Analysis &amp; Table Workflow</h1>
            <p className="mt-1 text-sm text-slate-600">
              Pareto/Zipf concentration, 5-tier whole-file deduplication &amp; shingling, directory/download review,
              JSON inspection, and LPT workflow scheduling for <code>crawl_dir/raw</code> + <code>crawl_dir/runs</code>.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            {READ_ONLY ? (
              <p className="text-slate-600">
                Read-only copy, recorded {new Date(recordedAt()).toLocaleDateString()}. This is not a GEHA website.
              </p>
            ) : (
              <>
                <span className="text-slate-600">{me.username} · {me.role}</span>
                <button type="button" className={secondary} onClick={() => setChangingPassword(true)}>Change password</button>
                <button type="button" className={secondary} onClick={() => void signOut()}>Sign out</button>
              </>
            )}
          {RAW_TABS.includes(activeTab) && can('corpus.scan') && (
            <button
              type="button"
              disabled={rescanning}
              onClick={() => void handleRescan({ shingle_k: 5, min_jaccard: 0.25, min_containment: 0.6 })}
              className="rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {rescanning ? 'Scanning crawl_dir/raw…' : 'Rescan crawl_dir/raw'}
            </button>
          )}
          </div>
        </header>

        {/* Top Navigation Tabs */}
        <nav className="flex flex-wrap gap-1.5 border-b border-slate-200 pb-2">
          {tabs.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => route.go(t.id)}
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

        {activeTab === 'pipeline' ? (
          <PipelineTab />
        ) : activeTab === 'harness' ? (
          <HarnessTab />
        ) : activeTab === 'guides' ? (
          <GuideTab />
        ) : activeTab === 'chunks' ? (
          <ChunkReviewTab />
        ) : activeTab === 'indexes' ? (
          <PlanIndexesTab />
        ) : activeTab === 'search' ? (
          <PlanSearchTab />
        ) : activeTab === 'state-machine' ? null : activeTab === 'approved' ? (
          <ApprovedTab />
        ) : activeTab === 'labels' ? (
          <LabelsTab />
        ) : activeTab === 'users' ? (
          <UsersTab />
        ) : activeTab === 'audit' ? (
          <AuditTab />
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
              disabled={rescanning || !can('corpus.scan')}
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
  )
}
