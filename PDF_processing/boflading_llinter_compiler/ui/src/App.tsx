import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  CellJsonPayload,
  CompareRunRow,
  CompareRunsResponse,
  CriticalJsonPayload,
  DocResult,
  DocsIndex,
  OcrEngine,
  RerunJob,
  RunsIndex,
} from "./types";

type MainTab = "inspector" | "benchmark";
type RhsMode = "critical" | "cells" | "canonical";
type LhsMode = "interactive" | "rawpdf";

function fmtVal(v: unknown): string {
  if (v === null || v === undefined) return "null";
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

export default function App() {
  const [mainTab, setMainTab] = useState<MainTab>("inspector");
  const [compareRuns, setCompareRuns] = useState<CompareRunRow[]>([]);
  const [benchRunId, setBenchRunId] = useState<string>("");

  const [runsIndex, setRunsIndex] = useState<RunsIndex | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [ocrEngine, setOcrEngine] = useState<OcrEngine>("tesseract");
  const [ocrDpi, setOcrDpi] = useState<number>(144);
  const [tier2Enabled, setTier2Enabled] = useState<boolean>(false);
  const [activeJob, setActiveJob] = useState<RerunJob | null>(null);

  const [index, setIndex] = useState<DocsIndex | null>(null);
  const [docIdx, setDocIdx] = useState<number>(0);
  const [docResult, setDocResult] = useState<DocResult | null>(null);
  const [rhsMode, setRhsMode] = useState<RhsMode>("critical");
  const [lhsMode, setLhsMode] = useState<LhsMode>("interactive");

  const [critIdx, setCritIdx] = useState<number>(0);
  const [cellIdx, setCellIdx] = useState<number>(0);

  const [critPayload, setCritPayload] = useState<CriticalJsonPayload | null>(null);
  const [cellPayload, setCellPayload] = useState<CellJsonPayload | null>(null);

  const [zoom, setZoom] = useState<number>(52);
  const [showAllBoxes, setShowAllBoxes] = useState<boolean>(true);
  const [copied, setCopied] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const iframeRef = useRef<HTMLIFrameElement | null>(null);

  const runQs = selectedRunId ? `?run=${encodeURIComponent(selectedRunId)}` : "";

  // 1. Load all crawl_dir-timestamped runs + VLM provider status + comparison table
  const refreshRuns = useCallback(async (selectRun?: string) => {
    const [r, rc] = await Promise.all([fetch("/api/runs"), fetch("/api/runs/compare")]);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = (await r.json()) as RunsIndex;
    setRunsIndex(data);
    if (rc.ok) {
      const cmp = (await rc.json()) as CompareRunsResponse;
      setCompareRuns(cmp.runs);
      if (selectRun) {
        setBenchRunId(selectRun);
      } else if (!benchRunId && cmp.runs.length > 0) {
        setBenchRunId(cmp.runs[0].run_id);
      }
    }
    if (selectRun) {
      setSelectedRunId(selectRun);
    } else if (!selectedRunId && data.latest_run_id) {
      setSelectedRunId(data.latest_run_id);
    }
  }, [selectedRunId, benchRunId]);

  useEffect(() => {
    refreshRuns().catch((e) => setError(`Failed to load /api/runs: ${String(e)}`));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 2. Load the 9 PDFs index for the currently selected run
  useEffect(() => {
    fetch(`/api/docs${runQs}`)
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json() as Promise<DocsIndex>;
      })
      .then((data) => {
        setIndex(data);
        setDocIdx((prev) => Math.min(prev, Math.max(0, data.documents.length - 1)));
      })
      .catch((e) => setError(`Failed to load /api/docs: ${String(e)}`));
  }, [runQs]);

  const currentSummary = index?.documents[docIdx] ?? null;

  // 3. Load selected PDF's result.json whenever PDF or Run changes
  useEffect(() => {
    if (!currentSummary) return;
    setDocResult(null);
    setCritPayload(null);
    setCellPayload(null);
    setCritIdx(0);
    setCellIdx(0);
    fetch(`/api/docs/${encodeURIComponent(currentSummary.stem)}${runQs}`)
      .then((r) => r.json() as Promise<DocResult>)
      .then((data) => setDocResult(data))
      .catch((e) => setError(`Failed to load ${currentSummary.stem}: ${String(e)}`));
  }, [currentSummary, runQs]);

  const activeCritRef = docResult?.critical_files[critIdx] ?? null;
  const activeCellRef = docResult?.cell_files[cellIdx] ?? null;

  // 4. Load active Critical Field JSON file
  useEffect(() => {
    if (!currentSummary || !activeCritRef) return;
    fetch(
      `/api/docs/${encodeURIComponent(currentSummary.stem)}/critical/${encodeURIComponent(activeCritRef.filename)}${runQs}`
    )
      .then((r) => r.json() as Promise<CriticalJsonPayload>)
      .then(setCritPayload)
      .catch(() => {});
  }, [currentSummary, activeCritRef, runQs]);

  // 5. Load active Cell JSON file
  useEffect(() => {
    if (!currentSummary || !activeCellRef) return;
    fetch(
      `/api/docs/${encodeURIComponent(currentSummary.stem)}/cells/${encodeURIComponent(activeCellRef.filename)}${runQs}`
    )
      .then((r) => r.json() as Promise<CellJsonPayload>)
      .then(setCellPayload)
      .catch(() => {});
  }, [currentSummary, activeCellRef, runQs]);

  // 6. Trigger a rerun (either Tier-1 Only $0 OR current Tier-2 toggle state)
  const triggerRerun = async (useTier2: boolean) => {
    const engineLabel = ocrEngine === "rapidocr" ? "RapidOCR" : "Tesseract";
    setActiveJob({
      job_id: "pending",
      status: "running",
      ocr_engine: ocrEngine,
      ocr_dpi: ocrDpi,
      tier2_vlm: useTier2,
      done: 0,
      total: 9,
      message: useTier2
        ? `Starting ${engineLabel} @ ${ocrDpi} DPI + Tier-2 Vision LLM rerun...`
        : `Starting ${engineLabel} @ ${ocrDpi} DPI Tier-1 Only ($0) rerun...`,
      run_id: null,
      error: null,
    });
    try {
      const resp = await fetch("/api/runs/rerun", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ocr_engine: ocrEngine, ocr_dpi: ocrDpi, tier2_vlm: useTier2, conf_threshold: 90.0 }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setActiveJob({
          job_id: "err",
          status: "error",
          ocr_engine: ocrEngine,
          tier2_vlm: useTier2,
          done: 0,
          total: 9,
          message: data.error || `HTTP ${resp.status}`,
          run_id: null,
          error: data.error || `HTTP ${resp.status}`,
        });
        return;
      }
      setActiveJob(data as RerunJob);
    } catch (e) {
      setActiveJob({
        job_id: "err",
        status: "error",
        ocr_engine: ocrEngine,
        tier2_vlm: useTier2,
        done: 0,
        total: 9,
        message: String(e),
        run_id: null,
        error: String(e),
      });
    }
  };

  // Poll running job until completion, then switch dropdown to new timestamped run
  useEffect(() => {
    if (!activeJob || activeJob.status !== "running" || activeJob.job_id === "pending") return;
    const timer = window.setInterval(async () => {
      try {
        const r = await fetch(`/api/runs/jobs/${encodeURIComponent(activeJob.job_id)}`);
        if (!r.ok) return;
        const job = (await r.json()) as RerunJob;
        setActiveJob(job);
        if (job.status === "done" && job.run_id) {
          window.clearInterval(timer);
          await refreshRuns(job.run_id);
        } else if (job.status === "error") {
          window.clearInterval(timer);
        }
      } catch {
        // ignore transient poll error
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [activeJob, refreshRuns]);

  // Compute active highlight box for LHS iframe
  const highlightState = useMemo(() => {
    if (rhsMode === "critical" && activeCritRef) {
      return {
        box: activeCritRef.box_px,
        label: `${activeCritRef.index}/${docResult?.critical_files.length ?? 0}: ${activeCritRef.field}`,
        status: activeCritRef.matched ? "pass" : "fail",
      };
    }
    if (rhsMode === "cells" && activeCellRef) {
      return {
        box: activeCellRef.box_px,
        label: `${activeCellRef.index}/${docResult?.cell_files.length ?? 0}: ${activeCellRef.cell_id}`,
        status: activeCellRef.escalate_to_vlm ? "fail" : "pass",
      };
    }
    return { box: null, label: "", status: "neutral" };
  }, [rhsMode, activeCritRef, activeCellRef, docResult]);

  // Push zoom, overlay toggle & active box highlight to the LHS iframe via postMessage
  const syncIframe = useCallback(
    (scrollToActive: boolean) => {
      const win = iframeRef.current?.contentWindow;
      if (!win || lhsMode !== "interactive") return;
      win.postMessage(
        {
          type: "viewerState",
          zoom,
          showAllBoxes,
          activeBox: highlightState.box,
          activeLabel: highlightState.label,
          activeStatus: highlightState.status,
          scrollToActive,
        },
        "*"
      );
    },
    [zoom, showAllBoxes, highlightState, lhsMode]
  );

  useEffect(() => {
    syncIframe(true);
  }, [syncIframe]);

  // Click any box inside LHS iframe -> jump RHS to that cell
  useEffect(() => {
    const onMsg = (ev: MessageEvent) => {
      const d = ev.data || {};
      if (d.type === "viewerReady") {
        syncIframe(true);
      } else if (d.type === "selectCell" && docResult) {
        const idx = docResult.cell_files.findIndex((c) => c.cell_id === d.cellId);
        if (idx >= 0) {
          setRhsMode("cells");
          setCellIdx(idx);
        }
      }
    };
    window.addEventListener("message", onMsg);
    return () => window.removeEventListener("message", onMsg);
  }, [docResult, syncIframe]);

  // Keyboard shortcuts for JSON Prev/Next
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLSelectElement || e.target instanceof HTMLInputElement) return;
      if (e.key === "ArrowRight" || e.key === "]") {
        if (rhsMode === "critical" && docResult) {
          setCritIdx((i) => Math.min(docResult.critical_files.length - 1, i + 1));
        } else if (rhsMode === "cells" && docResult) {
          setCellIdx((i) => Math.min(docResult.cell_files.length - 1, i + 1));
        }
      } else if (e.key === "ArrowLeft" || e.key === "[") {
        if (rhsMode === "critical") setCritIdx((i) => Math.max(0, i - 1));
        else if (rhsMode === "cells") setCellIdx((i) => Math.max(0, i - 1));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [rhsMode, docResult]);

  if (error) {
    return <div className="status-msg">Error: {error}</div>;
  }
  if (!index || !currentSummary) {
    return <div className="status-msg">Loading 9 Logistics Bill of Lading runs...</div>;
  }

  const critPct = (currentSummary.critical_accuracy * 100).toFixed(1);
  const critClass =
    currentSummary.critical_matched === currentSummary.critical_total
      ? "critical-perfect"
      : currentSummary.critical_accuracy >= 0.9
      ? "critical-warn"
      : "critical-fail";

  const totalJsonCount =
    rhsMode === "critical"
      ? docResult?.critical_files.length ?? 0
      : docResult?.cell_files.length ?? 0;
  const activeJsonIdx = rhsMode === "critical" ? critIdx : cellIdx;

  const activeJsonObject =
    rhsMode === "critical"
      ? critPayload
      : rhsMode === "cells"
      ? cellPayload
      : docResult
      ? {
          run_id: docResult.run_id,
          source_pdf: docResult.source_pdf,
          template_fingerprint: docResult.template_fingerprint,
          tier2_vlm: docResult.tier2_vlm,
          lint_report: docResult.lint_report,
          invariants: docResult.invariants,
          verification: docResult.verification,
          fields: docResult.fields,
          containers: docResult.containers,
        }
      : null;

  const runPrefix = selectedRunId ? `runs/${selectedRunId}` : "results";
  const activeFilename =
    rhsMode === "critical"
      ? `${runPrefix}/${currentSummary.stem}/critical/${activeCritRef?.filename ?? ""}`
      : rhsMode === "cells"
      ? `${runPrefix}/${currentSummary.stem}/cells/${activeCellRef?.filename ?? ""}`
      : `${runPrefix}/${currentSummary.stem}/result.json`;

  const copyJson = () => {
    if (!activeJsonObject) return;
    navigator.clipboard.writeText(JSON.stringify(activeJsonObject, null, 2));
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  };

  const isRunning = activeJob?.status === "running";
  const vlmInfo = runsIndex?.vlm_provider;

  const viewerRunParam = selectedRunId ? `&run=${encodeURIComponent(selectedRunId)}` : "";
  const iframeSrc =
    lhsMode === "interactive"
      ? `/api/docs/${encodeURIComponent(currentSummary.stem)}/viewer?zoom=${zoom}${viewerRunParam}`
      : `/api/docs/${encodeURIComponent(currentSummary.stem)}/pdf${runQs}#zoom=${zoom}`;

  return (
    <div className="app-shell">
      {/* TOP BAR 1: Main View Tabs + PDF Prev/Next + Live Critical Fields Stats */}
      <header className="topbar">
        <div className="topbar-left">
          <span className="brand">BoL 3-Layer Inspector</span>
          <div className="seg">
            <button
              className={mainTab === "inspector" ? "active" : ""}
              onClick={() => setMainTab("inspector")}
            >
              Inspector
            </button>
            <button
              className={mainTab === "benchmark" ? "active" : ""}
              onClick={() => setMainTab("benchmark")}
            >
              Benchmark Runs ({compareRuns.length})
            </button>
          </div>
          {mainTab === "inspector" && (
          <div className="doc-nav">
            <button
              className="btn"
              disabled={docIdx <= 0}
              onClick={() => setDocIdx((i) => Math.max(0, i - 1))}
            >
              ← Prev PDF
            </button>
            <select
              className="doc-select"
              value={docIdx}
              onChange={(e) => setDocIdx(Number(e.target.value))}
            >
              {index.documents.map((d, i) => (
                <option key={d.stem} value={i}>
                  {i + 1}. {d.pdf_name} ({d.critical_matched}/{d.critical_total} · {(d.critical_accuracy * 100).toFixed(1)}%)
                </option>
              ))}
            </select>
            <button
              className="btn"
              disabled={docIdx >= index.documents.length - 1}
              onClick={() => setDocIdx((i) => Math.min(index.documents.length - 1, i + 1))}
            >
              Next PDF →
            </button>
            <span className="doc-counter">
              {docIdx + 1} / {index.documents.length}
            </span>
          </div>
          )}
        </div>

        <div className="topbar-stats">
          <span className={`stat-pill ${critClass}`}>
            Critical Fields: {currentSummary.critical_matched}/{currentSummary.critical_total} ({critPct}%)
          </span>
          <span className="stat-pill">
            Core: {currentSummary.core_scalar_matched}/{currentSummary.core_scalar_total}
          </span>
          <span className="stat-pill">
            Containers: {currentSummary.container_count_actual}/{currentSummary.container_count_expected} ({currentSummary.container_fields_matched}/{currentSummary.container_fields_total})
          </span>
          <span className="stat-pill good">
            Lint {currentSummary.lint_score} · Invariants {currentSummary.all_invariants_passed ? "PASS" : "FAIL"}
          </span>
          <span className="stat-pill muted">
            Run Total: {index.overall.critical_matched}/{index.overall.critical_total} ({(index.overall.critical_accuracy * 100).toFixed(1)}%)
          </span>
        </div>
      </header>

      {/* TOP BAR 2: crawl_dir Run Selector + Tier-1 OCR Engine + Tier-2 Vision LLM Toggle + Rerun Controls */}
      <div className="runbar">
        <div className="runbar-group">
          <span className="run-label">Run (UTC)</span>
          <select
            className="run-select"
            value={selectedRunId}
            onChange={(e) => setSelectedRunId(e.target.value)}
          >
            {(runsIndex?.runs ?? []).map((r) => (
              <option key={r.run_id} value={r.run_id}>
                {r.run_id} — {r.critical_matched}/{r.critical_total} ({(r.critical_accuracy * 100).toFixed(1)}%) · Core {r.core_scalar_matched}/{r.core_scalar_total} · {r.ocr_engine === "rapidocr" ? "RapidOCR" : "Tesseract"} @{r.ocr_dpi ?? 144}dpi
                {r.tier2_vlm_enabled ? ` + VLM (${r.tier2_model ?? "on"}, ${r.tier2_cells_updated} upd)` : " ($0)"}
              </option>
            ))}
          </select>
          <span className="doc-counter">
            {runsIndex?.run_count ?? 0} saved run{(runsIndex?.run_count ?? 0) === 1 ? "" : "s"}
          </span>
        </div>

        <div className="runbar-group">
          <span className="run-label">Tier-1 OCR</span>
          <div className="seg">
            <button
              className={ocrEngine === "tesseract" ? "active" : ""}
              onClick={() => setOcrEngine("tesseract")}
              title={runsIndex?.ocr_engines?.tesseract?.detail ?? "Tesseract 5 TSV"}
            >
              Tesseract
            </button>
            <button
              className={ocrEngine === "rapidocr" ? "active" : ""}
              disabled={runsIndex?.ocr_engines ? !runsIndex.ocr_engines.rapidocr?.available : false}
              onClick={() => setOcrEngine("rapidocr")}
              title={runsIndex?.ocr_engines?.rapidocr?.detail ?? "RapidOCR PP-OCRv6 ONNX (Docling OCR backend)"}
            >
              RapidOCR (PP-OCRv6)
            </button>
          </div>

          <span className="run-label">PNG DPI</span>
          <div className="seg">
            <button
              className={ocrDpi === 144 ? "active" : ""}
              onClick={() => setOcrDpi(144)}
              title="Render cell PNG crops at 144 DPI (faster)"
            >
              144
            </button>
            <button
              className={ocrDpi === 300 ? "active" : ""}
              onClick={() => setOcrDpi(300)}
              title="Render cell PNG crops at 300 DPI (OCR standard)"
            >
              300
            </button>
          </div>

          <button
            className={`btn ${tier2Enabled ? "toggle-on" : "toggle-off"}`}
            onClick={() => setTier2Enabled((v) => !v)}
            title={
              vlmInfo?.available
                ? `Active Tier-2 VLM: ${vlmInfo.provider}/${vlmInfo.model}`
                : "No API key detected in server env (NOUS_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY)"
            }
          >
            Tier-2 Vision LLM: {tier2Enabled ? "ON" : "OFF"}
            {vlmInfo?.available ? ` (${vlmInfo.model})` : " (no key)"}
          </button>

          <button
            className="btn primary"
            disabled={isRunning}
            onClick={() => triggerRerun(false)}
            title={`Rerun all 9 Logistics PDFs using ${ocrEngine === "rapidocr" ? "RapidOCR (PP-OCRv6)" : "Tesseract"} Tier-1 only ($0, no Vision LLM)`}
          >
            {isRunning && !activeJob?.tier2_vlm
              ? `Running ${ocrEngine === "rapidocr" ? "RapidOCR" : "Tesseract"}...`
              : `Rerun ${ocrEngine === "rapidocr" ? "RapidOCR" : "Tesseract"} ($0)`}
          </button>

          <button
            className="btn vlm-run"
            disabled={isRunning || !tier2Enabled}
            onClick={() => triggerRerun(true)}
            title={
              !tier2Enabled
                ? "Toggle 'Tier-2 Vision LLM: ON' first to enable VLM escalation rerun"
                : `Rerun all 9 Logistics PDFs with ${ocrEngine} + Tier-2 Vision LLM escalation on low-confidence cells`
            }
          >
            {isRunning && activeJob?.tier2_vlm ? "Running Tier-2 VLM..." : "Rerun with Tier-2 VLM"}
          </button>
        </div>
      </div>

      {/* LIVE RERUN PROGRESS / STATUS BANNER */}
      {activeJob && (
        <div className={`job-banner ${activeJob.status}`}>
          <span>
            {activeJob.status === "running"
              ? `⏳ [${activeJob.done}/${activeJob.total}] ${activeJob.message}`
              : activeJob.status === "done"
              ? `✓ ${activeJob.message}`
              : `✗ ${activeJob.message}`}
          </span>
          {activeJob.status !== "running" && (
            <button className="btn" onClick={() => setActiveJob(null)}>
              Dismiss
            </button>
          )}
        </div>
      )}

      {/* MAIN BODY: Either Benchmark Runs Comparison Tab OR Split Inspector Workspace */}
      {mainTab === "benchmark" ? (
        (() => {
          const activeBenchRun =
            compareRuns.find((r) => r.run_id === (benchRunId || selectedRunId)) ?? compareRuns[0] ?? null;
          const pctBadge = (matched: number, total: number) => {
            const pct = total ? (matched / total) * 100 : 100;
            const cls = matched === total ? "badge-green" : pct >= 95 ? "badge-cyan" : "badge-amber";
            return (
              <span className={`badge ${cls}`}>
                {matched}/{total} ({pct.toFixed(1)}%)
              </span>
            );
          };
          return (
            <div className="bench-view">
              <section className="bench-card">
                <div className="bench-card-head">
                  <div>
                    <div className="bench-title">Grand Comparison — All Saved Runs (9 Logistics BoLs, 6 Carrier Layouts)</div>
                    <div className="bench-sub">
                      Click any run row to preview its per-PDF breakdown below, or click Inspect to open it in the side-by-side verifier.
                    </div>
                  </div>
                  <span className="badge badge-muted">{compareRuns.length} saved runs</span>
                </div>
                <div className="bench-table-wrap">
                  <table className="bench-table">
                    <thead>
                      <tr>
                        <th>Pipeline &amp; Run ID (UTC)</th>
                        <th>Regexes?</th>
                        <th className="num">Critical (138)</th>
                        <th className="num">Core Scalars (156)</th>
                        <th className="num">Containers (96)</th>
                        <th className="num">100% Crit PDFs</th>
                        <th className="num">100% All PDFs</th>
                        <th className="num">T2 Esc / Upd</th>
                        <th className="num">Wall Time</th>
                        <th></th>
                      </tr>
                    </thead>
                    <tbody>
                      {compareRuns.map((r) => (
                        <tr
                          key={r.run_id}
                          className={activeBenchRun?.run_id === r.run_id ? "selected-row" : ""}
                          onClick={() => setBenchRunId(r.run_id)}
                        >
                          <td>
                            <strong>{r.label}</strong>
                            <span className="run-id-sub">{r.run_id}</span>
                          </td>
                          <td>
                            <span className={`badge ${r.uses_regexes ? "badge-muted" : "badge-green"}`}>
                              {r.uses_regexes ? "Yes" : "None (Zero-Regex)"}
                            </span>
                          </td>
                          <td className="num">{pctBadge(r.critical_matched, r.critical_total)}</td>
                          <td className="num">{pctBadge(r.core_scalar_matched, r.core_scalar_total)}</td>
                          <td className="num">{pctBadge(r.container_fields_matched, r.container_fields_total)}</td>
                          <td className="num">{r.perfect_critical_pdfs} / {r.pdf_count}</td>
                          <td className="num">{r.perfect_all_pdfs} / {r.pdf_count}</td>
                          <td className="num">
                            {r.tier2_vlm_enabled ? `${r.tier2_cells_escalated} / ${r.tier2_cells_updated}` : `0 (${r.flagged_cells} flagged)`}
                          </td>
                          <td className="num">{r.duration_s != null ? `${r.duration_s.toFixed(1)} s` : "—"}</td>
                          <td>
                            <button
                              className="btn primary"
                              onClick={(e) => {
                                e.stopPropagation();
                                setSelectedRunId(r.run_id);
                                setMainTab("inspector");
                              }}
                            >
                              Inspect →
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              {activeBenchRun && (
                <section className="bench-card">
                  <div className="bench-card-head">
                    <div>
                      <div className="bench-title">
                        Per-PDF Breakdown — {activeBenchRun.label}
                      </div>
                      <div className="bench-sub">
                        Run: {activeBenchRun.run_id} · Click any PDF to jump directly to it in the Inspector.
                      </div>
                    </div>
                    <button
                      className="btn primary"
                      onClick={() => {
                        setSelectedRunId(activeBenchRun.run_id);
                        setMainTab("inspector");
                      }}
                    >
                      Open Run in Inspector →
                    </button>
                  </div>
                  <div className="bench-table-wrap">
                    <table className="bench-table">
                      <thead>
                        <tr>
                          <th>#</th>
                          <th>PDF</th>
                          <th className="num">Cells</th>
                          <th className="num">Critical</th>
                          <th className="num">Core Scalars</th>
                          <th className="num">Container Fields</th>
                          <th className="num">Invariants</th>
                          <th className="num">T2 Esc / Upd</th>
                          <th className="num">Latency</th>
                          <th></th>
                        </tr>
                      </thead>
                      <tbody>
                        {activeBenchRun.documents.map((d, i) => (
                          <tr
                            key={d.stem}
                            onClick={() => {
                              setSelectedRunId(activeBenchRun.run_id);
                              setDocIdx(i);
                              setMainTab("inspector");
                            }}
                          >
                            <td>{i + 1}</td>
                            <td>
                              <strong>{d.pdf_name}</strong>
                              <span className="run-id-sub">{d.carrier_name} · fp={d.template_fingerprint}</span>
                            </td>
                            <td className="num">{d.cell_count}</td>
                            <td className="num">{pctBadge(d.critical_matched, d.critical_total)}</td>
                            <td className="num">{pctBadge(d.core_scalar_matched, d.core_scalar_total)}</td>
                            <td className="num">{pctBadge(d.container_fields_matched, d.container_fields_total)}</td>
                            <td className="num">
                              <span className={`badge ${d.all_invariants_passed ? "badge-green" : "badge-amber"}`}>
                                {d.all_invariants_passed ? "PASS" : "FAIL"}
                              </span>
                            </td>
                            <td className="num">
                              {activeBenchRun.tier2_vlm_enabled
                                ? `${d.tier2_cells_escalated ?? 0} / ${d.tier2_cells_updated ?? 0}`
                                : `${d.escalate_to_vlm_count} flagged`}
                            </td>
                            <td className="num">{d.latency_s != null ? `${d.latency_s.toFixed(1)} s` : "—"}</td>
                            <td>
                              <button className="btn">Open PDF →</button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              )}
            </div>
          );
        })()
      ) : (
      /* SPLIT WORKSPACE: LHS IFRAME + RHS JSON STEPPER */
      <main className="workspace">
        {/* LHS: Scrollable & Zoomable PDF Iframe */}
        <section className="pane pane-lhs">
          <div className="pane-toolbar">
            <div className="toolbar-group">
              <button
                className="btn"
                onClick={() => setZoom((z) => Math.max(25, z - 15))}
                title="Zoom out"
              >
                −
              </button>
              <span className="zoom-readout">{zoom}%</span>
              <button
                className="btn"
                onClick={() => setZoom((z) => Math.min(300, z + 15))}
                title="Zoom in"
              >
                +
              </button>
              <button className="btn" onClick={() => setZoom(52)}>
                Fit
              </button>
              <button className="btn" onClick={() => setZoom(100)}>
                100%
              </button>
              <button className="btn" onClick={() => setZoom(160)}>
                160%
              </button>
            </div>

            <div className="toolbar-group">
              {lhsMode === "interactive" && (
                <button
                  className={`btn ${showAllBoxes ? "active" : ""}`}
                  onClick={() => setShowAllBoxes((v) => !v)}
                >
                  {showAllBoxes ? "Boxes: ON" : "Boxes: OFF"}
                </button>
              )}
              <button
                className={`btn ${lhsMode === "interactive" ? "active" : ""}`}
                onClick={() => setLhsMode("interactive")}
              >
                Box Viewer (iframe)
              </button>
              <button
                className={`btn ${lhsMode === "rawpdf" ? "active" : ""}`}
                onClick={() => setLhsMode("rawpdf")}
              >
                Raw PDF (iframe)
              </button>
            </div>
          </div>

          <iframe
            key={`${selectedRunId}-${currentSummary.stem}-${lhsMode}`}
            ref={iframeRef}
            className="pdf-iframe"
            src={iframeSrc}
            title={`${currentSummary.pdf_name} viewer`}
          />
        </section>

        {/* RHS: Per-JSON Prev/Next Stepper & Verification View */}
        <section className="pane">
          <div className="pane-toolbar">
            <div className="rhs-tabs">
              <button
                className={`btn ${rhsMode === "critical" ? "active" : ""}`}
                onClick={() => setRhsMode("critical")}
              >
                Critical JSONs ({docResult?.critical_files.length ?? currentSummary.critical_total})
              </button>
              <button
                className={`btn ${rhsMode === "cells" ? "active" : ""}`}
                onClick={() => setRhsMode("cells")}
              >
                All Cell JSONs ({docResult?.cell_files.length ?? currentSummary.cell_count})
              </button>
              <button
                className={`btn ${rhsMode === "canonical" ? "active" : ""}`}
                onClick={() => setRhsMode("canonical")}
              >
                Full Canonical
              </button>
            </div>
            <span className="doc-counter">fp: {currentSummary.template_fingerprint}</span>
          </div>

          {rhsMode !== "canonical" && (
            <>
              <div className="stepper-bar">
                <div className="stepper-controls">
                  <button
                    className="btn primary"
                    disabled={activeJsonIdx <= 0}
                    onClick={() =>
                      rhsMode === "critical"
                        ? setCritIdx((i) => Math.max(0, i - 1))
                        : setCellIdx((i) => Math.max(0, i - 1))
                    }
                  >
                    ← Prev JSON
                  </button>
                  <span className="stepper-pos">
                    {totalJsonCount ? activeJsonIdx + 1 : 0} / {totalJsonCount}
                  </span>
                  <button
                    className="btn primary"
                    disabled={activeJsonIdx >= totalJsonCount - 1}
                    onClick={() =>
                      rhsMode === "critical"
                        ? setCritIdx((i) => Math.min(totalJsonCount - 1, i + 1))
                        : setCellIdx((i) => Math.min(totalJsonCount - 1, i + 1))
                    }
                  >
                    Next JSON →
                  </button>
                </div>
                <span className="filename-badge" title={activeFilename}>
                  {rhsMode === "critical" ? activeCritRef?.filename : activeCellRef?.filename}
                </span>
              </div>

              <div className="pill-strip">
                {rhsMode === "critical" &&
                  docResult?.critical_files.map((cf, i) => (
                    <button
                      key={cf.filename}
                      className={`jump-pill ${cf.matched ? "ok" : "fail"} ${i === critIdx ? "selected" : ""}`}
                      onClick={() => setCritIdx(i)}
                    >
                      {cf.matched ? "✓" : "✗"} {cf.index}. {cf.field}
                      {cf.tier2_updated ? " ⚡" : ""}
                    </button>
                  ))}
                {rhsMode === "cells" &&
                  docResult?.cell_files.map((cf, i) => (
                    <button
                      key={cf.filename}
                      className={`jump-pill ${cf.escalate_to_vlm ? "fail" : "ok"} ${i === cellIdx ? "selected" : ""}`}
                      onClick={() => setCellIdx(i)}
                    >
                      {cf.index}. {cf.cell_id}
                      {cf.mapped_fields.length ? ` (${cf.mapped_fields.length})` : ""}
                      {cf.tier2_updated ? " ⚡" : ""}
                    </button>
                  ))}
              </div>
            </>
          )}

          <div className="rhs-body">
            {rhsMode === "critical" && critPayload && (
              <div className={`verify-card ${critPayload.matched ? "pass" : "fail"}`}>
                <div className="verify-head">
                  <span className="field-title">{critPayload.field}</span>
                  <span className={critPayload.matched ? "badge-pass" : "badge-fail"}>
                    {critPayload.matched ? "MATCH ✓" : "MISMATCH ✗"}
                  </span>
                </div>
                <div className="kv-grid">
                  <span className="kv-label">Extracted</span>
                  <span className={`kv-val ${critPayload.matched ? "" : "mismatch"}`}>
                    {fmtVal(critPayload.actual)}
                  </span>
                  <span className="kv-label">Ground Truth</span>
                  <span className="kv-val">{fmtVal(critPayload.expected)}</span>
                  <span className="kv-label">Source Cell</span>
                  <span className="kv-val">
                    {critPayload.source_cell_id ?? "unmapped"}{" "}
                    {critPayload.box_px ? `box=${JSON.stringify(critPayload.box_px)}` : ""}
                  </span>
                  <span className="kv-label">OCR Conf</span>
                  <span className="kv-val">
                    min={critPayload.ocr_min_conf ?? "—"} · mean={critPayload.ocr_mean_conf ?? "—"} ·{" "}
                    {critPayload.tier2_vlm
                      ? `Tier-2 VLM (${critPayload.tier2_vlm.model}, ${critPayload.tier2_vlm.latency_ms}ms, changed=${String(critPayload.tier2_vlm.changed)})`
                      : critPayload.escalate_to_vlm
                      ? "escalate_to_vlm=true"
                      : "Tier-1 auto-pass"}
                  </span>
                </div>
              </div>
            )}

            {rhsMode === "cells" && cellPayload && (
              <div className={`verify-card ${cellPayload.escalate_to_vlm && !cellPayload.tier2_vlm ? "fail" : "pass"}`}>
                <div className="verify-head">
                  <span className="field-title">Cell {cellPayload.cell_id}</span>
                  <span className={cellPayload.escalate_to_vlm && !cellPayload.tier2_vlm ? "badge-fail" : "badge-pass"}>
                    {cellPayload.tier2_vlm
                      ? `TIER-2 VLM (${cellPayload.tier2_vlm.model})`
                      : `min_conf ${cellPayload.tier1_ocr?.min_conf ?? cellPayload.ocr.min_conf} ${
                          cellPayload.escalate_to_vlm ? "· ESCALATE" : "· HIGH CONF"
                        }`}
                  </span>
                </div>
                <div className="kv-grid">
                  <span className="kv-label">Box (px)</span>
                  <span className="kv-val">{JSON.stringify(cellPayload.box_px)}</span>
                  <span className="kv-label">Mapped Fields</span>
                  <span className="kv-val">
                    {cellPayload.mapped_fields.length ? cellPayload.mapped_fields.join(", ") : "(none)"}
                  </span>
                  <span className="kv-label">Tier-1 OCR</span>
                  <span className="kv-val">{cellPayload.tier1_ocr?.text ?? cellPayload.ocr.text ?? "(empty)"}</span>
                  {cellPayload.tier2_vlm && (
                    <>
                      <span className="kv-label">Tier-2 VLM</span>
                      <span className="kv-val">{cellPayload.tier2_vlm.text || cellPayload.tier2_vlm.error || "(empty)"}</span>
                    </>
                  )}
                </div>
              </div>
            )}

            <div className="json-box">
              <div className="json-box-head">
                <span>{activeFilename}</span>
                <button className="btn" onClick={copyJson}>
                  {copied ? "Copied!" : "Copy JSON"}
                </button>
              </div>
              <pre className="json-pre">
                {activeJsonObject ? JSON.stringify(activeJsonObject, null, 2) : "Loading JSON..."}
              </pre>
            </div>
          </div>
        </section>
      </main>
      )}
    </div>
  );
}
