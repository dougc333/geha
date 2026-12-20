import React from "react";
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut, RotateCcw, Layers } from "lucide-react";
import { pageImageUrl } from "../api";
import type { Bbox, BoxesPayload, CalculatedTable, PagePayload } from "../types";
import { BOX_COLORS } from "../types";

interface Props {
  payload: PagePayload | null;
  page: number;
  zoom: number;
  selectedTableId: string | null;
  showSpecBbox: boolean;
  showZoomCropBbox: boolean;
  showLlmBbox: boolean;
  boxes: BoxesPayload | null;
  drawing: boolean;
  onDrawn: (bbox: Bbox) => void;
  onPageChange: (p: number) => void;
  onZoomChange: (z: number) => void;
  onSelectTable: (tableId: string) => void;
  onToggleSpecBbox: () => void;
  onToggleZoomCropBbox: () => void;
  onToggleLlmBbox: () => void;
}

export const PdfViewerPane: React.FC<Props> = ({
  payload,
  page,
  zoom,
  selectedTableId,
  showSpecBbox,
  showZoomCropBbox,
  showLlmBbox,
  boxes,
  drawing,
  onDrawn,
  onPageChange,
  onZoomChange,
  onSelectTable,
  onToggleSpecBbox,
  onToggleZoomCropBbox,
  onToggleLlmBbox,
}) => {
  const pageCount = payload?.page_count ?? 1;
  const ocrSet = new Set(payload?.ocr_pages ?? []);
  const tables: CalculatedTable[] = payload?.pre_llm_spec.calculated_tables ?? [];
  const llmTables = payload?.llm_response?.pass2_zoomed_table_crops ?? [];

  const [drag, setDrag] = React.useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const toCanvas = (e: React.PointerEvent<SVGElement>) => {
    const r = e.currentTarget.ownerSVGElement!.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1000, Math.round(((e.clientX - r.left) / r.width) * 1000))),
      y: Math.max(0, Math.min(1000, Math.round(((e.clientY - r.top) / r.height) * 1000))),
    };
  };

  const zoomOut = () => onZoomChange(Math.max(50, zoom - 25));
  const zoomIn = () => onZoomChange(Math.min(300, zoom + 25));

  return (
    <section className="pane left-pane">
      <div className="pane-toolbar">
        <div className="toolbar-group">
          <button
            className="btn"
            disabled={!payload || page <= 1}
            onClick={() => onPageChange(page - 1)}
            title="Previous PDF page"
          >
            <ChevronLeft size={16} /> Prev
          </button>
          <span className="page-indicator">
            Page <strong>{page}</strong> / {pageCount}
          </span>
          <button
            className="btn"
            disabled={!payload || page >= pageCount}
            onClick={() => onPageChange(page + 1)}
            title="Next PDF page"
          >
            Next <ChevronRight size={16} />
          </button>
        </div>

        <div className="toolbar-group">
          <button className="btn icon-btn" onClick={zoomOut} disabled={zoom <= 50} title="Zoom out (-)">
            <ZoomOut size={15} />
          </button>
          <span className="zoom-readout">{zoom}%</span>
          <button className="btn icon-btn" onClick={zoomIn} disabled={zoom >= 300} title="Zoom in (+)">
            <ZoomIn size={15} />
          </button>
          <button className="btn icon-btn" onClick={() => onZoomChange(100)} title="Reset zoom to 100%">
            <RotateCcw size={14} />
          </button>
        </div>
      </div>

      {/* Page pills strip + BBox layer toggles */}
      <div className="sub-toolbar">
        <div className="page-pills">
          {Array.from({ length: Math.min(pageCount, 30) }, (_, idx) => idx + 1).map((p) => {
            const isOcr = ocrSet.has(p);
            const hv = payload?.harness?.pages?.[String(p)];
            const hClass = hv ? `h-${hv === "no_tables" ? "approve" : hv}` : "";
            return (
              <button
                key={p}
                className={`page-pill ${p === page ? "active" : ""} ${isOcr ? "ocr" : ""} ${hClass}`}
                onClick={() => onPageChange(p)}
                title={`${isOcr ? `Page ${p} (OCR / LLM 7-page track)` : `Page ${p} ($0 native)`}${hv ? ` · harness: ${hv}` : ""}`}
              >
                {p}
                {isOcr && <span className="ocr-dot" />}
              </button>
            );
          })}
          {pageCount > 30 && <span className="muted-tiny">… +{pageCount - 30} pages (use Prev/Next)</span>}
        </div>

        <div className="bbox-toggles">
          <Layers size={13} className="muted-icon" />
          <label className="chk blue">
            <input type="checkbox" checked={showSpecBbox} onChange={onToggleSpecBbox} />
            Spec/Py BBox
          </label>
          <label className="chk amber">
            <input type="checkbox" checked={showZoomCropBbox} onChange={onToggleZoomCropBbox} />
            300-DPI Crop
          </label>
          {payload?.llm_response && (
            <label className="chk green">
              <input type="checkbox" checked={showLlmBbox} onChange={onToggleLlmBbox} />
              LLM BBox
            </label>
          )}
        </div>
      </div>

      {/* Scrollable Zoomed PDF Canvas + 1:1 SVG BBox Overlay */}
      <div className="pdf-scroll-area">
        {!payload ? (
          <div className="empty-state">Loading PDF page…</div>
        ) : (
          <div className="pdf-canvas-wrap" style={{ width: `${zoom}%` }}>
            <img
              src={pageImageUrl(payload.document_id, payload.page, 180)}
              alt={`${payload.source_name} page ${payload.page}`}
              className="pdf-img"
              draggable={false}
            />
            <svg
              className="bbox-svg"
              viewBox="0 0 1000 1000"
              preserveAspectRatio="none"
            >
              {/* Pre-LLM Spec / Python table_bbox + padded zoom_crop_bbox */}
              {tables.map((t) => {
                const isSelected = t.table_id === selectedTableId;
                const [x1, y1, x2, y2] = t.table_bbox;
                const [zx1, zy1, zx2, zy2] = t.zoom_crop_bbox;
                return (
                  <g
                    key={t.table_id}
                    className="bbox-group"
                    onClick={() => onSelectTable(t.table_id)}
                  >
                    {showZoomCropBbox && (
                      <rect
                        x={zx1}
                        y={zy1}
                        width={zx2 - zx1}
                        height={zy2 - zy1}
                        fill="rgba(251, 191, 36, 0.06)"
                        stroke="#f59e0b"
                        strokeWidth={isSelected ? 4 : 2.5}
                        strokeDasharray="12 6"
                      />
                    )}
                    {showSpecBbox && (
                      <>
                        <rect
                          x={x1}
                          y={y1}
                          width={x2 - x1}
                          height={y2 - y1}
                          fill={isSelected ? "rgba(56, 189, 248, 0.16)" : "rgba(56, 189, 248, 0.08)"}
                          stroke="#38bdf8"
                          strokeWidth={isSelected ? 4.5 : 3}
                        />
                        <rect
                          x={x1}
                          y={Math.max(0, y1 - 28)}
                          width={Math.min(460, x2 - x1)}
                          height={26}
                          fill="#0284c7"
                          rx={4}
                        />
                        <text
                          x={x1 + 8}
                          y={Math.max(18, y1 - 9)}
                          fill="#ffffff"
                          fontSize="16"
                          fontFamily="monospace"
                          fontWeight="700"
                        >
                          {t.table_id} · {t.schema.num_cols}c×{t.schema.num_data_rows}r [{x1},{y1},{x2},{y2}]
                        </text>
                      </>
                    )}
                  </g>
                );
              })}

              {/* LLM Returned BBoxes (for the 7 OCR pages) */}
              {showLlmBbox &&
                llmTables.map((lt, idx) => {
                  const [lx1, ly1, lx2, ly2] = lt.returned_bbox_norm;
                  return (
                    <g key={`llm-${idx}`}>
                      <rect
                        x={lx1 + 3}
                        y={ly1 + 3}
                        width={Math.max(1, lx2 - lx1 - 6)}
                        height={Math.max(1, ly2 - ly1 - 6)}
                        fill="rgba(74, 222, 128, 0.10)"
                        stroke="#22c55e"
                        strokeWidth={3.5}
                      />
                      <rect
                        x={Math.max(0, lx2 - 270)}
                        y={Math.max(0, ly2 + 4)}
                        width={270}
                        height={24}
                        fill="#15803d"
                        rx={4}
                      />
                      <text
                        x={Math.max(8, lx2 - 262)}
                        y={Math.max(20, ly2 + 21)}
                        fill="#ffffff"
                        fontSize="15"
                        fontFamily="monospace"
                        fontWeight="700"
                      >
                        LLM 300-DPI [{lx1},{ly1},{lx2},{ly2}]
                      </text>
                    </g>
                  );
                })}

              {/* Detector boxes: PyMuPDF (orange) / Docling (violet) / user-drawn (pink) */}
              {(boxes?.boxes ?? [])
                .filter((b) => b.status !== "deleted")
                .map((b) => {
                  const [x1, y1, x2, y2] = b.bbox;
                  const color = BOX_COLORS[b.source];
                  const ok = b.status === "approved";
                  return (
                    <g key={b.id} pointerEvents="none">
                      <rect
                        x={x1}
                        y={y1}
                        width={x2 - x1}
                        height={y2 - y1}
                        fill={color}
                        fillOpacity={ok ? 0.18 : 0.07}
                        stroke={color}
                        strokeWidth={ok ? 5 : 3}
                        strokeDasharray={ok ? undefined : "14 8"}
                      />
                      <rect x={x1} y={Math.max(0, y1 - 26)} width={230} height={24} fill={color} rx={4} />
                      <text x={x1 + 8} y={Math.max(17, y1 - 8)} fill="#fff" fontSize="15" fontFamily="monospace" fontWeight="700">
                        {ok ? "✓ " : ""}
                        Docling {b.id.split("-")[1]}
                      </text>
                    </g>
                  );
                })}
              {boxes?.custom && (
                <g pointerEvents="none">
                  <rect
                    x={boxes.custom[0]}
                    y={boxes.custom[1]}
                    width={boxes.custom[2] - boxes.custom[0]}
                    height={boxes.custom[3] - boxes.custom[1]}
                    fill={BOX_COLORS.custom}
                    fillOpacity={0.14}
                    stroke={BOX_COLORS.custom}
                    strokeWidth={5}
                  />
                  <rect x={boxes.custom[0]} y={Math.max(0, boxes.custom[1] - 26)} width={150} height={24} fill={BOX_COLORS.custom} rx={4} />
                  <text x={boxes.custom[0] + 8} y={Math.max(17, boxes.custom[1] - 8)} fill="#fff" fontSize="15" fontFamily="monospace" fontWeight="700">
                    Drawn box
                  </text>
                </g>
              )}
              {drag && (
                <rect
                  x={Math.min(drag.x0, drag.x1)}
                  y={Math.min(drag.y0, drag.y1)}
                  width={Math.abs(drag.x1 - drag.x0)}
                  height={Math.abs(drag.y1 - drag.y0)}
                  fill={BOX_COLORS.custom}
                  fillOpacity={0.2}
                  stroke={BOX_COLORS.custom}
                  strokeWidth={4}
                  pointerEvents="none"
                />
              )}
              {drawing && (
                <rect
                  x={0}
                  y={0}
                  width={1000}
                  height={1000}
                  fill="transparent"
                  style={{ cursor: "crosshair" }}
                  onPointerDown={(e) => {
                    e.currentTarget.setPointerCapture(e.pointerId);
                    const { x, y } = toCanvas(e);
                    setDrag({ x0: x, y0: y, x1: x, y1: y });
                  }}
                  onPointerMove={(e) => {
                    if (!drag) return;
                    const { x, y } = toCanvas(e);
                    setDrag({ ...drag, x1: x, y1: y });
                  }}
                  onPointerUp={() => {
                    if (!drag) return;
                    const box: Bbox = [
                      Math.min(drag.x0, drag.x1),
                      Math.min(drag.y0, drag.y1),
                      Math.max(drag.x0, drag.x1),
                      Math.max(drag.y0, drag.y1),
                    ];
                    setDrag(null);
                    if (box[2] - box[0] >= 5 && box[3] - box[1] >= 5) onDrawn(box);
                  }}
                />
              )}
            </svg>
          </div>
        )}
      </div>
    </section>
  );
};
