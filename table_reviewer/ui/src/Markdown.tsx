import React, { memo } from 'react';

// Small renderer for the Markdown subset Docling emits. It builds React elements, so
// document text is never injected as HTML.

const ENTITIES: Record<string, string> = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#124;': '|', '&#x27;': "'", '&#39;': "'" };
const unescape = (s: string) =>
  s.replace(/&(?:amp|lt|gt|quot|#124|#x27|#39);/g, (m) => ENTITIES[m]).replace(/\\([\\`*_{}[\]()#+\-.!|<>~])/g, '$1');

function inline(text: string): React.ReactNode[] {
  const out: React.ReactNode[] = [];
  const re = /\*\*(.+?)\*\*|\[([^\]]+)\]\(([^)\s]+)\)|`([^`]+)`|<!--\s*(.*?)\s*-->/g;
  let last = 0;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (m.index > last) out.push(unescape(text.slice(last, m.index)));
    if (m[1] !== undefined) out.push(<strong key={m.index}>{unescape(m[1])}</strong>);
    else if (m[2] !== undefined)
      out.push(
        /^(https?:|mailto:)/i.test(m[3]) ? (
          <a key={m.index} href={m[3]} target="_blank" rel="noreferrer">{unescape(m[2])}</a>
        ) : (
          unescape(m[2])
        )
      );
    else if (m[4] !== undefined) out.push(<code key={m.index}>{m[4]}</code>);
    else out.push(<span key={m.index} className="md-note">[{m[5]}]</span>);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(unescape(text.slice(last)));
  return out;
}

const cells = (row: string) =>
  row.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '').split(/(?<!\\)\|/).map((c) => c.trim());

const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

function Markdown({ source }: { source: string }) {
  const lines = source.split('\n');
  const blocks: React.ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const key = i;
    const heading = /^(#{1,6})\s+(.*)$/.exec(line);
    if (!line.trim()) {
      i++;
    } else if (heading) {
      blocks.push(React.createElement(`h${heading[1].length}`, { key }, inline(heading[2])));
      i++;
    } else if (line.startsWith('```')) {
      const body: string[] = [];
      for (i++; i < lines.length && !lines[i].startsWith('```'); i++) body.push(lines[i]);
      i++;
      blocks.push(<pre key={key}>{body.join('\n')}</pre>);
    } else if (line.trim().startsWith('|')) {
      const rows: string[][] = [];
      for (; i < lines.length && lines[i].trim().startsWith('|'); i++) rows.push(cells(lines[i]));
      const hasHead = rows.length > 1 && rows[1].every((c) => /^:?-+:?$/.test(c));
      const body = hasHead ? rows.slice(2) : rows;
      blocks.push(
        <div key={key} className="md-table">
          <table>
            {hasHead && <thead><tr>{rows[0].map((c, k) => <th key={k}>{inline(c)}</th>)}</tr></thead>}
            <tbody>{body.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{inline(c)}</td>)}</tr>)}</tbody>
          </table>
        </div>
      );
    } else if (LIST.test(line)) {
      const items: React.ReactNode[] = [];
      for (let m = LIST.exec(line); m; m = i < lines.length ? LIST.exec(lines[i]) : null) {
        items.push(
          <li key={i} style={{ marginLeft: `${m[1].length * 0.4}em` }}>
            <span>{/\d/.test(m[2]) ? m[2] : '•'}</span>
            <div>{inline(m[3])}</div>
          </li>
        );
        i++;
      }
      blocks.push(<ul key={key}>{items}</ul>);
    } else {
      const para = [line];
      for (i++; i < lines.length && lines[i].trim() && !/^(#{1,6}\s|```|\s*\|)/.test(lines[i]) && !LIST.test(lines[i]); i++) para.push(lines[i]);
      // Two spaces at a line's end are a line break; any other line end is just wrapping.
      const parts = para.map((l) => l.trimEnd() + (l.endsWith('  ') ? '\n' : ' ')).join('').split('\n');
      blocks.push(<p key={key}>{parts.map((t, k) => <React.Fragment key={k}>{k > 0 && <br />}{inline(t.trim())}</React.Fragment>)}</p>);
    }
  }
  return <>{blocks}</>;
}

export default memo(Markdown);
