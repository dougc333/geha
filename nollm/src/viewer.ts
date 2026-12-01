import DOMPurify from "dompurify";
import { marked } from "marked";
import * as pdfjs from "pdfjs-dist";
import pdfWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import type { HostMessage, ReviewConfig, ViewerMessage, ViewerMode } from "./types";
import "./viewer.css";

pdfjs.GlobalWorkerOptions.workerSrc = pdfWorker;

const root = document.getElementById("viewer")!;
const params = new URLSearchParams(window.location.search);
const mode: ViewerMode = params.get("mode") === "markdown" ? "markdown" : "pdf";
let zoom = 1;
let currentPage = 1;
let suppressUntil = 0;
let config: ReviewConfig;
const renderedPdfPages = new Map<number, number>();

const post = (message: ViewerMessage) => window.parent.postMessage(message, window.location.origin);

function pageElements(): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>("[data-page]"));
}

function findCurrentPage(): number {
  const anchor = root.scrollTop + Math.min(180, root.clientHeight * 0.28);
  let selected = 1;
  let distance = Number.POSITIVE_INFINITY;
  for (const element of pageElements()) {
    const delta = Math.abs(element.offsetTop - anchor);
    if (delta < distance) {
      distance = delta;
      selected = Number(element.dataset.page);
    }
  }
  return selected;
}

function emitPageFromScroll() {
  const next = findCurrentPage();
  if (next === currentPage) return;
  currentPage = next;
  if (performance.now() >= suppressUntil) post({ type: "page-change", mode, page: next });
}

let scrollTimer = 0;
root.addEventListener("scroll", () => {
  window.clearTimeout(scrollTimer);
  scrollTimer = window.setTimeout(emitPageFromScroll, 70);
});

function setPage(page: number) {
  const bounded = Math.min(config.pageCount, Math.max(1, page));
  currentPage = bounded;
  suppressUntil = performance.now() + 450;
  root.querySelector<HTMLElement>(`[data-page="${bounded}"]`)?.scrollIntoView({ block: "start" });
}

async function renderMarkdown() {
  root.className = "viewer-root markdown-viewer";
  root.innerHTML = "";
  const responses = await Promise.all(
    Array.from({ length: config.pageCount }, (_, index) =>
      fetch(`/api/pages/${index + 1}/markdown`).then(async (response) => {
        if (!response.ok) throw new Error(`Page ${index + 1}: ${await response.text()}`);
        return response.text();
      }),
    ),
  );
  responses.forEach((markdown, index) => {
    const page = index + 1;
    const article = document.createElement("article");
    article.className = "markdown-page";
    article.dataset.page = String(page);
    article.style.setProperty("--content-zoom", String(zoom));
    article.innerHTML = `
      <div class="page-label">Extracted page ${page}</div>
      <div class="markdown-content">${DOMPurify.sanitize(marked.parse(markdown, { async: false }) as string)}</div>
    `;
    root.appendChild(article);
  });
}

async function renderPdfPage(pdf: pdfjs.PDFDocumentProxy, pageNumber: number, force = false) {
  if (!force && renderedPdfPages.get(pageNumber) === zoom) return;
  const shell = root.querySelector<HTMLElement>(`[data-page="${pageNumber}"]`)!;
  const canvas = shell.querySelector<HTMLCanvasElement>("canvas")!;
  const page = await pdf.getPage(pageNumber);
  const viewport = page.getViewport({ scale: 1.25 * zoom });
  const pixelRatio = Math.min(window.devicePixelRatio || 1, 2);
  canvas.width = Math.floor(viewport.width * pixelRatio);
  canvas.height = Math.floor(viewport.height * pixelRatio);
  canvas.style.width = `${viewport.width}px`;
  canvas.style.height = `${viewport.height}px`;
  shell.style.width = `${viewport.width}px`;
  shell.style.minHeight = `${viewport.height}px`;
  const context = canvas.getContext("2d", { alpha: false });
  if (!context) throw new Error("Canvas rendering is unavailable");
  await page.render({
    canvas,
    canvasContext: context,
    viewport,
    transform: pixelRatio === 1 ? undefined : [pixelRatio, 0, 0, pixelRatio, 0, 0],
  }).promise;
  renderedPdfPages.set(pageNumber, zoom);
}

async function renderPdf() {
  root.className = "viewer-root pdf-viewer";
  root.innerHTML = "";
  const pdf = await pdfjs.getDocument("/api/source.pdf").promise;
  const first = await pdf.getPage(1);
  const initialViewport = first.getViewport({ scale: 1.25 * zoom });
  for (let page = 1; page <= pdf.numPages; page += 1) {
    const shell = document.createElement("section");
    shell.className = "pdf-page";
    shell.dataset.page = String(page);
    shell.style.width = `${initialViewport.width}px`;
    shell.style.minHeight = `${initialViewport.height}px`;
    shell.innerHTML = `<div class="page-label">PDF page ${page}</div><canvas aria-label="PDF page ${page}"></canvas>`;
    root.appendChild(shell);
  }
  const observer = new IntersectionObserver(
    (entries) => {
      entries.filter((entry) => entry.isIntersecting).forEach((entry) => {
        void renderPdfPage(pdf, Number((entry.target as HTMLElement).dataset.page));
      });
    },
    { root, rootMargin: "1200px 0px" },
  );
  pageElements().forEach((element) => observer.observe(element));

  window.addEventListener("message", (event: MessageEvent<HostMessage>) => {
    if (event.origin !== window.location.origin || event.data.type !== "set-zoom") return;
    zoom = event.data.zoom;
    renderedPdfPages.clear();
    const visible = findCurrentPage();
    void Promise.all(
      [visible - 1, visible, visible + 1]
        .filter((page) => page >= 1 && page <= pdf.numPages)
        .map((page) => renderPdfPage(pdf, page, true)),
    ).then(() => setPage(visible));
  });
}

window.addEventListener("message", (event: MessageEvent<HostMessage>) => {
  if (event.origin !== window.location.origin || !event.data) return;
  if (event.data.type === "set-page") setPage(event.data.page);
  if (event.data.type === "set-zoom" && mode === "markdown") {
    zoom = event.data.zoom;
    pageElements().forEach((element) => element.style.setProperty("--content-zoom", String(zoom)));
    setPage(currentPage);
  }
});

async function start() {
  try {
    const response = await fetch("/api/config");
    if (!response.ok) throw new Error(await response.text());
    config = (await response.json()) as ReviewConfig;
    if (mode === "pdf") await renderPdf();
    else await renderMarkdown();
    post({ type: "viewer-ready", mode });
  } catch (reason) {
    const message = reason instanceof Error ? reason.message : String(reason);
    root.innerHTML = `<div class="viewer-failure"><strong>Viewer failed</strong><span>${DOMPurify.sanitize(message)}</span></div>`;
    post({ type: "viewer-error", mode, message });
  }
}

void start();
