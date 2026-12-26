import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

async function json(url, options) {
  const response = await fetch(url, {cache:'no-store', ...options});
  if (!response.ok) {
    const info = await response.json().catch(() => ({}));
    const error = Error(typeof info.detail === 'string' ? info.detail : `Request failed (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

const asset = path => '/artifacts/' + path.split('/').map(encodeURIComponent).join('/');
const detector = box => box.detector || ({manual:'Manual',docling:'Docling'}[box.evidence] || 'PyMuPDF');
const bounded = (value, scale) => Math.min(scale, Math.max(0, value));
const bounds = (x1, y1, x2, y2) => [Math.min(x1,x2),Math.min(y1,y2),Math.max(x1,x2),Math.max(y1,y2)];

function manualBoxId(kind) {
  const words = crypto.getRandomValues(new Uint32Array(4));
  const suffix = Array.from(words, word => word.toString(16).padStart(8, '0')).join('');
  return `${kind}-${suffix}`;
}

function applyChanges(boxes, changes) {
  if (!changes) return boxes;
  const existing = new Set(boxes.map(box => box.id));
  return [
    ...boxes.map(box => Object.hasOwn(changes, box.id) ? changes[box.id] : box).filter(Boolean),
    ...Object.values(changes).filter(box => box && !existing.has(box.id)),
  ];
}

const pagePath = key => {
  const [document, page] = key.split('/');
  return `/api/documents/${document}/pages/${page}`;
};

function HtmlPreview({src, bbox}) {
  const host = useRef(null);
  const [available, setAvailable] = useState(0);
  useLayoutEffect(() => {
    const panel = host.current;
    if (!panel) return;
    const measure = () => setAvailable(panel.clientWidth);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(panel);
    return () => observer.disconnect();
  }, [Boolean(bbox)]);

  if (!bbox) return <iframe title="Extracted HTML" src={src} sandbox=""/>;
  const width = Math.ceil((bbox[2] - bbox[0]) * 1.45) + 4;
  const height = Math.max(125, Math.ceil((bbox[3] - bbox[1]) * 1.45) + 62);
  const scale = available ? Math.min(1, available / width) : 1;
  return <div className="fitted-html" ref={host} style={{height:Math.ceil(height * scale)}}>
    <iframe title="Extracted HTML" src={src} sandbox=""
      style={{width,height,transform:`scale(${scale})`}}/>
  </div>;
}

function TextPreview({src, label='Markdown'}) {
  const [text, setText] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(src, {signal:controller.signal,cache:'no-store'});
        if (!response.ok) throw Error(`${label} request failed (${response.status}).`);
        setText(await response.text());
      } catch (error) {
        if (error.name !== 'AbortError') setError(error.message);
      }
    }
    load();
    return () => controller.abort();
  }, [src]);

  return <div className="markdown-preview">
    <a className="fileLink" href={src} target="_blank" rel="noreferrer">Open {label}</a>
    {text === null ? <p className="hint">{error || `Loading ${label}…`}</p> :
      <pre aria-label={label}>{text}</pre>}
  </div>;
}

const CHECK_STATUS = {passed:['✓','Matches the PDF'], failed:['✗','Doesn’t match the PDF'],
  'by-position':['✓','Read by position'], 'not-checked':['–','Not checked']};

/** Which code or model read this box, what was checked, and links to the functions that did it. */
function Provenance({result}) {
  const [open, setOpen] = useState(null);
  const provenance = result.provenance;
  if (!provenance) return <section className="provenance" aria-label="How it was read and checked">
    <h3>How it was read and checked</h3>
    <p className="hint">Not recorded. This was extracted before the app saved it. Re-extract to record it.</p>
  </section>;
  const reader = provenance.read_by;
  const old = [reader, ...provenance.checks.map(check => check.checked_by)].some(item => item.current === false);
  return <section className="provenance" aria-label="How it was read and checked">
    <h3>How it was read and checked</h3>
    <dl>
      <dt>Read by</dt>
      <dd>{reader.kind === 'llm' && <span>LLM {reader.model.split('/').at(-1)}, called from </span>}
        <CodeLink item={reader} onOpen={setOpen}/></dd>
      {provenance.checks.map(check => {
        const [mark, words] = CHECK_STATUS[check.status];
        return <React.Fragment key={check.name}>
          <dt>{check.name}</dt>
          <dd>
            <strong className={`check-${check.status}`}>{mark} {words}</strong>
            {check.note && <span>{check.note}.</span>}
            {check.issues.length > 0 && <ul>{check.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
            <span className="hint">{check.status === 'by-position' ? 'Read by ' : 'Checked by '}<CodeLink item={check.checked_by} onOpen={setOpen}/></span>
          </dd>
        </React.Fragment>;
      })}
      {provenance.checks.length === 0 && <><dt>Checks</dt><dd>Code doesn’t check charts and figures. Only the LLM reviewed this one.</dd></>}
    </dl>
    {old && <p className="old-code">Made with older code. Re-extract to use the current code.</p>}
    {open && <CodeViewer item={open} onClose={() => setOpen(null)}/>}
  </section>;
}

const sameTable = (first, second) => {
  const width = Math.min(first[2], second[2]) - Math.max(first[0], second[0]);
  const height = Math.min(first[3], second[3]) - Math.max(first[1], second[1]);
  const smaller = Math.min(...[first, second].map(box => (box[2] - box[0]) * (box[3] - box[1])));
  return width > 0 && height > 0 && width * height > smaller / 2;
};

/** The saved Docling spec of each table on the page, at the bottom of the review panel. */
function TableSpecs({specs, chosen, shown, onChoose, onShow}) {
  const [code, setCode] = useState(null);
  if (!specs) return <section className="table-specs"><h2>Table spec</h2><p className="hint">Loading…</p></section>;
  if (!specs.length) return <section className="table-specs"><h2>Table spec</h2><p className="hint">Docling found no table on this page.</p></section>;
  const {spec, file, pdf_changed: changed} = specs.find(item => item.spec.id === chosen) || specs[0];
  const cells = new Map(spec.cells.map(cell => [`${cell.row}/${cell.column}`, cell]));
  const covered = new Set(spec.cells.flatMap(cell => Array.from({length:cell.row_span * cell.column_span},
    (_, index) => `${cell.row + Math.floor(index / cell.column_span)}/${cell.column + index % cell.column_span}`)));
  return <section className="table-specs" aria-label="Table spec">
    <header>
      <h2>Table spec</h2>
      {specs.length > 1 && <div className="cluster" role="group" aria-label="Tables on this page">
        {specs.map(item => <button key={item.spec.id} aria-pressed={item.spec.id === spec.id} onClick={() => onChoose(item.spec.id)}>
          Table {item.spec.table}{item.to_review ? ' ⚠' : ''}</button>)}
      </div>}
      <button aria-pressed={shown} onClick={() => onShow(!shown)}>{shown ? 'Hide spec boxes' : 'Show spec boxes'}</button>
    </header>
    <p><strong>{spec.title || `Table ${spec.table}`}</strong> <span className="hint">page {spec.page}, {spec.rows} rows, {spec.columns} columns</span></p>
    <p className="hint">{file}</p>
    {changed && <p className="old-code">The PDF changed after this spec was made. Build the specs again.</p>}
    <dl>
      <dt>Read by</dt>
      <dd>Docling {spec.made_by.docling}, from <CodeLink item={spec.made_by} onOpen={setCode}/></dd>
      {spec.checks.map(check => {
        const [mark, words] = CHECK_STATUS[check.status];
        return <React.Fragment key={check.name}><dt>{check.name}</dt><dd>
          <strong className={`check-${check.status}`}>{mark} {words}</strong>{check.note && <span>{check.note}.</span>}
          {check.issues.length > 0 && <ul>{check.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
        </dd></React.Fragment>;
      })}
    </dl>
    <div className="spec-scroll" tabIndex={0} role="region" aria-label="Table as Docling read it"><table><tbody>
      {Array.from({length:spec.rows}, (_, row) => <tr key={row}>{Array.from({length:spec.columns}, (_, column) => {
        const cell = cells.get(`${row}/${column}`);
        if (!cell) return covered.has(`${row}/${column}`) ? null : <td key={column}/>;
        const Tag = cell.header ? 'th' : 'td';
        return <Tag key={column} rowSpan={cell.row_span} colSpan={cell.column_span}>{cell.text}</Tag>;
      })}</tr>)}
    </tbody></table></div>
    <details open><summary>Spec file</summary><pre tabIndex={0} aria-label="Spec file">{JSON.stringify(spec, null, 2)}</pre></details>
    {code && <CodeViewer item={code} onClose={() => setCode(null)}/>}
  </section>;
}

function CodeLink({item, onOpen}) {
  return <button type="button" className="code-link" onClick={() => onOpen(item)}>
    <code>{item.function}()</code> in {item.file}, line {item.line}</button>;
}

function CodeViewer({item, onClose}) {
  const dialog = useRef(null);
  const start = useRef(null);
  const [code, setCode] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { dialog.current.showModal(); }, []);
  useEffect(() => {
    json(`/api/code?${new URLSearchParams({file:item.file,function:item.function})}`).then(setCode)
      .catch(problem => setError(problem.message));
  }, [item]);
  useLayoutEffect(() => { start.current?.scrollIntoView({block:'start'}); }, [code]);
  return <dialog ref={dialog} className="code-viewer" aria-label={`Code of ${item.function}`} onClose={onClose}>
    <header>
      <strong>{item.function}() in {item.file}</strong>
      <button type="button" onClick={() => dialog.current.close()}>Close</button>
    </header>
    {item.current === false && <p className="old-code">This file changed after the extraction. You are looking at the current code.</p>}
    {error && <p className="extraction-error" role="alert">{error}</p>}
    {code && !code.line && <p className="hint">This function is no longer in the file.</p>}
    {code && <pre tabIndex={0}>{code.text.split('\n').map((line, index) => {
      const number = index + 1;
      return <span key={number} ref={number === code.line ? start : null}
        className={number >= code.line && number <= code.end_line ? 'in-function' : ''}><i>{number}</i>{line}{'\n'}</span>;
    })}</pre>}
  </dialog>;
}

function FigureComparison({result,mode,iteration}) {
  const file = name => result?.assets?.includes(name) ? asset(`${result.path}/${name}`) : null;
  const activeMode = iteration?.mode || mode;
  const html = file(iteration?.html || `figure-${activeMode}.html`);
  const png = file(iteration?.png || `figure-${activeMode}.png`);
  const title = activeMode[0].toUpperCase()+activeMode.slice(1);
  const label = iteration ? `${title} iteration ${iteration.iteration}` : `${title}-equivalent`;
  return <section className="figure-comparison" aria-label="Figure reconstruction comparison">
    <div className="comparison-row reconstruction-row">
      <article><h3>{label} HTML</h3>
        {html ? <iframe title={`${label} HTML`} src={html} sandbox=""/> : <p className="hint">Not generated.</p>}
      </article>
      <article><h3>{label} PNG</h3>
        {png ? <img src={png} alt={`${label} PNG`}/> : <p className="hint">Not generated.</p>}
      </article>
    </div>
  </section>;
}

function markdownCells(line) {
  return line.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());
}

function MarkdownDocument({text}) {
  const lines = text.split('\n');
  const blocks = [];
  for (let index = 0; index < lines.length;) {
    const line = lines[index].trimEnd();
    if (!line.trim() || line.trim() === '<!-- image -->') { index += 1; continue; }
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      const Tag = `h${heading[1].length}`;
      blocks.push(<Tag key={index}>{heading[2]}</Tag>);
      index += 1;
      continue;
    }
    if (line.trimStart().startsWith('|') && lines[index + 1]?.match(/^\s*\|?\s*:?-+/)) {
      const headers = markdownCells(line);
      index += 2;
      const rows = [];
      while (index < lines.length && lines[index].trimStart().startsWith('|')) {
        rows.push(markdownCells(lines[index]));
        index += 1;
      }
      blocks.push(<div className="verify-table-wrap" key={`table-${index}`}><table>
        <thead><tr>{headers.map((cell, column) => <th key={column}>{cell}</th>)}</tr></thead>
        <tbody>{rows.map((row, number) => <tr key={number}>{row.map((cell, column) => <td key={column}>{cell}</td>)}</tr>)}</tbody>
      </table></div>);
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items = [];
      while (index < lines.length && /^\s*[-*]\s+/.test(lines[index])) {
        items.push(lines[index].replace(/^\s*[-*]\s+/, ''));
        index += 1;
      }
      blocks.push(<ul key={`list-${index}`}>{items.map((item, number) => <li key={number}>{item}</li>)}</ul>);
      continue;
    }
    const paragraph = [line.trim()];
    index += 1;
    while (index < lines.length && lines[index].trim() &&
      !/^(#{1,6})\s+/.test(lines[index]) && !lines[index].trimStart().startsWith('|') &&
      !/^\s*[-*]\s+/.test(lines[index])) {
      paragraph.push(lines[index].trim());
      index += 1;
    }
    blocks.push(<p key={`p-${index}`}>{paragraph.join(' ')}</p>);
  }
  return <div className="verify-markdown-document">{blocks}</div>;
}

function AppLinks() {
  const verification = window.location.pathname === '/verify';
  const compare = window.location.pathname === '/compare';
  const chunkingReview = window.location.pathname === '/chunkingreview';
  const durableWorkflow = window.location.pathname === '/durableworkflow';
  const contextassy = window.location.pathname === '/contextassy';
  return <nav className="app-topbar" aria-label="Application views">
    <div className="cluster">
      <a href="/verify" aria-current={verification ? 'page' : undefined}>PDF / Markdown verification (/verify)</a>
      <a href="/compare" aria-current={compare ? 'page' : undefined}>Parser comparison (/compare)</a>
      <a href="/" aria-current={!verification && !compare && !chunkingReview && !durableWorkflow && !contextassy ? 'page' : undefined}>table_figure review (/)</a>
      <a href="/chunkingreview" aria-current={chunkingReview ? 'page' : undefined}>Chunking review (/chunkingreview)</a>
      <a href="/durableworkflow" aria-current={durableWorkflow ? 'page' : undefined}>Durable workflow (/durableworkflow)</a>
      <a href="/contextassy" aria-current={contextassy ? 'page' : undefined}>Context assembly (/contextassy)</a>
    </div>
    <a href="http://127.0.0.1:8243/namespaces/default/workflows" target="_blank" rel="noreferrer">Temporal history</a>
  </nav>;
}

function CompareApp() {
  const [data,setData] = useState(null);
  const [message,setMessage] = useState('Loading parser comparison…');
  const [enabled,setEnabled] = useState([]);
  const [sourceZoom,setSourceZoom] = useState(100);
  const [comparisonZoom,setComparisonZoom] = useState(100);
  const [pages,setPages] = useState({source:1,comparison:1});
  const sourceFrame = useRef(null);
  const comparisonFrame = useRef(null);

  async function refresh(reloadViewer=false) {
    try {
      const result = await json('/api/compare');
      setData(result);
      setEnabled(previous => previous.length ? previous.filter(name=>result.parsers.some(row=>row.id===name)) :
        result.parsers.filter(row=>row.status==='completed').map(row=>row.id));
      setMessage('');
      if (reloadViewer) {
        sourceFrame.current?.contentWindow?.postMessage({type:'compare-viewer-reload'},window.location.origin);
        comparisonFrame.current?.contentWindow?.postMessage({type:'compare-viewer-reload'},window.location.origin);
      }
      return result;
    } catch (error) {
      setMessage(error.message);
      return null;
    }
  }

  useEffect(()=>{ refresh(); },[]);
  useEffect(()=>{
    if (!data?.parsers.some(row=>row.status==='running')) return;
    const timer=setInterval(()=>refresh(true),2000);
    return()=>clearInterval(timer);
  },[data?.parsers.map(row=>`${row.id}:${row.status}`).join('|')]);

  useEffect(()=>{
    function synchronize(event) {
      if (event.origin!==window.location.origin) return;
      const value=event.data||{};
      if (!['compare-viewer-scroll','compare-viewer-page','compare-viewer-ready'].includes(value.type)) return;
      if (value.page) setPages(previous=>({...previous,[value.side]:value.page}));
      if (value.type==='compare-viewer-scroll') {
        const other=value.side==='source'?'comparison':'source';
        const frame=other==='source'?sourceFrame:comparisonFrame;
        frame.current?.contentWindow?.postMessage({type:'compare-viewer-sync',side:other,page:value.page,ratio:value.ratio},window.location.origin);
      }
      if (value.type==='compare-viewer-ready') {
        const zoom=value.side==='source'?sourceZoom:comparisonZoom;
        const frame=value.side==='source'?sourceFrame:comparisonFrame;
        frame.current?.contentWindow?.postMessage({type:'compare-viewer-zoom',side:value.side,zoom},window.location.origin);
        if (value.side==='comparison') frame.current?.contentWindow?.postMessage({type:'compare-viewer-parsers',parsers:enabled},window.location.origin);
      }
    }
    window.addEventListener('message',synchronize);
    return()=>window.removeEventListener('message',synchronize);
  },[sourceZoom,comparisonZoom,enabled.join('|')]);

  useEffect(()=>{
    comparisonFrame.current?.contentWindow?.postMessage({type:'compare-viewer-parsers',parsers:enabled},window.location.origin);
  },[enabled.join('|')]);

  function zoom(side,delta) {
    const setter=side==='source'?setSourceZoom:setComparisonZoom;
    const frame=side==='source'?sourceFrame:comparisonFrame;
    setter(value=>{const next=Math.max(50,Math.min(220,value+delta));frame.current?.contentWindow?.postMessage({type:'compare-viewer-zoom',side,zoom:next},window.location.origin);return next});
  }
  function go(_side,page) {
    const next=Math.max(1,Math.min(data?.page_count||88,page));
    setPages({source:next,comparison:next});
    sourceFrame.current?.contentWindow?.postMessage({type:'compare-viewer-page',side:'source',page:next},window.location.origin);
    comparisonFrame.current?.contentWindow?.postMessage({type:'compare-viewer-page',side:'comparison',page:next},window.location.origin);
  }
  async function run(parser) {
    setMessage(`Starting ${parser.label}…`);
    try {
      await json(`/api/compare/${parser.id}/run`,{method:'POST'});
      await refresh();
      setMessage(`${parser.label} detection started.`);
    } catch(error) { setMessage(error.message); }
  }
  function toggle(name) {
    setEnabled(value=>value.includes(name)?value.filter(item=>item!==name):[...value,name]);
  }
  const viewerControls=(side,title,current,zoomValue)=><div className="compare-viewer-toolbar">
    <strong>{title}</strong><div className="cluster">
      <button disabled={current<=1} onClick={()=>go(side,current-1)}>Previous</button>
      <span>Page {current} / {data?.page_count||'—'}</span>
      <button disabled={!data||current>=data.page_count} onClick={()=>go(side,current+1)}>Next</button>
      <button aria-label={`Zoom ${side} out`} onClick={()=>zoom(side,-10)}>−</button>
      <span>{zoomValue}%</span>
      <button aria-label={`Zoom ${side} in`} onClick={()=>zoom(side,10)}>+</button>
    </div></div>;
  return <div className="compare-root">
    <AppLinks/>
    <header className="compare-header"><div><small>TABLE + FIGURE DETECTOR BENCHMARK</small><h1>{data?.title||'Microsoft · FY2026 parser comparison'}</h1></div><span role="status">{message}</span></header>
    <section className="compare-overlay-controls" aria-label="Bounding box overlay controls">
      <strong>Bounding box overlays</strong>
      <div className="cluster">
        {data?.parsers.map(parser=>{
          const active=enabled.includes(parser.id);
          const hasResults=(parser.box_count||0)>0;
          return <button key={parser.id} type="button" className="compare-overlay-toggle"
            style={{'--parser-color':parser.color}} aria-pressed={active}
            disabled={!hasResults} onClick={()=>toggle(parser.id)}>
            <span className="compare-color-swatch"/>
            {parser.label}
            <small>{hasResults?(active?'On':'Off'):'No results'}</small>
          </button>;
        })}
      </div>
    </section>
    <section className="compare-parsers" aria-label="Parser legend">
      {data?.parsers.map(parser=><article key={parser.id} style={{'--parser-color':parser.color}}>
        <b>{parser.label}</b>
        <span className={`parser-status ${parser.status}`}>{parser.status}</span>
        <small>{parser.table_count||0} tables · {parser.figure_count||0} figures</small>
        <small title={parser.message}>{parser.message}</small>
        <button disabled={parser.status==='running'} onClick={()=>run(parser)}>{parser.status==='completed'?'Run again':parser.status==='running'?'Running…':'Run detector'}</button>
      </article>)}
    </section>
    <main className="compare-main">
      <section className="compare-pane">{viewerControls('source','Original microsoft.pdf',pages.source,sourceZoom)}
        <iframe ref={sourceFrame} title="Original Microsoft PDF" src="/compare-viewer?side=source"/></section>
      <section className="compare-pane">{viewerControls('comparison','Table and figure detector overlays',pages.comparison,comparisonZoom)}
        <iframe ref={comparisonFrame} title="Parser detection overlays" src="/compare-viewer?side=comparison"/></section>
    </main>
  </div>;
}

function App() {
  const [docs,setDocs] = useState([]);
  const [doc,setDoc] = useState('');
  const [n,setN] = useState(1);
  const [pages,setPages] = useState({});
  const [drafts,setDrafts] = useState({});
  const [selection,setSelection] = useState({id:'',last:false,reveal:false});
  const [kind,setKind] = useState('table');
  const [drawing,setDrawing] = useState(false);
  const [preview,setPreview] = useState(null);
  const [zoom,setZoom] = useState(100);
  const [message,setMessage] = useState('');
  const [savingBoxes,setSavingBoxes] = useState(false);
  const [startingExtraction,setStartingExtraction] = useState(false);
  const [extractionError,setExtractionError] = useState(null);
  const pending = savingBoxes || startingExtraction;
  const [onlyBoxes,setOnlyBoxes] = useState(false);
  const [queue,setQueue] = useState('pages');
  const [docling,setDocling] = useState([]);
  const [specPages,setSpecPages] = useState({});
  const [specId,setSpecId] = useState('');
  const [showSpecs,setShowSpecs] = useState(false);
  const [reviewId,setReviewId] = useState('');
  const [candidateId,setCandidateId] = useState('');
  const [view,setView] = useState('html');
  const [iteration,setIteration] = useState('selected');
  const [equivalenceMode,setEquivalenceMode] = useState('visual');
  const [runView,setRunView] = useState('last');
  const [newRunAttempt,setNewRunAttempt] = useState(null);
  const gesture = useRef(null);
  const saving = useRef(false);
  const rail = useRef(null);
  const scrollPane = useRef(null);
  const focusedPage = useRef(1);
  const requestedPage = useRef(1);
  const scrollFrame = useRef(0);
  const expectedScrollTop = useRef(null);
  const current = docs.find(row => row.id === doc);
  const pageKey = `${doc}/${n}`;
  const data = pages[pageKey];
  const draft = drafts[pageKey];
  const dirty = Boolean(draft);
  const boxes = applyChanges(data?.boxes || [], draft);
  const chosen = boxes.find(box => box.id === selection.id) || boxes[selection.last ? boxes.length - 1 : 0];
  const boxIndex = chosen ? boxes.indexOf(chosen) : -1;
  const pendingPages = (current?.page_summaries || []).filter(page => !page.approved && page.table_boxes > 0);
  const pendingCount = pendingPages.reduce((total, page) => total + page.table_boxes, 0);
  const doclingRemaining = docling.filter(item => candidateState(item) !== 'approved').length;
  const candidate = queue === 'docling' && docling.find(item => item.id === candidateId && item.page === n);
  const candidateBox = candidate && boxOf(candidate, boxes);
  const specs = specPages[pageKey];
  const toReview = docling.filter(item => item.issues.length);
  const reviewing = queue === 'review' ? toReview.find(item => item.id === reviewId && item.page === n) : undefined;
  const reviewIndex = toReview.indexOf(reviewing);
  const specShown = reviewing ? reviewing.spec : specs?.some(item => item.spec.id === specId) ? specId
    : specs?.find(item => chosen && sameTable(item.spec.bbox, chosen.bbox))?.spec.id;
  const candidateIndex = candidate ? docling.indexOf(candidate) : -1;
  const visiblePages = (current?.page_summaries || []).filter(page => !onlyBoxes || pageHasBoxes(page));
  const boxPages = queue === 'pending' ? pendingPages : current?.page_summaries || [];
  const earlierPage = boxPages.filter(page => page.page < n && pageHasBoxes(page)).at(-1);
  const laterPage = boxPages.find(page => page.page > n && pageHasBoxes(page));
  const approved = Boolean(data?.approved && !dirty);
  const savedResults = data?.results || {};
  const previousRun = data?.extraction?.displaying_previous;
  const newRunActive = runView === 'new' && newRunAttempt !== null
    && newRunAttempt === data?.extraction?.attempt;
  const results = runView === 'last' || newRunActive ? savedResults : {};
  const result = results[chosen?.id];
  const displayingPrevious = runView === 'last' ? previousRun : null;
  const extractionState = runView === 'new' && !newRunActive
    ? 'not-started' : data?.extraction?.state || 'not-started';
  const extractionProgress = runView === 'new' && !newRunActive
    ? [] : data?.extraction?.progress || [];
  const latestProgress = extractionProgress.at(-1);
  const retryExtraction = ['completed', 'failed'].includes(extractionState);
  const extractionLabel = runView === 'new' && !newRunActive
    ? 'New run · no results yet'
    : displayingPrevious
    ? `Last completed run · revision ${displayingPrevious.revision}, attempt ${displayingPrevious.attempt}`
    : startingExtraction ? 'Starting extraction…' : {
    'running': latestProgress ? 'Extracting…' : 'Queued in Temporal',
    'completed': Object.values(results).some(item => item.status !== 'passed') ? 'Review needed' : 'Extraction complete',
    'failed': 'Extraction failed',
    'unavailable': 'Extraction status unavailable',
  }[extractionState] || (approved && boxes.length ? 'Ready to extract' : 'Extraction pending');
  const prefix = pagePath(pageKey);

  useEffect(() => {
    json('/api/documents').then(rows => { setDocs(rows); setDoc(rows[0]?.id || ''); })
      .catch(error => setMessage(error.message));
  }, []);

  useEffect(() => {
    if (!doc) return;
    const controller = new AbortController();
    json(`/api/documents/${doc}/docling-candidates`, {signal:controller.signal}).then(setDocling)
      .catch(error => { if (error.name !== 'AbortError') setMessage(error.message); });
    return () => controller.abort();
  }, [doc]);

  useEffect(() => {
    if (!doc || specPages[pageKey]) return;
    const controller = new AbortController();
    json(`${prefix}/specs`, {signal:controller.signal}).then(found => setSpecPages(previous => ({...previous,[pageKey]:found})))
      .catch(error => { if (error.name !== 'AbortError') setMessage(error.message); });
    return () => controller.abort();
  }, [pageKey]);

  useEffect(() => setSpecId(''), [pageKey, chosen?.id]);

  useEffect(() => {
    if (!doc) return;
    const controller = new AbortController();
    function refresh() { refreshResults(controller.signal); }
    refresh();
    window.addEventListener('focus', refresh);
    return () => {
      controller.abort();
      window.removeEventListener('focus', refresh);
    };
  }, [prefix]);

  useEffect(() => {
    setView(chosen?.kind === 'figure' ? 'visual-html' : 'html');
    setIteration('selected');
    setEquivalenceMode('visual');
  }, [chosen?.id]);

  useEffect(() => {
    setRunView('last');
    setNewRunAttempt(null);
  }, [pageKey]);

  useEffect(() => {
    if (!Object.keys(drafts).length) return;
    function warn(event) {
      event.preventDefault();
      event.returnValue = true;
    }
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [drafts]);

  useEffect(() => {
    if (!['running', 'unavailable'].includes(extractionState)) return;
    const controller = new AbortController();
    const delay = extractionState === 'running' ? 500 : 2000;
    let timer = setTimeout(poll, delay);
    async function poll() {
      await refreshResults(controller.signal);
      if (!controller.signal.aborted) timer = setTimeout(poll, delay);
    }
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [prefix, extractionState]);

  useEffect(() => {
    const list = rail.current;
    const item = list?.querySelector('[aria-current="page"]');
    if (!item) return;
    const bounds = item.getBoundingClientRect();
    const viewport = list.getBoundingClientRect();
    if (bounds.top < viewport.top) list.scrollTop += bounds.top - viewport.top;
    else if (bounds.bottom > viewport.bottom) list.scrollTop += bounds.bottom - viewport.bottom;
  }, [n, doc, onlyBoxes, queue, candidateId, reviewId]);

  useLayoutEffect(() => {
    const page = requestedPage.current;
    if (page !== n) return;
    const element = scrollPane.current?.querySelector(`[data-page="${n}"]`);
    if (element) {
      scrollSource(element.offsetTop - 12);
      requestedPage.current = null;
    }
  }, [doc, current?.pages, n]);

  useLayoutEffect(() => {
    if (gesture.current || !selection.reveal || (!candidate && !chosen && !reviewing)) return;
    const scroller = scrollPane.current;
    const selector = reviewing ? '.review-mark.active' : candidate && !candidateBox ? '.box.docling-preview' : '.box.active';
    const box = scroller?.querySelector(selector);
    if (!box) return;
    const region = box.getBoundingClientRect();
    const viewport = scroller.getBoundingClientRect();
    if (region.top < viewport.top + 24 || region.bottom > viewport.bottom - 12) {
      scrollSource(scroller.scrollTop + region.top - viewport.top - 28);
    }
  }, [selection, chosen?.id, candidate?.id, candidateBox?.id, reviewing?.id, doc, n]);

  useEffect(() => {
    const panel = reviewing && specs && document.querySelector('.table-specs');
    if (panel) panel.scrollIntoView({block:'start'});
  }, [reviewing?.id, Boolean(specs)]);

  useEffect(() => () => cancelAnimationFrame(scrollFrame.current), []);

  async function refreshResults(signal) {
    try {
      const page = await json(prefix, {signal});
      setPages(previous => {
        const cached = previous[pageKey];
        if (cached && (cached.revision > page.revision
          || (cached.revision === page.revision
            && (cached.extraction?.attempt || 0) > page.extraction.attempt))) return previous;
        return {...previous,[pageKey]:page};
      });
    } catch (error) {
      if (error.name !== 'AbortError') setMessage(error.message);
    }
  }

  async function extract() {
    if (!data || saving.current) return;
    const reject = message => setExtractionError({key:pageKey,message});
    if (!approved) {
      reject('Approve the current boxes before extracting.');
      return;
    }
    if (!boxes.length) {
      reject('Add and approve at least one box before extracting.');
      return;
    }
    saving.current = true;
    setStartingExtraction(true);
    setExtractionError(null);
    setMessage('');
    try {
      const extraction = await json(`${prefix}/extract`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({revision:data.revision,verification_mode:'both'}),
      });
      setRunView('new');
      setNewRunAttempt(extraction.attempt);
      setPages(previous => {
        const page = previous[pageKey];
        if (page?.revision !== data.revision) return previous;
        return {...previous,[pageKey]:{...page,extraction,results:{}}};
      });
    } catch (error) {
      if (error.status === 409) {
        const latest = await json(prefix).catch(() => null);
        if (latest) setPages(previous => ({...previous,[pageKey]:latest}));
      }
      reject(error.message);
    } finally {
      saving.current = false;
      setStartingExtraction(false);
    }
  }

  async function approveFigure(stage) {
    if (!chosen || chosen.kind !== 'figure') return;
    saving.current = true;
    setStartingExtraction(true);
    setExtractionError(null);
    try {
      await json(`${prefix}/figures/${encodeURIComponent(chosen.id)}/${stage}-approval`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({approved:true}),
      });
      await refreshResults();
      setMessage(stage === 'reconstruction'
        ? 'Figure reconstruction approved. Deterministic spec and Python renderer created.'
        : 'Deterministic figure spec approved.');
    } catch (error) {
      setExtractionError({key:pageKey,message:error.message});
    } finally {
      saving.current = false;
      setStartingExtraction(false);
    }
  }

  function scrollSource(top) {
    const scroller = scrollPane.current;
    const previous = scroller.scrollTop;
    scroller.scrollTop = top;
    if (previous !== scroller.scrollTop) expectedScrollTop.current = scroller.scrollTop;
  }

  /** The box on the page that covers this Docling table, whoever drew it. */
  function boxOf(item, list) {
    return list.find(box => box.id === item.id) || list.find(box => box.kind === 'table' && sameTable(box.bbox, item.bbox));
  }

  function candidateState(item) {
    const key = `${doc}/${item.page}`;
    const saved = pages[key];
    if (!saved) return item.state;
    if (!boxOf(item, applyChanges(saved.boxes, drafts[key]))) return 'candidate';
    return saved.approved && !drafts[key] ? 'approved' : 'added';
  }

  function openCandidate(item) {
    setCandidateId(item.id);
    switchPage(item.page);
    const list = applyChanges(pages[`${doc}/${item.page}`]?.boxes || [], drafts[`${doc}/${item.page}`]);
    select(boxOf(item, list)?.id || item.id, false, true);
  }

  function openReview(item) {
    setReviewId(item.id);
    switchPage(item.page);
    const list = applyChanges(pages[`${doc}/${item.page}`]?.boxes || [], drafts[`${doc}/${item.page}`]);
    select(boxOf(item, list)?.id || '', false, true);
  }

  /** In the review list, the buttons in the spec panel move the list too. A table that passed closes the list. */
  function chooseSpec(id) {
    const item = queue === 'review' && toReview.find(item => item.page === n && item.spec === id);
    if (item) return openReview(item);
    if (queue === 'review') openQueue('pages');
    setSpecId(id);
  }

  function openQueue(mode) {
    setQueue(mode);
    setCandidateId('');
    setReviewId('');
    if (mode === 'review' && toReview.length) openReview(toReview.find(item => item.page >= n) || toReview[0]);
    if (mode === 'pending' && !pendingPages.some(page => page.page === n) && pendingPages.length) {
      switchPage(pendingPages[0].page);
    }
    if (mode === 'docling' && docling.length) {
      openCandidate(docling.find(item => item.page === n && candidateState(item) !== 'approved')
        || docling.find(item => candidateState(item) !== 'approved') || docling[0]);
    }
  }

  function stageCandidate(item) {
    const box = {id:item.id, kind:'table', bbox:item.bbox, evidence:'docling', detector:'Docling'};
    edit(pageKey, box.id, box);
    select(box.id, false, true);
    setMessage('Candidate added. Review the box, then approve the page.');
  }

  function setSelectedKind(nextKind) {
    if (!chosen || chosen.kind === nextKind) return;
    edit(pageKey, chosen.id, {...chosen,kind:nextKind});
    setKind(nextKind);
    setMessage(`Selected box will be processed as a ${nextKind}. Approve boxes to save the change.`);
  }

  function pageHasBoxes(page) {
    const key = `${doc}/${page.page}`;
    if (pages[key]) return applyChanges(pages[key].boxes, drafts[key]).length > 0;
    return page.boxes > 0 || Object.values(drafts[key] || {}).some(Boolean);
  }

  function moveBox(direction) {
    const neighbor = boxes[boxIndex + direction];
    if (neighbor) {
      select(neighbor.id, false, true);
      return;
    }
    const target = direction > 0 ? laterPage : earlierPage;
    if (target) switchPage(target.page, doc, direction > 0 ? 'first' : 'last');
  }

  function activatePage(page, boxEdge) {
    if (page === focusedPage.current) return;
    focusedPage.current = page;
    setN(page);
    setMessage('');
    select('', boxEdge === 'last', Boolean(boxEdge));
  }

  function syncScroll() {
    cancelAnimationFrame(scrollFrame.current);
    const top = expectedScrollTop.current;
    expectedScrollTop.current = null;
    if (top === scrollPane.current?.scrollTop || saving.current || gesture.current) return;
    scrollFrame.current = requestAnimationFrame(() => {
      const scroller = scrollPane.current;
      if (!scroller || gesture.current) return;
      const frame = scroller.getBoundingClientRect();
      const page = Number(document.elementFromPoint(
        frame.left + frame.width / 2, frame.top + frame.height / 3
      )?.closest('[data-page]')?.dataset.page);
      if (page) activatePage(page);
    });
  }

  function switchPage(page, documentId = doc, boxEdge) {
    cancelAnimationFrame(scrollFrame.current);
    requestedPage.current = page;
    if (page === n && documentId === doc) {
      const element = scrollPane.current?.querySelector(`[data-page="${page}"]`);
      if (element) scrollSource(element.offsetTop - 12);
      requestedPage.current = null;
    }
    if (documentId !== doc) {
      setDoc(documentId);
      setDrawing(false);
      setDocling([]);
      setQueue('pages');
      setCandidateId('');
      setReviewId('');
      setMessage('');
      select('');
    }
    activatePage(page, boxEdge);
  }

  function edit(key, id, box) {
    setDrafts(previous => ({...previous,[key]:{...previous[key],[id]:box}}));
  }

  function select(id, last = false, reveal = false) {
    setSelection({id,last,reveal});
    setIteration('table');
    setView('html');
  }

  function point(event, drag) {
    const frame = drag.sheet.getBoundingClientRect();
    return [bounded(drag.page.width * (event.clientX-frame.left)/frame.width, drag.page.width),
            bounded(drag.page.height * (event.clientY-frame.top)/frame.height, drag.page.height)];
  }

  function pointerDown(event, page, resizeBox) {
    if (saving.current || gesture.current || event.button !== 0 || (!drawing && !resizeBox)) return;
    event.preventDefault();
    event.stopPropagation();
    cancelAnimationFrame(scrollFrame.current);
    const sheet = event.currentTarget.closest('.sheet');
    const drag = {sheet,page,key:`${doc}/${page.page}`,id:event.pointerId,box:resizeBox,kind};
    drag.start = resizeBox ? resizeBox.bbox.slice(0,2) : point(event, drag);
    sheet.setPointerCapture(drag.id);
    gesture.current = drag;
    activatePage(page.page);
  }

  function pointerMove(event) {
    const drag = gesture.current;
    if (drag?.id === event.pointerId) {
      setPreview({key:drag.key,bbox:bounds(...drag.start, ...point(event, drag))});
    }
  }

  function toggleDrawing() {
    if (drawing) stopGesture();
    setDrawing(active => !active);
  }

  function stopGesture(event) {
    if (event && gesture.current?.id !== event.pointerId) return;
    gesture.current = null;
    setPreview(null);
  }

  function pointerUp(event) {
    const drag = gesture.current;
    if (drag?.id !== event.pointerId) return;
    const bbox = bounds(...drag.start, ...point(event, drag));
    stopGesture(event);
    if (bbox[2]-bbox[0] < 4 || bbox[3]-bbox[1] < 4) return;

    const box = drag.box ? {...drag.box,bbox} : {
      id:manualBoxId(drag.kind),kind:drag.kind,bbox,evidence:'manual',detector:'Manual',
    };
    edit(drag.key, box.id, box);
    select(box.id);
    save('save', drag.key, {[box.id]:box});
  }

  async function save(action, key = pageKey, changes = drafts[key]) {
    if (saving.current) return;
    const [documentId, page] = key.split('/');
    const path = pagePath(key);
    saving.current = true;
    setSavingBoxes(true);
    setMessage('');
    setExtractionError(null);
    try {
      let base = pages[key] || await json(path);
      const submit = current => json(`${path}/${action}`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({revision:current.revision, boxes:applyChanges(current.boxes, changes)}),
      });
      let updated;
      try {
        updated = await submit(base);
      } catch (error) {
        if (error.status !== 409) throw error;
        base = await json(path);
        updated = await submit(base);
      }
      setPages(previous => ({...previous,[key]:{...base,...updated,results:{},extraction:{state:'not-started',attempt:0}}}));
      setDrafts(previous => {
        if (!changes || !previous[key]) return previous;
        const remaining = {...previous[key]};
        for (const [id, box] of Object.entries(changes)) {
          if (remaining[id] === box) delete remaining[id];
        }
        const next = {...previous};
        if (Object.keys(remaining).length) next[key] = remaining;
        else delete next[key];
        return next;
      });
      setDocs(previous => previous.map(row => row.id === documentId ? {...row,page_summaries:row.page_summaries.map(item =>
        item.page === Number(page) ? {...item,boxes:updated.boxes.length,
          table_boxes:updated.boxes.filter(box => box.kind === 'table').length,approved:updated.approved} : item)} : row));
      setMessage(action === 'approve' ? 'Boxes approved.' : `Page ${page} boxes saved.`);
    } catch (error) {
      if (error.status === 409) {
        const latest = await json(path).catch(() => null);
        if (latest) {
          setPages(previous => ({...previous,[key]:latest}));
          setMessage(`Page ${page} changed again while saving. Your edits are still here; use Save draft to retry.`);
          return;
        }
      }
      setMessage(`Could not save page ${page}. Your edits are still here. ${error.message}`);
    } finally {
      saving.current = false;
      setSavingBoxes(false);
    }
  }

  function pos(box, page) {
    return {left:`${box[0]/page.width*100}%`,top:`${box[1]/page.height*100}%`,
            width:`${(box[2]-box[0])/page.width*100}%`,height:`${(box[3]-box[1])/page.height*100}%`};
  }
  const savedFiles = result?.assets || [];
  const iterationOptions = (result?.iterations || []).map(row => ({
    value:`iteration-${row.mode ? `${row.mode}-` : ''}${String(row.iteration).padStart(2,'0')}`,
    mode:row.mode,
    label:`${row.mode ? row.mode[0].toUpperCase()+row.mode.slice(1)+' ' : ''}iteration ${row.iteration}`
      + (Number.isInteger(row.error_count) ? ` · ${row.error_count} error${row.error_count===1?'':'s'}` : ''),
  }));
  const listResult = result?.content_type === 'list';
  const figureResult = result?.content_type === 'figure' || chosen?.kind === 'figure';
  const finalStem = figureResult ? 'figure' : listResult ? 'list' : 'table';
  const stem = iteration === 'selected' || view === 'md' ? finalStem : iteration;
  const specialFiles = {source:'source.png',
    'visual-html':'figure-visual.html','visual-png':'figure-visual.png','visual-md':'figure-visual.md',
    'text-html':'figure-text.html','text-png':'figure-text.png','text-md':'figure-text.md',
    'spec-visual-html':'spec-visual.html','spec-visual-png':'spec-visual.png',
    'spec-text-html':'spec-text.html','spec-text-png':'spec-text.png',
    'spec-json':'figure-spec.json','spec-code':'recreate_figure.py'};
  const modeView = view.match(/^(visual|text)-(html|png|md)$/);
  const iterationExtension = view.endsWith('-html') ? 'html' : view.endsWith('-png') ? 'png' : null;
  const latestModeIteration = modeView && (result?.iterations || [])
    .filter(row => row.mode === modeView[1])
    .sort((left,right) => right.iteration-left.iteration)[0];
  const latestModeFile = latestModeIteration && modeView[2] !== 'md'
    ? (latestModeIteration[modeView[2]] || `iteration-${modeView[1]}-${String(latestModeIteration.iteration).padStart(2,'0')}.${modeView[2]}`)
    : null;
  const requestedFile = figureResult && iteration !== 'selected' && iterationExtension
    ? `${iteration}.${iterationExtension}` : specialFiles[view] || `${stem}.${view}`;
  const resultFile = [iteration === 'selected' ? specialFiles[view] : null, requestedFile, latestModeFile]
    .find(file => file && savedFiles.includes(file)) || requestedFile;
  const image = result && savedFiles.includes(resultFile) ? asset(`${result.path}/${resultFile}`) : null;
  const previewModes = figureResult
    ? ['visual-html','visual-png','visual-md','text-html','text-png','text-md','source',
      ...(result?.reconstruction_approval?.approved
      ? ['spec-visual-html','spec-visual-png','spec-text-html','spec-text-png','spec-json','spec-code'] : [])]
    : ['html','png','md','source'];
  const iterationSelections = [{value:'selected',label:'Selected final result'},...iterationOptions];
  const activeIterationValue = iteration;
  const activeIterationIndex = iterationSelections.findIndex(item => item.value === activeIterationValue);
  const activeIterationOption = iterationOptions.find(item => item.value === activeIterationValue);
  const activeIteration = activeIterationOption
    ? (result?.iterations || []).find(row => row.mode === activeIterationOption.mode
      && `iteration-${row.mode}-${String(row.iteration).padStart(2,'0')}` === activeIterationValue)
    : null;
  const pairMode = activeIteration?.mode || equivalenceMode;
  const pairTitle = pairMode[0].toUpperCase()+pairMode.slice(1);
  const pairLabel = activeIteration ? `${pairTitle} iteration ${activeIteration.iteration}` : `${pairTitle}-equivalent final`;
  const iterationHtmlName = activeIteration?.html || `figure-${pairMode}.html`;
  const iterationPngName = activeIteration?.png || `figure-${pairMode}.png`;
  const iterationHtml = savedFiles.includes(iterationHtmlName) ? asset(`${result.path}/${iterationHtmlName}`) : null;
  const iterationPng = savedFiles.includes(iterationPngName) ? asset(`${result.path}/${iterationPngName}`) : null;
  function selectIteration(value) {
    setIteration(value);
    const selected=iterationOptions.find(item=>item.value===value);
    if(selected?.mode) {
      setEquivalenceMode(selected.mode);
      setView(`${selected.mode}-html`);
    }
  }

  return <>
    <AppLinks/>
    <header className="bar">
      <div><small>DOCUMENT WORKSPACE</small><h1>table_figure review</h1></div>
    </header>
    <div className="control">
      <label>Document
        <select aria-label="Document" disabled={pending} value={doc} onChange={event=>switchPage(1,event.target.value)}>
          {docs.map(row=><option key={row.id} value={row.id}>{row.title}</option>)}
        </select>
      </label>
      <div className="paging"><button disabled={n===1 || pending} onClick={()=>switchPage(n-1)}>Previous</button>
        <label>Page <input aria-label="Page number" min="1" max={current?.pages || 1} type="number" key={doc+n} defaultValue={n} disabled={pending}
          onKeyDown={event=>{if(event.key==='Enter') switchPage(bounded(+event.target.value,current.pages)||1);}}/></label>
        <span>of {current?.pages || 0}</span>
        <button disabled={!current || n>=current.pages || pending} onClick={()=>switchPage(n+1)}>Next</button></div>
      {queue === 'pages' && <label className="check"><input type="checkbox" checked={onlyBoxes}
        onChange={event=>setOnlyBoxes(event.target.checked)}/> Pages with boxes</label>}
      <nav className="cluster" aria-label="Review queues">
        <button aria-pressed={queue==='pages'} disabled={pending} onClick={()=>openQueue('pages')}>All pages</button>
        <button aria-pressed={queue==='pending'} disabled={pending} onClick={()=>openQueue('pending')}>
          Pending boxes ({pendingCount})
        </button>
        <button aria-pressed={queue==='docling'} disabled={pending || !docling.length}
          onClick={()=>openQueue('docling')}>Review Docling candidates ({doclingRemaining})</button>
        <button className="review-button" aria-pressed={queue==='review'} disabled={pending || !toReview.length}
          onClick={()=>openQueue('review')}>⚠ Tables to review ({toReview.length})</button>
      </nav>
      <span role="status">{message}</span>
    </div>
    <main className={['docling','review'].includes(queue) ? 'candidate-queue' : undefined}>
      <aside className="rail" ref={rail}
        aria-label={queue==='review' ? 'Tables to review' : queue==='docling' ? 'Docling candidates' : queue==='pending' ? 'Pending table boxes' : 'Document pages'}>
        {queue==='pending' && !pendingPages.length && <p className="hint">No tables awaiting approval.</p>}
        {queue==='review' ? toReview.map(item => <button key={item.id} aria-current={reviewing?.id===item.id?'page':undefined}
          disabled={pending} onClick={()=>openReview(item)}>
          Page {item.page} <small>Table {item.table}</small>
          <small className="review-flag">⚠ {item.issues.length} {item.issues.length === 1 ? 'problem' : 'problems'}</small>
        </button>) : queue==='docling' ? docling.map(item => {
          const state = candidateState(item);
          return <button key={item.id} aria-current={candidate?.id===item.id?'page':undefined}
            disabled={pending} onClick={()=>openCandidate(item)}>
            Page {item.page} <small>{item.rows} rows · {item.columns} columns</small>
            <small>{state==='approved'?'Approved':state==='added'?'Added to page':'Needs review'}</small>
          </button>;
        }) : (queue==='pending' ? pendingPages : visiblePages).map(page=><button key={page.page}
          aria-current={page.page===n?'page':undefined} onClick={()=>switchPage(page.page)} disabled={pending}>
          Page {page.page} <small>{queue==='pending' ? `${page.table_boxes} awaiting approval`
            : drafts[`${doc}/${page.page}`]?'Unsaved edits':page.approved?'Approved':page.boxes?`${page.boxes} boxes`:'No boxes'}</small>
          {toReview.some(item => item.page === page.page) && <small className="review-flag">⚠ Table to review</small>}
        </button>)}
      </aside>
      <section className="source pane">
        <header className="panehead"><h2>Source page {n}</h2>
          <div className="cluster">
            <button aria-label="Zoom out" onClick={()=>setZoom(z=>Math.max(65,z-15))}>−</button><span>{zoom}%</span>
            <button aria-label="Zoom in" onClick={()=>setZoom(z=>Math.min(200,z+15))}>+</button>
            <button aria-pressed={showSpecs} disabled={!specs?.length} onClick={()=>setShowSpecs(shown=>!shown)}>
              {showSpecs ? 'Hide spec boxes' : 'Show spec boxes'}</button>
            {doc && <a target="_blank" rel="noreferrer" href={`/api/documents/${doc}/source#page=${n}`}>Open full PDF</a>}
          </div>
        </header>
        {drawing && <div className="drawing-hint">
          Drag on any page to draw a {kind} box. Release to save. Click Redraw mode again to turn it off.
        </div>}
        <div className={`sheetwrap ${preview?'dragging':''}`} ref={scrollPane} onScroll={syncScroll}
          onPointerMove={pointerMove} onPointerUp={pointerUp}
          onPointerCancel={stopGesture} onLostPointerCapture={stopGesture}>
          {current?.page_summaries.map(page => {
            const active = n === page.page;
            const key = `${doc}/${page.page}`;
            const pageBoxes = active ? boxes : applyChanges(pages[key]?.boxes || [], drafts[key]);
            const source = `${doc}/pages/page-${String(page.page).padStart(4,'0')}/source.png`;
            return <div className="paper" key={`${doc}-${page.page}`} data-page={page.page}>
              <small>PDF page {page.page}</small>
              <div className={`sheet ${drawing?'drawing':''}`}
                style={{width:`${zoom}%`,aspectRatio:page.width / page.height}}
                onPointerDown={event=>pointerDown(event,page)}>
                <img loading={n === page.page ? 'eager' : 'lazy'} draggable="false"
                  alt={`Source PDF page ${page.page}`} src={asset(source)}/>
                {pageBoxes.map(box=><div className={`box ${active && box.id===chosen?.id?'active':''}`} key={box.id} style={pos(box.bbox,page)}>
                  {active && <button className="tag" onClick={()=>select(box.id)}>{box.kind}</button>}
                  {active && chosen?.id===box.id && <button className="resize" aria-label="Resize selected box"
                    onPointerDown={event=>pointerDown(event,page,box)}/>}
                </div>)}
                {active && candidate && !candidateBox && <div className="box docling-preview"
                  aria-label="Docling candidate outline" style={pos(candidate.bbox,page)}>
                  <span className="tag">Docling candidate</span>
                </div>}
                {toReview.filter(item => item.page === page.page).map(item => <div key={item.id} style={pos(item.bbox,page)}
                  className={`review-mark ${reviewing?.id === item.id ? 'active' : ''}`}><span>⚠ Needs review</span></div>)}
                {showSpecs && <svg className="spec-boxes" viewBox={`0 0 ${page.width} ${page.height}`} preserveAspectRatio="none"
                  role="img" aria-label={`Spec boxes of ${specPages[key]?.length || 0} tables`}>
                  {(specPages[key] || []).map(({spec}) => <g key={spec.id}>
                    {spec.cells.map((cell, index) => cell.bbox && <rect key={index} className={cell.header ? 'spec-header' : 'spec-cell'}
                      x={cell.bbox[0]} y={cell.bbox[1]} width={cell.bbox[2]-cell.bbox[0]} height={cell.bbox[3]-cell.bbox[1]}/>)}
                    <rect className="spec-table" x={spec.bbox[0]} y={spec.bbox[1]} width={spec.bbox[2]-spec.bbox[0]} height={spec.bbox[3]-spec.bbox[1]}/>
                  </g>)}
                </svg>}
                {preview?.key === key && <div className="box preview" style={pos(preview.bbox,page)}/>}
              </div>
            </div>;
          })}
          {!current && <p className="blank">No source documents available yet.</p>}
        </div>
      </section>
      <section className="review pane">
        <header className="panehead"><h2>Region review</h2><span className={'state '+(data?.approved&&!dirty?'approved':'')}>
          {savingBoxes?'Saving…':dirty?'Unsaved changes':approved?'Boxes approved':'Approval pending'}</span></header>
        {reviewing && <nav className="actions box-navigation" aria-label="Tables to review navigation">
          <button disabled={pending || reviewIndex <= 0}
            onClick={()=>openReview(toReview[reviewIndex - 1])}>Previous table</button>
          <span>⚠ {reviewIndex + 1} of {toReview.length} to review</span>
          <button disabled={pending || reviewIndex + 1 >= toReview.length}
            onClick={()=>openReview(toReview[reviewIndex + 1])}>Next table</button>
        </nav>}
        {candidate && <nav className="actions box-navigation" aria-label="Candidate navigation">
          <button disabled={pending || candidateIndex <= 0}
            onClick={()=>openCandidate(docling[candidateIndex - 1])}>Previous candidate</button>
          <span>{candidateIndex + 1} of {docling.length}</span>
          <button disabled={pending || candidateIndex + 1 >= docling.length}
            onClick={()=>openCandidate(docling[candidateIndex + 1])}>Next candidate</button>
        </nav>}
        {candidate && <div className="actions candidate-card">
          <strong>Docling candidate</strong>
          <span>Page {candidate.page} · {candidate.rows} rows · {candidate.columns} columns</span>
          {candidateBox
            ? <span>{candidateState(candidate)==='approved'?'Approved':'Added. Use Approve boxes below.'}</span>
            : <button className="primary" disabled={!data || pending} onClick={()=>stageCandidate(candidate)}>Add candidate box</button>}
          {candidate.samples.length > 0 && <details>
            <summary>Detected text</summary>
            <ul>{candidate.samples.map((sample, index)=><li key={index}>{sample}</li>)}</ul>
          </details>}
        </div>}
        {!candidate && <nav className="actions box-navigation" aria-label="Box navigation">
          <button disabled={!data || pending || (boxIndex <= 0 && !earlierPage)} onClick={()=>moveBox(-1)}>Previous box</button>
          <span>{chosen ? `Box ${boxIndex + 1} of ${boxes.length}` : 'No boxes on this page'}</span>
          <button disabled={!data || pending || (boxIndex + 1 >= boxes.length && !laterPage)} onClick={()=>moveBox(1)}>Next box</button>
        </nav>}
        <div className="actions">
          <span>New box</span>
          <button aria-pressed={kind==='table'} onClick={()=>setKind('table')}>Add table</button>
          <button aria-pressed={kind==='figure'} onClick={()=>setKind('figure')}>Add figure</button>
          <button className="redraw-toggle" disabled={!current} aria-pressed={drawing} onClick={toggleDrawing}>
            Redraw mode <span aria-hidden="true">{drawing ? 'On' : 'Off'}</span>
          </button>
          <button disabled={!chosen || pending} onClick={()=>{edit(pageKey, chosen.id, null);select('');}}>Delete selected</button>
        </div>
        {chosen && <div className="actions selected-kind">
          <span>Process selected box as</span>
          <button aria-pressed={chosen.kind==='table'} disabled={pending} onClick={()=>setSelectedKind('table')}>Table</button>
          <button aria-pressed={chosen.kind==='figure'} disabled={pending} onClick={()=>setSelectedKind('figure')}>Figure</button>
        </div>}
        <div className="actions">
          <button disabled={!data||!dirty||pending} onClick={()=>save('save')}>Save draft</button>
          <button className="primary" disabled={!data || pending || approved} onClick={()=>save('approve')}>
            {approved ? 'Boxes approved' : 'Approve boxes'}
          </button>
        </div>
        <div className="items" aria-label="Detected boxes">
          {!boxes.length && <p className="hint">No regions on this page.</p>}
          {boxes.map((box,index)=><button key={box.id} aria-pressed={chosen?.id===box.id} onClick={()=>select(box.id, false, true)}>
            <b>{results[box.id]?.content_type === 'figure' ? 'figure' : results[box.id]?.content_type === 'list' ? 'list' : box.kind} {index+1}</b><small>{detector(box)}{!['manual','docling'].includes(box.evidence) && ` · ${box.evidence}`}</small>
            {results[box.id] && <small>{data.results[box.id].status}</small>}
          </button>)}
        </div>
        <div className="output">
          <header className="panehead"><h2>Extraction</h2>
            <div className="cluster">
              <label>Run
                <select aria-label="Extraction run" value={runView} onChange={event=>setRunView(event.target.value)}>
                  <option value="last">{previousRun
                    ? `Saved run · revision ${previousRun.revision} · attempt ${previousRun.attempt}`
                    : 'Last completed run'}</option>
                  <option value="new">New run</option>
                </select>
              </label>
              <span>Figures: 2 loops × up to 4 iterations</span>
              <button className="primary" disabled={!data || pending || !approved || extractionState === 'running'} onClick={extract}>
                {startingExtraction ? 'Starting…' : extractionState === 'running' ? 'Extracting…' : retryExtraction ? 'Re-extract' : 'Extract'}
              </button>
              <button disabled={!data || pending} onClick={()=>refreshResults()}>Refresh results</button>
            </div>
            {result && <nav className="cluster" aria-label="Preview format">
              {previewModes.map(mode=><button key={mode} aria-pressed={view===mode} onClick={()=>{
                setView(mode);
                if(mode.startsWith('visual-')) setEquivalenceMode('visual');
                if(mode.startsWith('text-')) setEquivalenceMode('text');
              }}>
                {({source:'Source crop','visual-html':'Visual HTML','visual-png':'Visual PNG','visual-md':'Visual MD',
                  'text-html':'Text HTML','text-png':'Text PNG','text-md':'Text MD',
                  'spec-visual-html':'Spec visual HTML','spec-visual-png':'Spec visual PNG',
                  'spec-text-html':'Spec text HTML','spec-text-png':'Spec text PNG',
                  'spec-json':'Spec JSON','spec-code':'Python code'})[mode] || mode.toUpperCase()}
              </button>)}
            </nav>}
          </header>
          {result && <section className="artifact-preview" aria-live="polite" aria-label="Selected extraction artifact">
            {image ? ((view==='source'||view.endsWith('-png'))?<img className="resultImage" src={image} alt={`${view} extraction preview`}/>:
              (view.endsWith('-md')||['spec-json','spec-code'].includes(view))?<TextPreview key={image} src={image}
                label={({ 'visual-md':'Visual Markdown','text-md':'Text Markdown',
                  'spec-json':'Figure spec JSON','spec-code':'Python renderer'})[view]}/>:
              <HtmlPreview key={image} src={image} bbox={result.table_bbox || result.list_bbox}/>)
              : <p className="hint">No {view.toUpperCase()} artifact for this result.</p>}
          </section>}
          {result && figureResult && iterationOptions.length>0 && <section className="iteration-review" aria-label="Iteration review">
            <div className="actions iteration-navigation">
              <button disabled={activeIterationIndex<=0}
                onClick={()=>selectIteration(iterationSelections[activeIterationIndex-1].value)}>Previous iteration</button>
              <select aria-label="HTML and PNG iteration" value={activeIterationValue}
                onChange={event=>selectIteration(event.target.value)}>
                {iterationSelections.map(item=><option key={item.value} value={item.value}>{item.label}</option>)}
              </select>
              <button disabled={activeIterationIndex<0 || activeIterationIndex>=iterationSelections.length-1}
                onClick={()=>selectIteration(iterationSelections[activeIterationIndex+1].value)}>Next iteration</button>
            </div>
            <div className="iteration-pair">
              <article><h3>{pairLabel} HTML</h3>
                {iterationHtml ? <iframe title={`${pairLabel} HTML`} src={iterationHtml} sandbox=""/> : <p className="hint">HTML not available.</p>}
              </article>
              <article><h3>{pairLabel} PNG</h3>
                {iterationPng ? <img src={iterationPng} alt={`${pairLabel} PNG`}/> : <p className="hint">PNG not available.</p>}
              </article>
            </div>
          </section>}
          <div className="actions extraction-state" role="status">
            <strong>{extractionLabel}</strong>
            {displayingPrevious && <span>Read-only history; current boxes were not re-extracted.</span>}
            {latestProgress &&
              <span>Box {latestProgress.box} of {boxes.length} · {latestProgress.events.at(-1)?.message}</span>}
          </div>
          {extractionProgress.length > 0 && <details className="extraction-progress" open={extractionState === 'running'}
            key={`${pageKey}/${data.revision}/${data.extraction.attempt}`}>
            <summary>Extraction progress</summary>
            <div className="extraction-progress-log">
              {extractionProgress.map(({box, events}) => <div key={box} className="extraction-progress-box">
                <strong>Box {box} of {boxes.length}</strong>
                <ol>{events.map((event, index) => <li key={index}>
                  <span>{event.message}</span><small>{event.seconds.toFixed(2)} s</small>
                </li>)}</ol>
              </div>)}
            </div>
          </details>}
          {extractionError?.key === pageKey && <p className="extraction-error" role="alert">{extractionError.message}</p>}
          {result ? <>
            <div className="actions extraction-result">
              <strong>{result.status}</strong>
              <span>{figureResult ? `visual + text · ${result.error_count} errors`
                : listResult ? `${result.item_count} items` : `${result.rows} rows`} · {result.seconds.toFixed(2)} s</span>
              {figureResult && <span>{result.provider || 'fireworks'} · {result.model}</span>}
            </div>
            <Provenance key={result.path} result={result}/>
            {figureResult && <div className="actions figure-approvals">
              <button className="primary" disabled={pending || displayingPrevious || result.status !== 'passed' || result.error_count !== 0
                || result.verification_mode !== 'both' || result.reconstruction_approval?.approved}
                onClick={()=>approveFigure('reconstruction')}>
                {result.reconstruction_approval?.approved ? 'Reconstruction approved' : 'Approve zero-error reconstruction'}
              </button>
              <button className="primary" disabled={pending || displayingPrevious || !result.reconstruction_approval?.approved
                || result.spec_verification?.status !== 'passed' || result.spec_approval?.approved}
                onClick={()=>approveFigure('spec')}>
                {result.spec_approval?.approved ? 'Spec approved' : 'Approve reproducible spec'}
              </button>
              {result.spec_verification && <span>Spec: {result.spec_verification.status} · LLM used: no</span>}
              {result.verification_mode !== 'both' && <span>Legacy single-mode result. Re-extract to create both modes.</span>}
            </div>}
            {figureResult && <FigureComparison result={result} mode={equivalenceMode} iteration={activeIteration}/>} 
            <details><summary>Verification history</summary><pre>{JSON.stringify(result.iterations,null,2)}</pre></details>
          </> : <p className="blank">{!approved ? 'Approve the current boxes before extracting.'
            : extractionState === 'running' ? (latestProgress ? 'Results appear as each box finishes.'
              : 'Waiting for the extraction worker to report its first step.')
            : extractionState === 'failed' ? 'Try Re-extract or check Temporal history.'
            : retryExtraction ? 'Select a box to view its result.'
            : boxes.length ? 'Click Extract to start processing the approved boxes.'
            : 'Add and approve a box to extract it.'}</p>}
          {doc && <TableSpecs specs={specs} chosen={specShown} shown={showSpecs} onChoose={chooseSpec} onShow={setShowSpecs}/>}
        </div>
      </section>
    </main>
  </>;
}

const VERIFICATION_DOCUMENTS = {
  microsoft: {name:'Microsoft', label:'Microsoft multipage PDF', title:'Microsoft · FY2026', pages:88},
  alphabet: {name:'Alphabet', label:'Alphabet multipage PDF', title:'Alphabet · FY2024', pages:110},
  airbnb: {name:'Airbnb', label:'Airbnb multipage PDF', title:'Airbnb · FY2024', pages:107},
};

function VerificationApp() {
  const [selectedDocument, setSelectedDocument] = useState('microsoft');
  const [data, setData] = useState(null);
  const [activePage, setActivePage] = useState(1);
  const [zoom, setZoom] = useState(100);
  const [markdownZoom, setMarkdownZoom] = useState(100);
  const [message, setMessage] = useState('Loading document…');
  const [saving, setSaving] = useState(false);
  const [savingDocument, setSavingDocument] = useState(false);
  const [chunkRun, setChunkRun] = useState(null);
  const [startingChunk, setStartingChunk] = useState(false);
  const [converting, setConverting] = useState(false);
  const pdfScroll = useRef(null);
  const markdownScroll = useRef(null);
  const scrollFrame = useRef(0);
  const selectedDocumentConfig = VERIFICATION_DOCUMENTS[selectedDocument];

  async function loadDocument(document = selectedDocument) {
    return json(`/api/document-verification?document=${document}`).then(result => {
      setData(result);
      setMessage(['queued','running'].includes(result.conversion?.state)
        ? `${result.title} Markdown conversion is in progress…`
        : result.conversion?.state === 'failed' ? `Markdown conversion failed: ${result.conversion.error}` : '');
      return result;
    });
  }

  useEffect(() => {
    setData(null);
    setActivePage(1);
    setMessage('Loading document…');
    loadDocument(selectedDocument).catch(error => setMessage(error.message));
  }, [selectedDocument]);

  useEffect(() => {
    if (!['queued','running'].includes(data?.conversion?.state)) return;
    const timer = setTimeout(() => {
      loadDocument(selectedDocument).catch(error => setMessage(error.message));
    }, 2000);
    return () => clearTimeout(timer);
  }, [data?.conversion?.state, selectedDocument]);

  useEffect(() => {
    let timer;
    let stopped = false;
    async function refresh() {
      try {
        const result = await json('/api/workflows/chunk');
        if (stopped) return;
        setChunkRun(result);
        if (['waiting-for-approval','chunking'].includes(result.phase)) timer = setTimeout(refresh, 2000);
      } catch (error) {
        if (!stopped) setMessage(error.message);
      }
    }
    refresh();
    return () => { stopped = true; clearTimeout(timer); };
  }, [chunkRun?.workflow_id]);

  useEffect(() => {
    if (!data) return;
    const pane = markdownScroll.current;
    const article = pane?.querySelector(`[data-md-page="${activePage}"]`);
    if (pane && article) {
      const top = article.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop;
      pane.scrollTo({top:top - 12, behavior:'auto'});
    }
  }, [activePage, data]);

  function trackPage() {
    cancelAnimationFrame(scrollFrame.current);
    scrollFrame.current = requestAnimationFrame(() => {
      const pane = pdfScroll.current;
      if (!pane) return;
      const frame = pane.getBoundingClientRect();
      const target = frame.top + Math.min(frame.height * .28, 220);
      let nearest = null;
      let distance = Infinity;
      pane.querySelectorAll('[data-pdf-page]').forEach(element => {
        const delta = Math.abs(element.getBoundingClientRect().top - target);
        if (delta < distance) { distance = delta; nearest = Number(element.dataset.pdfPage); }
      });
      if (nearest) setActivePage(nearest);
    });
  }

  function goToPage(page) {
    if (!data) return;
    const next = Math.max(1, Math.min(data.pages.length, Number(page) || 1));
    const element = pdfScroll.current?.querySelector(`[data-pdf-page="${next}"]`);
    if (element) pdfScroll.current.scrollTo({top:element.offsetTop - 12, behavior:'smooth'});
    setActivePage(next);
  }

  async function setApproved(approved) {
    setSaving(true);
    setMessage('Saving approval…');
    try {
      const result = await json(`/api/document-verification/pages/${activePage}/approval?document=${selectedDocument}`, {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({approved}),
      });
      setData(previous => ({...previous,pages:previous.pages.map(page =>
        page.page === activePage ? {...page,approved:result.approved,approved_at:result.approved_at} : page),
        document_approval:result.document_approval}));
      setMessage(approved ? `PDF page ${activePage} approved.` : `Approval removed from PDF page ${activePage}.`);
    } catch (error) {
      setMessage(error.message);
    } finally {
      setSaving(false);
    }
  }

  async function setDocumentApproved(approved) {
    setSavingDocument(true);
    setMessage('Saving complete Markdown approval…');
    try {
      const result = await json(`/api/document-verification/approval?document=${selectedDocument}`, {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({approved}),
      });
      setData(previous => ({...previous,document_approval:result}));
      setMessage(approved ? 'Complete Markdown approved for chunking.' : 'Complete Markdown approval removed.');
    } catch (error) {
      setMessage(error.message);
    } finally {
      setSavingDocument(false);
    }
  }

  async function startChunking() {
    setStartingChunk(true);
    setMessage('Starting the Temporal chunk workflow…');
    try {
      const result = await json('/api/workflows/chunk', {method:'POST'});
      setChunkRun(result);
      setMessage(result.phase === 'waiting-for-approval'
        ? 'Chunk workflow started and is waiting for document approval.'
        : 'Chunk workflow started.');
    } catch (error) {
      setMessage(error.message);
    } finally {
      setStartingChunk(false);
    }
  }

  async function computeMarkdown() {
    setConverting(true);
    setMessage(`Queuing ${selectedDocumentConfig.name} PDF-to-Markdown conversion…`);
    try {
      const result = await json(`/api/document-verification/convert?document=${selectedDocument}`, {method:'POST'});
      setData(previous => previous ? {...previous,conversion:result} : previous);
      setMessage('Conversion queued. Progress will update automatically.');
    } catch (error) {
      setMessage(error.message);
    } finally {
      setConverting(false);
    }
  }

  const page = data?.pages.find(item => item.page === activePage);
  const selectedPageStatus = page
    ? `PDF page ${activePage} ${page.approved ? 'approved' : 'not approved'}.`
    : '';
  const approvedCount = data?.pages.filter(item => item.approved).length || 0;
  return <div className="verify-root">
    <AppLinks/>
    <header className="verify-header">
      <div><small>DOCUMENT VERIFICATION</small><h1>{data?.title || selectedDocumentConfig.title}</h1></div>
      <div className="cluster">
        <label>Document <select aria-label="Verification document" value={selectedDocument}
          onChange={event=>setSelectedDocument(event.target.value)}>
          {Object.entries(VERIFICATION_DOCUMENTS).map(([value, document]) =>
            <option value={value} key={value}>{document.label}</option>)}
        </select></label>
        <button onClick={computeMarkdown} disabled={converting || ['queued','running'].includes(data?.conversion?.state)}>
          {converting || ['queued','running'].includes(data?.conversion?.state)
            ? 'Computing Markdown…' : `Compute ${selectedDocumentConfig.name} Markdown`}
        </button>
        <span className="verify-count">{approvedCount} / {data?.pages.length || selectedDocumentConfig.pages} pages approved</span>
        {data?.document_approval?.approved && <span className="chunking-approved">
          Chunking approved by {data.document_approval.approved_by}
        </span>}
        {selectedDocument === 'microsoft' && chunkRun && <span className={`workflow-phase ${chunkRun.phase}`}>Workflow: {
          ({'not-started':'Not started','waiting-for-approval':'Waiting for approval',chunking:'Chunking',
            completed:'Completed',failed:'Failed',terminated:'Terminated',canceled:'Canceled',unavailable:'Unavailable'})[chunkRun.phase] || chunkRun.phase
        }</span>}
        {selectedDocument === 'microsoft' && <button className="primary" disabled={startingChunk || ['waiting-for-approval','chunking'].includes(chunkRun?.phase)}
          onClick={startChunking} title={chunkRun?.workflow_id || ''}>
          {startingChunk ? 'Starting…' : chunkRun?.phase === 'completed' ? 'Run chunking again' : 'Start chunking'}
        </button>}
      </div>
    </header>
    <div className="verify-toolbar">
      <div className="cluster">
        <button disabled={!data || activePage === 1} onClick={()=>goToPage(activePage-1)}>Previous</button>
        <label>PDF page <input aria-label="PDF page" type="number" min="1" max={data?.pages.length || selectedDocumentConfig.pages}
          value={activePage} onChange={event=>goToPage(event.target.value)}/></label>
        <button disabled={!data || activePage === data.pages.length} onClick={()=>goToPage(activePage+1)}>Next</button>
      </div>
      <div className="cluster">
        <button aria-label="Zoom out" onClick={()=>setZoom(value=>Math.max(50,value-10))}>−</button>
        <span>{zoom}%</span>
        <button aria-label="Zoom in" onClick={()=>setZoom(value=>Math.min(200,value+10))}>+</button>
        <a href={`/api/documents/${selectedDocument}/source`} target="_blank" rel="noreferrer">Open source PDF</a>
        <a href={`/api/document-verification/markdown?document=${selectedDocument}`} target="_blank" rel="noreferrer">Open full Markdown</a>
      </div>
      <div className="verify-statuses">
        {message && <span role="status" className="verify-message">{message}</span>}
        <span className={`verify-page-status ${page?.approved ? 'approved' : 'pending'}`}
          aria-live="polite">{selectedPageStatus}</span>
      </div>
    </div>
    <main className="verify-main">
      <section className="verify-pane">
        <div className="verify-pane-title"><h2>Source PDF</h2><span>Scroll to synchronize Markdown</span></div>
        <div className="verify-pdf-scroll" ref={pdfScroll} onScroll={trackPage}>
          {data?.pages.map(item => <article className="verify-pdf-page" data-pdf-page={item.page} key={item.page}
            style={{width:`${zoom}%`,maxWidth:'none'}}>
            <header><span>PDF page {item.page}</span>{item.approved && <strong>Approved</strong>}</header>
            <img src={asset(item.source)} alt={`${data?.title || selectedDocument} PDF page ${item.page}`}/>
          </article>)}
        </div>
      </section>
      <section className="verify-pane">
        <div className="verify-pane-title">
          <div><h2>Extracted Markdown</h2><span>PDF page {activePage}</span></div>
          <div className="cluster verify-md-controls" aria-label="Markdown controls">
            <button aria-label="Zoom Markdown out" onClick={()=>setMarkdownZoom(value=>Math.max(60,value-10))}>−</button>
            <span aria-live="polite">{markdownZoom}%</span>
            <button aria-label="Zoom Markdown in" onClick={()=>setMarkdownZoom(value=>Math.min(200,value+10))}>+</button>
            <button className={data?.document_approval?.markdown_approved ? 'approved-button' : ''}
              disabled={!data || savingDocument || !data?.document_approval?.markdown_available}
              title={!data?.document_approval?.markdown_available ? 'Compute the full Markdown file before approving it.' : ''}
              onClick={()=>setDocumentApproved(!data.document_approval.markdown_approved)}>
              {savingDocument ? 'Saving…' : !data?.document_approval?.markdown_available ? 'Compute Markdown first'
                : data?.document_approval?.markdown_approved ? 'Full Markdown approved ✓' : 'Approve full Markdown'}
            </button>
            <button className={page?.approved ? 'approved-button' : 'primary'} disabled={!page || saving}
              onClick={()=>setApproved(!page.approved)}>
              {saving ? 'Saving…' : page?.approved ? 'Approved ✓' : `Approve page ${activePage}`}
            </button>
          </div>
        </div>
        <div className="verify-md-scroll" ref={markdownScroll} style={{fontSize:`${markdownZoom}%`}}>
          {data?.pages.map(item => <article className="verify-md-page" data-md-page={item.page} key={item.page}>
            <header><h2>PDF page {item.page}</h2>{item.approved && <span>Approved</span>}</header>
            {item.markdown ? <MarkdownDocument text={item.markdown}/> : <p className="verify-empty">
              {['queued','running'].includes(data?.conversion?.state)
                ? 'Markdown conversion is in progress. This page will populate when the full document conversion finishes.'
                : 'No Markdown content on this page.'}
            </p>}
          </article>)}
        </div>
      </section>
    </main>
  </div>;
}

function WorkflowApp({durable=false}) {
  const [data, setData] = useState(null);
  const [message, setMessage] = useState('Loading workflow status…');
  const [saving, setSaving] = useState(false);
  const [starting, setStarting] = useState(false);
  const [stageStarting, setStageStarting] = useState(null);
  const [sourceZoom, setSourceZoom] = useState(100);
  const [annotatedZoom, setAnnotatedZoom] = useState(100);
  const [chunkSet, setChunkSet] = useState('docling');
  const [indexBackend, setIndexBackend] = useState('local');
  const [retrievalMethod, setRetrievalMethod] = useState('hybrid');
  const sourceFrame = useRef(null);
  const annotatedFrame = useRef(null);

  useEffect(() => {
    function synchronize(event) {
      if (event.origin !== window.location.origin || event.data?.type !== 'chunk-viewer-scroll' || event.data.side !== 'source') return;
      annotatedFrame.current?.contentWindow?.postMessage({
        type:'chunk-viewer-sync', side:'annotated', page:event.data.page, ratio:event.data.ratio,
      }, window.location.origin);
    }
    window.addEventListener('message', synchronize);
    return () => window.removeEventListener('message', synchronize);
  }, []);

  function changeViewerZoom(side, delta) {
    const setter = side === 'source' ? setSourceZoom : setAnnotatedZoom;
    const frame = side === 'source' ? sourceFrame : annotatedFrame;
    setter(value => {
      const zoom = Math.max(50, Math.min(220, value + delta));
      frame.current?.contentWindow?.postMessage({type:'chunk-viewer-zoom', side, zoom}, window.location.origin);
      return zoom;
    });
  }

  function initializeViewer(side) {
    const zoom = side === 'source' ? sourceZoom : annotatedZoom;
    const frame = side === 'source' ? sourceFrame : annotatedFrame;
    frame.current?.contentWindow?.postMessage({type:'chunk-viewer-zoom', side, zoom}, window.location.origin);
  }

  async function refresh() {
    try {
      const result = await json('/api/workflow-pipeline');
      setData(result);
      setMessage('');
      return result;
    } catch (error) {
      setMessage(error.message);
      return null;
    }
  }

  useEffect(() => {
    let timer;
    let stopped = false;
    async function poll() {
      const result = await refresh();
      if (!stopped && (result?.workflow?.state === 'running' || result?.stage_runs?.some(row=>row.state === 'running'))) {
        timer = setTimeout(poll, 2000);
      }
    }
    poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [data?.workflow?.workflow_id, (data?.stage_runs || []).map(row=>row.workflow_id).join('|')]);

  async function setMarkdownApproved(approved) {
    setSaving(true);
    setMessage(approved ? 'Approving the checksum-bound Markdown artifact…' : 'Removing Markdown approval…');
    try {
      await json('/api/document-verification/approval', {
        method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({approved}),
      });
      await refresh();
      setMessage(approved ? 'Full Markdown approved. The approval gate is open.' : 'Full Markdown approval removed.');
    } catch (error) {
      setMessage(error.message);
    } finally {
      setSaving(false);
    }
  }

  async function runChunking() {
    setStarting(true);
    setMessage('Starting the Temporal chunking workflow…');
    try {
      await json('/api/workflows/chunk', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({index_backend:indexBackend,retrieval_method:retrievalMethod}),
      });
      const result = await refresh();
      setMessage(result?.workflow?.pipeline?.message || 'Temporal durable document pipeline started.');
    } catch (error) {
      setMessage(error.message);
    } finally {
      setStarting(false);
    }
  }

  async function runStage(number) {
    const previous = data?.stage_runs?.find(row=>row.stage === number && row.workflow_id)
      || stage(number)?.status === 'completed';
    setStageStarting(number);
    setMessage(`${previous ? 'Restarting' : 'Starting'} Temporal stage ${number}…`);
    try {
      await json(`/api/workflow-pipeline/stages/${number}/${previous ? 'restart' : 'run'}`, {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({index_backend:indexBackend,retrieval_method:retrievalMethod}),
      });
      const result = await refresh();
      const run = result?.stage_runs?.find(row=>row.stage === number);
      setMessage(run?.pipeline?.message || `Temporal stage ${number} started.`);
    } catch (error) {
      setMessage(error.message);
    } finally {
      setStageStarting(null);
    }
  }

  const approval = data?.approval;
  const workflow = data?.workflow;
  const pipeline = workflow?.pipeline;
  const running = workflow?.state === 'running';
  const stageRuns = data?.stage_runs || [];
  const independentRunning = stageRuns.some(row=>row.state === 'running');
  const phaseLabel = ({'not-started':'Not started','waiting-for-approval':'Waiting for approval',
    running:'Running',chunking:'Chunking and indexing',completed:'Completed',failed:'Failed',terminated:'Terminated',
    canceled:'Canceled',unavailable:'Temporal unavailable'})[workflow?.phase] || workflow?.phase || 'Loading';
  const stageRun = number => stageRuns.find(item=>item.stage === number);
  const stage = number => {
    const parent = pipeline?.stages?.find(item=>item.number === number);
    const independent = stageRun(number);
    if (!independent?.pipeline) return parent;
    if (!parent?.started_at || new Date(independent.started_at) >= new Date(parent.started_at)) return independent.pipeline;
    return parent;
  };
  const stageClass = (number, fallback='') => {
    const status = stage(number)?.status;
    return status === 'completed' ? 'complete' : status === 'running' ? 'active' : status === 'failed' ? 'failed' : fallback;
  };
  const stageProgress = number => stage(number) ? <div className={`stage-progress ${stage(number).status}`}>
    <strong>{stage(number).status}</strong><span>{stage(number).message}</span>
  </div> : null;
  const stageControl = number => {
    const previous = stageRun(number)?.workflow_id || stage(number)?.status === 'completed';
    const active = stageRun(number)?.state === 'running';
    return <button className="stage-run-button" disabled={running || independentRunning || stageStarting !== null}
      onClick={()=>runStage(number)}>
      {stageStarting === number ? 'Starting…' : active ? 'Running…' : previous ? 'Restart stage' : 'Run stage'}
    </button>;
  };
  return <div className="pipeline-root">
    <AppLinks/>
    {durable ? <>
    <header className="pipeline-header">
      <div><small>TEMPORAL DOCUMENT PIPELINE</small><h1>{data?.title || 'Microsoft · FY2026'}</h1></div>
      <div className="cluster">
        <span className={`workflow-phase ${workflow?.phase}`}>Workflow: {phaseLabel}</span>
        <label>Index backend <select value={indexBackend} disabled={running}
          onChange={event=>setIndexBackend(event.target.value)}>
          <option value="local">Local deterministic</option>
          <option value="cohere">Cohere embeddings</option>
        </select></label>
        <label>Retrieval <select value={retrievalMethod} disabled={running}
          onChange={event=>setRetrievalMethod(event.target.value)}>
          <option value="bm25">BM25</option>
          <option value="vector">Vector</option>
          <option value="hybrid">Hybrid</option>
        </select></label>
        <button onClick={refresh}>Refresh</button>
        <button className="primary" disabled={starting || running || independentRunning} onClick={runChunking}>
          {starting ? 'Starting…' : workflow?.phase === 'completed' ? 'Run pipeline again' : 'Run durable pipeline'}
        </button>
      </div>
    </header>
    <div className="pipeline-message" role="status">{message}</div>
    <main className="pipeline-main">
      <section className={`pipeline-stage ${stageClass(1, data?.source.available ? 'complete' : 'blocked')}`}>
        <div className="stage-number">1</div><div>
          <small>SOURCE</small><h2>Multipage PDF</h2>
          <p><strong>{data?.source.name || 'microsoft.pdf'}</strong></p>
          <p>{data?.source.pages || 0} pages · {Math.round((data?.source.bytes || 0)/1024)} KB</p>
          <a href="/api/documents/microsoft/source" target="_blank" rel="noreferrer">Open PDF</a>
          <div className="cluster">{stageControl(1)}</div>
          {stageProgress(1)}
        </div>
      </section>
      <section className={`pipeline-stage ${stageClass(2, data?.markdown.available ? 'complete' : 'blocked')}`}>
        <div className="stage-number">2</div><div>
          <small>WHOLE-PDF CONVERSION</small><h2>PDF → one Markdown file</h2>
          <p><strong>{data?.markdown.name || 'microsoft.md'}</strong></p>
          <p>{data?.markdown.available ? `${Math.round(data.markdown.bytes/1024)} KB · already populated` : 'Markdown is missing'}</p>
          <a href="/api/document-verification/markdown" target="_blank" rel="noreferrer">Open Markdown</a>
          <div className="cluster">{stageControl(2)}</div>
          {stageProgress(2)}
        </div>
      </section>
      <section className={`pipeline-stage ${stageClass(3, approval?.approved ? 'complete' : 'blocked')}`}>
        <div className="stage-number">3</div><div>
          <small>APPROVAL GATE</small><h2>{approval?.approved ? 'Gate open' : 'Approval required'}</h2>
          <p>{approval?.approved_by === 'pages'
            ? `All ${approval.approved_pages} of ${approval.expected_pages} pages are approved.`
            : approval?.approved_by === 'markdown' ? 'The complete Markdown file is approved.'
            : `${approval?.approved_pages || 0} of ${approval?.expected_pages || 0} pages approved.`}</p>
          <p>Either all pages or the checksum-bound full Markdown approval opens this gate.</p>
          <div className="cluster">
            <a className="button" href="/verify">Review PDF and Markdown</a>
            <button className={approval?.markdown_approved ? 'approved-button' : ''} disabled={!data?.markdown.available || saving}
              onClick={()=>setMarkdownApproved(!approval?.markdown_approved)}>
              {saving ? 'Saving…' : approval?.markdown_approved ? 'Full Markdown approved ✓' : 'Approve full Markdown'}
            </button>
            {stageControl(3)}
          </div>
          {stageProgress(3)}
        </div>
      </section>
      <section className={`pipeline-stage ${stageClass(4, data?.chunks.up_to_date ? 'complete' : approval?.approved ? '' : 'blocked')}`}>
        <div className="stage-number">4</div><div>
          <small>DOCLING HIERARCHICAL CHUNKING</small><h2>{data?.chunks.count || 0} chunks</h2>
          <p>{data?.chunks.available ? 'The page-aware chunk set is already populated.' : 'No canonical chunks found.'}</p>
          <p>{data?.chunks.source_matches ? 'Source checksum matches microsoft.pdf.' : 'Chunks must be regenerated for the current PDF.'}</p>
          <p>Docling chunks the whole PDF directly. The Markdown is the human-reviewed approval artifact for this gate.</p>
          <code>pdf/microsoft/{data?.chunks.folder || 'docling_hierarchial'}/chunks.jsonl</code>
          <div className="cluster">{stageControl(4)}</div>
          {stageProgress(4)}
        </div>
      </section>
      <section className={`pipeline-stage ${stageClass(5, workflow?.phase === 'completed' ? 'complete' : '')}`}>
        <div className="stage-number">5</div><div>
          <small>TEMPORAL</small><h2>Chunk and index workflow</h2>
          <p>{phaseLabel}</p>
          <p>Selected: <strong>{workflow?.config?.index_backend || indexBackend}</strong> indexes with <strong>{workflow?.config?.retrieval_method || retrievalMethod}</strong> retrieval.</p>
          <p>The workflow downloads and validates the PDF, converts Markdown, waits durably at approval, generates canonical chunks, and builds the selected indexes.</p>
          {workflow?.workflow_id && <code>{workflow.workflow_id}</code>}
          <div className="cluster">{stageControl(5)}</div>
          {stageProgress(5)}
        </div>
      </section>
    </main>
    </> : <>
    <header className="pipeline-header">
      <div><small>CHUNK COORDINATE VERIFICATION</small><h1>{data?.title || 'Microsoft · FY2026'}</h1></div>
      <button onClick={refresh}>Refresh</button>
    </header>
    <div className="pipeline-message" role="status">{message}</div>
    <section className="chunk-compare" aria-label="Chunk coordinate comparison">
      <header>
        <div><small>CHUNK COORDINATE VERIFICATION</small><h2>Original PDF and annotated chunks</h2></div>
        <div className="cluster">
          <label>Annotation set <select aria-label="Annotation set" value={chunkSet} onChange={event=>setChunkSet(event.target.value)}>
            <option value="docling">Docling chunks ({data?.chunks.count || 590})</option>
            <option value="section">Section-merged chunks ({data?.section_chunks.count || 0})</option>
          </select></label>
          <p>Scroll the source on the left to synchronize the annotated document.</p>
        </div>
      </header>
      <div className="chunk-viewers">
        <article className="chunk-viewer-pane">
          <div className="chunk-viewer-toolbar">
            <strong>Original Microsoft PDF</strong>
            <div className="cluster">
              <button aria-label="Zoom source out" onClick={()=>changeViewerZoom('source',-10)}>−</button>
              <span>{sourceZoom}%</span>
              <button aria-label="Zoom source in" onClick={()=>changeViewerZoom('source',10)}>+</button>
            </div>
          </div>
          <iframe ref={sourceFrame} onLoad={()=>initializeViewer('source')} title="Original Microsoft PDF viewer"
            src="/chunk-pdf-viewer?side=source&amp;annotated=0"/>
        </article>
        <article className="chunk-viewer-pane">
          <div className="chunk-viewer-toolbar">
            <strong>Chunk annotations</strong>
            <div className="cluster">
              <button aria-label="Zoom annotations out" onClick={()=>changeViewerZoom('annotated',-10)}>−</button>
              <span>{annotatedZoom}%</span>
              <button aria-label="Zoom annotations in" onClick={()=>changeViewerZoom('annotated',10)}>+</button>
            </div>
          </div>
          <iframe key={chunkSet} ref={annotatedFrame} onLoad={()=>initializeViewer('annotated')} title="Annotated Microsoft PDF viewer"
            src={`/chunk-pdf-viewer?side=annotated&annotated=1&chunk_set=${chunkSet}`}/>
        </article>
      </div>
    </section>
    </>}
  </div>;
}

function ContextAssyApp() {
  const [data,setData] = useState(null);
  const [selected,setSelected] = useState(1);
  const [detail,setDetail] = useState(null);
  const [message,setMessage] = useState('Loading contextual chunk catalog…');
  const [sourceZoom,setSourceZoom] = useState(100);
  const [chunkZoom,setChunkZoom] = useState(100);
  const [working,setWorking] = useState(false);
  const sourceFrame = useRef(null);
  const chunkFrame = useRef(null);
  const programmaticPdfUntil = useRef(0);

  async function refreshCatalog(quiet=false) {
    try {
      const result = await json('/api/contextassy');
      setData(result);
      if (!quiet) setMessage('');
      return result;
    } catch (error) {
      setMessage(error.message);
      return null;
    }
  }

  async function loadChunk(number, syncPdf=false) {
    if (!number) return;
    setSelected(number);
    try {
      const row = await json(`/api/contextassy/chunks/${number}`);
      setDetail(row);
      chunkFrame.current?.contentWindow?.postMessage({type:'context-viewer-select',chunk:number}, window.location.origin);
      sourceFrame.current?.contentWindow?.postMessage({type:'chunk-viewer-highlight',side:'source',id:row.id},window.location.origin);
      if (syncPdf) {
        const page=row.pages[0];
        const pageBounds=row.page_bounds?.[String(page)];
        programmaticPdfUntil.current=Date.now()+700;
        sourceFrame.current?.contentWindow?.postMessage({
          type:'chunk-viewer-sync',side:'source',page,pdfY:pageBounds?.[1] ?? 0,
        }, window.location.origin);
      }
    } catch (error) { setMessage(error.message); }
  }

  useEffect(() => { refreshCatalog().then(result => result && loadChunk(1)); }, []);

  useEffect(() => {
    function synchronize(event) {
      if (event.origin !== window.location.origin) return;
      if (event.data?.type === 'chunk-viewer-scroll' && event.data.side === 'source' && data && Date.now() >= programmaticPdfUntil.current) {
        const match = data.chunks.find(row => row.pages.includes(event.data.page));
        if (match && match.number !== selected) loadChunk(match.number);
      }
      if (event.data?.type === 'context-viewer-ready') {
        chunkFrame.current?.contentWindow?.postMessage({type:'context-viewer-zoom',zoom:chunkZoom}, window.location.origin);
        chunkFrame.current?.contentWindow?.postMessage({type:'context-viewer-select',chunk:selected}, window.location.origin);
      }
      if (event.data?.type === 'chunk-viewer-ready' && event.data.side === 'source') {
        sourceFrame.current?.contentWindow?.postMessage({type:'chunk-viewer-zoom',side:'source',zoom:sourceZoom},window.location.origin);
        const id=data?.chunks?.[selected-1]?.id;
        if (id) sourceFrame.current?.contentWindow?.postMessage({type:'chunk-viewer-highlight',side:'source',id},window.location.origin);
      }
    }
    window.addEventListener('message', synchronize);
    return () => window.removeEventListener('message', synchronize);
  }, [data, selected, chunkZoom, sourceZoom]);

  useEffect(() => {
    if (!working && !data?.counts?.processing) return;
    const timer = setInterval(async () => {
      const result = await refreshCatalog(true);
      await loadChunk(selected);
      if (result && result.counts.processing === 0) {
        setWorking(false);
        setMessage('Context processing finished.');
      }
    }, 1800);
    return () => clearInterval(timer);
  }, [working, data?.counts?.processing, selected]);

  function zoomSource(delta) {
    setSourceZoom(value => {
      const zoom=Math.max(50,Math.min(220,value+delta));
      sourceFrame.current?.contentWindow?.postMessage({type:'chunk-viewer-zoom',side:'source',zoom},window.location.origin);
      return zoom;
    });
  }
  function zoomChunk(delta) {
    setChunkZoom(value => {
      const zoom=Math.max(60,Math.min(220,value+delta));
      chunkFrame.current?.contentWindow?.postMessage({type:'context-viewer-zoom',zoom},window.location.origin);
      return zoom;
    });
  }

  async function preprocess() {
    setWorking(true); setMessage('Starting sequential Fireworks preprocessing for chunks 100–590…');
    try {
      await json('/api/contextassy/preprocess-range',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({start:100,end:590})});
      setMessage('Temporal started chunks 100–590. Completed chunk 100 is skipped; chunks 101–590 reuse the identical document prefix.');
    } catch (error) { setWorking(false); setMessage(error.message); }
  }
  async function reprocess() {
    setWorking(true); setMessage(`Submitting chunk ${selected} to DeepSeek through Temporal…`);
    try {
      await json(`/api/contextassy/chunks/${selected}/reprocess`,{
        method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({force:true}),
      });
    } catch (error) { setWorking(false); setMessage(error.message); }
  }

  const rates=data?.pricing;
  const estimate=detail?.estimate;
  const outputEstimate=220;
  const cost = estimate && rates?.configured && rates.input != null && rates.output != null
    ? ((estimate.total_input_tokens*rates.input + outputEstimate*rates.output)/1e6) : null;
  const cachedRate=rates?.cached_input ?? rates?.input;
  const cachedCost = estimate && rates?.configured && cachedRate != null && rates.output != null
    ? ((estimate.document_tokens*cachedRate + estimate.chunk_tokens*rates.input + outputEstimate*rates.output)/1e6) : null;
  const row=data?.chunks?.[selected-1];
  return <div className="context-root">
    <AppLinks/>
    <header className="context-header">
      <div><small>FIREWORKS CONTEXTUAL RETRIEVAL</small><h1>Microsoft FY2026 context assembly</h1></div>
      <aside className="token-card" aria-label="Token and cost estimate">
        <strong>Token &amp; cost estimator</strong>
        <span>Document ≈ {estimate?.document_tokens?.toLocaleString() || data?.document_estimated_tokens?.toLocaleString() || '—'} tokens</span>
        <span>Chunk + instruction ≈ {estimate?.chunk_tokens?.toLocaleString() || '—'} tokens</span>
        <span>First call: {cost == null ? 'rates not configured' : `≈ $${cost.toFixed(4)}`}</span>
        <span>Cache-eligible repeat: {cachedCost == null ? 'rates not configured' : `≈ $${cachedCost.toFixed(4)}`}</span>
        {detail?.usage && <span>Actual: {detail.usage.prompt_tokens.toLocaleString()} in · {detail.usage.cached_tokens.toLocaleString()} cached · {detail.usage.completion_tokens.toLocaleString()} out</span>}
      </aside>
    </header>
    <div className="context-controls">
      <button disabled={selected <= 1} onClick={()=>loadChunk(selected-1,true)}>Previous chunk</button>
      <strong>Chunk {selected} of {data?.chunk_count || '—'}</strong>
      <button disabled={!data || selected >= data.chunk_count} onClick={()=>loadChunk(selected+1,true)}>Next chunk</button>
      <span>Page {row?.pages?.join(', ') || '—'} · {row?.status || 'loading'}</span>
      <button disabled={working} onClick={preprocess}>Preprocess chunks 100–590</button>
      <button className="primary" disabled={working || !detail} onClick={reprocess}>{working?'Processing…':'Reprocess selected chunk'}</button>
      <span role="status">{message}</span>
    </div>
    <main className="context-main">
      <section className="context-pane">
        <div className="context-toolbar"><strong>Original microsoft.pdf</strong><div className="cluster">
          <button aria-label="Zoom PDF out" onClick={()=>zoomSource(-10)}>−</button><span>{sourceZoom}%</span>
          <button aria-label="Zoom PDF in" onClick={()=>zoomSource(10)}>+</button>
        </div></div>
        <iframe ref={sourceFrame} title="Original Microsoft PDF with chunk boxes" src="/chunk-pdf-viewer?side=source&annotated=1&chunk_set=docling"
          onLoad={()=>sourceFrame.current?.contentWindow?.postMessage({type:'chunk-viewer-zoom',side:'source',zoom:sourceZoom},window.location.origin)}/>
      </section>
      <section className="context-pane">
        <div className="context-toolbar"><strong>Original + contextual chunk</strong><div className="cluster">
          <button aria-label="Zoom chunks out" onClick={()=>zoomChunk(-10)}>−</button><span>{chunkZoom}%</span>
          <button aria-label="Zoom chunks in" onClick={()=>zoomChunk(10)}>+</button>
        </div></div>
        <iframe ref={chunkFrame} title="Original and contextual chunks" src="/context-chunk-viewer"/>
      </section>
    </main>
  </div>;
}

createRoot(document.getElementById('root')).render(
  window.location.pathname === '/verify' ? <VerificationApp/> :
    window.location.pathname === '/compare' ? <CompareApp/> :
      window.location.pathname === '/chunkingreview' ? <WorkflowApp/> :
        window.location.pathname === '/durableworkflow' ? <WorkflowApp durable/> :
          window.location.pathname === '/contextassy' ? <ContextAssyApp/> : <App/>
);
