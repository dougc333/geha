import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import Markdown from './Markdown';
import { DatabaseCard, type DatabaseTables, type NewBox } from './Database';
import { QuestionsCard } from './Questions';
import { PagesFrame, TableFrame, type BoxTables } from './Tables';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Layers,
  Plus,
  Save,
  ScanSearch,
  Flag, Trash2, ZoomIn, ZoomOut } from 'lucide-react';

interface PdfItem {
  id: string;
  folder: string;
  filename: string;
  label: string;
  path: string;
  has_annotations: boolean;
}

interface BBox {
  id: string;
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  label: string;
  group_id: string;
  approved: boolean;
  source: 'docling' | 'manual' | 'error';
  note?: string;
}

interface Segment {
  id: string;
  name: string;
  start_page: number;
  end_page: number;
}

interface PageCheck {
  not_in_pdf: string[];
  missing: string[];
  run_together?: string[];
  misplaced?: string[];
  attempt?: number;
}

interface DoclingExtract {
  status: 'none' | 'partial' | 'outdated' | 'running' | 'done' | 'error';
  error: string | null;
  done_pages: number;
  progress: number;
  split_pages: number;
  pages: Record<string, { markdown: string; boxes: BBox[]; split?: boolean; check?: PageCheck }>;
}

type Pane = 'pdf' | 'md' | 'html';
const PANES: Pane[] = ['pdf', 'md', 'html'];
// Reading position shared by all panes: a page plus how far down it we are.
// 'top' puts that point at the top of the pane (page jumps); 'anchor' uses the sliding reading line.
interface ReadPos { page: number; frac: number; align: 'top' | 'anchor' }

type Edge = 'n' | 'e' | 's' | 'w' | 'nw' | 'ne' | 'sw' | 'se';
const EDGES: Edge[] = ['n', 'e', 's', 'w', 'nw', 'ne', 'sw', 'se'];
const MIN_SIZE = 0.005;
// Names like "Manual Table 3" say nothing about the table, so the app suggests better ones.
const isPlaceholder = (label: string) => /^\s*((manual )?table \d*)?\s*$/i.test(label);

const sameRect = (a: BBox, b: BBox) => a.x0 === b.x0 && a.y0 === b.y0 && a.x1 === b.x1 && a.y1 === b.y1;

type DragMode =
  | { kind: 'move'; id: string; page: number; startX: number; startY: number; orig: BBox }
  | { kind: 'resize'; id: string; corner: Edge; page: number; startX: number; startY: number; orig: BBox }
  | { kind: 'draw'; page: number; startX: number; startY: number; curX: number; curY: number };

const clampZoom = (z: number) => Math.min(4, Math.max(0.4, Math.round(z * 100) / 100));
const clamp = (v: number) => Math.max(0, Math.min(1, Number(v.toFixed(4))));

export default function App() {
  const [pdfs, setPdfs] = useState<PdfItem[]>([]);
  const [selectedPdfId, setSelectedPdfId] = useState<string>('');
  const [pageCount, setPageCount] = useState<number>(1);
  const [page, setPage] = useState<number>(1);
  const [pagesMap, setPagesMap] = useState<Record<string, BBox[]>>({});
  const [segments, setSegments] = useState<Segment[]>([]);
  const [selectedBoxId, setSelectedBoxId] = useState<string | null>(null);
  const [drag, setDrag] = useState<DragMode | null>(null);
  const [loadedPdfId, setLoadedPdfId] = useState<string>('');
  // What is on disk (plus untouched Docling boxes), to tell real edits from loaded data.
  const [saved, setSaved] = useState<{ pages: Record<string, BBox[]>; segments: Segment[]; version?: string }>({ pages: {}, segments: [] });
  const [saving, setSaving] = useState(false);
  const [view, setView] = useState<'both' | 'markdown' | 'tables'>('tables');
  const [boxTables, setBoxTables] = useState<BoxTables | null>(null);
  const [tablesError, setTablesError] = useState('');
  const [htmlMode, setHtmlMode] = useState<'page' | 'tables'>('page');
  const [pagesHtml, setPagesHtml] = useState<{ pdfId: string; html: string; error: string } | null>(null);
  const [suggested, setSuggested] = useState<Record<string, string>>({});
  const [nameDrafts, setNameDrafts] = useState<Record<string, string>>({});
  const [database, setDatabase] = useState<DatabaseTables | null>(null);
  const [databaseError, setDatabaseError] = useState('');
  // Boxes just drawn, which take their suggested name as soon as it arrives.
  const newBoxIds = useRef(new Set<string>());
  const [markingError, setMarkingError] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [status, setStatus] = useState('Select a PDF and run the Docling extract.');

  // Lets slow responses check that their PDF is still the selected one.
  const selectedPdfIdRef = useRef(selectedPdfId);
  selectedPdfIdRef.current = selectedPdfId;

  const [pageSizes, setPageSizes] = useState<[number, number][]>([]);
  const [docling, setDocling] = useState<DoclingExtract | null>(null);
  const [zoom, setZoom] = useState<Record<Pane, number>>({ pdf: 1, md: 1, html: 1 });
  const [showPanel, setShowPanel] = useState(true);

  const paneRefs = { pdf: useRef<HTMLDivElement | null>(null), md: useRef<HTMLDivElement | null>(null) };
  const frameRef = useRef<HTMLIFrameElement | null>(null);
  const scroller = (pane: Pane): Element | null =>
    pane === 'html' ? frameRef.current?.contentDocument?.scrollingElement ?? null : paneRefs[pane].current;
  // The pane the user is scrolling. The others follow, and their scroll events are ignored.
  const driver = useRef<Pane | null>(null);
  const readPos = useRef<ReadPos>({ page: 1, frac: 0, align: 'top' });

  const pageEl = (pane: Pane, n: number) =>
    scroller(pane)?.querySelector<HTMLElement>(`[data-page="${n}"]`) ?? null;

  const scrollPaneTo = (pane: Pane, pos: ReadPos) => {
    const box = scroller(pane);
    const el = pageEl(pane, pos.page);
    if (!box || !el) return;
    const y = el.offsetTop + pos.frac * el.offsetHeight;
    const max = box.scrollHeight - box.clientHeight;
    box.scrollTop = pos.align === 'top' ? y - 8 : (y * max) / box.scrollHeight;
  };

  const onPaneScroll = (pane: Pane) => {
    if (driver.current !== pane) return;
    const box = scroller(pane)!;
    const max = box.scrollHeight - box.clientHeight;
    if (max <= 0) return;
    // The reading line slides from the top of the pane to the bottom, so all panes start and end together.
    const y = (box.scrollTop * box.scrollHeight) / max;
    let current: HTMLElement | null = null;
    for (const el of box.querySelectorAll<HTMLElement>('[data-page]')) {
      if (current && el.offsetTop > y) break;
      current = el;
    }
    if (!current) return;
    const frac = Math.min(1, Math.max(0, (y - current.offsetTop) / current.offsetHeight));
    readPos.current = { page: Number(current.dataset.page), frac, align: 'anchor' };
    setPage(readPos.current.page);
    PANES.filter((p) => p !== pane).forEach((p) => scrollPaneTo(p, readPos.current));
  };

  const goToPage = (n: number) => {
    const target = Math.max(1, Math.min(pageCount, n || 1));
    driver.current = null;
    readPos.current = { page: target, frac: 0, align: 'top' };
    setPage(target);
    PANES.forEach((p) => scrollPaneTo(p, readPos.current));
  };

  const paneProps = (pane: 'pdf' | 'md') => ({
    ref: paneRefs[pane],
    onScroll: () => onPaneScroll(pane),
    onWheel: () => { driver.current = pane; },
    onPointerDown: () => { driver.current = pane; },
    onTouchStart: () => { driver.current = pane; },
    onKeyDown: () => { driver.current = pane; },
    tabIndex: 0,
  });

  const pinch = (pane: Pane) => (e: WheelEvent) => {
    if (!e.ctrlKey && !e.metaKey) return;
    e.preventDefault();
    const step = Math.max(-0.15, Math.min(0.15, -e.deltaY * 0.01));
    setZoom((z) => ({ ...z, [pane]: clampZoom(z[pane] * (1 + step)) }));
  };

  // The HTML pages live in an iframe, so its scrolling is watched from here.
  const watchFrame = (win: Window) => {
    const take = () => { driver.current = 'html'; };
    for (const type of ['wheel', 'pointerdown', 'touchstart', 'keydown']) win.addEventListener(type, take, { passive: true });
    win.addEventListener('wheel', pinch('html'), { passive: false });
    win.addEventListener('scroll', () => onPaneScroll('html'));
  };

  // Keep the same spot in view when a pane is resized by zoom, the side panel, or newly extracted pages.
  useLayoutEffect(() => {
    const box = paneRefs.pdf.current;
    driver.current = null;
    PANES.forEach((p) => scrollPaneTo(p, readPos.current));
    if (box) box.scrollLeft = (box.scrollWidth - box.clientWidth) / 2;
  }, [zoom, showPanel, pageSizes]);

  useLayoutEffect(() => {
    scrollPaneTo('md', readPos.current);
  }, [docling?.done_pages, view]);

  // Trackpad pinch and Ctrl/Cmd + wheel. React's wheel listener is passive, so attach directly.
  useEffect(() => {
    const stops = (['pdf', 'md'] as const).map((pane) => {
      const box = paneRefs[pane].current!;
      const onWheel = pinch(pane);
      box.addEventListener('wheel', onWheel, { passive: false });
      return () => box.removeEventListener('wheel', onWheel);
    });
    return () => stops.forEach((stop) => stop());
  }, []);

  const zoomControls = (pane: Pane) => (
    <span className="zoom">
      <button className="btn" title="Zoom out" aria-label={`Zoom out ${pane}`} onClick={() => setZoom((z) => ({ ...z, [pane]: clampZoom(z[pane] / 1.2) }))}><ZoomOut size={14} /></button>
      <button className="btn zoom-level" title="Reset zoom" onClick={() => setZoom((z) => ({ ...z, [pane]: 1 }))}>{Math.round(zoom[pane] * 100)}%</button>
      <button className="btn" title="Zoom in" aria-label={`Zoom in ${pane}`} onClick={() => setZoom((z) => ({ ...z, [pane]: clampZoom(z[pane] * 1.2) }))}><ZoomIn size={14} /></button>
    </span>
  );

  const loadDocling = useCallback(async (pdfId: string, method: 'GET' | 'POST') => {
    try {
      const res = await fetch(`/api/pdfs/${pdfId}/docling`, { method });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const d: DoclingExtract = await res.json();
      if (selectedPdfIdRef.current === pdfId) setDocling(d);
    } catch (e) {
      if (selectedPdfIdRef.current !== pdfId) return;
      setDocling((prev) => ({ done_pages: 0, progress: 0, split_pages: 0, pages: {}, ...prev, status: 'error', error: String(e) }));
    }
  }, []);

  useEffect(() => {
    setDocling(null);
    if (selectedPdfId) loadDocling(selectedPdfId, 'GET');
  }, [selectedPdfId, loadDocling]);

  // Rebuild a PDF that was already split when the clean-up rules improve. New PDFs wait for the button.
  useEffect(() => {
    if (docling?.status === 'outdated' && docling.split_pages === docling.done_pages) loadDocling(selectedPdfId, 'POST');
  }, [docling?.status, docling?.split_pages, selectedPdfId, loadDocling]);

  useEffect(() => {
    if (docling?.status !== 'running') return;
    const t = setTimeout(() => loadDocling(selectedPdfId, 'GET'), 1500);
    return () => clearTimeout(t);
  }, [docling, selectedPdfId, loadDocling]);

  // Show extracted table boxes on pages that have no saved or edited boxes yet.
  useEffect(() => {
    if (!docling || loadedPdfId !== selectedPdfId) return;
    const merge = (prev: Record<string, BBox[]>) => {
      const added = Object.entries(docling.pages).filter(([n, p]) => p.boxes.length > 0 && !(n in prev));
      return added.length ? { ...prev, ...Object.fromEntries(added.map(([n, p]) => [n, p.boxes])) } : prev;
    };
    setPagesMap(merge);
    setSaved((prev) => ({ ...prev, pages: merge(prev.pages) }));
  }, [docling, loadedPdfId, selectedPdfId]);

  useEffect(() => {
    fetch('/api/pdfs')
      .then((r) => r.json())
      .then((d) => {
        setPdfs(d.pdfs || []);
        if (d.pdfs?.length) setSelectedPdfId(d.pdfs[0].id);
      });
  }, []);

  useEffect(() => {
    if (!selectedPdfId) return;
    let stale = false;
    setLoadedPdfId('');
    setPage(1);
    setPageCount(1);
    setPageSizes([]);
    setDrag(null);
    setMarkingError(false);
    readPos.current = { page: 1, frac: 0, align: 'top' };
    setPagesMap({});
    setSegments([]);
    setSaved({ pages: {}, segments: [] });
    setSelectedBoxId(null);
    setStatus('Loading PDF info...');
    fetch(`/api/pdfs/${selectedPdfId}/info`)
      .then((r) => r.json())
      .then((d) => {
        if (stale) return;
        setPageCount(d.page_count || 1);
        setPageSizes(d.page_sizes || []);
        setPage(1);
        setPagesMap(d.annotations?.pages || {});
        setSegments(d.annotations?.segments || []);
        setSaved({ pages: d.annotations?.pages || {}, segments: d.annotations?.segments || [], version: d.annotations_version });
        setSelectedBoxId(null);
        setLoadedPdfId(selectedPdfId);
        setStatus(`Loaded ${d.label} (${d.page_count} pages).`);
      });
    return () => {
      stale = true;
    };
  }, [selectedPdfId]);

  const currentBoxes: BBox[] = pagesMap[String(page)] || [];

  const setBoxes = (n: number, updater: (prev: BBox[]) => BBox[]) => {
    setPagesMap((prev) => ({ ...prev, [String(n)]: updater(prev[String(n)] || []) }));
  };
  const setCurrentBoxes = (updater: (prev: BBox[]) => BBox[]) => setBoxes(page, updater);

  const handleDetect = async () => {
    if (!selectedPdfId) return;
    const pdfId = selectedPdfId;
    setDetecting(true);
    setStatus(`Running Docling table detection on page ${page}...`);
    try {
      const res = await fetch(`/api/pdfs/${pdfId}/page/${page}/detect`, { method: 'POST' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (selectedPdfIdRef.current !== pdfId) return;
      // Replaces Docling's boxes on this page but keeps the ones drawn by hand.
      setBoxes(page, (prev) => [...(data.boxes || []), ...prev.filter((b) => b.source !== 'docling')]);
      setStatus(`Docling detected ${(data.boxes || []).length} table(s) on page ${page}.`);
    } catch (e) {
      if (selectedPdfIdRef.current === pdfId) setStatus(`Detection error: ${String(e)}`);
    } finally {
      setDetecting(false);
    }
  };

  const loaded = !!selectedPdfId && loadedPdfId === selectedPdfId;
  const dirty = useMemo(
    () => loaded && (JSON.stringify(pagesMap) !== JSON.stringify(saved.pages) || JSON.stringify(segments) !== JSON.stringify(saved.segments)),
    [loaded, pagesMap, segments, saved]
  );

  const handleSave = async (): Promise<boolean> => {
    // Saving before annotations load would overwrite them with an empty set.
    if (!loaded || saving) return false;
    const pdfId = selectedPdfId;
    const snapshot = { pages: pagesMap, segments };
    setSaving(true);
    try {
      const res = await fetch(`/api/pdfs/${pdfId}/annotations`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ...snapshot, base_version: saved.version }),
      });
      if (res.status === 409) {
        const { detail } = await res.json();
        if (selectedPdfIdRef.current === pdfId) {
          setSaved((prev) => ({ ...prev, version: detail.version }));
          setStatus('Not saved: boxes were changed in another tab. Press Save again to replace them with yours, or reload to see them.');
        }
        return false;
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const { version } = await res.json();
      setPdfs((prev) => prev.map((p) => (p.id === pdfId ? { ...p, has_annotations: true } : p)));
      if (selectedPdfIdRef.current === pdfId) {
        setSaved({ ...snapshot, version });
        setStatus(`Saved ${Object.values(snapshot.pages).flat().length} box(es).`);
      }
      applyBoxes(pdfId, Object.values(snapshot.pages).flat().length);
      return true;
    } catch (e) {
      setStatus(`Not saved: ${String(e)}. Your changes are still here; try again.`);
      return false;
    } finally {
      setSaving(false);
    }
  };

  // Writes the HTML table files and puts reviewed tables into the Markdown. The save itself is already done.
  const applyBoxes = async (pdfId: string, count: number) => {
    try {
      const res = await fetch(`/api/pdfs/${pdfId}/apply-boxes`, { method: 'POST' });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || `HTTP ${res.status}`);
      const d = await res.json();
      if (selectedPdfIdRef.current !== pdfId) return;
      setDocling(d.docling);
      const pages: number[] = d.updated_pages;
      setStatus(`Saved ${count} box(es), ${d.file_count} HTML table(s).${pages.length ? ` Updated page ${pages.length > 8 ? `${pages.slice(0, 8).join(', ')} and ${pages.length - 8} more` : pages.join(', ')}.` : ''}`);
    } catch (e) {
      if (selectedPdfIdRef.current === pdfId) setStatus(`Boxes saved, but the HTML table files were not updated: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const discardChanges = () => {
    setPagesMap(saved.pages);
    setSegments(saved.segments);
    setSelectedBoxId(null);
    setStatus('Went back to the last saved boxes.');
  };

  // Switching PDFs saves pending edits first, and stays put if that fails.
  const selectPdf = async (id: string) => {
    if (dirty && !(await handleSave())) return;
    setSelectedPdfId(id);
  };

  const fitToText = async (boxes: BBox[]) => {
    const pdfId = selectedPdfId;
    try {
      const res = await fetch(`/api/pdfs/${pdfId}/fit`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ boxes }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const fitted: BBox[] = (await res.json()).boxes;
      if (selectedPdfIdRef.current !== pdfId) return;
      const byId = new Map(fitted.map((b) => [b.id, b]));
      const changed = fitted.filter((b, k) => !sameRect(b, boxes[k])).length;
      setPagesMap((prev) =>
        Object.fromEntries(
          Object.entries(prev).map(([n, list]) => [
            n,
            list.map((b) => {
              const f = byId.get(b.id);
              return f ? { ...b, x0: f.x0, y0: f.y0, x1: f.x1, y1: f.y1 } : b;
            }),
          ])
        )
      );
      setStatus(changed ? `Adjusted ${changed} box(es) to fit the text.` : 'No text is cut off, so nothing changed.');
    } catch (e) {
      setStatus(`Could not fit to text: ${String(e)}`);
    }
  };

  const doclingOriginal = (b: BBox) =>
    b.source === 'docling' ? docling?.pages[String(b.page)]?.boxes.find((o) => o.id === b.id) : undefined;

  const handleExtract = async () => {
    if (!(await handleSave())) return;
    const res = await fetch(`/api/pdfs/${selectedPdfId}/extract`, { method: 'POST' });
    const d = await res.json().catch(() => null);
    if (!res.ok) {
      setStatus(`Not exported: ${d?.detail || `HTTP ${res.status}`}`);
      return;
    }
    setStatus(`Exported ${d.approved_count} approved table(s) as ${d.file_count} HTML file(s)${Object.entries(d.database || {}).map(([name, n]) => `, ${n} ${name} row(s)`).join('')} to ${d.output_path}`);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        if (dirty) handleSave();
        return;
      }
      if (e.key === 'Escape') {
        setMarkingError(false);
        setSelectedBoxId(null);
        return;
      }
      if (!selectedBoxId || (e.target as HTMLElement).closest('input, select, textarea')) return;
      
      const dir = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (!dir || e.metaKey || e.ctrlKey) return;
      e.preventDefault();
      const step = e.shiftKey ? 0.01 : 0.001;
      setPagesMap((prev) =>
        Object.fromEntries(
          Object.entries(prev).map(([n, list]) => [
            n,
            list.map((b) => {
              if (b.id !== selectedBoxId) return b;
              const dx = Math.max(-b.x0, Math.min(1 - b.x1, dir[0] * step));
              const dy = Math.max(-b.y0, Math.min(1 - b.y1, dir[1] * step));
              return { ...b, x0: clamp(b.x0 + dx), x1: clamp(b.x1 + dx), y0: clamp(b.y0 + dy), y1: clamp(b.y1 + dy) };
            }),
          ])
        )
      );
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [dirty]);

  const addSegmentFromPage = () => {
    const id = `seg-${Date.now().toString(36)}`;
    const seg: Segment = {
      id,
      name: `Table Segment p.${page}-${Math.min(page + 1, pageCount)}`,
      start_page: page,
      end_page: Math.min(page + 1, pageCount),
    };
    setSegments((prev) => [...prev, seg]);
  };

  const errorBoxes = Object.values(pagesMap).flat().filter((b) => b.source === 'error').sort((a, b) => a.page - b.page || a.y0 - b.y0);
  const updateBox = (b: BBox, patch: Partial<BBox>) => setBoxes(b.page, (prev) => prev.map((x) => (x.id === b.id ? { ...x, ...patch } : x)));

  // Ask for names for the boxes that still have a placeholder, once dragging stops.
  const nameRequest = useMemo(() => {
    if (!loaded) return '';
    const boxes = Object.values(pagesMap).flat().filter((b) => b.source !== 'error');
    if (!boxes.some((b) => isPlaceholder(b.label))) return '';
    return JSON.stringify({ boxes: boxes.map(({ id, page: n, x0, y0, x1, y1, label, group_id, source }) => ({ id, page: n, x0, y0, x1, y1, label, group_id, source })) });
  }, [loaded, pagesMap]);
  useEffect(() => {
    setSuggested({});
    setNameDrafts({});
    newBoxIds.current.clear();
  }, [selectedPdfId]);
  useEffect(() => {
    if (!nameRequest || drag) return;
    let stale = false;
    const t = setTimeout(async () => {
      try {
        const res = await fetch(`/api/pdfs/${selectedPdfId}/table-names`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: nameRequest });
        if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || `HTTP ${res.status}`);
        const names: Record<string, string> = (await res.json()).names;
        if (stale) return;
        setSuggested(names);
        const fresh = Object.fromEntries(Object.entries(names).filter(([id]) => newBoxIds.current.has(id)));
        if (Object.keys(fresh).length) {
          newBoxIds.current.clear();
          renameBoxes(fresh);
        }
      } catch (e) {
        if (!stale) setStatus(`Could not suggest table names: ${e instanceof Error ? e.message : String(e)}`);
      }
    }, 400);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [nameRequest, drag, selectedPdfId]);

  const renameBoxes = (names: Record<string, string>) =>
    setPagesMap((prev) =>
      Object.fromEntries(Object.entries(prev).map(([n, list]) => [n, list.map((b) => (names[b.id]?.trim() ? { ...b, label: names[b.id].trim() } : b))]))
    );

  // Which boxes feed which database table, from the boxes and approvals as they are now, saved or not.
  const databaseRequest = useMemo(() => {
    if (!loaded || !docling?.split_pages) return '';
    const boxes = Object.values(pagesMap).flat().filter((b) => b.source !== 'error');
    return JSON.stringify({ boxes: boxes.map(({ id, page: n, x0, y0, x1, y1, label, group_id, source, approved }) => ({ id, page: n, x0, y0, x1, y1, label, group_id, source, approved })) });
  }, [loaded, docling?.split_pages, pagesMap]);
  useEffect(() => {
    setDatabase(null);
    setDatabaseError('');
  }, [selectedPdfId]);
  useEffect(() => {
    if (!databaseRequest || drag) return;
    let stale = false;
    const t = setTimeout(async () => {
      try {
        const res = await fetch(`/api/pdfs/${selectedPdfId}/database-tables`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: databaseRequest });
        if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || `HTTP ${res.status}`);
        const d: DatabaseTables = await res.json();
        if (stale) return;
        setDatabase(d);
        setDatabaseError('');
      } catch (e) {
        if (!stale) setDatabaseError(`Could not check the database tables: ${e instanceof Error ? e.message : String(e)}`);
      }
    }, 400);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [databaseRequest, drag, selectedPdfId]);

  const addNewBoxes = (boxes: NewBox[]) => {
    const stamp = Date.now().toString(36);
    setPagesMap((prev) => {
      const next = { ...prev };
      boxes.forEach(({ page: n, x0, y0, x1, y1, label }, k) => {
        next[String(n)] = [...(next[String(n)] || []), { id: `p${n}-m${stamp}${k}`, page: n, x0, y0, x1, y1, label, group_id: '', approved: false, source: 'manual' }];
      });
      return next;
    });
    if (boxes.length) goToPage(boxes[0].page);
    setStatus(`Added ${boxes.length} box(es) to review. Approve the ones that are right, then save.`);
  };
  // Pages with a bold heading on the left and its text on the right: one box per heading, named after it.
  const boxSideHeadings = async () => {
    const pdfId = selectedPdfId;
    setStatus(`Looking for left-hand headings from page ${page}...`);
    try {
      const boxes = Object.values(pagesMap).flat();
      const res = await fetch(`/api/pdfs/${pdfId}/side-heading-boxes`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ boxes, from_page: page }) });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || `HTTP ${res.status}`);
      const d: { boxes: NewBox[]; replaces: string[] } = await res.json();
      if (selectedPdfIdRef.current !== pdfId) return;
      if (!d.boxes.length) {
        setStatus(`No pages from ${page} on have bold headings on the left with text on the right.`);
        return;
      }
      const gone = new Set(d.replaces);
      // A box already drawn around exactly this row keeps its approval.
      const approved = (n: NewBox) => boxes.some((b) => b.approved && b.page === n.page && Math.abs(b.y0 - n.y0) < 0.015 && Math.abs(b.y1 - n.y1) < 0.015);
      const stamp = Date.now().toString(36);
      setPagesMap((prev) => {
        const next = Object.fromEntries(Object.entries(prev).map(([n, list]) => [n, list.filter((b) => !gone.has(b.id))]));
        d.boxes.forEach((b, k) => {
          next[String(b.page)] = [...(next[String(b.page)] || []), { id: `p${b.page}-s${stamp}${k}`, page: b.page, x0: b.x0, y0: b.y0, x1: b.x1, y1: b.y1, label: b.label, group_id: '', approved: approved(b), source: 'manual' }];
        });
        return next;
      });
      setSelectedBoxId(null);
      setStatus(`Boxed ${d.boxes.length} heading(s) on ${new Set(d.boxes.map((b) => b.page)).size} page(s), replacing ${gone.size} box(es). Review, then save.`);
    } catch (e) {
      if (selectedPdfIdRef.current === pdfId) setStatus(`Headings were not boxed: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const databaseOf = (id: string) => database?.tables.find((t) => t.boxes.some((b) => b.id === id))?.name;

  // Read the tables from the boxes as drawn now, saved or not, once dragging stops.
  const tableRequest = useMemo(
    () =>
      view !== 'markdown' && htmlMode === 'tables' && loaded
        ? JSON.stringify({ boxes: Object.values(pagesMap).flat().filter((b) => b.source !== 'error').map(({ id, page: n, x0, y0, x1, y1, label, group_id, source }) => ({ id, page: n, x0, y0, x1, y1, label, group_id, source })) })
        : '',
    [view, htmlMode, loaded, pagesMap]
  );
  useEffect(() => {
    setBoxTables(null);
  }, [selectedPdfId]);
  useEffect(() => {
    if (!tableRequest || drag) return;
    let stale = false;
    const t = setTimeout(async () => {
      try {
        const res = await fetch(`/api/pdfs/${selectedPdfId}/tables`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: tableRequest });
        if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || `HTTP ${res.status}`);
        const d: BoxTables = await res.json();
        if (stale) return;
        setBoxTables(d);
        setTablesError('');
      } catch (e) {
        if (!stale) setTablesError(`Tables could not be read: ${e instanceof Error ? e.message : String(e)}`);
      }
    }, 400);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [tableRequest, drag, selectedPdfId]);

  // The saved HTML of every page. Fetched again when an extract or a save changes it.
  const showPages = view !== 'markdown' && htmlMode === 'page' && !!docling?.split_pages;
  useEffect(() => {
    if (!showPages || !selectedPdfId) return;
    let stale = false;
    (async () => {
      try {
        const res = await fetch(`/api/pdfs/${selectedPdfId}/pages.html`, { cache: 'no-cache' });
        if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || `HTTP ${res.status}`);
        const html = await res.text();
        if (!stale) setPagesHtml({ pdfId: selectedPdfId, html, error: '' });
      } catch (e) {
        if (!stale) setPagesHtml({ pdfId: selectedPdfId, html: '', error: e instanceof Error ? e.message : String(e) });
      }
    })();
    return () => {
      stale = true;
    };
  }, [showPages, selectedPdfId, docling]);

  const getRelPoint = (e: React.MouseEvent, n: number): [number, number] => {
    const rect = pageEl('pdf', n)!.getBoundingClientRect();
    return [clamp((e.clientX - rect.left) / rect.width), clamp((e.clientY - rect.top) / rect.height)];
  };

  const onStageMouseDown = (e: React.MouseEvent, n: number) => {
    if (e.button !== 0 || loadedPdfId !== selectedPdfId) return;
    const [x, y] = getRelPoint(e, n);
    setPage(n);
    setSelectedBoxId(null);
    setDrag({ kind: 'draw', page: n, startX: x, startY: y, curX: x, curY: y });
  };

  const onStageMouseMove = (e: React.MouseEvent) => {
    if (!drag) return;
    const [x, y] = getRelPoint(e, drag.page);
    if (drag.kind === 'draw') {
      setDrag({ ...drag, curX: x, curY: y });
    } else if (drag.kind === 'move') {
      const dx = x - drag.startX;
      const dy = y - drag.startY;
      const w = drag.orig.x1 - drag.orig.x0;
      const h = drag.orig.y1 - drag.orig.y0;
      const nx0 = clamp(Math.min(1 - w, Math.max(0, drag.orig.x0 + dx)));
      const ny0 = clamp(Math.min(1 - h, Math.max(0, drag.orig.y0 + dy)));
      setBoxes(drag.page, (boxes) =>
        boxes.map((b) => (b.id === drag.id ? { ...b, x0: nx0, y0: ny0, x1: clamp(nx0 + w), y1: clamp(ny0 + h) } : b))
      );
    } else if (drag.kind === 'resize') {
      setBoxes(drag.page, (boxes) =>
        boxes.map((b) => {
          if (b.id !== drag.id) return b;
          let { x0, y0, x1, y1 } = drag.orig;
          const dx = x - drag.startX;
          const dy = y - drag.startY;
          if (drag.corner.includes('w')) x0 = Math.min(x1 - MIN_SIZE, x0 + dx);
          if (drag.corner.includes('e')) x1 = Math.max(x0 + MIN_SIZE, x1 + dx);
          if (drag.corner.includes('n')) y0 = Math.min(y1 - MIN_SIZE, y0 + dy);
          if (drag.corner.includes('s')) y1 = Math.max(y0 + MIN_SIZE, y1 + dy);
          return { ...b, x0: clamp(x0), y0: clamp(y0), x1: clamp(x1), y1: clamp(y1) };
        })
      );
    }
  };

  const onStageMouseUp = () => {
    if (drag?.kind === 'draw') {
      const x0 = Math.min(drag.startX, drag.curX);
      const y0 = Math.min(drag.startY, drag.curY);
      const x1 = Math.max(drag.startX, drag.curX);
      const y1 = Math.max(drag.startY, drag.curY);
      // A misread heading can be a single short line, so error boxes may be much smaller than tables.
      const minSize = markingError ? 0.006 : 0.02;
      if (x1 - x0 > minSize && y1 - y0 > minSize) {
        const existing = pagesMap[String(drag.page)] || [];
        const newBox: BBox = {
          id: `p${drag.page}-${markingError ? 'e' : 'm'}${Date.now().toString(36)}`,
          page: drag.page,
          x0,
          y0,
          x1,
          y1,
          label: markingError ? `Error ${errorBoxes.length + 1}` : `Manual Table ${existing.filter((b) => b.source !== 'error').length + 1}`,
          group_id: '',
          approved: false,
          source: markingError ? 'error' : 'manual',
          ...(markingError ? { note: '' } : {}),
        };
        if (!markingError) newBoxIds.current.add(newBox.id);
        setBoxes(drag.page, (prev) => [...prev, newBox]);
        setSelectedBoxId(newBox.id);
        setMarkingError(false);
      }
    }
    setDrag(null);
  };

  // Brochures first; the pipeline's own run copies are many and rarely wanted, so they go last.
  const isRunCopy = (p: PdfItem) => p.path.includes('/crawl_dir/runs/');
  const pdfGroups = [
    ...['dental', 'fehb', 'pshb'].map((f) => ({ name: f.toUpperCase(), items: pdfs.filter((p) => p.folder === f && !isRunCopy(p)) })),
    { name: 'Pipeline run copies', items: pdfs.filter(isRunCopy) },
  ].filter((g) => g.items.length > 0);
  const tableBoxes = Object.values(pagesMap).flat().filter((b) => b.source !== 'error');
  const selectedPdf = pdfs.find((p) => p.id === selectedPdfId);
  const pageTables = currentBoxes.filter((b) => b.source !== 'error');
  const totalBoxes = tableBoxes.length;
  const unnamed = tableBoxes.filter((b) => isPlaceholder(b.label)).sort((a, b) => a.page - b.page || a.y0 - b.y0);
  const nameFor = (b: BBox) => nameDrafts[b.id] ?? suggested[b.id] ?? '';
  const totalApproved = Object.values(pagesMap).flat().filter((b) => b.approved).length;

  const startDrag = (e: React.MouseEvent, b: BBox, n: number, corner?: Edge) => {
    if (markingError) return; // let the page start a new error box, even on top of a table
    e.stopPropagation();
    if (e.button !== 0) return;
    setPage(n);
    setSelectedBoxId(b.id);
    const [startX, startY] = getRelPoint(e, n);
    const base = { id: b.id, page: n, startX, startY, orig: { ...b } };
    setDrag(corner ? { kind: 'resize', corner, ...base } : { kind: 'move', ...base });
  };

  const rerunPage = async (n: number) => {
    const pdfId = selectedPdfId;
    setStatus(`Running Docling on page ${n}...`);
    try {
      const res = await fetch(`/api/pdfs/${pdfId}/pages/${n}/docling`, { method: 'POST' });
      if (!res.ok) throw new Error((await res.json().catch(() => null))?.detail || `HTTP ${res.status}`);
      const d: DoclingExtract = await res.json();
      if (selectedPdfIdRef.current !== pdfId) return;
      setDocling(d);
      setStatus(`Page ${n} extracted again.`);
    } catch (e) {
      if (selectedPdfIdRef.current === pdfId) setStatus(`Page ${n} was not extracted: ${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const extracting = docling?.status === 'running';
  const pageCheck = docling?.pages[String(page)]?.check;
  const checkProblems = pageCheck
    ? [
        ...(pageCheck.not_in_pdf.length ? [`Not in the PDF: ${pageCheck.not_in_pdf.join(', ')}`] : []),
        ...(pageCheck.missing.length ? [`Missing: ${pageCheck.missing.join(', ')}`] : []),
        ...(pageCheck.run_together?.length ? [`Lines run together: ${pageCheck.run_together.join(', ')}`] : []),
        ...(pageCheck.misplaced?.length ? [`Out of order: ${pageCheck.misplaced.join(', ')}`] : []),
      ]
    : [];
  const needsSplit = (docling?.status === 'done' || docling?.status === 'outdated') && docling.split_pages < docling.done_pages;
  const canExtract = !!docling && (needsSplit || docling.status === 'none' || docling.status === 'partial' || docling.status === 'error');

  return (
    <div className="app">
      <header>
        <div>
          <h1>Docling Table BBox Reviewer</h1>
          <select className="pdf-select" aria-label="Choose a PDF" value={selectedPdfId} onChange={(e) => selectPdf(e.target.value)}>
            {pdfGroups.map((g) => (
              <optgroup key={g.name} label={`${g.name} (${g.items.length})`}>
                {g.items.map((p) => (
                  <option key={p.id} value={p.id}>{p.label.replace(/\.pdf$/i, '')}{p.has_annotations ? ' ✓' : ''}</option>
                ))}
              </optgroup>
            ))}
          </select>
        </div>
        <div className="row">
          <span className="status-msg" title={status}>{status}</span>
          <button className="btn" onClick={() => setShowPanel((s) => !s)}>{showPanel ? 'Hide panel' : 'Show panel'}</button>
          <button className="btn" onClick={discardChanges} disabled={!dirty || saving}>Discard changes</button>
          <button className={`btn ${dirty ? 'btn-primary' : ''}`} onClick={handleSave} disabled={!dirty || saving}><Save size={13} /> {saving ? 'Saving...' : dirty ? 'Save changes' : 'Saved'}</button>
          <button className="btn btn-ok" onClick={handleExtract} disabled={totalApproved === 0}>
            <Download size={13} /> Extract Approved ({totalApproved})
          </button>
        </div>
      </header>

      <div className={`layout ${showPanel ? '' : 'no-panel'}`}>
        <section className="left-pane">
          <div className="toolbar">
            <button className="btn" disabled={page <= 1} onClick={() => goToPage(page - 1)}>
              <ChevronLeft size={14} /> Prev
            </button>
            <span className="mono">Page</span>
            <input
              type="number"
              min={1}
              max={pageCount}
              value={page}
              onChange={(e) => goToPage(Number(e.target.value))}
              style={{ width: 64 }}
            />
            <span className="mono">/ {pageCount}</span>
            <button className="btn" disabled={page >= pageCount} onClick={() => goToPage(page + 1)}>
              Next <ChevronRight size={14} />
            </button>
            <button className="btn btn-primary" onClick={handleDetect} disabled={detecting || !selectedPdfId || loadedPdfId !== selectedPdfId}>
              <ScanSearch size={14} /> {detecting ? 'Detecting...' : 'Detect page'}
            </button>
            <button
              className={`btn ${markingError ? 'btn-error' : ''}`}
              aria-pressed={markingError}
              disabled={!loaded}
              onClick={() => setMarkingError((m) => !m)}
            >
              <Flag size={14} /> {markingError ? 'Drag over the error' : 'Mark error'}
            </button>
            {zoomControls('pdf')}
          </div>

          <div className="viewer-scroll" {...paneProps('pdf')} onMouseMove={onStageMouseMove} onMouseUp={onStageMouseUp} onMouseLeave={onStageMouseUp}>
            {pageSizes.map(([w, h], idx) => {
              const n = idx + 1;
              return (
                <div
                  key={`${selectedPdfId}-${n}`}
                  data-page={n}
                  className={`page-stage ${markingError ? 'marking' : ''}`}
                  style={{ width: `${zoom.pdf * 100}%`, aspectRatio: `${w} / ${h}` }}
                  onMouseDown={(e) => onStageMouseDown(e, n)}
                >
                  <img loading="lazy" src={`/api/pdfs/${selectedPdfId}/page/${n}/image?scale=${zoom.pdf > 1.5 ? 3 : 1.6}`} alt={`Page ${n}`} />

                  {(pagesMap[String(n)] || []).map((b) => (
                    <div
                      key={b.id}
                      className={`bbox ${b.source} ${selectedBoxId === b.id ? 'selected' : ''} ${b.approved ? 'approved' : ''}`}
                      style={{
                        left: `${b.x0 * 100}%`,
                        top: `${b.y0 * 100}%`,
                        width: `${(b.x1 - b.x0) * 100}%`,
                        height: `${(b.y1 - b.y0) * 100}%`,
                      }}
                      onMouseDown={(e) => startDrag(e, b, n)}
                    >
                      <div className="bbox-tag">
                        {b.approved ? '✓ ' : ''}{b.label.replace(/^Qualifying Life Event: /, 'QLE: ')}{b.note ? `: ${b.note}` : ''}{b.group_id ? ` · ${segments.find((s) => s.id === b.group_id)?.name ?? b.group_id}` : ''}
                      </div>
                      {EDGES.map((corner) => (
                        <div key={corner} className={`handle ${corner} ${corner.length === 1 ? 'edge' : 'corner'}`} onMouseDown={(e) => startDrag(e, b, n, corner)} />
                      ))}
                    </div>
                  ))}

                  {drag?.kind === 'draw' && drag.page === n && (
                    <div
                      className={`bbox ${markingError ? 'error' : 'manual'} selected`}
                      style={{
                        left: `${Math.min(drag.startX, drag.curX) * 100}%`,
                        top: `${Math.min(drag.startY, drag.curY) * 100}%`,
                        width: `${Math.abs(drag.curX - drag.startX) * 100}%`,
                        height: `${Math.abs(drag.curY - drag.startY) * 100}%`,
                      }}
                    />
                  )}
                </div>
              );
            })}
          </div>
          {dirty && (
            <div className="save-bar" role="status" style={{ pointerEvents: drag ? 'none' : undefined }}>
              <span>{status.startsWith('Not saved') ? status : 'Unsaved changes'}</span>
              <button className="btn" onClick={discardChanges} disabled={saving}>Discard</button>
              <button className="btn btn-primary" onClick={handleSave} disabled={saving}>
                <Save size={14} /> {saving ? 'Saving...' : 'Save'}
              </button>
            </div>
          )}
        </section>

        <section className="left-pane">
          <div className="toolbar">
            <div className="view-switch pane-title" role="group" aria-label="Right pane">
              {([['both', 'Both'], ['markdown', 'Markdown'], ['tables', 'HTML']] as const).map(([v, name]) => (
                <button key={v} className={`btn ${view === v ? 'btn-primary' : ''}`} aria-pressed={view === v} onClick={() => setView(v)}>{name}</button>
              ))}
            </div>
            {(canExtract || extracting) && (
              <button className="btn btn-primary" disabled={extracting} onClick={() => loadDocling(selectedPdfId, 'POST')}>
                <ScanSearch size={14} />
                {extracting ? `Extracting page ${docling!.progress} / ${pageCount}` : needsSplit ? 'Split into pages' : docling!.done_pages > 0 ? 'Resume Docling extract' : 'Run Docling extract'}
              </button>
            )}
            {selectedPdfId && (
              <a className="btn" href={`/api/pdfs/${selectedPdfId}/docling-md`} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }}>
                Docling .md ↗
              </a>
            )}
            {view !== 'tables' && zoomControls('md')}
          </div>
          {docling?.error && <div className="pane-error">{docling.error}</div>}
          <div className="md-scroll" {...paneProps('md')} style={{ fontSize: `${13 * zoom.md}px`, display: view === 'tables' ? 'none' : undefined }}>
            {docling && docling.done_pages === 0 && (
              <p className="md-note">
                {extracting ? 'Docling is starting. Pages appear here as they finish.' : 'This PDF has not been through Docling here yet. Run the extract to see its Markdown and table boxes.'}
              </p>
            )}
            {docling && docling.done_pages > 0 && pageSizes.map((_, idx) => {
              const p = docling.pages[String(idx + 1)];
              return (
                <article key={`${selectedPdfId}-${idx}`} data-page={idx + 1} className="md-page">
                  <div className="md-page-no">
                    <span>Page {idx + 1}</span>
                    {p?.split && (
                      <>
                        <a href={`/api/pdfs/${selectedPdfId}/pages/${idx + 1}/page.pdf`} target="_blank" rel="noreferrer">Page PDF</a>
                        <a href={`/api/pdfs/${selectedPdfId}/pages/${idx + 1}/page.md`} target="_blank" rel="noreferrer">Page .md</a>
                      </>
                    )}
                    <button disabled={extracting} onClick={() => rerunPage(idx + 1)}>{p?.split ? 'Extract again' : 'Extract this page'}</button>
                  </div>
                  {!p ? <p className="md-note">{extracting ? 'Waiting for Docling to reach this page' : 'Not extracted yet'}</p> : p.markdown.trim() ? <Markdown source={p.markdown} /> : <p className="md-note">Docling found no text on this page</p>}
                </article>
              );
            })}
          </div>
          {view !== 'markdown' && (
            <div className="table-pane">
              <div className="toolbar">
                <strong className="pane-title">HTML, page {page}</strong>
                <div className="view-switch" role="group" aria-label="HTML shown">
                  <button className={`btn ${htmlMode === 'page' ? 'btn-primary' : ''}`} aria-pressed={htmlMode === 'page'} onClick={() => setHtmlMode('page')}>Pages</button>
                  <button className={`btn ${htmlMode === 'tables' ? 'btn-primary' : ''}`} aria-pressed={htmlMode === 'tables'} onClick={() => setHtmlMode('tables')}>Boxed tables</button>
                </div>
                {htmlMode === 'page' && pageCheck && (
                  checkProblems.length === 0 ? (
                    <span className="check-ok">✓ Text matches the PDF</span>
                  ) : (
                    <span className="check-bad" title={checkProblems.join('\n')}>{checkProblems.join('; ')}</span>
                  )
                )}
                {htmlMode === 'page' && docling?.pages[String(page)]?.split && (
                  <a className="btn" href={`/api/pdfs/${selectedPdfId}/pages/${page}/page.html`} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }} title="Opens the saved file">Open file ↗</a>
                )}
                {htmlMode === 'tables' && (boxTables?.pages[page]?.files ?? []).map((f) => (
                  <a key={f.url} className="btn" href={f.url} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }} title="Opens the saved file">{f.label} ↗</a>
                ))}
                {zoomControls('html')}
              </div>
              {htmlMode === 'tables' && tablesError && <div className="pane-error">{tablesError}</div>}
              {htmlMode === 'page' ? (
                pagesHtml?.html && pagesHtml.pdfId === selectedPdfId ? (
                  <PagesFrame
                    key={selectedPdfId}
                    html={pagesHtml.html}
                    zoom={zoom.html}
                    title="HTML version of every page"
                    frameRef={frameRef}
                    onReady={watchFrame}
                    onChange={() => scrollPaneTo('html', readPos.current)}
                  />
                ) : (
                  <p className="table-empty">{pagesHtml?.pdfId === selectedPdfId && pagesHtml.error ? pagesHtml.error : showPages || !docling ? 'Loading...' : 'This PDF has not been split into pages yet.'}</p>
                )
              ) : boxTables?.pages[page] ? (
                <TableFrame html={boxTables.pages[page].html} zoom={zoom.html} title={`Extracted tables on page ${page}`} />
              ) : (
                <p className="table-empty">{boxTables ? 'No table boxes on this page.' : tablesError ? '' : 'Reading the tables in your boxes...'}</p>
              )}
            </div>
          )}
        </section>

        <aside className="right-pane">
          <div className="panel-scroll">
            {!!docling?.split_pages && (
              <DatabaseCard
                data={database}
                error={databaseError}
                pdfId={selectedPdfId}
                dirty={dirty}
                onGo={(n, id) => { goToPage(n); setSelectedBoxId(id ?? null); }}
                onAdd={addNewBoxes}
              />
            )}

            {selectedPdfId && <QuestionsCard pdfId={selectedPdfId} page={page} />}

            <div className="card">
              <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
                <h3 style={{ margin: 0 }}><Layers size={12} /> Multi-Page Table Segments</h3>
                <button className="btn" onClick={addSegmentFromPage}><Plus size={12} /> New Segment</button>
              </div>
              {segments.length === 0 && <div className="sub">Group consecutive pages that belong to one multi-page table.</div>}
              {segments.map((seg) => (
                <div key={seg.id} className="box-item">
                  <div className="row">
                    <input
                      type="text"
                      value={seg.name}
                      style={{ flex: 1 }}
                      onChange={(e) =>
                        setSegments((prev) => prev.map((s) => (s.id === seg.id ? { ...s, name: e.target.value } : s)))
                      }
                    />
                    <button
                      className="btn btn-danger"
                      onClick={() => setSegments((prev) => prev.filter((s) => s.id !== seg.id))}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                  <div className="row">
                    <span className="mono">Pages:</span>
                    <input
                      type="number"
                      min={1}
                      max={pageCount}
                      value={seg.start_page}
                      style={{ width: 60 }}
                      onChange={(e) =>
                        setSegments((prev) =>
                          prev.map((s) => (s.id === seg.id ? { ...s, start_page: Number(e.target.value) || 1 } : s))
                        )
                      }
                    />
                    <span className="mono">to</span>
                    <input
                      type="number"
                      min={1}
                      max={pageCount}
                      value={seg.end_page}
                      style={{ width: 60 }}
                      onChange={(e) =>
                        setSegments((prev) =>
                          prev.map((s) => (s.id === seg.id ? { ...s, end_page: Number(e.target.value) || 1 } : s))
                        )
                      }
                    />
                    <button className="btn" onClick={() => goToPage(seg.start_page)}>Go</button>
                  </div>
                </div>
              ))}
            </div>

            {unnamed.length > 0 && (
              <div className="card">
                <h3>Tables to name ({unnamed.length})</h3>
                <div className="sub" style={{ marginBottom: 8 }}>These still have placeholder names. Edit a suggestion if needed, then use it.</div>
                <button className="btn btn-primary" disabled={unnamed.some((b) => !nameFor(b).trim())} onClick={() => renameBoxes(Object.fromEntries(unnamed.map((b) => [b.id, nameFor(b)])))}>
                  <Check size={12} /> Use all {unnamed.length} names
                </button>
                <div className="name-list">
                  {unnamed.map((b) => (
                    <div key={b.id} className={`box-item ${selectedBoxId === b.id ? 'selected' : ''}`}>
                      <div className="row">
                        <span className="mono" style={{ flex: 1 }}>{b.label || 'No name'}, page {b.page}</span>
                        <button className="btn" onClick={() => { goToPage(b.page); setSelectedBoxId(b.id); }}>Go</button>
                        <button className="btn btn-ok" disabled={!nameFor(b).trim()} onClick={() => renameBoxes({ [b.id]: nameFor(b) })}>Use</button>
                      </div>
                      <textarea
                        rows={2}
                        aria-label={`Name for ${b.label}, page ${b.page}`}
                        placeholder="Reading the table..."
                        value={nameFor(b)}
                        onChange={(e) => setNameDrafts((prev) => ({ ...prev, [b.id]: e.target.value }))}
                      />
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="card">
              <h3>Errors ({errorBoxes.length})</h3>
              {errorBoxes.length === 0 && <div className="sub">Click "Mark error" above the PDF, drag over the problem, then describe it here.</div>}
              {errorBoxes.map((b) => (
                <div key={b.id} className={`box-item error-item ${selectedBoxId === b.id ? 'selected' : ''}`}>
                  <div className="row">
                    <strong style={{ flex: 1, fontSize: 12 }}>{b.label} · page {b.page}</strong>
                    <button className="btn" onClick={() => { goToPage(b.page); setSelectedBoxId(b.id); }}>Go</button>
                    <button className="btn btn-danger" aria-label={`Delete ${b.label}`} onClick={() => setBoxes(b.page, (prev) => prev.filter((x) => x.id !== b.id))}>
                      <Trash2 size={12} />
                    </button>
                  </div>
                  <textarea
                    rows={2}
                    placeholder="What is wrong? e.g. heading not next to its text"
                    aria-label={`Note for ${b.label}`}
                    autoFocus={selectedBoxId === b.id && !b.note}
                    value={b.note || ''}
                    onFocus={() => setSelectedBoxId(b.id)}
                    onChange={(e) => updateBox(b, { note: e.target.value })}
                  />
                </div>
              ))}
            </div>

            <div className="card">
              <h3>Page {page} Table Boxes ({pageTables.length})</h3>
              {totalBoxes > 0 && (
                <div className="row" style={{ marginBottom: 8 }}>
                  <button className="btn" onClick={() => fitToText(tableBoxes)}>Fit all {totalBoxes} boxes to text</button>
                </div>
              )}
              {!!docling?.split_pages && (
                <div className="row" style={{ marginBottom: 8, flexWrap: 'wrap' }}>
                  <button className="btn" onClick={boxSideHeadings} disabled={!loaded} title="Makes one box for each bold heading on the left with its text on the right, named after the heading">Box left-hand headings, page {page} on</button>
                  {pageTables.some((b) => !b.approved) && (
                    <button className="btn btn-ok" onClick={() => setCurrentBoxes((prev) => prev.map((b) => (b.source === 'error' ? b : { ...b, approved: true })))}><Check size={12} /> Approve all on page {page}</button>
                  )}
                </div>
              )}
              {pageTables.length > 0 && (
                <div className="sub" style={{ marginBottom: 8 }}>Drag a box to move it, or its edges and corners to resize. Arrow keys nudge the selected box; hold Shift for bigger steps.</div>
              )}
              {pageTables.length === 0 && (
                <div className="sub">No boxes on page {page}. Run the Docling extract, detect this page, or draw on the PDF.</div>
              )}
              {pageTables.map((b) => (
                <div
                  key={b.id}
                  className={`box-item ${selectedBoxId === b.id ? 'selected' : ''}`}
                  onClick={() => setSelectedBoxId(b.id)}
                >
                  {database && (
                    databaseOf(b.id)
                      ? <div className="db-chip">Goes into <strong>{databaseOf(b.id)}</strong></div>
                      : <div className="sub">HTML only, not in the database</div>
                  )}
                  <label className="field-label" htmlFor={`name-${b.id}`}>Table name</label>
                  <div className="row">
                    <input
                      id={`name-${b.id}`}
                      type="text"
                      value={b.label}
                      title={b.label}
                      style={{ flex: 1, minWidth: 0 }}
                      onChange={(e) =>
                        setCurrentBoxes((prev) => prev.map((x) => (x.id === b.id ? { ...x, label: e.target.value } : x)))
                      }
                    />
                    <button
                      className={`btn ${b.approved ? 'btn-ok' : ''}`}
                      onClick={() =>
                        setCurrentBoxes((prev) => prev.map((x) => (x.id === b.id ? { ...x, approved: !x.approved } : x)))
                      }
                    >
                      <Check size={12} /> {b.approved ? 'Approved' : 'Approve'}
                    </button>
                    <button
                      className="btn btn-danger"
                      onClick={() => setCurrentBoxes((prev) => prev.filter((x) => x.id !== b.id))}
                    >
                      <Trash2 size={12} />
                    </button>
                  </div>
                  {isPlaceholder(b.label) && suggested[b.id] && (
                    <div className="row suggestion">
                      <span style={{ flex: 1 }}>Suggested: <strong>{suggested[b.id]}</strong></span>
                      <button className="btn btn-ok" onClick={() => renameBoxes({ [b.id]: suggested[b.id] })}>Use</button>
                    </div>
                  )}
                  <div className="row">
                    <button className="btn" onClick={() => fitToText([b])}>Fit to text</button>
                    {doclingOriginal(b) && !sameRect(b, doclingOriginal(b)!) && (
                      <button
                        className="btn"
                        onClick={() => {
                          const { x0, y0, x1, y1 } = doclingOriginal(b)!;
                          setCurrentBoxes((prev) => prev.map((x) => (x.id === b.id ? { ...x, x0, y0, x1, y1 } : x)));
                        }}
                      >
                        Reset to Docling
                      </button>
                    )}
                  </div>
                  <div className="row">
                    <span className="mono">Segment:</span>
                    <select
                      style={{ flex: 1 }}
                      value={b.group_id}
                      onChange={(e) =>
                        setCurrentBoxes((prev) => prev.map((x) => (x.id === b.id ? { ...x, group_id: e.target.value } : x)))
                      }
                    >
                      <option value="">None (single-page table)</option>
                      {segments.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name} (p.{s.start_page}-{s.end_page})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="mono">
                    [{b.source}] x0={b.x0} y0={b.y0} x1={b.x1} y1={b.y1}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
