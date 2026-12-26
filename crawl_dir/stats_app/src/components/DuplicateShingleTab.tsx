import { useMemo, useState } from 'react'
import type { ReviewUpdateInput } from '../rawApi'
import type { DuplicateCluster, RawAnalysisBundle, ShinglePair } from '../rawTypes'
import { useAuth } from '../useAuth'

interface Props {
  bundle: RawAnalysisBundle
  rescanning: boolean
  onRescan: (params: { shingle_k: number; min_jaccard: number; min_containment: number }) => Promise<void>
  onSaveReviews: (updates: ReviewUpdateInput[]) => Promise<void>
}

export function DuplicateShingleTab({ bundle, rescanning, onRescan, onSaveReviews }: Props) {
  const { can } = useAuth()
  const { params } = bundle.analysis
  const { duplicate_clusters, shingle_pairs, decisions } = bundle

  const [shingleK, setShingleK] = useState(params.shingle_k)
  const [minJaccard, setMinJaccard] = useState(params.min_jaccard)
  const [minContainment, setMinContainment] = useState(params.min_containment)
  const [tierFilter, setTierFilter] = useState<string>('all')
  const [relationFilter, setRelationFilter] = useState<string>('all')
  const [selectedPairId, setSelectedPairId] = useState<string | null>(shingle_pairs[0]?.pair_id ?? null)
  const [saving, setSaving] = useState(false)
  const locked = saving || !can('review.write')

  const filteredPairs = useMemo(() => {
    return shingle_pairs.filter((p) => {
      if (tierFilter !== 'all' && !p.tiers.includes(tierFilter)) return false
      if (relationFilter !== 'all' && p.relation !== relationFilter) return false
      return true
    })
  }, [shingle_pairs, tierFilter, relationFilter])

  const activePair: ShinglePair | null =
    filteredPairs.find((p) => p.pair_id === selectedPairId) ?? filteredPairs[0] ?? null

  const promoteCanonical = async (cluster: DuplicateCluster, canonicalPath: string) => {
    setSaving(true)
    try {
      const updates: ReviewUpdateInput[] = cluster.members.map((m) =>
        m === canonicalPath
          ? { rel_path: m, status: 'keep_canonical', canonical_of: '' }
          : { rel_path: m, status: 'duplicate_skip', canonical_of: canonicalPath },
      )
      await onSaveReviews(updates)
    } finally {
      setSaving(false)
    }
  }

  const markPairDecision = async (pair: ShinglePair, mode: 'dup_b_of_a' | 'distinct_revision') => {
    setSaving(true)
    try {
      if (mode === 'dup_b_of_a') {
        await onSaveReviews([
          { rel_path: pair.file_a, status: 'keep_canonical' },
          { rel_path: pair.file_b, status: 'duplicate_skip', canonical_of: pair.file_a },
        ])
      } else {
        await onSaveReviews([
          { rel_path: pair.file_a, status: 'distinct_revision' },
          { rel_path: pair.file_b, status: 'distinct_revision' },
        ])
      }
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="grid gap-5">
      {/* Shingling & Detection Controls */}
      <section className="flex flex-wrap items-end justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 text-xs">
        <div className="flex flex-wrap items-end gap-4">
          <label className="grid gap-1">
            <span className="font-semibold text-slate-600">Shingle k-words</span>
            <select
              value={shingleK}
              onChange={(e) => setShingleK(Number(e.target.value))}
              className="rounded border border-slate-300 bg-white px-2.5 py-1.5 font-mono"
            >
              <option value={3}>k = 3 (sensitive)</option>
              <option value={5}>k = 5 (recommended)</option>
              <option value={7}>k = 7 (strict)</option>
            </select>
          </label>
          <label className="grid gap-1">
            <span className="font-semibold text-slate-600">Min Jaccard: {(minJaccard * 100).toFixed(0)}%</span>
            <input
              type="range"
              min={0.1}
              max={0.95}
              step={0.05}
              value={minJaccard}
              onChange={(e) => setMinJaccard(Number(e.target.value))}
            />
          </label>
          <label className="grid gap-1">
            <span className="font-semibold text-slate-600">Min Containment: {(minContainment * 100).toFixed(0)}%</span>
            <input
              type="range"
              min={0.2}
              max={0.95}
              step={0.05}
              value={minContainment}
              onChange={(e) => setMinContainment(Number(e.target.value))}
            />
          </label>
          <div className="rounded bg-slate-100 px-2.5 py-1.5 font-mono text-[11px] text-slate-600">
            Binary Fuzzy: {params.tlsh_available ? 'TLSH' : 'CTPH-32 (pure Python)'}
          </div>
        </div>
        <button
          type="button"
          disabled={rescanning || !can('corpus.scan')}
          onClick={() => void onRescan({ shingle_k: shingleK, min_jaccard: minJaccard, min_containment: minContainment })}
          className="rounded-lg bg-sky-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-sky-700 disabled:opacity-50"
        >
          {rescanning ? 'Running 5-Tier Scan…' : 'Re-Scan 5-Tier Dedup'}
        </button>
      </section>

      {/* Tier 1 & 2 Exact Hash Clusters */}
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-bold text-slate-900">
            Tier 1 &amp; 2 — Exact Byte SHA-256 &amp; Canonical Text Clusters ({duplicate_clusters.length})
          </h2>
          <span className="text-xs text-slate-500">Click any member to set it as canonical &amp; mark duplicates skip</span>
        </div>
        <div className="mt-3 grid gap-3">
          {duplicate_clusters.map((cl) => (
            <div key={cl.cluster_id} className="rounded-lg border border-amber-200 bg-amber-50/50 p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="rounded bg-amber-200 px-2 py-0.5 font-mono font-bold text-amber-900">
                    {cl.cluster_id}
                  </span>{' '}
                  <span className="font-mono text-slate-600">{cl.tier}</span> ·{' '}
                  <code className="text-[11px] text-slate-700">{cl.hash_key.slice(0, 20)}…</code>
                </div>
                <span className="font-mono text-amber-900">
                  {cl.member_count} files · saves {cl.wasted_pages}p ({(cl.wasted_bytes / 1024).toFixed(0)} KB)
                </span>
              </div>
              <div className="mt-2 grid gap-1.5">
                {cl.members.map((m) => {
                  const dec = decisions[m]?.status
                  const isCanon = dec === 'keep_canonical' || (!dec && m === cl.canonical)
                  return (
                    <div
                      key={m}
                      className="flex flex-wrap items-center justify-between gap-2 rounded bg-white px-2.5 py-1.5 border border-slate-200"
                    >
                      <span className="font-mono text-[11.5px] text-slate-800">{m}</span>
                      <div className="flex items-center gap-2">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${
                            isCanon ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-900'
                          }`}
                        >
                          {dec ?? (isCanon ? 'default_canonical' : 'exact_duplicate')}
                        </span>
                        <button
                          type="button"
                          disabled={locked}
                          onClick={() => void promoteCanonical(cl, m)}
                          className="rounded border border-slate-300 px-2 py-0.5 text-[11px] font-medium hover:bg-slate-100"
                        >
                          Set Canonical
                        </button>
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          ))}
          {duplicate_clusters.length === 0 && (
            <div className="text-xs text-slate-500">No exact byte or canonical-text duplicate clusters found.</div>
          )}
        </div>
      </section>

      {/* Tier 3, 4, 5 Shingling / Fuzzy / Visual Pairs */}
      <section className="rounded-xl border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-bold text-slate-900">
            Tier 3–5 — Shingling (k={params.shingle_k}), MinHash LSH, Binary Fuzzy &amp; Visual dHash Pairs (
            {filteredPairs.length})
          </h2>
          <div className="flex flex-wrap gap-2 text-xs">
            <select
              value={tierFilter}
              onChange={(e) => setTierFilter(e.target.value)}
              className="rounded border border-slate-300 bg-white px-2 py-1"
            >
              <option value="all">All Tiers</option>
              <option value="tier3_binary_fuzzy">Tier 3: Binary Fuzzy</option>
              <option value="tier4_shingling_minhash">Tier 4: Shingling / MinHash</option>
              <option value="tier5_visual_dhash">Tier 5: Visual dHash</option>
            </select>
            <select
              value={relationFilter}
              onChange={(e) => setRelationFilter(e.target.value)}
              className="rounded border border-slate-300 bg-white px-2 py-1"
            >
              <option value="all">All Relations</option>
              <option value="near_dup_revision_material_diff">Near-Dup Revision (Material Diff)</option>
              <option value="near_duplicate">Near Duplicate (No Material Diff)</option>
              <option value="subset_or_excerpt">Subset / Excerpt (High Containment)</option>
              <option value="shared_template_boilerplate">Shared Template Boilerplate</option>
            </select>
          </div>
        </div>

        <div className="mt-3 grid gap-4 lg:grid-cols-[1fr_1.1fr]">
          {/* Left Pair List */}
          <div className="max-h-[460px] overflow-y-auto rounded-lg border border-slate-200">
            {filteredPairs.slice(0, 120).map((p) => {
              const active = p.pair_id === activePair?.pair_id
              return (
                <button
                  key={p.pair_id}
                  type="button"
                  onClick={() => setSelectedPairId(p.pair_id)}
                  className={`grid w-full gap-1 border-b border-slate-100 p-2.5 text-left text-xs ${
                    active ? 'bg-sky-50' : 'hover:bg-slate-50'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-[11px] font-bold text-slate-700">
                      J={(p.jaccard * 100).toFixed(1)}% · C={(p.containment * 100).toFixed(1)}%
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                        p.material_diff_warning
                          ? 'bg-rose-100 text-rose-800'
                          : 'bg-emerald-100 text-emerald-800'
                      }`}
                    >
                      {p.material_diff_warning ? 'MATERIAL DIFF' : p.relation}
                    </span>
                  </div>
                  <div className="truncate font-mono text-[11px] text-slate-800">A: {p.file_a}</div>
                  <div className="truncate font-mono text-[11px] text-slate-600">B: {p.file_b}</div>
                </button>
              )
            })}
            {filteredPairs.length === 0 && (
              <div className="p-6 text-center text-xs text-slate-500">No pairs match the current filter.</div>
            )}
          </div>

          {/* Right Pair Inspector */}
          <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-xs">
            {!activePair ? (
              <div className="text-slate-500">Select a pair to inspect shingle overlap and material diffs.</div>
            ) : (
              <div className="grid gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono font-bold text-slate-900">{activePair.pair_id}</span>
                  <div className="flex gap-1.5">
                    <button
                      type="button"
                      disabled={locked}
                      onClick={() => void markPairDecision(activePair, 'dup_b_of_a')}
                      className="rounded bg-amber-600 px-2.5 py-1 font-semibold text-white"
                    >
                      Mark B Duplicate of A
                    </button>
                    <button
                      type="button"
                      disabled={locked}
                      onClick={() => void markPairDecision(activePair, 'distinct_revision')}
                      className="rounded bg-emerald-600 px-2.5 py-1 font-semibold text-white"
                    >
                      Keep Both (Distinct Revision)
                    </button>
                  </div>
                </div>

                <div className="grid gap-1 rounded bg-white p-2.5 font-mono text-[11px] border border-slate-200">
                  <div>
                    <strong>A ({activePair.pages_a}p):</strong> {activePair.file_a}
                  </div>
                  <div>
                    <strong>B ({activePair.pages_b}p):</strong> {activePair.file_b}
                  </div>
                </div>

                {/* Multi-tier similarity metrics */}
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                  <div className="rounded bg-white p-2 border border-slate-200">
                    <div className="text-[10.5px] text-slate-500">Jaccard (k={activePair.shingle_k})</div>
                    <div className="font-mono text-sm font-bold text-sky-800">
                      {(activePair.jaccard * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div className="rounded bg-white p-2 border border-slate-200">
                    <div className="text-[10.5px] text-slate-500">Containment</div>
                    <div className="font-mono text-sm font-bold text-indigo-800">
                      {(activePair.containment * 100).toFixed(1)}%
                    </div>
                  </div>
                  <div className="rounded bg-white p-2 border border-slate-200">
                    <div className="text-[10.5px] text-slate-500">SimHash Hamming</div>
                    <div className="font-mono text-sm font-bold text-slate-800">
                      {activePair.simhash_hamming} / 64
                    </div>
                  </div>
                  <div className="rounded bg-white p-2 border border-slate-200">
                    <div className="text-[10.5px] text-slate-500">Binary Fuzzy</div>
                    <div className="font-mono text-sm font-bold text-slate-800">
                      {(activePair.fuzzy_similarity * 100).toFixed(0)}%
                    </div>
                  </div>
                </div>

                {/* Material Numeric / Year / HCPCS Diff Guard */}
                {activePair.material_diff_warning && (
                  <div className="rounded-lg border border-rose-200 bg-rose-50 p-2.5 text-rose-900">
                    <div className="font-bold">Hard-Negative Guard: Material Numeric / Plan-Year Differences Found</div>
                    <div className="mt-1 grid gap-1 font-mono text-[11px]">
                      {Object.entries(activePair.material_diffs).map(([k, v]) => (
                        <div key={k}>
                          <strong>{k}:</strong> A-only [{v.only_a.join(', ')}] vs B-only [{v.only_b.join(', ')}]
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Sample Shingles */}
                <div className="grid gap-2">
                  <div className="rounded bg-white p-2.5 border border-slate-200">
                    <div className="font-semibold text-slate-700">
                      Shared {activePair.shingle_k}-Shingles ({activePair.shared_shingles.toLocaleString()} total)
                    </div>
                    <div className="mt-1 flex flex-wrap gap-1">
                      {activePair.sample_shared_shingles.map((s) => (
                        <span key={s} className="rounded bg-sky-50 px-1.5 py-0.5 font-mono text-[10.5px] text-sky-900">
                          {s}
                        </span>
                      ))}
                    </div>
                  </div>
                  <div className="grid gap-2 sm:grid-cols-2">
                    <div className="rounded bg-white p-2 border border-slate-200">
                      <div className="font-semibold text-slate-600">Only in A (sample)</div>
                      <ul className="mt-1 list-disc pl-4 font-mono text-[10.5px] text-slate-700">
                        {activePair.sample_only_a.map((s) => (
                          <li key={s}>{s}</li>
                        ))}
                      </ul>
                    </div>
                    <div className="rounded bg-white p-2 border border-slate-200">
                      <div className="font-semibold text-slate-600">Only in B (sample)</div>
                      <ul className="mt-1 list-disc pl-4 font-mono text-[10.5px] text-slate-700">
                        {activePair.sample_only_b.map((s) => (
                          <li key={s}>{s}</li>
                        ))}
                      </ul>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </section>
    </div>
  )
}
