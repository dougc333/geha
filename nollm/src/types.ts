export type ReviewConfig = {
  documentId: string;
  runId: string;
  pageCount: number;
  sourcePdf: string;
  pagesPath: string;
  qcStatus: string;
};

export type ViewerMode = "pdf" | "markdown";

export type ViewerMessage =
  | { type: "viewer-ready"; mode: ViewerMode }
  | { type: "page-change"; mode: ViewerMode; page: number }
  | { type: "viewer-error"; mode: ViewerMode; message: string };

export type HostMessage =
  | { type: "set-page"; page: number }
  | { type: "set-zoom"; zoom: number };
