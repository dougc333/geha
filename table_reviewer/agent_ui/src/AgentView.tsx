import { ArrowRightLeft, BookText, Bot, Brain, ChevronDown, ChevronRight, Database, FileText, Ruler, User, MessageSquareMore, Wrench } from 'lucide-react';
import { lazy, type ReactNode, Suspense, useEffect, useRef, useState } from 'react';
import { type Agent, type Claim, type Context, FIXED, type Member, type Mode, type Status, type StreamEvent } from './api';
import type { Turn } from './App';

const StateMachine = lazy(() => import('./StateMachine'));

const CARD = 'rounded-lg border border-gray-200 bg-white shadow-xs';

function Section({ title, icon: Icon, open = true, children }: { title: string; icon: typeof Bot; open?: boolean; children: ReactNode }) {
  const [show, setShow] = useState(open);
  const Chevron = show ? ChevronDown : ChevronRight;
  return (
    <section className="mb-5">
      <h2 className="mb-3 text-lg font-semibold">
        <button type="button" className="flex w-full items-center text-left" aria-expanded={show} onClick={() => setShow(!show)}>
          <span className="mr-2 rounded-md bg-blue-600/10 p-1.5"><Icon className="h-4 w-4 text-blue-600" /></span>
          {title}
          <Chevron className="ml-auto h-4 w-4" />
        </button>
      </h2>
      {show && children}
    </section>
  );
}

function AgentCard({ agent, active }: { agent: Agent; active: boolean }) {
  const [show, setShow] = useState(false);
  return (
    <div className={`rounded-lg bg-white p-3 ${active ? 'shadow-md ring-1 ring-blue-500' : 'border border-gray-200 shadow-xs'}`}>
      <div className="flex items-center gap-2">
        <h3 className="text-sm font-semibold">{agent.name}</h3>
        {active && <span className="ml-auto rounded-full bg-blue-600 px-2.5 py-0.5 text-xs font-semibold text-white">Active</span>}
      </div>
      <p className="mt-1 text-sm text-zinc-600">{agent.description}</p>
      <p className="mt-2 text-xs text-zinc-600">Model: {agent.model}</p>
      {agent.handoffs.length > 0 && <p className="mt-1 text-xs text-zinc-600">Can hand over to: {agent.handoffs.join(', ')}</p>}
      <button type="button" className="mt-1 text-xs text-blue-700 underline" aria-expanded={show} onClick={() => setShow(!show)}>
        {show ? 'Hide instructions' : 'Show instructions'}
      </button>
      {show && <pre className="mt-3 max-h-96 overflow-y-auto rounded-md border border-gray-200 bg-gray-50 p-3 font-sans text-sm whitespace-pre-wrap">{agent.instructions}</pre>}
    </div>
  );
}

const money = (amount: number | null) => (amount === null ? 'Not decided' : amount.toLocaleString('en-US', { style: 'currency', currency: 'USD' }));

function Members({ members, memberId, current, onMember }: { members: Member[]; memberId: string; current: Member | null; onMember: (id: string) => void }) {
  const shown = current ?? members.find((m) => m.member_id === memberId);
  return (
    <div className={`${CARD} space-y-3 p-3 text-sm`}>
      {FIXED ? <p className="text-zinc-600">{shown ? 'A made-up person.' : 'No member chosen for this chat.'}</p> : <label className="flex flex-wrap items-center gap-2">Chat as
        <select className="rounded-md border border-gray-300 bg-white px-2 py-1" value={memberId} onChange={(e) => onMember(e.target.value)}>
          <option value="">No one (the agent asks)</option>
          {members.map((m) => <option key={m.member_id} value={m.member_id}>{m.name}, {m.option} Option</option>)}
        </select>
        <span className="text-xs text-zinc-600">Made-up people. Changing this starts a new chat.</span>
      </label>}
      {shown && (
        <div>
          <h3 className="font-semibold">{shown.name} ({shown.member_id})</h3>
          <p className="mt-1 text-zinc-600">{shown.group}. {shown.option} Option, {shown.enrollment}, since {shown.covered_since}. ZIP code {shown.zip}. Medical: {shown.medical_plan}.</p>
          {shown.family.length > 0 && <p className="mt-1 text-zinc-600">Family: {shown.family.join('; ')}</p>}
          <dl className="mt-3 grid grid-cols-3 gap-2">
            {([['Yearly maximum', shown.limit === null ? 'None' : money(shown.limit)], ['GEHA has paid', money(shown.in_network + shown.out_of_network)], ['Left', shown.left === null ? 'No limit' : money(shown.left)]]).map(([label, value]) => (
              <div key={label} className="rounded-md border border-gray-200 p-2"><dt className="text-xs text-zinc-600">{label}</dt><dd className="tabular-nums">{value}</dd></div>
            ))}
          </dl>
          <p className="mt-2 text-xs text-zinc-600">As of {shown.as_of}. Claims: {shown.claims.join(', ') || 'none'}</p>
        </div>
      )}
    </div>
  );
}

function Claims({ claims, current, running, onSend }: { claims: Claim[]; current: Claim | null; running: boolean; onSend: (text: string) => void }) {
  return (
    <div className="space-y-3">
      <p className="text-sm text-zinc-600">{claims.length ? `Made-up claims for testing.${FIXED ? '' : ' Click one to ask about it.'}` : 'This member has no claims.'}</p>
      <ul className={claims.length ? `${CARD} divide-y divide-gray-200` : 'hidden'}>
        {claims.map((claim) => (
          <li key={claim.claim_id}>
            <button type="button" disabled={FIXED || running} onClick={() => onSend(`What happened with my claim ${claim.claim_id}?`)}
              className={`flex w-full items-baseline gap-3 px-3 py-2 text-left text-sm hover:bg-gray-50 ${FIXED ? '' : 'disabled:opacity-60'} ${claim.claim_id === current?.claim_id ? 'bg-blue-50' : ''}`}>
              <span className="font-mono">{claim.claim_id}</span><span>{claim.title}</span><span className="ml-auto text-xs whitespace-nowrap text-zinc-600">{claim.status}</span>
            </button>
          </li>
        ))}
      </ul>
      {current && (
        <div className={`${CARD} p-3 text-sm`}>
          <h3 className="font-semibold">{current.claim_id}: {current.status}</h3>
          <p className="mt-1 text-zinc-600">{current.service}, {current.service_date}. {current.network}, {current.option} Option. As of {current.today}.</p>
          <dl className="mt-3 grid grid-cols-2 gap-2 md:grid-cols-4">
            {([['Billed', current.billed], ['Allowed', current.allowed], ['GEHA paid', current.geha_paid], ['Member owes', current.member_owes]] as const).map(([label, amount]) => (
              <div key={label} className="rounded-md border border-gray-200 p-2"><dt className="text-xs text-zinc-600">{label}</dt><dd className="tabular-nums">{money(amount)}</dd></div>
            ))}
          </dl>
          <p className="mt-3">{current.next}</p>
          <p className="mt-1 text-zinc-600">Date to {current.deadline_for}: {current.deadline}</p>
        </div>
      )}
    </div>
  );
}

const PARTS = [['Instructions', 'instructions'], ['Tool descriptions', 'tools'], ['Saved memories', 'memories'], ['Messages', 'messages'], ['Tool calls and results', 'tool_results']] as const;

function ContextLengths({ agents, turns }: { agents: Agent[]; turns: Turn[] }) {
  // each model call: our estimate of what fills it, then the provider's own count once it has answered
  const calls = turns.flatMap((turn, t) => {
    const counted = turn.events.filter((e) => e.type === 'thought');
    return turn.events.filter((e) => e.type === 'thinking').map((e, i) => ({ turn: t + 1, agent: e.agent, length: e.context_length, counted: counted[i]?.tokens_in }));
  });
  const last = calls[calls.length - 1];
  if (!last) {
    return (
      <div className={`${CARD} p-3 text-sm`}>
        <p className="text-zinc-600">Before anyone says anything, each agent already sends about this many tokens:</p>
        <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-6 gap-y-1 md:w-80">
          {agents.map((a) => <div key={a.name} className="contents"><dt>{a.name}</dt><dd className="text-right tabular-nums">{(a.context_length.instructions + a.context_length.tools).toLocaleString()}</dd></div>)}
        </dl>
      </div>
    );
  }
  return (
    <div className={`${CARD} space-y-3 p-3 text-sm`}>
      <div>
        <h3 className="font-semibold">Latest model call: about {last.length.total.toLocaleString()} tokens</h3>
        <dl className="mt-2 grid grid-cols-[1fr_auto] gap-x-6 gap-y-1 md:w-80">
          {PARTS.map(([label, part]) => <div key={part} className="contents"><dt className="text-zinc-600">{label}</dt><dd className="text-right tabular-nums">{last.length[part].toLocaleString()}</dd></div>)}
        </dl>
      </div>
      <div className="max-h-64 overflow-y-auto border-t border-gray-200 pt-2">
        <table className="w-full text-left tabular-nums">
          <thead className="text-xs text-zinc-600"><tr><th className="py-1 font-normal">Question</th><th className="font-normal">Agent</th><th className="text-right font-normal">Estimate</th>{!FIXED && <th className="text-right font-normal">Model's count</th>}</tr></thead>
          <tbody>{calls.map((c, i) => (
            <tr key={i} className="border-t border-gray-100"><td className="py-1">{c.turn}</td><td>{c.agent}</td><td className="text-right">{c.length.total.toLocaleString()}</td>{!FIXED && <td className="text-right">{c.counted?.toLocaleString() ?? '…'}</td>}</tr>
          ))}</tbody>
        </table>
      </div>
    </div>
  );
}

function Memories({ memories, member, running, onClear }: { memories: string[]; member?: Member; running: boolean; onClear: (id: string) => void }) {
  return (
    <div className={`${CARD} p-3 text-sm`}>
      <p className="text-zinc-600">{member ? `Kept for ${member.name} from one chat to the next.` : 'No member chosen, so anything saved lasts for this chat only.'}</p>
      {memories.length ? <ul className="mt-2 list-disc space-y-1 pl-5">{memories.map((fact) => <li key={fact} className="wrap-anywhere">{fact}</li>)}</ul> : <p className="mt-2">Nothing saved yet.</p>}
      {!FIXED && member && memories.length > 0 && (
        <button type="button" disabled={running} className="mt-3 text-blue-700 underline disabled:opacity-60" onClick={() => onClear(member.member_id)}>Clear these memories and start a new chat</button>
      )}
    </div>
  );
}

const seconds = (ms: number) => `${(ms / 1000).toFixed(1)} s`;

function argumentsOf(text: string): [string, unknown][] {
  try { return Object.entries(JSON.parse(text)); } catch { return text ? [['arguments', text]] : []; }
}

function ToolCard({ call, result }: { call: Extract<StreamEvent, { type: 'tool_call' }>; result?: Extract<StreamEvent, { type: 'tool_result' }> }) {
  const [open, setOpen] = useState(false);
  const args = argumentsOf(call.arguments);
  const long = (result?.result.length ?? 0) > 2500; // whole brochure pages
  return (
    <div className={`${CARD} p-3`}>
      <div className="flex items-center gap-2 text-sm">
        <Wrench className="h-4 w-4 shrink-0 text-blue-600" />
        <span className="font-mono font-medium">{call.tool}</span>
        <span className="ml-auto text-xs text-zinc-500">{result ? seconds(result.ms) : 'Running…'}</span>
      </div>
      <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 font-mono text-xs">
        {args.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-zinc-500">{name}</dt>
            <dd className="wrap-anywhere">{typeof value === 'string' ? value || '""' : JSON.stringify(value)}</dd>
          </div>
        ))}
        {!args.length && <dt className="text-zinc-500">No arguments</dt>}
      </dl>
      {result && (
        <div className="mt-2 border-t border-gray-200 pt-2 text-sm">
          <p className="mb-1 text-xs text-zinc-500">What the tool returned to the model</p>
          <p className={`whitespace-pre-wrap wrap-anywhere ${long && !open ? 'line-clamp-[20]' : ''}`}>{result.result}</p>
          {long && (
            <button type="button" className="mt-1 text-blue-700 underline" aria-expanded={open} onClick={() => setOpen(!open)}>
              {open ? 'Show less' : 'Show all'}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function TurnSteps({ turn, number }: { turn: Turn; number: number }) {
  const waiting = turn.events.filter((e) => e.type === 'thinking').length > turn.events.filter((e) => e.type === 'thought').length;
  const last = turn.events[turn.events.length - 1];
  return (
    <li className="space-y-2">
      <p className="text-sm font-medium wrap-anywhere">{number}. {turn.message}</p>
      {turn.events.map((event, i) => {
        if (event.type === 'thought') {
          return <p key={i} className="text-xs text-zinc-500">{event.agent}, model call: {seconds(event.ms)}, {event.tokens_in.toLocaleString()} tokens in, {event.tokens_out.toLocaleString()} out</p>;
        }
        if (event.type === 'tool_call') {
          return <ToolCard key={i} call={event} result={turn.events.find((e) => e.type === 'tool_result' && e.id === event.id) as never} />;
        }
        if (event.type === 'handoff') {
          return <p key={i} className="flex items-center gap-2 rounded-lg bg-blue-50 p-3 text-sm font-medium text-blue-900"><ArrowRightLeft className="h-4 w-4" />{event.source} handed over to {event.target}</p>;
        }
        if (event.type === 'error') return <p key={i} className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm wrap-anywhere text-red-800">{event.text}</p>;
        if (event.type === 'reply') return <p key={i} className="text-xs text-zinc-500">Replied to the member</p>;
        return null;
      })}
      {waiting && last?.type === 'thinking' && <p className="text-xs text-zinc-500">Waiting for the model…</p>}
    </li>
  );
}

function ContextGrid({ context, agent }: { context: Context | null; agent?: Agent }) {
  const facts = Object.keys(agent?.tools.find((t) => t.name === 'check_eligibility')?.parameters ?? {});
  const known = context?.eligibility_facts ?? {};
  const rows: [string, string | undefined][] = [
    ...(context?.today ? [['today', context.today] as [string, string]] : []),
    ['years_stated', context?.years_stated.join(', ')],
    ...[...new Set([...facts, ...Object.keys(known)])].map((name): [string, string | undefined] => [name, known[name]]),
  ];
  return (
    <div className={`${CARD} grid gap-2 p-3 md:grid-cols-2`}>
      {rows.map(([name, value]) => (
        <div key={name} className="flex items-center gap-2 rounded-md border border-gray-200 p-2 text-xs">
          <span className={`h-2 w-2 shrink-0 rounded-full ${value && value !== 'not_known' ? 'bg-blue-500' : 'bg-gray-300'}`} />
          <div className="min-w-0 wrap-anywhere">
            <div className="text-zinc-500">{name}:</div>
            {value ? <span>{value}</span> : <span className="text-gray-500 italic">null</span>}
          </div>
        </div>
      ))}
    </div>
  );
}

function ReviewedData({ status, practice, onPractice }: { status: Status; practice: boolean; onPractice: (on: boolean) => void }) {
  return (
    <div className={`${CARD} space-y-3 p-3 text-sm`}>
      {Object.entries(status.holds).map(([year, counts]) => (
        <div key={year}>
          <h3 className="font-semibold">{year} brochure</h3>
          <dl className="mt-1 grid grid-cols-[1fr_auto] gap-x-6 text-zinc-700 md:w-80">
            {Object.entries(counts).map(([what, n]) => (
              <div key={what} className="contents"><dt>{what.replace(/_/g, ' ')}</dt><dd className="text-right tabular-nums">{n}</dd></div>
            ))}
          </dl>
        </div>
      ))}
      {status.not_extracted_yet.length > 0 && (
        <div className="rounded-md bg-amber-50 p-2 text-amber-900">
          <p className="font-medium">Saved in the reviewer but not extracted yet:</p>
          <ul className="list-disc pl-5">{status.not_extracted_yet.map((x) => <li key={x}>{x}</li>)}</ul>
        </div>
      )}
      {!FIXED && <label className="flex items-start gap-2 border-t border-gray-200 pt-3">
        <input type="checkbox" className="mt-1" checked={practice} onChange={(e) => onPractice(e.target.checked)} />
        <span>Practice with unreviewed 2027 rules
          <span className="block text-xs text-zinc-500">For debugging only. Nobody has approved these rules. Changing this starts a new chat.</span>
        </span>
      </label>}
    </div>
  );
}

export function AgentView({ agents, active, mode, claims, members, memberId, memories, onClearMemory, running, onMode, onSend, onMember, status, problem, turns, context, practice, onRetry, onPractice, showStates, onShowStates }: {
  showStates: boolean; onShowStates: (on: boolean) => void;
  agents: Agent[]; active?: string; mode: Mode; claims: Claim[]; members: Member[]; memberId: string; memories: string[]; onClearMemory: (id: string) => void; running: boolean; onMember: (id: string) => void; onMode: (mode: Mode) => void; onSend: (text: string) => void;
  status: Status | null; problem: string; turns: Turn[]; context: Context | null; practice: boolean;
  onRetry: () => void; onPractice: (on: boolean) => void;
}) {
  const output = useRef<HTMLDivElement>(null);
  useEffect(() => { output.current?.scrollTo({ top: output.current.scrollHeight }); }, [turns, showStates]);
  return (
    <div className={`flex h-full w-3/5 min-w-0 flex-col rounded-xl bg-white shadow-xs ${FIXED ? 'max-md:h-auto max-md:w-full' : ''}`}>
      <header className="flex h-12 shrink-0 items-center gap-3 rounded-t-xl bg-blue-600 px-4 text-white">
        <Bot className="h-5 w-5 max-md:hidden" />
        <h1 className="sr-only">GEHA dental chatbot</h1>
        <div className="flex h-full gap-4" role="tablist" aria-label="What to show">
          {([[false, 'Agent View'], [true, 'State Machine']] as const).map(([states, label]) => (
            <button key={label} type="button" role="tab" aria-selected={showStates === states} onClick={() => onShowStates(states)}
              className={`border-b-4 pt-1 text-lg font-semibold whitespace-nowrap max-md:text-sm ${showStates === states ? 'border-white' : 'border-transparent text-blue-100 hover:text-white'}`}>{label}</button>
          ))}
        </div>
        <div className="ml-auto flex rounded-lg bg-white/15 p-0.5 text-sm" role="group" aria-label="Mode">
          {([['simple', 'Simple'], ['multi', 'Multi-agent']] as const).map(([value, label]) => (
            <button key={value} type="button" aria-pressed={mode === value} onClick={() => value !== mode && onMode(value)}
              className={`rounded-md px-3 py-1 whitespace-nowrap max-md:px-1.5 max-md:text-xs ${mode === value ? 'bg-white font-semibold text-blue-700' : 'text-white hover:bg-white/10'}`}>{label}</button>
          ))}
        </div>
      </header>
      {showStates && <Suspense fallback={<p className="p-6 text-sm text-zinc-600">Loading the graph…</p>}><StateMachine turns={turns} practice={practice} /></Suspense>}
      <div className={`flex-1 overflow-y-auto bg-gray-50/50 p-6 ${showStates ? 'hidden' : ''}`}>
        {problem && (
          <div role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            {problem} <button type="button" className="underline" onClick={onRetry}>Retry</button>
          </div>
        )}
        <Section title="Available Agents" icon={Bot}>
          <div className={`grid gap-3 ${agents.length > 1 ? 'lg:grid-cols-2' : ''}`}>{agents.map((agent) => <AgentCard key={agent.name} agent={agent} active={agent.name === active} />)}</div>
        </Section>
        <Section title="Runner Output" icon={MessageSquareMore}>
          <div ref={output} className="max-h-[55vh] overflow-y-auto rounded-lg border border-gray-200 bg-gray-100 p-3">
            {turns.length ? <ol className="space-y-5">{turns.map((turn, i) => <TurnSteps key={i} turn={turn} number={i + 1} />)}</ol>
              : <p className="p-4 text-center text-sm text-zinc-500">Each tool call and its result appears here as the agent works.</p>}
          </div>
        </Section>
        {mode === 'multi' && (
          <Section title="Simulated Member" icon={User}><Members members={members} memberId={memberId} current={context?.member ?? null} onMember={onMember} /></Section>
        )}
        {mode === 'multi' && (
          <Section title="Simulated Claims" icon={FileText}><Claims claims={memberId ? claims.filter((c) => c.member === members.find((m) => m.member_id === memberId)?.name) : claims} current={context?.claim ?? null} running={running} onSend={onSend} /></Section>
        )}
        {mode === 'multi' && (
          <Section title="Memory" icon={Brain}>
            <Memories memories={memories} member={context?.member ?? members.find((m) => m.member_id === memberId)} running={running} onClear={onClearMemory} />
          </Section>
        )}
        <Section title="Context Length" icon={Ruler}><ContextLengths agents={agents} turns={turns} /></Section>
        <Section title="Conversation Context" icon={BookText}>
          <ContextGrid context={context} agent={agents.find((agent) => agent.tools.some((tool) => tool.name === 'check_eligibility'))} />
        </Section>
        <Section title="Tools" icon={Wrench} open={false}>
          <ul className={`${CARD} divide-y divide-gray-200`}>
            {[...new Map(agents.flatMap((agent) => agent.tools).map((tool) => [tool.name, tool])).values()].map((tool) => (
              <li key={tool.name} className="p-3 text-sm">
                <span className="font-mono font-medium">{tool.name}</span>
                <p className="mt-1 whitespace-pre-wrap text-zinc-600">{tool.description}</p>
              </li>
            ))}
          </ul>
        </Section>
        {status && <Section title="Reviewed Data" icon={Database}><ReviewedData status={status} practice={practice} onPractice={onPractice} /></Section>}
      </div>
    </div>
  );
}
