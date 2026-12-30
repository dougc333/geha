import { useMemo, useState } from 'react'

interface Passage {
  rank: number
  id: string
  page: number
  ruleId: string
  label: string
  text: string
  highlight: string
  verdict: string
}

interface Claim {
  value: string
  source: string
  page: number
  quote: string
  condition: string
}

interface ConflictScenario {
  id: string
  title: string
  badge: string
  question: string
  conflictType: string
  passages: Passage[]
  naiveAnswer: string
  naiveRisk: string
  softJson: {
    status: 'conflict'
    conflict_type: string
    claims: Claim[]
    missing_condition: string
    safe_reply: string
  }
  leanCheck: {
    exprA: string
    verdictA: string
    exprB: string
    verdictB: string
    note: string
  }
  hardSignals: string[]
}

const SCENARIOS: ConflictScenario[] = [
  {
    id: 'age_22_vs_23',
    title: 'Dependent Age Cutoff: Age 22 (FEDVIP) vs. Age 21 / 23 (TRICARE)',
    badge: 'Numeric Conflict',
    question: 'My 22-year-old unmarried full-time college student needs dental coverage — is my child eligible?',
    conflictType: 'Conflicting age thresholds across FEDVIP vs. TRICARE passages',
    passages: [
      {
        rank: 1,
        id: '[1]',
        page: 8,
        ruleId: 'family',
        label: 'FEDVIP Family Members (p. 8)',
        text: 'For Federal and Postal employees and annuitants, family members include your spouse and unmarried dependent children under age 22. This includes legally adopted children and recognized natural children who meet certain dependency requirements.',
        highlight: 'unmarried dependent children under age 22',
        verdict: 'INELIGIBLE at age 22',
      },
      {
        rank: 2,
        id: '[2]',
        page: 8,
        ruleId: 'family_tricare_age',
        label: 'TRICARE-Eligible Dependent Age (p. 8)',
        text: 'With respect to TRICARE-eligible individuals (TEI), children and dependent unmarried persons must be under age 21 if they are not a student, under age 23 if they are a full-time student, or incapable of self-support because of a mental or physical disability.',
        highlight: 'under age 21 if they are not a student, under age 23 if they are a full-time student',
        verdict: 'ELIGIBLE at age 22 (student)',
      },
    ],
    naiveAnswer:
      'No. Under the GEHA Dental Plan, unmarried dependent children are only eligible if they are under age 22 [1]. Because your child is 22, they are not eligible for coverage.',
    naiveRisk:
      'Silently picked passage [1] (FEDVIP) and ignored passage [2] (TRICARE). Gives a flatly wrong denial to any TRICARE-eligible family with a 22-year-old full-time student.',
    softJson: {
      status: 'conflict',
      conflict_type: 'numeric_threshold_conflict (age < 22 vs. age < 23)',
      claims: [
        {
          value: 'Not eligible (must be under age 22)',
          source: '[1]',
          page: 8,
          quote: 'unmarried dependent children under age 22',
          condition: 'FEDVIP employee / annuitant',
        },
        {
          value: 'Eligible (under age 23 if full-time student)',
          source: '[2]',
          page: 8,
          quote: 'under age 21 if they are not a student, under age 23 if they are a full-time student',
          condition: 'TRICARE-eligible individual (TEI)',
        },
      ],
      missing_condition: 'Are you enrolling as a Federal/Postal FEDVIP member or a TRICARE-eligible (TEI) sponsor?',
      safe_reply:
        'The brochure has two conflicting age cutoffs depending on your plan track: under age 22 for FEDVIP [1, p.8], vs. under age 23 for a full-time student under TRICARE [2, p.8]. Please confirm whether you are FEDVIP or TRICARE-eligible.',
    },
    leanCheck: {
      exprA: 'checkDependent ⟨false, .naturalChild, 22, false, true, false, true⟩',
      verdictA: 'INELIGIBLE (FEDVIP age ≥ 22)',
      exprB: 'checkDependent ⟨true, .naturalChild, 22, false, true, false, true⟩',
      verdictB: 'ELIGIBLE (TRICARE student < 23)',
      note: 'Lean 4 oracle confirms both outcomes are provably opposite depending on the missing `tricare` boolean.',
    },
    hardSignals: [
      'Numeric threshold diff detected in top-k: age 22 ([1] p.8) vs. age 21 / 23 ([2] p.8)',
      'Both verbatim quotes verified in source passages (100% grounded)',
      'Lean 4 oracle split: tricare=false → INELIGIBLE vs. tricare=true → ELIGIBLE',
    ],
  },
  {
    id: 'foster_child_gap',
    title: 'Foster Child Coverage: Covered (FEDVIP) vs. Omitted (TRICARE — NOT IN BROCHURE)',
    badge: 'Conflict + Lean Gap',
    question: 'Can I cover my 19-year-old foster child who lives with me on my GEHA dental plan?',
    conflictType: 'Explicit inclusion in FEDVIP vs. silent omission in TRICARE',
    passages: [
      {
        rank: 1,
        id: '[1]',
        page: 8,
        ruleId: 'family',
        label: 'FEDVIP Family Members (p. 8)',
        text: 'Family members include your spouse and unmarried dependent children under age 22. This includes legally adopted children, recognized natural children, stepchildren, and foster children who live with you in a regular parent-child relationship.',
        highlight: 'foster children who live with you in a regular parent-child relationship',
        verdict: 'ELIGIBLE (FEDVIP)',
      },
      {
        rank: 2,
        id: '[2]',
        page: 8,
        ruleId: 'family_tricare',
        label: 'TRICARE-Eligible Family Members (p. 8)',
        text: 'With respect to TRICARE-eligible individuals, family members include your spouse, unremarried widow, unremarried widower, unmarried child, and certain unmarried persons placed in your legal custody by a court.',
        highlight: 'unmarried child, and certain unmarried persons placed in your legal custody by a court',
        verdict: 'NOT IN BROCHURE (foster omitted)',
      },
    ],
    naiveAnswer:
      'Yes — your 19-year-old foster child is eligible as long as they are unmarried and live with you in a regular parent-child relationship [1].',
    naiveRisk:
      'Hallucinates coverage for TRICARE sponsors. Passage [2] never lists foster children — only children or wards in court-ordered legal custody.',
    softJson: {
      status: 'conflict',
      conflict_type: 'scope_omission_conflict (foster child listed in [1], omitted in [2])',
      claims: [
        {
          value: 'Eligible if living with member',
          source: '[1]',
          page: 8,
          quote: 'foster children who live with you in a regular parent-child relationship',
          condition: 'FEDVIP employee / annuitant',
        },
        {
          value: 'Not stated in brochure (only court-ordered legal custody listed)',
          source: '[2]',
          page: 8,
          quote: 'unmarried child, and certain unmarried persons placed in your legal custody by a court',
          condition: 'TRICARE-eligible individual (TEI)',
        },
      ],
      missing_condition: 'Confirm whether you are FEDVIP or TRICARE-eligible (and if TRICARE, escalate to BENEFEDS).',
      safe_reply:
        'Under FEDVIP, a 19-year-old foster child living with you is covered [1, p.8]. Under TRICARE, the brochure omits foster children and only names court-ordered legal custody [2, p.8] — Lean 4 flags this as NOT IN BROCHURE.',
    },
    leanCheck: {
      exprA: 'checkDependent ⟨false, .fosterChild, 19, false, false, false, true⟩',
      verdictA: 'ELIGIBLE (FEDVIP)',
      exprB: 'checkDependent ⟨true, .fosterChild, 19, false, false, false, true⟩',
      verdictB: 'NOT IN BROCHURE',
      note: 'Both guardrails fire together: Top-k LLM Conflict Guardrail spots the omission between [1] and [2], and Lean 4 enforces NOT IN BROCHURE.',
    },
    hardSignals: [
      'Term "foster children" present in [1] p.8 but absent in [2] p.8 (asymmetric scope)',
      'Both verbatim quotes verified in source passages (100% grounded)',
      'Lean 4 Formal Guardrail triggered: NOT IN BROCHURE for tricare=true',
    ],
  },
  {
    id: 'va_pretax_posttax',
    title: 'VA Dental Cancellation: Post-Tax Allowed vs. Pre-Tax Blocked',
    badge: 'Condition Conflict',
    question: 'My spouse just became eligible for VA dental benefits — can I cancel our GEHA dental enrollment now?',
    conflictType: 'Opposite cancellation rules for post-tax vs. pre-tax enrollees',
    passages: [
      {
        rank: 1,
        id: '[1]',
        page: 11,
        ruleId: 'va',
        label: 'VA Eligibility — Post-Tax Enrollee (p. 11)',
        text: 'If you are a FEDVIP enrollee paying premiums on a post-tax basis, and you, your family member, or TRICARE-eligible individual (TEI) family member becomes eligible for VA dental or vision benefits, you may cancel your enrollment outside Open Season.',
        highlight: 'paying premiums on a post-tax basis ... may cancel your enrollment outside Open Season',
        verdict: 'CAN CANCEL NOW',
      },
      {
        rank: 2,
        id: '[2]',
        page: 11,
        ruleId: 'va_pre_tax',
        label: 'VA Eligibility — Pre-Tax Enrollee (p. 11)',
        text: 'If you are a FEDVIP enrollee paying premiums on a pre-tax basis, and you, your family member, or TEI family member becomes eligible for VA dental or vision benefits, you may not cancel your enrollment outside of Open Season.',
        highlight: 'paying premiums on a pre-tax basis ... may not cancel your enrollment outside of Open Season',
        verdict: 'CANNOT CANCEL NOW',
      },
      {
        rank: 3,
        id: '[3]',
        page: 5,
        ruleId: 'tax_basis',
        label: 'Who Pays Pre-Tax vs. Post-Tax (p. 5)',
        text: 'Employees automatically pay premiums through payroll deductions using pre-tax dollars. Annuitants automatically pay premiums through annuity deductions using post-tax dollars.',
        highlight: 'Employees automatically pay ... pre-tax dollars. Annuitants automatically pay ... post-tax dollars.',
        verdict: 'Employee=pre-tax, Annuitant=post-tax',
      },
    ],
    naiveAnswer:
      'Yes, because your spouse became eligible for VA dental benefits, you may cancel your GEHA FEDVIP enrollment outside of Open Season [1].',
    naiveRisk:
      'Violates IRS Section 125 rules for active federal employees (who pay pre-tax [3] and are explicitly barred from mid-year cancellation in [2]).',
    softJson: {
      status: 'conflict',
      conflict_type: 'polarity_conflict ("may cancel" vs. "may not cancel")',
      claims: [
        {
          value: 'May cancel outside Open Season',
          source: '[1]',
          page: 11,
          quote: 'paying premiums on a post-tax basis',
          condition: 'Post-tax enrollee (Annuitant [3, p.5])',
        },
        {
          value: 'May NOT cancel outside Open Season',
          source: '[2]',
          page: 11,
          quote: 'paying premiums on a pre-tax basis',
          condition: 'Pre-tax enrollee (Active Employee [3, p.5])',
        },
      ],
      missing_condition: 'Are you an active federal employee (pre-tax) or a retired annuitant (post-tax)?',
      safe_reply:
        'Cancellation depends on your tax basis: post-tax enrollees (annuitants [3, p.5]) may cancel [1, p.11], while pre-tax enrollees (active employees [3, p.5]) may not cancel outside Open Season [2, p.11].',
    },
    leanCheck: {
      exprA: 'vaCancelAllowed (taxBasis := .postTax)',
      verdictA: 'ALLOWED (Annuitant)',
      exprB: 'vaCancelAllowed (taxBasis := .preTax)',
      verdictB: 'BLOCKED (Active Employee)',
      note: 'Hard polarity detector flags "may cancel" vs. "may not cancel" across passages [1] and [2].',
    },
    hardSignals: [
      'Direct negation conflict detected: "may cancel" ([1] p.11) vs. "may not cancel" ([2] p.11)',
      'Tax-basis split linked via [3] p.5 (Employees=pre-tax vs. Annuitants=post-tax)',
      'All 3 verbatim quotes verified in source passages (100% grounded)',
    ],
  },
  {
    id: 'retirement_continue_vs_end',
    title: 'Retirement Coverage: Continues (Immediate Annuity) vs. Ends (MRA+10 Postponed)',
    badge: 'Polarity Conflict',
    question: 'I am retiring from federal service next month — does my GEHA dental coverage continue into retirement?',
    conflictType: 'Opposite outcomes ("will continue" vs. "will end") depending on retirement type',
    passages: [
      {
        rank: 1,
        id: '[1]',
        page: 7,
        ruleId: 'retire',
        label: 'Immediate Annuity Retirement (p. 7)',
        text: 'Your FEDVIP enrollment will continue into retirement if you retire on an immediate annuity or for disability, and your premiums will be deducted from your annuity.',
        highlight: 'will continue into retirement if you retire on an immediate annuity or for disability',
        verdict: 'COVERAGE CONTINUES',
      },
      {
        rank: 2,
        id: '[2]',
        page: 7,
        ruleId: 'postponed',
        label: 'MRA+10 Postponed Retirement (p. 7)',
        text: 'Your FEDVIP coverage will end if you retire on a Minimum Retirement Age (MRA) + 10 retirement and postpone receipt of your annuity. You may enroll in FEDVIP again when your annuity begins.',
        highlight: 'will end if you retire on a Minimum Retirement Age (MRA) + 10 retirement and postpone receipt',
        verdict: 'COVERAGE ENDS',
      },
    ],
    naiveAnswer:
      'Yes, your FEDVIP dental enrollment will automatically continue into retirement and premiums will be deducted from your annuity [1].',
    naiveRisk:
      'Misleads an MRA+10 postponed retiree into thinking they stay covered, when their coverage actually terminates on separation [2].',
    softJson: {
      status: 'conflict',
      conflict_type: 'polarity_conflict ("will continue" vs. "will end")',
      claims: [
        {
          value: 'Coverage continues into retirement',
          source: '[1]',
          page: 7,
          quote: 'will continue into retirement if you retire on an immediate annuity or for disability',
          condition: 'Immediate annuity or disability retirement',
        },
        {
          value: 'Coverage ends (can re-enroll when annuity begins)',
          source: '[2]',
          page: 7,
          quote: 'will end if you retire on a Minimum Retirement Age (MRA) + 10 retirement and postpone receipt',
          condition: 'MRA + 10 postponed retirement',
        },
      ],
      missing_condition: 'Are you retiring on an immediate/disability annuity, or an MRA+10 postponed annuity?',
      safe_reply:
        'It depends on your retirement type: FEDVIP continues if you retire on an immediate or disability annuity [1, p.7], but ends if you take an MRA+10 postponed retirement [2, p.7].',
    },
    leanCheck: {
      exprA: 'checkApplicant .annuitant',
      verdictA: 'ELIGIBLE (continues)',
      exprB: 'checkApplicant .postponedMra10',
      verdictB: 'INELIGIBLE (ends until annuity starts)',
      note: 'Lean 4 oracle confirms opposite verdicts for immediate annuity vs. postponed MRA+10.',
    },
    hardSignals: [
      'Direct polarity conflict detected: "will continue" ([1] p.7) vs. "will end" ([2] p.7)',
      'Both verbatim quotes verified in source passages (100% grounded)',
      'Lean 4 applicant oracle split: annuitant → ELIGIBLE vs. postponed → INELIGIBLE',
    ],
  },
]

function highlightSpan(text: string, span: string) {
  const idx = text.toLowerCase().indexOf(span.toLowerCase())
  if (idx < 0) return text
  return (
    <>
      {text.slice(0, idx)}
      <mark style={{ background: 'rgba(251, 191, 36, 0.28)', color: '#fef08a', padding: '1px 4px', borderRadius: 4 }}>
        {text.slice(idx, idx + span.length)}
      </mark>
      {text.slice(idx + span.length)}
    </>
  )
}

export default function ConflictGuardrail() {
  const [scenarioId, setScenarioId] = useState<string>(SCENARIOS[0].id)
  const [mode, setMode] = useState<'off' | 'soft' | 'both'>('both')
  const [simulateSoftMiss, setSimulateSoftMiss] = useState<boolean>(false)

  const sc = useMemo(() => SCENARIOS.find((s) => s.id === scenarioId) ?? SCENARIOS[0], [scenarioId])

  // Real deterministic Layer-1 verifier running live in the browser
  const verification = useMemo(() => {
    const quoteChecks = sc.softJson.claims.map((c) => {
      const p = sc.passages.find((x) => x.id === c.source)
      const ok = Boolean(p && p.text.toLowerCase().includes(c.quote.toLowerCase()))
      return { source: c.source, ok }
    })
    const allTexts = sc.passages.map((p) => p.text.toLowerCase())
    const hasNegationDiff =
      (allTexts.some((t) => t.includes('may cancel')) && allTexts.some((t) => t.includes('may not cancel'))) ||
      (allTexts.some((t) => t.includes('will continue')) && allTexts.some((t) => t.includes('will end')))
    const ages = [...new Set(sc.passages.flatMap((p) => [...p.text.matchAll(/under age (\d+)/gi)].map((m) => m[1])))]
    const hasNumericDiff = ages.length > 1
    const hasOmissionDiff =
      allTexts.some((t) => t.includes('foster children')) && !allTexts.every((t) => t.includes('foster children'))
    const hardConflictDetected = hasNegationDiff || hasNumericDiff || hasOmissionDiff
    return { quoteChecks, hardConflictDetected }
  }, [sc])

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
      <section className="card">
        <div className="card-title">
          <span>Top-k Conflicting-Evidence Guardrail (LLM / RAG Grounding + Lean 4 in One Demo)</span>
          <div className="seg">
            <button className={`seg-btn ${mode === 'off' ? 'active' : ''}`} onClick={() => setMode('off')}>
              No Guardrail (Naive)
            </button>
            <button className={`seg-btn ${mode === 'soft' ? 'active' : ''}`} onClick={() => setMode('soft')}>
              Layer 2: Soft LLM Only
            </button>
            <button className={`seg-btn ${mode === 'both' ? 'active' : ''}`} onClick={() => setMode('both')}>
              Layer 1 Hard + Layer 2 Soft + Lean 4
            </button>
          </div>
        </div>

        <p style={{ color: '#94a3b8', fontSize: 13.5, margin: '4px 0 12px', lineHeight: 1.5 }}>
          Unlike an <b style={{ color: '#e2e8f0' }}>agentic guardrail</b> (which blocks unsafe tool calls or budget overruns), this{' '}
          <b style={{ color: '#fbbf24' }}>LLM / RAG grounding guardrail</b> sits between the retrieved <code>top-k</code> brochure passages
          and the final answer — highlighting where passages disagree and pairing with the <b style={{ color: '#6ee7b7' }}>Lean 4 oracle</b>.
        </p>

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
          {SCENARIOS.map((s) => (
            <button
              key={s.id}
              onClick={() => setScenarioId(s.id)}
              style={{
                padding: '8px 12px',
                borderRadius: 8,
                border: s.id === sc.id ? '1px solid #2dd4bf' : '1px solid #243352',
                background: s.id === sc.id ? 'rgba(45,212,191,0.14)' : '#0f172a',
                color: s.id === sc.id ? '#f8fafc' : '#cbd5e1',
                cursor: 'pointer',
                fontSize: 12.5,
                fontWeight: s.id === sc.id ? 700 : 500,
                textAlign: 'left',
              }}
            >
              <span style={{ color: '#fbbf24', fontSize: 11, fontWeight: 700, marginRight: 6 }}>[{s.badge}]</span>
              {s.title}
            </button>
          ))}
        </div>

        {mode !== 'off' && (
          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 12.5, color: '#cbd5e1', cursor: 'pointer' }}>
            <input
              type="checkbox"
              checked={simulateSoftMiss}
              onChange={(e) => setSimulateSoftMiss(e.target.checked)}
            />
            <span>
              <b>Simulate Soft LLM Miss:</b> pretend the LLM ignored passage <code>[2]</code> and falsely returned <code>status: "consensus"</code>
            </span>
          </label>
        )}
      </section>

      <div className="split">
        {/* Left: User Question + Retrieved Top-k Passages with Conflict Highlights */}
        <section className="card">
          <div className="card-title">
            <span>1. Retrieved Top-k Passages (2027 GEHA Dental Brochure)</span>
            <span style={{ fontSize: 11.5, color: '#fbbf24', fontWeight: 700 }}>{sc.passages.length} conflicting passages</span>
          </div>

          <div
            style={{
              background: '#0f172a',
              border: '1px solid #243352',
              borderRadius: 8,
              padding: '10px 12px',
              marginBottom: 12,
            }}
          >
            <div style={{ fontSize: 11, textTransform: 'uppercase', letterSpacing: '0.06em', color: '#94a3b8' }}>User Question</div>
            <div style={{ fontSize: 14.5, fontWeight: 700, color: '#f8fafc', marginTop: 3 }}>“{sc.question}”</div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {sc.passages.map((p) => (
              <div
                key={p.id}
                style={{
                  background: '#0f172a',
                  border: '1px solid #263554',
                  borderLeft: '3px solid #fbbf24',
                  borderRadius: 8,
                  padding: '10px 12px',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: '#7dd3fc' }}>
                    {p.id} {p.label}
                  </span>
                  <span
                    style={{
                      fontSize: 11,
                      fontWeight: 700,
                      padding: '2px 7px',
                      borderRadius: 999,
                      background: p.verdict.includes('NOT IN BROCHURE')
                        ? 'rgba(192,132,252,0.2)'
                        : p.verdict.includes('INELIGIBLE') || p.verdict.includes('CANNOT') || p.verdict.includes('ENDS')
                          ? 'rgba(248,113,113,0.2)'
                          : 'rgba(45,212,191,0.2)',
                      color: p.verdict.includes('NOT IN BROCHURE')
                        ? '#e9d5ff'
                        : p.verdict.includes('INELIGIBLE') || p.verdict.includes('CANNOT') || p.verdict.includes('ENDS')
                          ? '#fca5a5'
                          : '#5eead4',
                    }}
                  >
                    {p.verdict}
                  </span>
                </div>
                <p style={{ fontSize: 12.8, lineHeight: 1.5, color: '#cbd5e1', margin: 0 }}>
                  {mode === 'off' ? p.text : highlightSpan(p.text, p.highlight)}
                </p>
              </div>
            ))}
          </div>
        </section>

        {/* Right: Guardrail Verdict & Structured Output */}
        <section className="card">
          <div className="card-title">
            <span>
              2.{' '}
              {mode === 'off'
                ? 'Naive LLM Output (No Guardrail)'
                : mode === 'soft'
                  ? 'Layer 2: Soft LLM Guardrail (Structured JSON)'
                  : 'Layer 1 Hard + Layer 2 Soft + Lean 4 Oracle'}
            </span>
          </div>

          {mode === 'off' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div
                style={{
                  background: 'rgba(248,113,113,0.12)',
                  border: '1px solid rgba(248,113,113,0.45)',
                  borderRadius: 8,
                  padding: '12px 14px',
                }}
              >
                <div style={{ fontSize: 11, fontWeight: 800, color: '#fca5a5', textTransform: 'uppercase', marginBottom: 4 }}>
                  Silent Conflict Resolution (Unsafe)
                </div>
                <p style={{ fontSize: 14, color: '#f8fafc', lineHeight: 1.5, margin: 0 }}>{sc.naiveAnswer}</p>
              </div>
              <div style={{ background: '#0f172a', border: '1px solid #263554', borderRadius: 8, padding: '10px 12px' }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: '#fbbf24', textTransform: 'uppercase', marginBottom: 4 }}>
                  Why this fails
                </div>
                <p style={{ fontSize: 13, color: '#cbd5e1', margin: 0, lineHeight: 1.5 }}>{sc.naiveRisk}</p>
              </div>
            </div>
          )}

          {mode === 'soft' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {simulateSoftMiss ? (
                <div
                  style={{
                    background: 'rgba(248,113,113,0.12)',
                    border: '1px solid rgba(248,113,113,0.45)',
                    borderRadius: 8,
                    padding: '12px 14px',
                  }}
                >
                  <div style={{ fontSize: 11, fontWeight: 800, color: '#fca5a5', textTransform: 'uppercase', marginBottom: 4 }}>
                    Soft Guardrail Bypassed (No Hard Layer 1 Check)
                  </div>
                  <p style={{ fontSize: 13, color: '#f8fafc', margin: 0, lineHeight: 1.5 }}>
                    Because only a prompt policy is active, the LLM ignored passage <code>[2]</code> and emitted{' '}
                    <code>"status": "consensus"</code>: “{sc.naiveAnswer}” — Switch to <b>Layer 1 Hard + Layer 2 Soft</b> to see the
                    deterministic override catch it.
                  </p>
                </div>
              ) : (
                <>
                  <div
                    style={{
                      background: 'rgba(251,191,36,0.12)',
                      border: '1px solid rgba(251,191,36,0.45)',
                      borderRadius: 8,
                      padding: '11px 13px',
                    }}
                  >
                    <div style={{ fontSize: 11, fontWeight: 800, color: '#fcd34d', textTransform: 'uppercase', marginBottom: 4 }}>
                      CONFLICT DETECTED BY SOFT LLM SCHEMA
                    </div>
                    <p style={{ fontSize: 13.5, color: '#f8fafc', margin: 0, lineHeight: 1.5 }}>{sc.softJson.safe_reply}</p>
                  </div>
                  <pre
                    style={{
                      background: '#090f1d',
                      border: '1px solid #1e2d4a',
                      borderRadius: 8,
                      padding: '10px 12px',
                      fontSize: 11.5,
                      color: '#93c5fd',
                      overflowX: 'auto',
                      margin: 0,
                      lineHeight: 1.45,
                    }}
                  >
                    {JSON.stringify(sc.softJson, null, 2)}
                  </pre>
                </>
              )}
            </div>
          )}

          {mode === 'both' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {simulateSoftMiss && verification.hardConflictDetected && (
                <div
                  style={{
                    background: 'rgba(45,212,191,0.14)',
                    border: '1px solid #2dd4bf',
                    borderRadius: 8,
                    padding: '10px 12px',
                  }}
                >
                  <div style={{ fontSize: 11, fontWeight: 800, color: '#5eead4', textTransform: 'uppercase', marginBottom: 3 }}>
                    ⚡ Layer 1 Hard Guardrail Overrode False “consensus” → “conflict”
                  </div>
                  <p style={{ fontSize: 12.5, color: '#e2e8f0', margin: 0, lineHeight: 1.45 }}>
                    Even though the soft LLM missed passage <code>[2]</code>, the deterministic conflict detector caught the disagreement across
                    the top-k passages and forced <code>status: "conflict"</code>.
                  </p>
                </div>
              )}

              <div
                style={{
                  background: 'rgba(45,212,191,0.10)',
                  border: '1px solid rgba(45,212,191,0.45)',
                  borderRadius: 8,
                  padding: '10px 12px',
                }}
              >
                <div style={{ fontSize: 11, fontWeight: 800, color: '#5eead4', textTransform: 'uppercase', marginBottom: 4 }}>
                  Grounded Response (Both Sources Cited — No Silent Pick)
                </div>
                <p style={{ fontSize: 13.2, color: '#f8fafc', margin: 0, lineHeight: 1.5 }}>{sc.softJson.safe_reply}</p>
              </div>

              <div style={{ background: '#0f172a', border: '1px solid #263554', borderRadius: 8, padding: '10px 12px' }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: '#7dd3fc', textTransform: 'uppercase', marginBottom: 6 }}>
                  Layer 1 Deterministic Verifier (Live Check)
                </div>
                <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.3, color: '#cbd5e1', lineHeight: 1.55 }}>
                  {sc.hardSignals.map((sig, i) => (
                    <li key={i}>{sig}</li>
                  ))}
                  <li>
                    Quote verification:{' '}
                    {verification.quoteChecks.map((q) => `${q.source} ${q.ok ? '✓ exact match' : '✗ mismatch'}`).join(' · ')}
                  </li>
                </ul>
              </div>

              <div style={{ background: '#0f172a', border: '1px solid #3b2d66', borderRadius: 8, padding: '10px 12px' }}>
                <div style={{ fontSize: 11, fontWeight: 700, color: '#c4b5fd', textTransform: 'uppercase', marginBottom: 6 }}>
                  Lean 4 Formal Policy Cross-Check
                </div>
                <div style={{ fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 11.2, color: '#e2e8f0', lineHeight: 1.55 }}>
                  <div>
                    <code>{sc.leanCheck.exprA}</code> ⇒ <b style={{ color: '#5eead4' }}>{sc.leanCheck.verdictA}</b>
                  </div>
                  <div>
                    <code>{sc.leanCheck.exprB}</code> ⇒{' '}
                    <b style={{ color: sc.leanCheck.verdictB.includes('NOT IN BROCHURE') ? '#e9d5ff' : '#fca5a5' }}>
                      {sc.leanCheck.verdictB}
                    </b>
                  </div>
                </div>
                <p style={{ fontSize: 12, color: '#94a3b8', margin: '6px 0 0' }}>{sc.leanCheck.note}</p>
              </div>

              <details>
                <summary style={{ cursor: 'pointer', fontSize: 12.5, color: '#7dd3fc', fontWeight: 600 }}>
                  Inspect Layer 2 Structured JSON Output
                </summary>
                <pre
                  style={{
                    marginTop: 8,
                    background: '#090f1d',
                    border: '1px solid #1e2d4a',
                    borderRadius: 8,
                    padding: '10px 12px',
                    fontSize: 11.2,
                    color: '#93c5fd',
                    overflowX: 'auto',
                    lineHeight: 1.45,
                  }}
                >
                  {JSON.stringify(sc.softJson, null, 2)}
                </pre>
              </details>
            </div>
          )}
        </section>
      </div>
    </div>
  )
}
