import React from 'react';
import { Database as DatabaseIcon, Plus } from 'lucide-react';

/** What the server says about each database table: the boxes that feed it and the rows no box holds yet. */
export interface DatabaseTables {
  tables: {
    name: string;
    title: string;
    ready: number;
    boxes: { id: string; page: number; label: string; rows: number; approved: boolean }[];
    new_boxes: NewBox[];
  }[];
  html_only: { id: string; page: number; label: string; candidate: string | null }[];
}
export interface NewBox { page: number; x0: number; y0: number; x1: number; y1: number; label: string; rows: number }

const count = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;
const onPage = (b: { page: number; label: string }) => (b.label.includes(`page ${b.page}`) ? '' : `, page ${b.page}`);
const contents = (rows: number) => (rows ? count(rows, 'row') : 'shared rule');

export function DatabaseCard({ data, error, pdfId, dirty, onGo, onAdd }: {
  data: DatabaseTables | null;
  error: string;
  pdfId: string;
  dirty: boolean;
  onGo: (page: number, id?: string) => void;
  onAdd: (boxes: NewBox[]) => void;
}) {
  return (
    <div className="card">
      <h3><DatabaseIcon size={12} /> Database tables</h3>
      {error && <div className="db-warn">{error}</div>}
      {!data && !error && <div className="sub">Checking which tables go into the database...</div>}
      {data?.tables.length === 0 && <div className="sub">None of the tables in this PDF go into a database table yet.</div>}
      {data?.tables.map((t) => {
        const waiting = t.boxes.filter((b) => !b.approved);
        const approved = t.boxes.filter((b) => b.approved);
        return (
          <div key={t.name} className="box-item">
            <div className="row">
              <strong className="db-name">{t.name}</strong>
              <span className={t.ready ? 'check-ok' : 'mono'}>{count(t.ready, 'row')} ready</span>
            </div>
            {t.new_boxes.length > 0 && (
              <div className="db-warn">
                Not in any box:
                <ul>
                  {t.new_boxes.map((b) => (
                    <li key={`${b.page}-${b.y0}`}>
                      <button className="link" onClick={() => onGo(b.page)}>Page {b.page}</button>, {contents(b.rows)}
                    </li>
                  ))}
                </ul>
                <button className="btn" onClick={() => onAdd(t.new_boxes)}><Plus size={12} /> Add {count(t.new_boxes.length, 'box').replace('boxs', 'boxes')} to review</button>
              </div>
            )}
            {waiting.length > 0 && (
              <div className="db-warn">
                Not approved yet:
                <ul>
                  {waiting.map((b) => (
                    <li key={b.id}><button className="link" onClick={() => onGo(b.page, b.id)}>{b.label}</button>{onPage(b)}, {contents(b.rows)}</li>
                  ))}
                </ul>
              </div>
            )}
            {approved.length > 0 && (
              <details>
                <summary>From {count(approved.length, 'approved table')}</summary>
                <ul>
                  {approved.map((b) => (
                    <li key={b.id}><button className="link" onClick={() => onGo(b.page, b.id)}>{b.label}</button>{onPage(b)}, {contents(b.rows)}</li>
                  ))}
                </ul>
              </details>
            )}
            {t.ready > 0 && (
              <a className="btn" href={`/api/pdfs/${pdfId}/database/${t.name}.html`} target="_blank" rel="noreferrer" style={{ textDecoration: 'none' }} title={dirty ? 'Shows the last saved boxes' : undefined}>
                View rows ↗
              </a>
            )}
          </div>
        );
      })}
      {data && data.html_only.length > 0 && (
        <details>
          <summary>Not going into the database ({data.html_only.length})</summary>
          <div className="sub">These are saved as HTML files only.</div>
          <ul>
            {data.html_only.map((b) => (
              <li key={b.id}>
                <button className="link" onClick={() => onGo(b.page, b.id)}>{b.label}</button>{onPage(b)}
                {b.candidate && <span className="db-candidate"> could be a table: {b.candidate}</span>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
