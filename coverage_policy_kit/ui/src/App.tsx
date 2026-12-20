import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, AlertCircle, Filter } from "lucide-react";
import { applyPageReview, fetchBoxes, fetchDocuments, fetchHealth, fetchPage } from "./api";
import { InspectorPane } from "./components/InspectorPane";
import { PdfViewerPane } from "./components/PdfViewerPane";
import type { BoxesPayload, DocumentSummary, HealthInfo, PagePayload } from "./types";

export const App: React.FC = () => {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [ocrOnly, setOcrOnly] = useState(false);
  const [docId, setDocId] = useState<string>("geha-coverage-policy-datroway");
  const [page, setPage] = useState<number>(1);
  const [zoom, setZoom] = useState<number>(100);
  const [payload, setPayload] = useState<PagePayload | null>(null);
  const [selectedTableId, setSelectedTableId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [boxes, setBoxes] = useState<BoxesPayload | null>(null);
  const [drawing, setDrawing] = useState(false);

  const [showSpecBbox, setShowSpecBbox] = useState(true);
  const [showZoomCropBbox, setShowZoomCropBbox] = useState(true);
  const [showLlmBbox, setShowLlmBbox] = useState(true);

  useEffect(() => {
    Promise.all([fetchHealth(), fetchDocuments()])
      .then(([h, list]) => {
        setHealth(h);
        setDocs(list);
        if (list.length > 0 && !list.some((d) => d.document_id === docId)) {
          setDocId(list[0].document_id);
        }
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  const loadPage = useCallback((targetDoc: string, targetPage: number) => {
    if (!targetDoc) return;
    setError(null);
    fetchPage(targetDoc, targetPage)
      .then((data) => {
        setPayload(data);
        setSelectedTableId(data.pre_llm_spec.calculated_tables[0]?.table_id ?? null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, []);

  useEffect(() => {
    loadPage(docId, page);
  }, [docId, page, loadPage]);

  const [reviewBusy, setReviewBusy] = useState(false);
  const approvedPages = payload?.document_id === docId ? payload.approved_pages : [];
  const pageApproved = approvedPages.includes(page);

  const handleReview = async (action: "approve" | "unapprove") => {
    const msg =
      action === "approve"
        ? `Approve page ${page} of ${docId} and write it to reviewed/ (production)?`
        : `Unapprove page ${page} of ${docId}? This DELETES that page's files from reviewed/.`;
    if (!window.confirm(msg)) return;
    setReviewBusy(true);
    setError(null);
    try {
      const res = await applyPageReview(docId, page, action);
      setPayload((prev) =>
        prev ? { ...prev, approved_pages: res.approved_pages, review_dir_exists: res.approved_pages.length > 0 } : prev
      );
      setDocs((prev) =>
        prev.map((d) => (d.document_id === docId ? { ...d, approved_pages: res.approved_pages } : d))
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setReviewBusy(false);
    }
  };

  // Detector boxes (PyMuPDF + Docling) for the current page; poll while Docling is still running.
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    setBoxes(null);
    setDrawing(false);
    const load = () =>
      fetchBoxes(docId, page)
        .then((b) => {
          if (cancelled) return;
          setBoxes(b);
          if (b.docling_status === "running") timer = window.setTimeout(load, 3000);
        })
        .catch((e) => !cancelled && setError(e instanceof Error ? e.message : String(e)));
    load();
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [docId, page]);

  const filteredDocs = ocrOnly ? docs.filter((d) => d.has_ocr) : docs;

  const handleSelectDoc = (nextId: string) => {
    setDocId(nextId);
    setPage(1);
  };

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-title">Coverage Policy Kit</span>
          <span className="brand-sub">
            {health
              ? `${health.total_pdfs} PDFs · ${health.total_pages} pages (${health.ocr_pages} OCR)`
              : "Loading corpus…"}
          </span>
        </div>

        <div className="doc-controls">
          <button
            className={`btn small ${ocrOnly ? "amber-active" : ""}`}
            onClick={() => {
              const next = !ocrOnly;
              setOcrOnly(next);
              if (next) {
                const firstOcr = docs.find((d) => d.has_ocr);
                if (firstOcr && !docs.find((d) => d.document_id === docId)?.has_ocr) {
                  setDocId(firstOcr.document_id);
                  setPage(1);
                }
              }
            }}
          >
            <Filter size={13} />
            {ocrOnly ? "Showing 7 OCR Pages (2 PDFs)" : "Filter: 7 OCR Pages Only"}
          </button>

          <select
            className="doc-select"
            value={docId}
            onChange={(e) => handleSelectDoc(e.target.value)}
          >
            {filteredDocs.map((d) => (
              <option key={d.document_id} value={d.document_id}>
                {d.has_ocr ? "[OCR] " : "[NATIVE] "}
                {d.document_id} ({d.page_count}p)
              </option>
            ))}
          </select>
        </div>

        <div className="header-status">
          {payload?.harness?.page && (
            <span
              className={`status-chip h-${payload.harness.page.verdict === "no_tables" ? "approve" : payload.harness.page.verdict}`}
              title={`Harness: ${payload.harness.page.reason}`}
            >
              HARNESS {payload.harness.page.verdict === "approve" || payload.harness.page.verdict === "no_tables" ? "✓ APPROVE" : payload.harness.page.verdict === "reject" ? "✗ REJECT" : "? UNRESOLVED"}
            </span>
          )}
          <span className={`status-chip ${pageApproved ? "green" : ""}`}>
            {pageApproved ? `PAGE ${page} APPROVED` : `PAGE ${page} NOT APPROVED`}
            {payload ? ` · ${approvedPages.length}/${payload.page_count} pages` : ""}
          </span>
          <button
            className="btn small primary"
            disabled={reviewBusy || !payload || pageApproved}
            onClick={() => void handleReview("approve")}
          >
            Approve page
          </button>
          <button
            className="btn small"
            disabled={reviewBusy || !payload || !pageApproved}
            onClick={() => void handleReview("unapprove")}
          >
            Unapprove page
          </button>
          {payload && (
            <>
              <span className={`status-chip ${payload.preflight.needs_ocr ? "amber" : "green"}`}>
                {payload.preflight.needs_ocr ? "OCR SPEC / LLM TRACK" : "$0 NATIVE TRACK"}
              </span>
              <span className={`status-chip ${payload.verify.passed ? "green" : "red"}`}>
                {payload.verify.passed ? (
                  <>
                    <CheckCircle2 size={13} /> PASS · 0 errors
                  </>
                ) : (
                  <>
                    <AlertCircle size={13} /> {payload.verify.hard_errors.length} error(s)
                  </>
                )}
              </span>
            </>
          )}
        </div>
      </header>

      {payload && (
        <div className="review-path">
          <span>Review dir{payload.review_dir_exists ? "" : " (created on first approval)"}:</span>
          <code title="Click to copy" onClick={() => void navigator.clipboard?.writeText(payload.review_dir)}>
            {payload.review_dir}
          </code>
        </div>
      )}

      {payload?.harness?.page && (
        <div className="review-path">
          <span>Harness verdict:</span>
          <code>
            {payload.harness.page.verdict} — {payload.harness.page.reason} ({payload.harness.page.source})
          </code>
          <span>· document: {payload.harness.doc_verdict}</span>
        </div>
      )}

      {error && <div className="error-banner">{error}</div>}

      <main className="workspace">
        <PdfViewerPane
          payload={payload}
          page={page}
          zoom={zoom}
          selectedTableId={selectedTableId}
          showSpecBbox={showSpecBbox}
          showZoomCropBbox={showZoomCropBbox}
          showLlmBbox={showLlmBbox}
          boxes={boxes}
          drawing={drawing}
          onDrawn={(bbox) => {
            setDrawing(false);
            void import("./api").then(({ setCustomBox }) =>
              setCustomBox(docId, page, bbox).then(setBoxes).catch((e) => setError(String(e)))
            );
          }}
          onPageChange={setPage}
          onZoomChange={setZoom}
          onSelectTable={setSelectedTableId}
          onToggleSpecBbox={() => setShowSpecBbox((v) => !v)}
          onToggleZoomCropBbox={() => setShowZoomCropBbox((v) => !v)}
          onToggleLlmBbox={() => setShowLlmBbox((v) => !v)}
        />

        <InspectorPane
          payload={payload}
          selectedTableId={selectedTableId}
          llmKeyConfigured={Boolean(health?.llm_key_configured)}
          onSelectTable={setSelectedTableId}
          boxes={boxes}
          onBoxesChange={setBoxes}
          drawing={drawing}
          onToggleDrawing={() => setDrawing((d) => !d)}
          onRefreshPage={() => loadPage(docId, page)}
        />
      </main>
    </div>
  );
};
