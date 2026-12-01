import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import * as pdfjs from 'pdfjs-dist';
import worker from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import './style.css';

pdfjs.GlobalWorkerOptions.workerSrc = worker;
const origin = location.origin;
const pageLabel = (page) => String(page).padStart(3, '0');
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));
async function api(path, action) {
  const response = await fetch('/qc/' + path, action && {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(action),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

function usePdf(url) {
  const [result, setResult] = useState({});
  useEffect(() => {
    if (!url) return;
    let active = true;
    const task = pdfjs.getDocument({
      url, standardFontDataUrl: '/pdf-data/standard_fonts/',
      cMapUrl: '/pdf-data/cmaps/', cMapPacked: true, wasmUrl: '/pdf-data/wasm/',
    });
    task.promise.then(async (pdf) => {
      const pages = await Promise.all(Array.from({ length: pdf.numPages }, (_, i) => pdf.getPage(i + 1)));
      if (active) setResult({ url, pages });
    }).catch((error) => { if (active) setResult({ url, error: error.message }); });
    return () => { active = false; void task.destroy().catch(console.error); };
  }, [url]);
  return result.url === url ? result : {};
}

function PdfCanvas({ page, scale }) {
  const ref = useRef();
  const [error, setError] = useState('');
  useEffect(() => {
    const canvas = ref.current;
    const ratio = Math.min(window.devicePixelRatio, 2);
    const viewport = page.getViewport({ scale: scale * ratio });
    canvas.width = Math.ceil(viewport.width);
    canvas.height = Math.ceil(viewport.height);
    const task = page.render({ canvas, viewport });
    task.promise.catch((e) => { if (e.name !== 'RenderingCancelledException') setError(e.message); });
    return () => task.cancel();
  }, [page, scale]);
  return <><canvas ref={ref} />{error && <div className="render-error" role="alert">{error}</div>}</>;
}

function BoxLayer({ draw, boxes, page, view, send }) {
  const start = useRef(null);
  const [draft, setDraft] = useState(null);
  const point = (event) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return { x: clamp((event.clientX - rect.left) / rect.width, 0, 1), y: clamp((event.clientY - rect.top) / rect.height, 0, 1) };
  };
  const rectangle = (a, b) => ({ x: Math.min(a.x, b.x), y: Math.min(a.y, b.y), width: Math.abs(b.x - a.x), height: Math.abs(b.y - a.y) });
  return <div className={'layer' + (draw ? ' drawing' : '')}
    onPointerDown={(event) => {
      if (!draw || event.button !== 0) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      start.current = point(event);
    }}
    onPointerMove={(event) => { if (start.current) setDraft(rectangle(start.current, point(event))); }}
    onPointerCancel={() => { start.current = null; setDraft(null); }}
    onPointerUp={(event) => {
      if (!start.current) return;
      const box = rectangle(start.current, point(event));
      start.current = null;
      setDraft(null);
      const rect = event.currentTarget.getBoundingClientRect();
      if (box.width * rect.width >= 5 && box.height * rect.height >= 5) send({ type: 'box', page, box: { ...box, view } });
    }}>
    {[...boxes, ...(draw && draft ? [{ ...draft, id: 'draft' }] : [])].map((box) => <div className="box" key={box.id}
      style={{ left: box.x * 100 + '%', top: box.y * 100 + '%', width: box.width * 100 + '%', height: box.height * 100 + '%' }} />)}
  </div>;
}

function Surface({ page, width, height, view, pdfPage, available, htmlUrl, config, send }) {
  const ref = useRef();
  const [near, setNear] = useState(view !== 'input' || page === 1);
  useEffect(() => {
    if (view !== 'input') return;
    const observer = new IntersectionObserver(([entry]) => setNear(entry.isIntersecting), { rootMargin: '700px 0px' });
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, [view]);
  const scale = config.width / width;
  const selected = config.page === page;
  return <section className="sheet" data-page={page} ref={ref} aria-label={'Page ' + page}
    style={{ width: config.width, height: height * scale }}>
    {available === false ? <p className="viewer-message">No artifact for this page.</p>
      : pdfPage && near ? <PdfCanvas key={scale} page={pdfPage} scale={scale} />
      : htmlUrl ? <iframe title={'Generated HTML for page ' + page} sandbox="" src={htmlUrl} tabIndex={-1}
        style={{ width, height, transform: 'scale(' + scale + ')' }} /> : null}
    <BoxLayer key={page + ':' + view + ':' + config.draw} draw={selected && config.draw}
      boxes={selected ? config.boxes.filter((box) => box.view === view) : []}
      send={send} page={page} view={view} />
  </section>;
}

function Viewer({ side }) {
  const source = side === 'left';
  const send = useCallback((message) => window.parent.postMessage({ channel: 'qc-viewer', ...message }, origin), []);
  const [config, setConfig] = useState(null);
  const [viewport, setViewport] = useState(window.innerWidth);
  const lastPage = useRef(1);
  const lastJump = useRef(-1);
  const lastWidth = useRef(0);
  useEffect(() => {
    const receive = (event) => {
      if (event.origin === origin && event.source === window.parent && event.data?.channel === 'qc-config') setConfig(event.data);
    };
    const resize = () => setViewport(window.innerWidth);
    window.addEventListener('message', receive);
    window.addEventListener('resize', resize);
    send({ type: 'ready' });
    return () => { window.removeEventListener('message', receive); window.removeEventListener('resize', resize); };
  }, [send]);
  const url = source ? '/qc/input.pdf' : config?.view === 'pdf' && config.entry?.pdf
    ? '/qc/pages/' + config.page + '/source.pdf' : null;
  const { pages, error } = usePdf(url);
  const width = Math.max(100, viewport - 44) * (config?.zoom ?? 100) / 100;
  useLayoutEffect(() => {
    if (!config) return;
    if (!source) return;
    if (!pages) return;
    if (lastJump.current !== config.jump || lastWidth.current !== width) {
      const navigate = lastJump.current !== config.jump;
      lastJump.current = config.jump;
      lastWidth.current = width;
      const target = navigate ? config.page : lastPage.current;
      lastPage.current = target;
      const sheet = document.querySelector('[data-page="' + target + '"]');
      if (sheet) sheet.scrollIntoView({ block: sheet.offsetHeight < window.innerHeight ? 'center' : 'start', inline: 'nearest' });
    }
  }, [config, pages, width, source]);
  useEffect(() => {
    if (!source || !pages) return;
    send({ type: 'count', count: pages.length });
    let frame;
    const scroll = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        const sheets = document.querySelectorAll('.sheet');
        const center = window.innerHeight / 2;
        let nearest = Infinity, page;
        for (const sheet of sheets) {
          const { top, bottom } = sheet.getBoundingClientRect();
          const distance = Math.max(top - center, center - bottom, 0);
          if (distance < nearest) { nearest = distance; page = Number(sheet.dataset.page); }
          if (distance === 0) break;
        }
        if (page && page !== lastPage.current) { lastPage.current = page; send({ type: 'page', page }); }
      });
    };
    window.addEventListener('scroll', scroll, { passive: true });
    return () => { cancelAnimationFrame(frame); window.removeEventListener('scroll', scroll); };
  }, [pages, send, source]);
  useLayoutEffect(() => { if (!source) window.scrollTo(0, 0); }, [source, config?.page, config?.view]);
  if (!config) return null;
  if (!source && !config.entry?.[config.view]) return <p className="viewer-message">No {config.view.toUpperCase()} artifact for page {config.page}.</p>;
  if (error) return <p className="viewer-message" role="alert">{error}</p>;
  const state = { ...config, width };
  if (!source && config.view === 'html') return <main className="sheets"><Surface
    key={config.page + ':html'} page={config.page} width={config.entry.width} height={config.entry.height}
    view="html" htmlUrl={'/qc/pages/' + config.page + '/final.html'} config={state} send={send} /></main>;
  if (!pages) return <p className="viewer-message">Loading PDF…</p>;
  const edgePadding = (pdfPage) => {
    const { width: w, height: h } = pdfPage.getViewport({ scale: 1 });
    return 'max(14px, calc(50vh - ' + (h * width / w / 2) + 'px))';
  };
  return <main className="sheets" style={source ? {
    paddingTop: edgePadding(pages[0]), paddingBottom: edgePadding(pages.at(-1)),
  } : undefined}>{(source ? pages : pages.slice(0, 1)).map((pdfPage, index) => {
    const size = pdfPage.getViewport({ scale: 1 });
    return <Surface key={url + ':' + index} page={source ? index + 1 : config.page}
      width={size.width} height={size.height} view={source ? 'input' : 'pdf'} pdfPage={pdfPage} config={state} send={send} />;
  })}</main>;
}

function Toolbar({ title, page, count, zoom, setZoom, go, children }) {
  return <header className="toolbar">
    <div className="pane-title">{title}{children}</div>
    <div className="controls">
      <button className="icon" aria-label="Previous page" onClick={() => go(page - 1)} disabled={page <= 1}>‹</button>
      <span className="page-count">Page <b>{page}</b> / {count || '…'}</span>
      <button className="icon" aria-label="Next page" onClick={() => go(page + 1)} disabled={!count || page >= count}>›</button>
      <span className="divider" />
      <button className="icon" aria-label="Zoom out" onClick={() => setZoom(Math.max(25, zoom - 25))} disabled={zoom <= 25}>−</button>
      <button className="zoom" title="Reset to fit width" onClick={() => setZoom(100)}>{zoom}%</button>
      <button className="icon" aria-label="Zoom in" onClick={() => setZoom(Math.min(300, zoom + 25))} disabled={zoom >= 300}>+</button>
    </div>
  </header>;
}

function ReviewApp() {
  const [entries, setEntries] = useState({});
  const [count, setCount] = useState(0);
  const [page, setPage] = useState(1);
  const [jump, setJump] = useState(0);
  const [leftZoom, setLeftZoom] = useState(100);
  const [rightZoom, setRightZoom] = useState(100);
  const [view, setView] = useState('html');
  const [draw, setDraw] = useState(false);
  const [review, setReview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [manifestError, setManifestError] = useState('');
  const [ready, setReady] = useState(0);
  const left = useRef();
  const right = useRef();
  const pending = useRef(false);
  const current = useRef(1);
  const changePage = useCallback((next) => {
    if (next === current.current) return;
    current.current = next;
    setDraw(false);
    setFailure('');
    setPage(next);
  }, []);
  const go = (next) => { changePage(clamp(next, 1, count || 1)); setJump((i) => i + 1); };
  useEffect(() => {
    api('pages').then((rows) => setEntries(Object.fromEntries(rows.map((row) => [row.page, row]))))
      .catch((error) => setManifestError(error.message));
  }, []);
  useEffect(() => {
    let active = true;
    api('review/' + page).then((data) => { if (active) setReview(data); })
      .catch((error) => { if (active) setFailure(error.message); });
    return () => { active = false; };
  }, [page]);
  const saved = review?.page === page ? review : null;
  const boxes = saved?.boxes || [];
  const commit = useCallback(async (target, action) => {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setFailure('');
    try {
      const data = await api('review/' + target, action);
      if (current.current === target) setReview(data);
    } catch (error) { if (current.current === target) setFailure(error.message); }
    finally { pending.current = false; setBusy(false); }
  }, []);
  useEffect(() => {
    const receive = (event) => {
      const fromLeft = event.source === left.current?.contentWindow;
      const fromRight = event.source === right.current?.contentWindow;
      if (event.origin !== origin || !(fromLeft || fromRight) || event.data?.channel !== 'qc-viewer') return;
      const message = event.data;
      if (message.type === 'ready') setReady((n) => n + 1);
      if (message.type === 'count' && fromLeft) setCount(message.count);
      if (message.type === 'page' && fromLeft) changePage(message.page);
      if (message.type === 'box' && draw && message.page === page && (fromLeft ? message.box.view === 'input' : message.box.view === view)) {
        setDraw(false);
        void commit(page, { type: 'add', box: message.box });
      }
    };
    window.addEventListener('message', receive);
    return () => window.removeEventListener('message', receive);
  }, [changePage, commit, draw, page, view]);
  useEffect(() => {
    for (const [ref, zoom] of [[left, leftZoom], [right, rightZoom]]) {
      ref.current?.contentWindow?.postMessage({
        channel: 'qc-config', page, jump, zoom, view, draw, boxes, entry: entries[page],
      }, origin);
    }
  }, [ready, entries, page, jump, leftZoom, rightZoom, view, draw, saved]);
  const frameLoaded = () => setReady((n) => n + 1);
  return <main className="workspace">
    <header className="masthead">
      <div><div className="eyebrow">DOCUMENT QA</div><h1>PDF / HTML review</h1></div>
      <span className="filename">Microsoft · input.pdf</span>
    </header>
    <div className="reviewbar">
      <div className="review-state"><span className={'status ' + (boxes.length ? 'flagged' : saved?.approved ? 'approved' : '')}>
        {boxes.length ? 'Needs correction' : saved?.approved ? 'Approved' : 'Pending review'}</span>
        <strong>Page {pageLabel(page)}</strong>
        {boxes.length > 0 && <span className="muted">{saved.errorFile}</span>}
      </div>
      <div className="actions">
        <button className={draw ? 'active' : ''} aria-pressed={draw} disabled={!saved || busy} onClick={() => setDraw(!draw)}>
          {draw ? 'Cancel drawing' : 'Add error box'}</button>
        <button className="primary" disabled={!saved || !entries[page]?.html || busy || draw || boxes.length > 0}
          onClick={() => commit(page, { type: saved.approved ? 'reopen' : 'approve' })}>
          {saved?.approved ? 'Reopen page' : 'Approve page'}</button>
      </div>
    </div>
    {(draw || failure || manifestError || boxes.length > 0) && <div className="notice" aria-live="polite">
      {(failure || manifestError) && <span role="alert">{failure || manifestError}</span>}
      {draw && <span>Drag a rectangle on either page to mark the mismatch.</span>}
      {boxes.map((box, i) => <span className="error-chip" key={box.id}>Box {i + 1} · {box.view === 'input' ? 'Input PDF' : box.view.toUpperCase()}
        <button aria-label={'Remove error box ' + (i + 1)} disabled={busy} onClick={() => commit(page, { type: 'remove', id: box.id })}>×</button>
      </span>)}
    </div>}
    <div className="panes">
      <section className="pane" aria-label="Input viewer">
        <Toolbar title="Input PDF" page={page} count={count} zoom={leftZoom} setZoom={setLeftZoom} go={go}>
          <span className="pane-detail">Full document</span>
        </Toolbar>
        <iframe className="viewer" title="Multipage input PDF" src="/?viewer=left" ref={left} onLoad={frameLoaded} />
      </section>
      <section className="pane" aria-label="Comparison viewer">
        <Toolbar title="Page comparison" page={page} count={count} zoom={rightZoom} setZoom={setRightZoom} go={go}>
          <div className="tabs" aria-label="Comparison format">{['html', 'pdf'].map((mode) =>
            <button key={mode} aria-pressed={view === mode} onClick={() => { setDraw(false); setView(mode); }}>{mode.toUpperCase()}</button>)}</div>
        </Toolbar>
        <iframe className="viewer" title="Individual page PDF or HTML" src="/?viewer=right" ref={right} onLoad={frameLoaded} />
      </section>
    </div>
  </main>;
}

const side = new URLSearchParams(location.search).get('viewer');
document.body.classList.toggle('viewer-body', Boolean(side));
createRoot(document.getElementById('root')).render(side ? <Viewer side={side} /> : <ReviewApp />);
