import { ArrowUp, SquarePen } from 'lucide-react';
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from 'react';
import { type Claim, FIXED, type FixedChat, type Mode } from './api';
import type { Turn } from './App';

const PROMPTS = [
  'Can I enroll in GEHA dental?',
  'I started a new federal job on December 1, 2026. Can I enroll?',
  'Can I cover my 21-year-old daughter?',
  'Can I cancel my dental plan?',
  "I'm already enrolled and just got married. What can I change?",
  'What does a crown cost?',
  'How do I file a dental claim?',
];
const CLAIM_PROMPTS = ['How much of my yearly maximum is left?', 'Why was my claim denied?', 'What happened with my claim CLM-1003?'];

/** The model sometimes writes **bold**. */
const withBold = (text: string) => text.split(/\*\*(.+?)\*\*/g).map((part, i) => (i % 2 ? <strong key={i}>{part}</strong> : part));

const cells = (line: string) => line.trim().replace(/^\||\|$/g, '').split('|').map((cell) => cell.trim());
const isRule = (line = '') => line.includes('|') && /^[\s|:-]+$/.test(line) && line.includes('-');

/** A reply as text, with any Markdown table drawn as a table. */
function Reply({ text }: { text: string }) {
  const lines = text.split('\n');
  const blocks: ReactNode[] = [];
  let words: string[] = [];
  const flush = () => {
    const said = words.join('\n').trim();
    if (said) blocks.push(<p key={blocks.length} className="leading-relaxed whitespace-pre-wrap wrap-anywhere">{withBold(said)}</p>);
    words = [];
  };
  for (let i = 0; i < lines.length; i++) {
    if (!lines[i].includes('|') || !isRule(lines[i + 1])) {
      words.push(lines[i]);
      continue;
    }
    flush();
    const head = cells(lines[i]);
    const rows: string[][] = [];
    for (i += 2; i < lines.length && lines[i].includes('|'); i++) rows.push(cells(lines[i]));
    i--;
    blocks.push(
      <div key={blocks.length} className="overflow-x-auto rounded-lg border border-gray-200">
        <table className="w-full text-left text-sm tabular-nums">
          <thead className="bg-gray-50"><tr>{head.map((cell, n) => <th key={n} scope="col" className="px-3 py-2 font-semibold">{withBold(cell)}</th>)}</tr></thead>
          <tbody>{rows.map((row, r) => (
            <tr key={r} className="border-t border-gray-200">{head.map((_, n) => <td key={n} className="px-3 py-2">{withBold(row[n] ?? '')}</td>)}</tr>
          ))}</tbody>
        </table>
      </div>,
    );
  }
  flush();
  return <div className="space-y-3">{blocks}</div>;
}

export function CustomerView({ chats, chat: fixed, onChoose, mode, claim, turns, running, practice, onSend, onNewChat }: {
  chats: FixedChat[]; chat: FixedChat | null; onChoose: (chat: FixedChat) => void; mode: Mode; claim: Claim | null; turns: Turn[]; running: boolean; practice: boolean; onSend: (text: string) => void; onNewChat: () => void;
}) {
  const [text, setText] = useState('');
  const chat = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { chat.current?.scrollTo({ top: chat.current.scrollHeight }); }, [turns]);
  useEffect(() => { if (!FIXED && !running) box.current?.focus(); }, [running]);

  const [paused, setPaused] = useState(false);
  const said = turns.length;
  const wanted = (FIXED && !running && fixed?.turns[said]?.message) || ''; // the member's next recorded message
  const answered = said ? (fixed?.turns[said - 1].events.at(-1) as { text: string } | undefined)?.text.length ?? 0 : 0;
  const sendNow = useRef(onSend);
  sendNow.current = onSend;
  useEffect(() => { // on the website: leave time to read the last reply, type the next message, send it
    if (!FIXED) return;
    setText(paused ? wanted : '');
    if (!wanted || paused) return;
    const read = said ? Math.min(1200 + answered * 12, 6000) : 300;
    const letter = Math.min(35, 1400 / wanted.length);
    const started = performance.now() + read;
    const typing = setInterval(() => {
      const shown = Math.floor((performance.now() - started) / letter);
      if (shown > 0) setText(wanted.slice(0, shown));
      if (shown < wanted.length + 400 / letter) return;
      clearInterval(typing);
      setText('');
      sendNow.current(wanted);
    }, 30);
    return () => clearInterval(typing);
  }, [fixed, said, wanted, answered, paused]);
  const over = !!fixed && !running && turns.length === fixed.turns.length;

  const submit = (event?: FormEvent) => {
    event?.preventDefault();
    if (running || !text.trim() || (FIXED && !paused)) return;
    onSend(text.trim());
    if (!FIXED) setText('');
  };

  const reply = turns[turns.length - 1]?.events.find((e) => e.type === 'reply');
  const next = (!FIXED && !running && reply?.type === 'reply' && reply.suggestions) || [];

  return (
    <div className={`flex h-full min-w-0 flex-1 flex-col rounded-xl bg-white shadow-xs ${FIXED ? 'max-md:h-[80dvh] max-md:flex-none' : ''}`}>
      <header className="flex h-12 shrink-0 items-center rounded-t-xl bg-blue-600 px-4 text-white">
        <h2 className="text-lg font-semibold">Customer View</h2>
      </header>
      {practice && <p className="bg-amber-50 px-4 py-2 text-sm text-amber-900">Practice mode: these answers use 2027 rules nobody has approved.</p>}
      {claim && <p className="bg-amber-50 px-4 py-2 text-sm text-amber-900">{claim.claim_id} is a made-up claim. Nothing is sent to GEHA.</p>}
      <div className="flex items-start gap-3 px-4 pt-3">
        {next.length > 0 && (
          <div className="flex flex-1 flex-wrap items-center gap-2" role="group" aria-label="Suggested next questions">
            <span className="text-sm text-gray-600">Next:</span>
            {next.map((idea) => (
              <button key={idea} type="button" className="rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-left text-sm text-blue-800 hover:bg-blue-100" onClick={() => onSend(idea)}>{idea}</button>
            ))}
          </div>
        )}
        <button type="button" aria-label="New chat" title="New chat" className="ml-auto rounded-md p-1.5 text-gray-600 hover:bg-gray-100" onClick={() => { setText(''); onNewChat(); }}>
          <SquarePen className="h-5 w-5" />
        </button>
      </div>
      <div ref={chat} className="flex-1 overflow-y-auto px-4 pt-3 pb-4" aria-live="polite">
        {FIXED && turns.length === 0 ? (
          <div className="flex min-h-full flex-col justify-end">
            {!fixed && <p className="text-2xl font-semibold">Choose a question below to watch the chat.</p>}
          </div>
        ) : turns.length === 0 ? (
          <div className="flex min-h-full flex-col justify-end">
            <p className="mb-3 text-2xl font-semibold">{mode === 'multi' ? "Hi! I'm your GEHA dental assistant." : "Hi! I'm your enrollment agent."} How can I help today?</p>
            {(mode === 'multi' ? [...PROMPTS, ...CLAIM_PROMPTS] : PROMPTS).map((prompt) => (
              <button key={prompt} type="button" className="py-1.5 text-left text-gray-600 hover:underline" onClick={() => onSend(prompt)}>{prompt}</button>
            ))}
          </div>
        ) : (
          <div className="space-y-5">
            {turns.map((turn, i) => {
              const end = turn.events.find((e) => e.type === 'reply' || e.type === 'error');
              return (
                <div key={i} className="space-y-4">
                  <p className="ml-auto w-fit max-w-[85%] rounded-2xl bg-gray-100 px-4 py-2 whitespace-pre-wrap wrap-anywhere">{turn.message}</p>
                  {end?.type === 'reply' && <Reply text={end.text} />}
                  {end?.type === 'error' && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm wrap-anywhere text-red-800">{end.text}</p>}
                  {!end && <p role="status" className="animate-pulse text-gray-500">Working…</p>}
                </div>
              );
            })}
          </div>
        )}
      </div>
      {FIXED && (
        <div className="flex flex-wrap items-center gap-2 px-4 pb-3" role="group" aria-label="Chats to watch">
          {chats.map((c) => (
            <button key={c.id} type="button" aria-pressed={c.id === fixed?.id} onClick={() => { setPaused(false); onChoose(c); }}
              className={`rounded-full border px-3 py-1 text-left text-sm ${c.id === fixed?.id ? 'border-blue-600 bg-blue-600 text-white' : 'border-blue-200 bg-blue-50 text-blue-800 hover:bg-blue-100'}`}>{c.title}</button>
          ))}
          {fixed && !over && <button type="button" className="px-1 text-sm text-blue-700 underline" onClick={() => setPaused(!paused)}>{paused ? 'Continue' : 'Pause'}</button>}
          {over && <span role="note" className="text-sm text-gray-600">End of this chat.</span>}
        </div>
      )}
      <form className="m-3 mt-0 flex items-end gap-2 rounded-2xl border border-gray-200 p-2 pl-4 shadow-sm focus-within:border-blue-500" onSubmit={submit}>
        <textarea
          ref={box} rows={1} value={text} readOnly={FIXED} placeholder={!FIXED ? 'Message...' : ''} aria-label="Message"
          className="field-sizing-content max-h-40 flex-1 resize-none py-1.5 outline-none"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(); } }}
        />
        <button type="submit" aria-label="Send" disabled={running || !text.trim() || (FIXED && !paused)} className="rounded-lg bg-blue-600 p-2 text-white disabled:bg-gray-300">
          <ArrowUp className="h-5 w-5" />
        </button>
      </form>
    </div>
  );
}
