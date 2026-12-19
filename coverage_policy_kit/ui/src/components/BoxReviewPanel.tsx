import React, { useEffect, useMemo, useRef, useState } from "react";
import { PenLine, Send, Trash2 } from "lucide-react";
import { retryDocling, setBoxStatus, setCustomBox, submitTableHtml } from "../api";
import { BOX_COLORS } from "../types";
import type { Bbox, BoxInfo, BoxesPayload, BoxStatus, DetectedSchema, PagePayload } from "../types";

interface Props {
  payload: PagePayload;
  boxes: BoxesPayload | null;
  onBoxesChange: (b: BoxesPayload) => void;
  drawing: boolean;
  onToggleDrawing: () => void;
  onResult: (html: string) => void;
}

const LS = { prompt: "cpk.prompt", schema: "cpk.schema", model: "cpk.model" };
const SOURCE_LABEL = { docling: "Docling" } as const;

function schemaToText(s: DetectedSchema): string {
  return JSON.stringify(
    {
      columns: s.columns,
      header_rows: s.header_rows,
      num_data_rows: s.num_data_rows,
      num_cols: s.num_cols,
      merged_cells: "Use colspan/rowspan only where the page visibly spans cells; otherwise one value per cell.",
      empty_cells: "Keep empty cells as <td></td>; never drop a column.",
    },
    null,
    2
  );
}

export const BoxReviewPanel: React.FC<Props> = ({ payload, boxes, onBoxesChange, drawing, onToggleDrawing, onResult }) => {
  const docId = payload.document_id;
  const page = payload.page;
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [prompt, setPrompt] = useState(() => localStorage.getItem(LS.prompt) ?? "");
  const [schema, setSchema] = useState(() => localStorage.getItem(LS.schema) ?? "");
  const [model, setModel] = useState(() => localStorage.getItem(LS.model) ?? "");
  const [includeImage, setIncludeImage] = useState(false);
  const [selected, setSelected] = useState<string>("");
  const [result, setResult] = useState<{ html: string; prompt_sent: string } | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const schemaTouched = useRef(false);

  // Fill editable fields from server defaults the first time (unless the user saved their own).
  useEffect(() => {
    if (!boxes) return;
    setPrompt((p) => p || boxes.default_prompt);
    setSchema((s) => s || boxes.default_schema);
    setModel((m) => m || boxes.default_model);
  }, [boxes?.default_prompt]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (prompt) localStorage.setItem(LS.prompt, prompt);
    if (schema) localStorage.setItem(LS.schema, schema);
    if (model) localStorage.setItem(LS.model, model);
  }, [prompt, schema, model]);

  const live = useMemo(() => (boxes?.boxes ?? []).filter((b) => b.status !== "deleted"), [boxes]);
  const candidates = useMemo(() => {
    const c: { id: string; label: string; bbox: Bbox; schema?: DetectedSchema }[] = live.map((b) => ({
      id: b.id,
      label: `${SOURCE_LABEL[b.source]} ${b.id.split("-")[1]}${b.status === "approved" ? " ✓" : ""}`,
      bbox: b.bbox,
      schema: b.schema,
    }));
    if (boxes?.custom) c.push({ id: "custom", label: "Drawn box", bbox: boxes.custom, schema: undefined });
    return c;
  }, [live, boxes?.custom]);

  // Default selection: drawn box, else first approved, else first candidate.
  useEffect(() => {
    if (candidates.some((c) => c.id === selected)) return;
    const pick =
      candidates.find((c) => c.id === "custom") ??
      candidates.find((c) => live.find((b) => b.id === c.id)?.status === "approved") ??
      candidates[0];
    setSelected(pick?.id ?? "");
  }, [candidates, selected, live]);

  // Selecting a detector box loads its detected schema into the editable schema (until the user edits it).
  useEffect(() => {
    const c = candidates.find((x) => x.id === selected);
    if (c?.schema && !schemaTouched.current) setSchema(schemaToText(c.schema));
  }, [selected]); // eslint-disable-line react-hooks/exhaustive-deps

  const wrap = async (fn: () => Promise<BoxesPayload>) => {
    setBusy(true);
    setError(null);
    try {
      onBoxesChange(await fn());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const setStatus = (b: BoxInfo, status: BoxStatus) => wrap(() => setBoxStatus(docId, page, b.id, status));

  const deleteAll = () =>
    wrap(async () => {
      let last = boxes!;
      for (const b of live) last = await setBoxStatus(docId, page, b.id, "deleted");
      return last;
    });

  const submit = async () => {
    const c = candidates.find((x) => x.id === selected);
    if (!c) return;
    setSubmitting(true);
    setError(null);
    setResult(null);
    try {
      const res = await submitTableHtml(docId, page, { bbox: c.bbox, prompt, schema, model, include_image: includeImage });
      setResult(res);
      onResult(res.html);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  };

  if (!boxes) return <div className="empty-state">Loading boxes…</div>;

  return (
    <div className="stack">
      {error && <div className="error-banner">{error}</div>}

      <div className="info-card">
        <div className="card-head">
          <span>Detected tables · page {page}</span>
          <span className={`status-chip ${boxes.docling_status === "ready" ? "green" : boxes.docling_status === "error" ? "red" : "amber"}`}>
            Docling: {boxes.docling_status === "running" ? "running (first run per PDF takes a while)…" : boxes.docling_status}
          </span>
        </div>
        {boxes.docling_status === "error" && (
          <div className="muted-tiny">
            {boxes.docling_error}{" "}
            <button className="btn small" onClick={() => void wrap(() => retryDocling(docId, page))}>
              Retry Docling
            </button>
          </div>
        )}
        <div className="stack" style={{ gap: 8 }}>
          {boxes.boxes.length === 0 && <div className="muted-tiny">No tables detected by either tool on this page.</div>}
          {boxes.boxes.map((b) => (
            <div key={b.id} className="br-row" style={{ opacity: b.status === "deleted" ? 0.5 : 1 }}>
              <span className="br-swatch" style={{ background: BOX_COLORS[b.source] }} />
              <div className="br-grow">
                <strong>
                  {SOURCE_LABEL[b.source]} {b.id.split("-")[1]}
                </strong>{" "}
                <code>[{b.bbox.join(", ")}]</code> · {b.status}
                <div className="muted-tiny">
                  {b.schema.num_cols} cols × {b.schema.num_data_rows} data rows · {b.schema.header_rows} header row(s)
                  {b.schema.columns.length > 0 && <> · {b.schema.columns.map((c) => c || "∅").join(" | ")}</>}
                </div>
              </div>
              <button className="btn small primary" disabled={busy || b.status === "approved"} onClick={() => void setStatus(b, "approved")}>
                Approve
              </button>
              <button className="btn small" disabled={busy || b.status !== "approved"} onClick={() => void setStatus(b, "pending")}>
                Unapprove
              </button>
              {b.status === "deleted" ? (
                <button className="btn small" disabled={busy} onClick={() => void setStatus(b, "pending")}>
                  Restore
                </button>
              ) : (
                <button className="btn small" disabled={busy} onClick={() => void setStatus(b, "deleted")}>
                  <Trash2 size={12} /> Delete
                </button>
              )}
            </div>
          ))}

          <div className="br-row">
            <span className="br-swatch" style={{ background: BOX_COLORS.custom }} />
            <div className="br-grow">
              <strong>Drawn box</strong> {boxes.custom ? <code>[{boxes.custom.join(", ")}]</code> : <span className="muted-tiny">none yet</span>}
            </div>
            <button className={`btn small ${drawing ? "amber-active" : "primary"}`} onClick={onToggleDrawing}>
              <PenLine size={12} /> {drawing ? "Drag on the PDF… (click to cancel)" : "Draw box"}
            </button>
            <button className="btn small" disabled={busy || !boxes.custom} onClick={() => void wrap(() => setCustomBox(docId, page, null))}>
              <Trash2 size={12} /> Delete
            </button>
          </div>

          <div>
            <button className="btn small" disabled={busy || live.length === 0} onClick={() => void deleteAll()}>
              <Trash2 size={12} /> Delete all detector boxes on this page
            </button>
          </div>
        </div>
      </div>

      <div className="info-card">
        <div className="card-head">
          <span>Send a box to DeepSeek (via Nous) for an HTML table</span>
          <span className={`status-chip ${boxes.nous_key_configured ? "green" : "red"}`}>
            {boxes.nous_key_configured ? "NOUS_API_KEY set on server" : "NOUS_API_KEY missing on server"}
          </span>
        </div>

        <div className="br-label">Box to send</div>
        <div className="br-row">
          {candidates.length === 0 && <span className="muted-tiny">Draw a box or restore a detector box first.</span>}
          {candidates.map((c) => (
            <label key={c.id} className="chk">
              <input type="radio" name="send-box" checked={selected === c.id} onChange={() => setSelected(c.id)} /> {c.label}{" "}
              <code>[{c.bbox.join(", ")}]</code>
            </label>
          ))}
        </div>

        <div className="br-label">
          <span>Table schema (editable, inserted into the prompt as {"{{schema}}"})</span>
          <span>
            {(() => {
              const c = candidates.find((x) => x.id === selected);
              return (
                <button
                  className="btn small"
                  disabled={!c?.schema}
                  onClick={() => {
                    schemaTouched.current = false;
                    if (c?.schema) setSchema(schemaToText(c.schema));
                  }}
                >
                  Use detected schema of selected box
                </button>
              );
            })()}{" "}
            <button
              className="btn small"
              onClick={() => {
                schemaTouched.current = false;
                setSchema(boxes.default_schema);
              }}
            >
              Reset
            </button>
          </span>
        </div>
        <textarea
          className="br-textarea"
          value={schema}
          onChange={(e) => {
            schemaTouched.current = true;
            setSchema(e.target.value);
          }}
          spellCheck={false}
        />

        <div className="br-label">
          <span>
            Prompt (editable; placeholders: {"{{document}} {{page}} {{bbox}} {{text}} {{schema}}"})
          </span>
          <button className="btn small" onClick={() => setPrompt(boxes.default_prompt)}>
            Reset to default
          </button>
        </div>
        <textarea className="br-textarea" style={{ minHeight: 220 }} value={prompt} onChange={(e) => setPrompt(e.target.value)} spellCheck={false} />
        {!prompt.includes("{{schema}}") && <div className="muted-tiny">⚠ The prompt has no {"{{schema}}"} placeholder, so the schema will not be sent.</div>}
        {!prompt.includes("{{text}}") && !includeImage && <div className="muted-tiny">⚠ The prompt has no {"{{text}}"} placeholder and no image is attached.</div>}

        <div className="br-row" style={{ marginTop: 8 }}>
          <label className="chk">
            Model <input className="br-input" style={{ width: 280 }} value={model} onChange={(e) => setModel(e.target.value)} />
          </label>
          <label className="chk">
            <input
              type="checkbox"
              checked={includeImage}
              onChange={(e) => {
                setIncludeImage(e.target.checked);
                if (e.target.checked && model === boxes.default_model) setModel(boxes.vision_model);
              }}
            />
            Send crop image (needs a vision model, e.g. {boxes.vision_model})
          </label>
          <button className="btn primary" disabled={submitting || !selected || !boxes.nous_key_configured} onClick={() => void submit()}>
            <Send size={13} /> {submitting ? "Asking DeepSeek…" : "Submit to DeepSeek"}
          </button>
        </div>

        {result && (
          <div className="stack" style={{ marginTop: 10 }}>
            <div className="br-label">Returned HTML table (rendered in a sandboxed frame)</div>
            <iframe className="br-result" sandbox="" srcDoc={`<style>body{font:13px sans-serif}table{border-collapse:collapse}td,th{border:1px solid #999;padding:3px 6px}</style>${result.html}`} title="DeepSeek table" />
            <details>
              <summary>Raw HTML</summary>
              <textarea className="br-textarea" readOnly value={result.html} />
            </details>
            <details>
              <summary>Exact prompt sent</summary>
              <textarea className="br-textarea" readOnly value={result.prompt_sent} />
            </details>
          </div>
        )}
      </div>
    </div>
  );
};
