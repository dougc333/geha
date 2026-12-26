import { useEffect, useState } from 'react';
import { MessageCircleQuestion } from 'lucide-react';

interface Heading { chunk_id: string; heading: string; section: string; pages: number[]; questions: string[] }

/** Questions a member might ask, under the heading that answers them, for the page being viewed. */
export function QuestionsCard({ pdfId, page }: { pdfId: string; page: number }) {
  const [loaded, setLoaded] = useState<{ pdfId: string; headings: Heading[] } | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!pdfId) return;
    let stale = false;
    setError('');
    fetch(`/api/pdfs/${pdfId}/questions`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((d) => !stale && setLoaded({ pdfId, headings: d.headings }))
      .catch((e) => !stale && setError(`Could not load the sample questions: ${e instanceof Error ? e.message : String(e)}`));
    return () => {
      stale = true;
    };
  }, [pdfId]);

  const all = loaded?.pdfId === pdfId ? loaded.headings : null;
  const here = (all || []).filter((h) => h.pages.includes(page));
  const count = here.reduce((n, h) => n + h.questions.length, 0);
  return (
    <div className="card">
      <h3><MessageCircleQuestion size={12} /> Sample questions, page {page} ({count})</h3>
      {error && <div className="db-warn">{error}</div>}
      {!all && !error && <div className="sub">Loading...</div>}
      {all?.length === 0 && <div className="sub">No sample questions for this PDF yet.</div>}
      {!!all?.length && here.length === 0 && <div className="sub">No headings with text on page {page}.</div>}
      {here.length > 0 && (
        <div className="questions" tabIndex={0} role="region" aria-label={`Sample questions, page ${page}`}>
          {here.map((h) => (
            <section key={h.chunk_id}>
              <h4>{h.heading}</h4>
              {h.questions.length ? <ul>{h.questions.map((q) => <li key={q}>{q}</li>)}</ul> : <div className="sub">No questions yet.</div>}
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
