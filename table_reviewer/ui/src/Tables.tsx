import React, { useEffect, useRef } from 'react';

/** What the server returns: one HTML document per page that has boxes, and the saved files behind it. */
export interface BoxTables {
  pages: Record<string, { html: string; files: { label: string; url: string }[] }>;
}

/** Shows generated HTML as a document of its own. Scripts are blocked. */
export function TableFrame({ html, zoom, title }: { html: string; zoom: number; title: string }) {
  return <iframe className="table-frame" title={title} sandbox="allow-popups" srcDoc={html.replace('<body>', `<body style="zoom:${zoom}">`)} />;
}

/**
 * Every page's HTML in one scrolling document. Scripts are blocked; same-origin lets the app read and set its scroll
 * position. New page content is swapped in place, so the reader doesn't lose their spot.
 */
export function PagesFrame({ html, zoom, title, frameRef, onReady, onChange }: {
  html: string;
  zoom: number;
  title: string;
  frameRef: React.MutableRefObject<HTMLIFrameElement | null>;
  onReady: (win: Window) => void;
  onChange: () => void;
}) {
  const first = useRef(html);
  const latest = useRef({ html, zoom });
  latest.current = { html, zoom };

  const update = () => {
    const doc = frameRef.current?.contentDocument;
    if (!doc?.querySelector('[data-page]')) return;
    doc.documentElement.style.fontSize = `${15 * latest.current.zoom}px`;
    const next = new DOMParser().parseFromString(latest.current.html, 'text/html').querySelectorAll('[data-page]');
    const shown = doc.querySelectorAll('[data-page]');
    next.forEach((el, i) => {
      if (shown[i] && shown[i].innerHTML !== el.innerHTML) shown[i].innerHTML = el.innerHTML;
    });
    onChange();
  };
  useEffect(update, [html, zoom]);

  return (
    <iframe
      ref={frameRef}
      className="table-frame"
      title={title}
      sandbox="allow-same-origin allow-popups"
      srcDoc={first.current}
      onLoad={() => {
        update();
        if (frameRef.current?.contentWindow) onReady(frameRef.current.contentWindow);
      }}
    />
  );
}
