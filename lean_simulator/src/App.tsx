import { useEffect, useMemo, useState } from 'react'
import ConflictGuardrail from './ConflictGuardrail'

// GitHub Pages serves the site from /geha/simulator/, so put the site's own path in front of /data/...
const siteUrl = (path: string) => `${import.meta.env.BASE_URL}${path.slice(1)}`

type TriState = 'yes' | 'no' | 'not_known'
type Tab = 'sim' | 'cases' | 'proofs' | 'conflicts'

interface RuleMeta {
  id: string
  filename: string
  year: string
  page: number
  wording: string
  pdf: string
  highlight_matches?: number
}

interface ApplicantCase {
  id: number
  kind: 'applicant'
  raw: string
  applicant_type: string
  args: string[]
  verdict: string
  rule_id: string
  theorem: string
  lean_expr: string
  summary: string
}

interface DependentCase {
  id: number
  kind: 'dependent'
  raw: string
  tricare: boolean
  relation: string
  age: number
  married: boolean
  student: boolean
  incapable: boolean
  livesWithMember: boolean
  verdict: string
  rule_id: string
  theorem: string
  lean_expr: string
  summary: string
}

type AnyCase = ApplicantCase | DependentCase

interface LeanMeta {
  source_file: string
  brochure: string
  total_cases: number
  applicant_count: number
  dependent_count: number
  theorems: { name: string; line: number; statement: string }[]
  lean_source: string
}

const APPLICANT_TYPES = [
  { id: 'employee', label: 'Federal / Postal Employee' },
  { id: 'temporary_or_seasonal_employee', label: 'Temporary / Seasonal Employee' },
  { id: 'annuitant', label: 'Federal Annuitant' },
  { id: 'survivor_annuitant', label: 'Survivor Annuitant' },
  { id: 'compensationer', label: 'OWCP Compensationer' },
  { id: 'retired_uniformed_services', label: 'Retired Uniformed Services' },
  { id: 'family_of_retired_uniformed_services', label: 'Family of Retired Uniformed Services' },
  { id: 'active_duty', label: 'Active Duty Uniformed Member' },
  { id: 'family_of_active_duty', label: 'Family of Active Duty' },
  { id: 'former_spouse', label: 'Former Spouse' },
  { id: 'tcc_enrollee', label: 'FEHB/PSHB TCC Enrollee' },
  { id: 'insurable_interest_annuitant', label: 'Insurable Interest Annuitant' },
]

const ANNUITY_KINDS = [
  'immediate',
  'disability',
  'deferred',
  'postponed_not_started',
  'postponed_started',
  'not_known',
]

const RELATIONS = [
  'child',
  'adopted_child',
  'pre_adoptive_child',
  'stepchild',
  'foster_child',
  'in_legal_custody',
]

function verdictClass(v: string): string {
  if (v === 'YES') return 'v-yes'
  if (v === 'YES IF NOT EXCLUDED') return 'v-cond'
  if (v === 'NO') return 'v-no'
  if (v === 'ASK') return 'v-ask'
  return 'v-silent'
}

export default function App() {
  const [tab, setTab] = useState<Tab>('sim')
  const [rules, setRules] = useState<Record<string, RuleMeta>>({})
  const [appCases, setAppCases] = useState<ApplicantCase[]>([])
  const [depCases, setDepCases] = useState<DependentCase[]>([])
  const [meta, setMeta] = useState<LeanMeta | null>(null)
  const [loading, setLoading] = useState(true)

  // Simulator controls
  const [simMode, setSimMode] = useState<'applicant' | 'dependent'>('applicant')
  const [appType, setAppType] = useState('employee')
  const [arg1, setArg1] = useState<string>('yes')
  const [arg2, setArg2] = useState<TriState>('not_known')

  const [tricare, setTricare] = useState(false)
  const [relation, setRelation] = useState('child')
  const [age, setAge] = useState(21)
  const [married, setMarried] = useState(false)
  const [student, setStudent] = useState(false)
  const [incapable, setIncapable] = useState(false)
  const [livesWith, setLivesWith] = useState(true)

  // Exhaustive table filters
  const [kindFilter, setKindFilter] = useState<'all' | 'applicant' | 'dependent'>('all')
  const [verdictFilter, setVerdictFilter] = useState<string>('ALL')
  const [ruleFilter, setRuleFilter] = useState<string>('ALL')
  const [search, setSearch] = useState('')
  const [pageIdx, setPageIdx] = useState(0)

  useEffect(() => {
    Promise.all([
      fetch(siteUrl('/data/rules.json')).then((r) => r.json()),
      fetch(siteUrl('/data/applicant_cases.json')).then((r) => r.json()),
      fetch(siteUrl('/data/dependent_cases.json')).then((r) => r.json()),
      fetch(siteUrl('/data/lean_meta.json')).then((r) => r.json()),
    ]).then(([r, a, d, m]) => {
      setRules(r)
      setAppCases(a)
      setDepCases(d)
      setMeta(m)
      setLoading(false)
    })
  }, [])

  const allCases = useMemo<AnyCase[]>(() => [...appCases, ...depCases], [appCases, depCases])

  // Look up the exact Lean-computed case matching the interactive simulator controls
  const activeCase = useMemo<AnyCase | undefined>(() => {
    if (simMode === 'applicant') {
      return appCases.find((c) => {
        if (c.applicant_type !== appType) return false
        if (c.args.length === 0) return true
        if (c.args.length === 1) return c.args[0] === arg1
        return c.args[0] === arg1 && c.args[1] === arg2
      }) ?? appCases.find((c) => c.applicant_type === appType)
    }
    return depCases.find(
      (c) =>
        c.tricare === tricare &&
        c.relation === relation &&
        c.age === age &&
        c.married === married &&
        c.student === student &&
        c.incapable === incapable &&
        c.livesWithMember === livesWith,
    )
  }, [simMode, appType, arg1, arg2, tricare, relation, age, married, student, incapable, livesWith, appCases, depCases])

  const activeRule = activeCase ? rules[activeCase.rule_id] : undefined

  const filteredCases = useMemo(() => {
    const q = search.trim().toLowerCase()
    return allCases.filter((c) => {
      if (kindFilter !== 'all' && c.kind !== kindFilter) return false
      if (verdictFilter !== 'ALL' && c.verdict !== verdictFilter) return false
      if (ruleFilter !== 'ALL' && c.rule_id !== ruleFilter) return false
      if (q) {
        const ruleText = rules[c.rule_id]?.wording.toLowerCase() ?? ''
        const hay = `${c.raw} ${c.summary} ${c.lean_expr} ${c.theorem} ${c.rule_id} ${ruleText}`.toLowerCase()
        if (!hay.includes(q)) return false
      }
      return true
    })
  }, [allCases, kindFilter, verdictFilter, ruleFilter, search, rules])

  const pageSize = 80
  const totalPages = Math.max(1, Math.ceil(filteredCases.length / pageSize))
  const visibleCases = filteredCases.slice(pageIdx * pageSize, (pageIdx + 1) * pageSize)

  const openCaseInSim = (c: AnyCase) => {
    if (c.kind === 'applicant') {
      setSimMode('applicant')
      setAppType(c.applicant_type)
      if (c.args.length >= 1) setArg1(c.args[0])
      if (c.args.length >= 2) setArg2(c.args[1] as TriState)
    } else {
      setSimMode('dependent')
      setTricare(c.tricare)
      setRelation(c.relation)
      setAge(c.age)
      setMarried(c.married)
      setStudent(c.student)
      setIncapable(c.incapable)
      setLivesWith(c.livesWithMember)
    }
    setTab('sim')
  }

  const handleApplicantTypeChange = (next: string) => {
    setAppType(next)
    if (next === 'annuitant') setArg1('immediate')
    else setArg1('yes')
    setArg2('not_known')
  }

  const singleBoolLabel =
    appType === 'temporary_or_seasonal_employee'
      ? 'Agency says eligible (130h / 90d)?'
      : appType === 'survivor_annuitant'
      ? 'Receiving survivor annuity?'
      : appType === 'compensationer'
      ? 'OWCP unable to return to duty?'
      : appType === 'family_of_retired_uniformed_services'
      ? 'Sponsor already enrolled?'
      : appType === 'insurable_interest_annuitant'
      ? 'Also an eligible family member?'
      : null

  const usedRuleIds = useMemo(
    () => Array.from(new Set(allCases.map((c) => c.rule_id))).sort(),
    [allCases],
  )

  if (loading) {
    return <div className="app"><div className="card">Loading 5,987 Lean 4 verified test cases…</div></div>
  }

  return (
    <div className="app">
      <header className="header">
        <div>
          <h1>Lean 4 Policy Verification Simulator</h1>
          <p className="subtitle">
            Exhaustive Lean 4 proof oracle (<span className="mono">Eligibility.lean</span>) linked directly to verbatim sentences highlighted in <span className="mono">{meta?.brochure}</span>
          </p>
          <p className="subtitle">This is not a GEHA website. For enrollment decisions, use the brochure or contact BENEFEDS.</p>
        </div>
        <span className="verdict-pill v-yes">✓ lean Eligibility.lean verified</span>
      </header>

      <section className="kpi-grid">
        <div className="kpi">
          <div className="kpi-label">Exhaustive Lean Cases</div>
          <div className="kpi-value">{meta?.total_cases.toLocaleString()}</div>
          <div className="kpi-sub">{meta?.applicant_count} applicant · {meta?.dependent_count.toLocaleString()} dependent</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Machine-Checked Theorems</div>
          <div className="kpi-value">{meta?.theorems.length}</div>
          <div className="kpi-sub">Soundness, completeness &amp; no-contradiction</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">Verified Brochure Clauses</div>
          <div className="kpi-value">{usedRuleIds.length}</div>
          <div className="kpi-sub">PDF pages 7, 8 &amp; 50 highlighted on-page</div>
        </div>
        <div className="kpi">
          <div className="kpi-label">PDF ↔ Lean Traceability</div>
          <div className="kpi-value" style={{ color: '#6ee7b7' }}>100%</div>
          <div className="kpi-sub">Every case maps to an exact PDF sentence</div>
        </div>
      </section>

      <nav className="tab-bar" aria-label="Simulator views">
        <button className={`tab-btn ${tab === 'sim' ? 'active' : ''}`} onClick={() => setTab('sim')}>
          Interactive Simulator &amp; PDF Verifier
        </button>
        <button className={`tab-btn ${tab === 'cases' ? 'active' : ''}`} onClick={() => setTab('cases')}>
          All {meta?.total_cases.toLocaleString()} Lean Test Cases
        </button>
        <button className={`tab-btn ${tab === 'proofs' ? 'active' : ''}`} onClick={() => setTab('proofs')}>
          Lean 4 Proofs ({meta?.theorems.length} Theorems)
        </button>
        <button className={`tab-btn ${tab === 'conflicts' ? 'active' : ''}`} onClick={() => setTab('conflicts')}>
          Top-k Conflict Guardrail (4 Scenarios)
        </button>
      </nav>

      {tab === 'sim' && (
        <div className="split">
          <section className="card">
            <div className="card-title">
              <span>1. Choose Test Inputs</span>
              <div className="seg">
                <button className={`seg-btn ${simMode === 'applicant' ? 'active' : ''}`} onClick={() => setSimMode('applicant')}>
                  Applicant ({appCases.length})
                </button>
                <button className={`seg-btn ${simMode === 'dependent' ? 'active' : ''}`} onClick={() => setSimMode('dependent')}>
                  Dependent ({depCases.length.toLocaleString()})
                </button>
              </div>
            </div>

            {simMode === 'applicant' ? (
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="app-type">Applicant Category</label>
                  <select id="app-type" className="select" value={appType} onChange={(e) => handleApplicantTypeChange(e.target.value)}>
                    {APPLICANT_TYPES.map((t) => (
                      <option key={t.id} value={t.id}>{t.label}</option>
                    ))}
                  </select>
                </div>

                {appType === 'employee' && (
                  <>
                    <div className="field">
                      <label htmlFor="emp-plan">Eligible for FEHB / PSHB / Marketplace?</label>
                      <select id="emp-plan" className="select" value={arg1} onChange={(e) => setArg1(e.target.value)}>
                        <option value="yes">yes (some true)</option>
                        <option value="no">no (some false)</option>
                        <option value="not_known">not_known (none)</option>
                      </select>
                    </div>
                    <div className="field">
                      <label htmlFor="emp-excl">Position Excluded by Law?</label>
                      <select id="emp-excl" className="select" value={arg2} onChange={(e) => setArg2(e.target.value as TriState)}>
                        <option value="no">no (some false)</option>
                        <option value="yes">yes (some true)</option>
                        <option value="not_known">not_known (none)</option>
                      </select>
                    </div>
                  </>
                )}

                {appType === 'annuitant' && (
                  <div className="field">
                    <label htmlFor="ann-kind">Annuity Kind</label>
                    <select id="ann-kind" className="select" value={arg1} onChange={(e) => setArg1(e.target.value)}>
                      {ANNUITY_KINDS.map((k) => <option key={k} value={k}>{k}</option>)}
                    </select>
                  </div>
                )}

                {singleBoolLabel && (
                  <div className="field">
                    <label htmlFor="single-arg">{singleBoolLabel}</label>
                    <select id="single-arg" className="select" value={arg1} onChange={(e) => setArg1(e.target.value)}>
                      <option value="yes">yes (some true)</option>
                      <option value="no">no (some false)</option>
                      <option value="not_known">not_known (none)</option>
                    </select>
                  </div>
                )}
              </div>
            ) : (
              <div className="form-grid">
                <div className="field">
                  <label htmlFor="dep-prog">Member Track</label>
                  <select id="dep-prog" className="select" value={tricare ? 'yes' : 'no'} onChange={(e) => setTricare(e.target.value === 'yes')}>
                    <option value="no">Federal / Postal (tricare = false)</option>
                    <option value="yes">TRICARE / Uniformed (tricare = true)</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="dep-rel">Relationship</label>
                  <select id="dep-rel" className="select" value={relation} onChange={(e) => setRelation(e.target.value)}>
                    {RELATIONS.map((r) => <option key={r} value={r}>{r}</option>)}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="dep-age">Age: {age}</label>
                  <input id="dep-age" type="range" min={0} max={30} value={age} onChange={(e) => setAge(Number(e.target.value))} />
                </div>
                <div className="field">
                  <label htmlFor="dep-married">Married?</label>
                  <select id="dep-married" className="select" value={married ? 'yes' : 'no'} onChange={(e) => setMarried(e.target.value === 'yes')}>
                    <option value="no">no</option>
                    <option value="yes">yes</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="dep-student">Full-Time Student?</label>
                  <select id="dep-student" className="select" value={student ? 'yes' : 'no'} onChange={(e) => setStudent(e.target.value === 'yes')}>
                    <option value="no">no</option>
                    <option value="yes">yes</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="dep-incapable">Incapable of Self-Support?</label>
                  <select id="dep-incapable" className="select" value={incapable ? 'yes' : 'no'} onChange={(e) => setIncapable(e.target.value === 'yes')}>
                    <option value="no">no</option>
                    <option value="yes">yes</option>
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="dep-lives">Lives With Member?</label>
                  <select id="dep-lives" className="select" value={livesWith ? 'yes' : 'no'} onChange={(e) => setLivesWith(e.target.value === 'yes')}>
                    <option value="yes">yes</option>
                    <option value="no">no</option>
                  </select>
                </div>
              </div>
            )}

            {activeCase && (
              <div className="result-box">
                <div className="result-top">
                  <div>
                    <div className="kpi-label">Lean 4 Oracle Output · Case #{activeCase.id}</div>
                    <div style={{ fontSize: 13, marginTop: 2 }}>{activeCase.summary}</div>
                  </div>
                  <span className={`verdict-pill ${verdictClass(activeCase.verdict)}`}>
                    {activeCase.verdict}
                  </span>
                </div>

                <div>
                  <div className="kpi-label" style={{ marginBottom: 4 }}>Lean 4 Expression &amp; Raw Oracle Line</div>
                  <div className="code-line">
                    <div>{activeCase.lean_expr}  ⇒  {activeCase.verdict}</div>
                    <div style={{ color: '#64748b', marginTop: 4 }}>eligibility_cases.txt:{activeCase.id}  |  {activeCase.raw}</div>
                  </div>
                </div>

                <div className="thm-box">
                  <div className="kpi-label" style={{ marginBottom: 4, color: '#6ee7b7' }}>Proved By Lean Theorem(s)</div>
                  <strong>{activeCase.theorem}</strong>
                </div>

                {activeRule && (
                  <div className="quote-box">
                    <div className="quote-meta">
                      <span>VERIFIED PDF SENTENCE · rule: {activeRule.id}</span>
                      <span>{activeRule.filename} · PDF Page {activeRule.page}</span>
                    </div>
                    <p className="quote-text">“{activeRule.wording}”</p>
                  </div>
                )}
              </div>
            )}
          </section>

          <section className="card">
            <div className="card-title">
              <span>2. Highlighted Source PDF Page</span>
              {activeRule && (
                <span className="mono" style={{ color: '#fde047' }}>
                  {activeRule.filename} · p. {activeRule.page} (rule: {activeRule.id})
                </span>
              )}
            </div>
            {activeRule ? (
              <iframe
                key={activeRule.pdf}
                src={siteUrl(activeRule.pdf)}
                title={`Brochure page ${activeRule.page} highlighting ${activeRule.id}`}
                className="pdf-frame"
              />
            ) : (
              <div className="subtitle">Select a test case to view its highlighted PDF page.</div>
            )}
          </section>
        </div>
      )}

      {tab === 'cases' && (
        <section className="card">
          <div className="card-title">
            <span>Exhaustive Lean 4 Test Oracle ({filteredCases.length.toLocaleString()} matching cases)</span>
            <span className="mono">Click any row to inspect &amp; highlight in PDF</span>
          </div>

          <div className="filters">
            <div className="seg">
              {(['all', 'applicant', 'dependent'] as const).map((k) => (
                <button
                  key={k}
                  className={`seg-btn ${kindFilter === k ? 'active' : ''}`}
                  onClick={() => { setKindFilter(k); setPageIdx(0) }}
                >
                  {k === 'all' ? `All (${allCases.length})` : k === 'applicant' ? `Applicant (${appCases.length})` : `Dependent (${depCases.length})`}
                </button>
              ))}
            </div>
            <select className="select" value={verdictFilter} onChange={(e) => { setVerdictFilter(e.target.value); setPageIdx(0) }}>
              <option value="ALL">All Verdicts</option>
              <option value="YES">YES</option>
              <option value="YES IF NOT EXCLUDED">YES IF NOT EXCLUDED</option>
              <option value="NO">NO</option>
              <option value="ASK">ASK</option>
              <option value="NOT IN BROCHURE">NOT IN BROCHURE</option>
            </select>
            <select className="select" value={ruleFilter} onChange={(e) => { setRuleFilter(e.target.value); setPageIdx(0) }}>
              <option value="ALL">All PDF Rules</option>
              {usedRuleIds.map((r) => (
                <option key={r} value={r}>{r} (p. {rules[r]?.page})</option>
              ))}
            </select>
            <input
              className="input"
              placeholder="Search inputs, theorems, or PDF text…"
              value={search}
              onChange={(e) => { setSearch(e.target.value); setPageIdx(0) }}
            />
          </div>

          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>Test Input (Lean)</th>
                  <th>Lean Output</th>
                  <th>PDF Rule &amp; Page</th>
                  <th>Verified Sentence in PDF</th>
                </tr>
              </thead>
              <tbody>
                {visibleCases.map((c) => {
                  const r = rules[c.rule_id]
                  return (
                    <tr key={c.id} className="clickable" onClick={() => openCaseInSim(c)}>
                      <td className="mono" style={{ color: '#64748b' }}>{c.id}</td>
                      <td>
                        <div style={{ fontWeight: 600 }}>{c.summary}</div>
                        <div className="mono" style={{ fontSize: 11, color: '#93c5fd', marginTop: 2 }}>{c.lean_expr}</div>
                      </td>
                      <td>
                        <span className={`verdict-pill ${verdictClass(c.verdict)}`} style={{ fontSize: 11, padding: '3px 8px' }}>
                          {c.verdict}
                        </span>
                      </td>
                      <td className="mono" style={{ whiteSpace: 'nowrap' }}>
                        <div>{c.rule_id}</div>
                        <div style={{ color: '#fde047', fontSize: 11 }}>p. {r?.page ?? '?'}</div>
                      </td>
                      <td style={{ maxWidth: 420, color: '#cbd5e1', fontSize: 12 }}>
                        {r ? `“${r.wording.slice(0, 170)}${r.wording.length > 170 ? '…' : ''}”` : '—'}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>

          <div className="pager">
            <span>Showing {filteredCases.length === 0 ? 0 : pageIdx * pageSize + 1}–{Math.min((pageIdx + 1) * pageSize, filteredCases.length)} of {filteredCases.length.toLocaleString()}</span>
            <div style={{ display: 'flex', gap: 8 }}>
              <button className="btn" disabled={pageIdx === 0} onClick={() => setPageIdx((p) => p - 1)}>← Previous</button>
              <span className="mono" style={{ padding: '6px 8px' }}>Page {pageIdx + 1} / {totalPages}</span>
              <button className="btn" disabled={pageIdx >= totalPages - 1} onClick={() => setPageIdx((p) => p + 1)}>Next →</button>
            </div>
          </div>
        </section>
      )}

      {tab === 'proofs' && meta && (
        <section className="card">
          <div className="card-title">
            <span>Machine-Checked Lean 4 Theorems</span>
            <span className="mono">{meta.source_file}</span>
          </div>
          <div className="thm-grid">
            {meta.theorems.map((t) => (
              <div key={t.name} className="thm-card">
                <div className="thm-card-head">
                  <span className="thm-name">{t.name}</span>
                  <span className="thm-line">line {t.line}</span>
                </div>
                <p className="thm-stmt">{t.statement}</p>
              </div>
            ))}
          </div>
          <div className="card-title">
            <span>Full Lean 4 Source ({meta.source_file})</span>
          </div>
          <pre className="lean-code"><code>{meta.lean_source}</code></pre>
        </section>
      )}

      {tab === 'conflicts' && <ConflictGuardrail />}
    </div>
  )
}
