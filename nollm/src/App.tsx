import { useCallback, useEffect, useRef, useState } from "react";
import type { HostMessage, ReviewConfig, ViewerMessage, ViewerMode } from "./types";

const clamp = (value: number, minimum: number, maximum: number) =>
  Math.min(maximum, Math.max(minimum, value));

type PanelProps = {
  title: string;
  subtitle: string;
  mode: ViewerMode;
  page: number;
  pageCount: number;
  zoom: number;
  frameRef: React.RefObject<HTMLIFrameElement | null>;
  onPrevious: () => void;
  onNext: () => void;
  onZoomOut: () => void;
  onZoomIn: () => void;
};

function ViewerPanel({
  title,
  subtitle,
  mode,
  page,
  pageCount,
  zoom,
  frameRef,
  onPrevious,
  onNext,
  onZoomOut,
  onZoomIn,
}: PanelProps) {
  return (
    <section className="viewer-panel" aria-label={title}>
      <header className="panel-header">
        <div className="panel-title-block">
          <span className={`panel-kicker panel-kicker--${mode}`}>
            {mode === "pdf" ? "Source" : "Extraction"}
          </span>
          <div>
            <h2>{title}</h2>
            <p>{subtitle}</p>
          </div>
        </div>
        <div className="panel-controls" aria-label={`${title} controls`}>
          <button type="button" onClick={onPrevious} disabled={page <= 1}>
            Previous
          </button>
          <span className="page-readout" aria-live="polite">
            Page <strong>{page}</strong> / {pageCount}
          </span>
          <button type="button" onClick={onNext} disabled={page >= pageCount}>
            Next
          </button>
          <span className="control-divider" aria-hidden="true" />
          <button className="icon-button" type="button" onClick={onZoomOut} aria-label={`Zoom out ${title}`}>
            −
          </button>
          <span className="zoom-readout">{Math.round(zoom * 100)}%</span>
          <button className="icon-button" type="button" onClick={onZoomIn} aria-label={`Zoom in ${title}`}>
            +
          </button>
        </div>
      </header>
      <div className="frame-shell">
        <iframe
          ref={frameRef}
          title={title}
          src={`/viewer.html?mode=${mode}`}
          className="document-frame"
        />
      </div>
    </section>
  );
}

export default function App() {
  const [config, setConfig] = useState<ReviewConfig | null>(null);
  const [page, setPage] = useState(1);
  const [pdfZoom, setPdfZoom] = useState(1);
  const [markdownZoom, setMarkdownZoom] = useState(1);
  const [error, setError] = useState<string | null>(null);
  const pdfFrame = useRef<HTMLIFrameElement>(null);
  const markdownFrame = useRef<HTMLIFrameElement>(null);

  const send = useCallback((mode: ViewerMode, message: HostMessage) => {
    const frame = mode === "pdf" ? pdfFrame.current : markdownFrame.current;
    frame?.contentWindow?.postMessage(message, window.location.origin);
  }, []);

  const goToPage = useCallback(
    (nextPage: number, source?: ViewerMode) => {
      if (!config) return;
      const bounded = clamp(nextPage, 1, config.pageCount);
      setPage(bounded);
      if (source !== "pdf") send("pdf", { type: "set-page", page: bounded });
      if (source !== "markdown") send("markdown", { type: "set-page", page: bounded });
    },
    [config, send],
  );

  useEffect(() => {
    fetch("/api/config")
      .then(async (response) => {
        if (!response.ok) throw new Error(await response.text());
        return response.json() as Promise<ReviewConfig>;
      })
      .then(setConfig)
      .catch((reason: unknown) => setError(reason instanceof Error ? reason.message : String(reason)));
  }, []);

  useEffect(() => {
    const onMessage = (event: MessageEvent<ViewerMessage>) => {
      if (event.origin !== window.location.origin || !event.data) return;
      if (event.data.type === "page-change") {
        goToPage(event.data.page, event.data.mode);
      } else if (event.data.type === "viewer-ready") {
        send(event.data.mode, { type: "set-page", page });
        send(event.data.mode, {
          type: "set-zoom",
          zoom: event.data.mode === "pdf" ? pdfZoom : markdownZoom,
        });
      } else if (event.data.type === "viewer-error") {
        setError(`${event.data.mode} viewer: ${event.data.message}`);
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [goToPage, markdownZoom, page, pdfZoom, send]);

  const updateZoom = (mode: ViewerMode, delta: number) => {
    const current = mode === "pdf" ? pdfZoom : markdownZoom;
    const next = clamp(Number((current + delta).toFixed(2)), 0.5, 2.5);
    if (mode === "pdf") setPdfZoom(next);
    else setMarkdownZoom(next);
    send(mode, { type: "set-zoom", zoom: next });
  };

  if (error) {
    return (
      <main className="state-page">
        <div className="state-card state-card--error">
          <p className="eyebrow">Viewer unavailable</p>
          <h1>Could not load the review workspace</h1>
          <pre>{error}</pre>
        </div>
      </main>
    );
  }

  if (!config) {
    return (
      <main className="state-page">
        <div className="state-card">
          <span className="loading-ring" aria-hidden="true" />
          <h1>Preparing the token-safe review</h1>
        </div>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <header className="app-header">
        <div>
          <p className="eyebrow">No-LLM verification workspace</p>
          <h1>Coverage policy extraction review</h1>
        </div>
        <div className="document-summary">
          <span className="status-badge">{config.qcStatus.replaceAll("_", " ")}</span>
          <div>
            <strong>{config.documentId.replaceAll("--", " / ")}</strong>
            <span>{config.runId} · {config.pageCount} pages</span>
          </div>
        </div>
      </header>

      <div className="sync-banner">
        <span className="sync-icon" aria-hidden="true">↕</span>
        <span>Scroll either document to synchronize the matching page.</span>
        <button type="button" onClick={() => goToPage(page)}>Recenter both</button>
      </div>

      <main className="workspace-grid">
        <ViewerPanel
          title="Original source PDF"
          subtitle="Immutable input/source.pdf"
          mode="pdf"
          page={page}
          pageCount={config.pageCount}
          zoom={pdfZoom}
          frameRef={pdfFrame}
          onPrevious={() => goToPage(page - 1)}
          onNext={() => goToPage(page + 1)}
          onZoomOut={() => updateZoom("pdf", -0.1)}
          onZoomIn={() => updateZoom("pdf", 0.1)}
        />
        <ViewerPanel
          title="Extracted page Markdown"
          subtitle="pages/page-NNN/page.md"
          mode="markdown"
          page={page}
          pageCount={config.pageCount}
          zoom={markdownZoom}
          frameRef={markdownFrame}
          onPrevious={() => goToPage(page - 1)}
          onNext={() => goToPage(page + 1)}
          onZoomOut={() => updateZoom("markdown", -0.1)}
          onZoomIn={() => updateZoom("markdown", 0.1)}
        />
      </main>
    </div>
  );
}
