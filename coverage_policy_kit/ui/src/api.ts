import type { Bbox, BoxStatus, BoxesPayload, DocumentSummary, HealthInfo, PagePayload } from "./types";

async function jsonFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data as T;
}

export function fetchHealth(): Promise<HealthInfo> {
  return jsonFetch<HealthInfo>("/api/health");
}

export async function fetchDocuments(): Promise<DocumentSummary[]> {
  const data = await jsonFetch<{ documents: DocumentSummary[] }>("/api/documents");
  return data.documents;
}

export function fetchPage(docId: string, page: number): Promise<PagePayload> {
  return jsonFetch<PagePayload>(`/api/documents/${encodeURIComponent(docId)}/page/${page}`);
}

export function pageImageUrl(docId: string, page: number, dpi = 180): string {
  return `/api/documents/${encodeURIComponent(docId)}/page/${page}/image.png?dpi=${dpi}`;
}

export function cropImageUrl(
  docId: string,
  page: number,
  bbox: [number, number, number, number],
  dpi = 300
): string {
  return `/api/documents/${encodeURIComponent(docId)}/page/${page}/crop.png?bbox=${bbox.join(",")}&dpi=${dpi}`;
}

export function triggerCompileOcr(
  docId: string,
  force = false
): Promise<{ result: Record<string, unknown> }> {
  return jsonFetch(`/api/documents/${encodeURIComponent(docId)}/compile-ocr`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ force }),
  });
}

export function applyPageReview(
  docId: string,
  page: number,
  action: "approve" | "unapprove"
): Promise<{ document_id: string; page: number; approved_pages: number[] }> {
  return jsonFetch(`/api/documents/${encodeURIComponent(docId)}/page/${page}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ action }),
  });
}

export function fetchBoxes(docId: string, page: number): Promise<BoxesPayload> {
  return jsonFetch(`/api/documents/${encodeURIComponent(docId)}/page/${page}/boxes`);
}

function postBoxes(docId: string, page: number, body: Record<string, unknown>): Promise<BoxesPayload> {
  return jsonFetch(`/api/documents/${encodeURIComponent(docId)}/page/${page}/boxes`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export const setBoxStatus = (docId: string, page: number, boxId: string, status: BoxStatus) =>
  postBoxes(docId, page, { box_id: boxId, status });

export const setCustomBox = (docId: string, page: number, custom: Bbox | null) =>
  postBoxes(docId, page, { custom });

export const retryDocling = (docId: string, page: number) => postBoxes(docId, page, { retry_docling: true });

export function submitTableHtml(
  docId: string,
  page: number,
  body: { bbox: Bbox; prompt: string; schema: string; model: string; include_image: boolean }
): Promise<{ html: string; prompt_sent: string }> {
  return jsonFetch(`/api/documents/${encodeURIComponent(docId)}/page/${page}/table-html`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
