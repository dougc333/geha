import React, { useState } from "react";
import {
  CheckCircle2,
  AlertTriangle,
  Sparkles,
  FileCode2,
  Table2,
  ScanSearch,
  RefreshCw,
} from "lucide-react";
import { cropImageUrl, triggerCompileOcr } from "../api";
import { BoxReviewPanel } from "./BoxReviewPanel";
import type { BoxesPayload, CalculatedTable, PagePayload } from "../types";

interface Props {
  payload: PagePayload | null;
  selectedTableId: string | null;
  llmKeyConfigured: boolean;
  onSelectTable: (tableId: string) => void;
  boxes: BoxesPayload | null;
  onBoxesChange: (b: BoxesPayload) => void;
  drawing: boolean;
  onToggleDrawing: () => void;
  onRefreshPage: () => void;
}

type IframeMode = "table" | "fullpage" | "crop" | "deepseek";
type InspectorTab = "pre_llm" | "llm_loop" | "box_review";

export const InspectorPane: React.FC<Props> = ({
  payload,
  selectedTableId,
  llmKeyConfigured,
  onSelectTable,
  boxes,
  onBoxesChange,
  drawing,
  onToggleDrawing,
  onRefreshPage,
}) => {
  const [iframeMode, setIframeMode] = useState<IframeMode>("table");
  const [tab, setTab] = useState<InspectorTab>("pre_llm");
  const [llmResult, setLlmResult] = useState<{ docId: string; page: number; html: string } | null>(null);
  const [compiling, setCompiling] = useState(false);
  const [compileMsg, setCompileMsg] = useState<string | null>(null);

  if (!payload) {
    return (
      <section className="pane right-pane">
        <div className="empty-state">Select a coverage-policy PDF to inspect extracted HTML &amp; schema.</div>
      </section>
    );
  }

  const tables: CalculatedTable[] = payload.pre_llm_spec.calculated_tables;
  const activeTable =
    tables.find((t) => t.table_id === selectedTableId) ?? tables[0] ?? null;
  const activeStandalone =
    payload.standalone_tables.find((s) => s.table_id === activeTable?.table_id) ??
    payload.standalone_tables[0] ??
    null;

  const deepseekHtml =
    llmResult && llmResult.docId === payload.document_id && llmResult.page === payload.page ? llmResult.html : null;

  const effectiveIframeMode: IframeMode =
    iframeMode === "deepseek" && !deepseekHtml
      ? "fullpage"
      : iframeMode === "table" && !activeStandalone
      ? "fullpage"
      : iframeMode === "crop" && !activeTable
      ? "fullpage"
      : iframeMode;

  const DEEPSEEK_STYLE =
    "<style>body{font:14px system-ui,sans-serif;margin:16px}table{border-collapse:collapse;width:100%}th{background:#0f2037;color:#fff;text-align:left}td,th{border:1px solid #9aa7b5;padding:5px 8px}</style>";
  const iframeSrcDoc =
    effectiveIframeMode === "deepseek" && deepseekHtml
      ? DEEPSEEK_STYLE + deepseekHtml
      : effectiveIframeMode === "table" && activeStandalone
      ? activeStandalone.html
      : payload.extracted_html;

  const isOcr = payload.preflight.needs_ocr;
  const llm = payload.llm_response;

  const handleCompile = async (force: boolean) => {
    setCompiling(true);
    setCompileMsg(null);
    try {
      const res = await triggerCompileOcr(payload.document_id, force);
      setCompileMsg(`Compiled OCR specs: ${JSON.stringify(res.result)}`);
      onRefreshPage();
    } catch (err) {
      setCompileMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setCompiling(false);
    }
  };

  return (
    <section className="pane right-pane">
      {/* TOP HALF: Extracted HTML iframe */}
      <div className="iframe-panel">
        <div className="pane-toolbar">
          <div className="toolbar-group">
            <button
              className={`btn ${effectiveIframeMode === "table" ? "primary" : ""}`}
              disabled={!activeStandalone}
              onClick={() => setIframeMode("table")}
            >
              <Table2 size={14} /> Extracted Table HTML
            </button>
            <button
              className={`btn ${effectiveIframeMode === "fullpage" ? "primary" : ""}`}
              onClick={() => setIframeMode("fullpage")}
            >
              <FileCode2 size={14} /> Full Page HTML
            </button>
            <button
              className={`btn ${effectiveIframeMode === "crop" ? "primary" : ""}`}
              disabled={!activeTable}
              onClick={() => setIframeMode("crop")}
            >
              <ScanSearch size={14} /> 300-DPI Zoomed Crop
            </button>
            <button
              className={`btn ${effectiveIframeMode === "deepseek" ? "primary" : ""}`}
              disabled={!deepseekHtml}
              title={deepseekHtml ? "" : "Submit a box to DeepSeek from the Box Review tab first"}
              onClick={() => setIframeMode("deepseek")}
            >
              <Sparkles size={14} /> DeepSeek Result
            </button>
          </div>

          {tables.length > 1 && (
            <div className="toolbar-group">
              {tables.map((t) => (
                <button
                  key={t.table_id}
                  className={`pill-btn ${t.table_id === activeTable?.table_id ? "active" : ""}`}
                  onClick={() => onSelectTable(t.table_id)}
                >
                  {t.table_id}
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="iframe-host">
          {effectiveIframeMode === "crop" && activeTable ? (
            <div className="crop-preview-wrap">
              <div className="crop-meta">
                300-DPI Padded Crop · <code>zoom_crop_bbox = [{activeTable.zoom_crop_bbox.join(", ")}]</code>{" "}
                (tight <code>table_bbox = [{activeTable.table_bbox.join(", ")}]</code>)
              </div>
              <img
                src={cropImageUrl(payload.document_id, payload.page, activeTable.zoom_crop_bbox, 300)}
                alt={`300 DPI crop for ${activeTable.table_id}`}
                className="crop-preview-img"
              />
            </div>
          ) : (
            <iframe
              title={`Extracted HTML - ${payload.document_id} page ${payload.page}`}
              srcDoc={iframeSrcDoc}
              sandbox={effectiveIframeMode === "deepseek" ? "" : "allow-same-origin"}
              className="html-iframe"
            />
          )}
        </div>
      </div>

      {/* BOTTOM HALF: Pre-LLM Spec & Schema vs. 7-Page LLM Response & Corrective Loop */}
      <div className="inspector-panel">
        <div className="inspector-tabs">
          <button
            className={`tab-btn ${tab === "pre_llm" ? "active" : ""}`}
            onClick={() => setTab("pre_llm")}
          >
            Pre-LLM Spec &amp; Python Schema ({tables.length} {tables.length === 1 ? "table" : "tables"})
          </button>
          <button
            className={`tab-btn ${tab === "llm_loop" ? "active" : ""} ${isOcr ? "ocr-highlight" : ""}`}
            onClick={() => setTab("llm_loop")}
          >
            <Sparkles size={14} />
            LLM Response &amp; Corrective Loop
            {isOcr && <span className="mini-tag amber">7-Page OCR Track</span>}
          </button>
          <button
            className={`tab-btn ${tab === "box_review" ? "active" : ""}`}
            onClick={() => setTab("box_review")}
          >
            <ScanSearch size={14} />
            Box Review &amp; DeepSeek Table
          </button>
        </div>

        <div className="inspector-scroll">
          {tab === "box_review" ? (
            <BoxReviewPanel
              payload={payload}
              boxes={boxes}
              onBoxesChange={onBoxesChange}
              drawing={drawing}
              onToggleDrawing={onToggleDrawing}
              onResult={(html) => {
                setLlmResult({ docId: payload.document_id, page: payload.page, html });
                setIframeMode("deepseek");
              }}
            />
          ) : tab === "pre_llm" ? (
            <div className="stack">
              {/* $0 PyMuPDF Preflight strip */}
              <div className="info-card">
                <div className="card-head">
                  <span>$0 PyMuPDF Preflight (Before Any LLM Call)</span>
                  <span className={`status-chip ${isOcr ? "amber" : "green"}`}>
                    {isOcr ? `NEEDS OCR · ${payload.preflight.reason}` : "NATIVE TEXT · $0 LOCAL"}
                  </span>
                </div>
                <div className="metrics-grid">
                  <div>
                    <span className="m-lbl">Extractable Chars</span>
                    <span className="m-val">{payload.preflight.char_count}</span>
                  </div>
                  <div>
                    <span className="m-lbl">Vector Drawings</span>
                    <span className="m-val">{payload.preflight.drawing_count}</span>
                  </div>
                  <div>
                    <span className="m-lbl">Max Image Area</span>
                    <span className="m-val">{Math.round(payload.preflight.max_image_area_frac * 100)}%</span>
                  </div>
                  <div>
                    <span className="m-lbl">Doc Verify Gate</span>
                    <span className={`m-val ${payload.verify.passed ? "ok-txt" : "err-txt"}`}>
                      {payload.verify.passed ? "PASS (0 errors)" : `${payload.verify.hard_errors.length} errors`}
                    </span>
                  </div>
                </div>
              </div>

              {/* Calculated Table BBox & Schema Cards */}
              {tables.length === 0 ? (
                <div className="info-card muted-box">
                  No tables detected on page {payload.page} (narrative / criteria page).
                </div>
              ) : (
                tables.map((t) => (
                  <div
                    key={t.table_id}
                    className={`info-card clickable ${t.table_id === activeTable?.table_id ? "selected" : ""}`}
                    onClick={() => onSelectTable(t.table_id)}
                  >
                    <div className="card-head">
                      <span>
                        <strong>{t.table_id}</strong> — {t.section}
                      </span>
                      <span className="mini-tag">{t.kind} · {t.extraction_method}</span>
                    </div>
                    <div className="schema-row">
                      <span>
                        <strong>table_bbox:</strong> <code>[{t.table_bbox.join(", ")}]</code>
                      </span>
                      <span>
                        <strong>zoom_crop_bbox:</strong> <code>[{t.zoom_crop_bbox.join(", ")}]</code>
                      </span>
                      <span>
                        <strong>Shape:</strong> <code>{t.schema.num_cols} cols × {t.schema.num_data_rows} rows</code>
                      </span>
                    </div>
                    <div className="col-chips">
                      {t.schema.columns.map((c) => (
                        <span key={c.index} className="col-chip">
                          <span className="col-idx">{c.index}</span> {c.name}
                        </span>
                      ))}
                    </div>
                  </div>
                ))
              )}

              <details className="raw-json">
                <summary>View Raw Pre-LLM Spec &amp; Schema JSON (SHA-256: {payload.source_sha256.slice(0, 12)}…)</summary>
                <pre>{JSON.stringify(payload.pre_llm_spec, null, 2)}</pre>
              </details>
            </div>
          ) : (
            <div className="stack">
              {!isOcr || !llm ? (
                <div className="info-card ok-card">
                  <div className="card-head">
                    <span><CheckCircle2 size={15} /> Zero LLM Calls Needed on This Page</span>
                    <span className="status-chip green">$0 NATIVE TRACK</span>
                  </div>
                  <p className="body-copy">
                    Page {payload.page} of <code>{payload.document_id}</code> has{" "}
                    <strong>{payload.preflight.char_count}</strong> native extractable characters and passes
                    deterministic PyMuPDF extraction. Switch to <strong>datroway</strong> (pages 1–4) or{" "}
                    <strong>elrexfio</strong> (pages 1–3) to inspect the 7-page LLM response &amp; corrective loop.
                  </p>
                </div>
              ) : (
                <>
                  {/* LLM Compilation & Replay Summary */}
                  <div className="info-card">
                    <div className="card-head">
                      <span>1-Time Vision LLM Spec → Eliminates 6-Pass Visual Correction Loop</span>
                      <button
                        className="btn small"
                        disabled={compiling || !llmKeyConfigured}
                        onClick={() => handleCompile(true)}
                        title={
                          llmKeyConfigured
                            ? "Re-run live Pass-1 + Pass-2 Vision LLM compile on this PDF"
                            : "Set ANTHROPIC_API_KEY or OPENAI_API_KEY to re-run live LLM compile"
                        }
                      >
                        <RefreshCw size={13} className={compiling ? "spin" : ""} />
                        {compiling ? "Compiling…" : llmKeyConfigured ? "Re-run Live LLM" : "Pinned Spec (Offline)"}
                      </button>
                    </div>
                    <div className="schema-row">
                      <span><strong>Pinned Spec:</strong> <code>{llm.spec_file}</code></span>
                      <span><strong>Compiled By:</strong> <code>{llm.compiled_by}</code></span>
                      <span><strong>Replay Cost:</strong> <code className="ok-txt">$0 · 0 LLM calls</code></span>
                    </div>
                    {compileMsg && <div className="compile-msg">{compileMsg}</div>}
                  </div>

                  {/* Pass 1 & Pass 2 Returned BBoxes */}
                  <div className="info-card">
                    <div className="card-head">
                      <span>LLM Returned Bounding Boxes (Pass 1 @ 150 DPI → Pass 2 @ 300 DPI Crop)</span>
                      <span className="mini-tag green">
                        {llm.pass2_zoomed_table_crops.length} verified{" "}
                        {llm.pass2_zoomed_table_crops.length === 1 ? "table" : "tables"}
                      </span>
                    </div>
                    {llm.pass2_zoomed_table_crops.length === 0 ? (
                      <p className="body-copy">
                        Pass 1 (150 DPI) returned {llm.pass1_full_page.returned_block_count ?? llm.returned_blocks.length}{" "}
                        narrative/list blocks and 0 tables on page {payload.page}.
                      </p>
                    ) : (
                      llm.pass2_zoomed_table_crops.map((crop, idx) => (
                        <div key={idx} className="llm-bbox-row">
                          <div>
                            <strong>{crop.section}</strong> <span className="mini-tag">{crop.kind}</span>
                          </div>
                          <div className="schema-row">
                            <span>
                              <strong>LLM returned bbox:</strong>{" "}
                              <code className="ok-txt">[{crop.returned_bbox_norm.join(", ")}]</code>
                            </span>
                            <span>
                              <strong>300-DPI zoom crop:</strong>{" "}
                              <code>[{crop.zoom_crop_bbox.join(", ")}]</code>
                            </span>
                            <span>
                              <strong>Verified:</strong> <code>{crop.num_cols}c × {crop.num_data_rows}r</code>
                            </span>
                          </div>
                        </div>
                      ))
                    )}
                  </div>

                  {/* Corrective Loop History (HTML <-> PNG/PDF) */}
                  <div className="info-card">
                    <div className="card-head">
                      <span>Corrective Loop Trace (HTML ↔ PNG/PDF Visual Diff)</span>
                      <span className="mini-tag amber">
                        {llm.corrective_loop_history.length} recorded iteration(s)
                      </span>
                    </div>
                    {llm.corrective_loop_history.map((step, idx) => {
                      const isMatch = step.verdict === "match";
                      return (
                        <div key={idx} className={`loop-step ${isMatch ? "match" : "mismatch"}`}>
                          <div className="loop-head">
                            <span>
                              {isMatch ? <CheckCircle2 size={14} /> : <AlertTriangle size={14} />}
                              <strong>Iteration {step.iteration}</strong> — verdict:{" "}
                              <code>{step.verdict}</code>
                            </span>
                            <span className="muted-tiny">{step.errors.length} error(s)</span>
                          </div>
                          {step.note && <p className="body-copy">{step.note}</p>}
                          {step.errors.map((err, eIdx) => (
                            <div key={eIdx} className="loop-err">
                              <div><strong>Category:</strong> <code>{err.category}</code></div>
                              <div><strong>PDF Source Evidence:</strong> {err.source_evidence}</div>
                              <div><strong>HTML Evidence:</strong> <code>{err.html_evidence}</code></div>
                              <div><strong>Correction Applied:</strong> {err.correction}</div>
                            </div>
                          ))}
                        </div>
                      );
                    })}
                  </div>

                  <details className="raw-json">
                    <summary>View Full LLM Response JSON ({llm.returned_blocks.length} blocks)</summary>
                    <pre>{JSON.stringify(llm, null, 2)}</pre>
                  </details>
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </section>
  );
};
