import { useCallback, useEffect, useRef, useState } from 'react';
import { AgentView } from './AgentView';
import { type Agent, type Claim, type Context, FIXED, type FixedChat, type Member, type Mode, type Status, type StreamEvent, clearMemories, getAgents, getClaims, getFixedChats, getMembers, getMemories, getStatus, playTurn, sendMessage } from './api';
import { CustomerView } from './CustomerView';

/** One message from the member and everything the agent did with it. */
export type Turn = { message: string; events: StreamEvent[] };

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function App() {
  const [agents, setAgents] = useState<Record<Mode, Agent[]>>({ simple: [], multi: [] });
  const [mode, setMode] = useState<Mode>('simple');
  const [active, setActive] = useState(''); // the agent handling the conversation; empty before the first message
  const [claims, setClaims] = useState<Claim[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [memberId, setMemberId] = useState(''); // the simulated member who is chatting; empty means the agent has to ask
  const [saved, setSaved] = useState<string[]>([]); // what the chosen member's earlier chats saved, shown until this chat starts
  const [status, setStatus] = useState<Status | null>(null);
  const [problem, setProblem] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [context, setContext] = useState<Context | null>(null);
  const [running, setRunning] = useState(false);
  const [practice, setPractice] = useState(false);
  const [showStates, setShowStates] = useState(false); // the left side's tab
  const [chats, setChats] = useState<FixedChat[]>([]); // the website's recorded chats
  const [chat, setChat] = useState<FixedChat | null>(null); // the one being played
  const session = useRef<string | null>(null);
  const request = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [nextAgents, nextStatus, nextClaims, nextMembers, nextChats] = await Promise.all([getAgents(), getStatus(), getClaims(), getMembers(), getFixedChats()]);
      setChats(nextChats);
      setMembers(nextMembers);
      setClaims(nextClaims);
      setAgents(nextAgents);
      setStatus(nextStatus);
      setProblem('');
    } catch (error) {
      setProblem(message(error));
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => { // read again when the member changes and whenever a chat is cleared
    setSaved([]);
    if (!memberId || context) return;
    let current = true;
    getMemories(memberId).then((facts) => { if (current) setSaved(facts); }, (error) => setProblem(message(error)));
    return () => { current = false; };
  }, [memberId, context]);

  const clearMemory = async (id: string) => {
    try {
      await clearMemories(id);
      setSaved([]);
      newChat();
    } catch (error) {
      setProblem(message(error));
    }
  };

  const newChat = () => {
    request.current?.abort();
    request.current = null;
    session.current = null;
    setTurns([]);
    setContext(null);
    setActive('');
    setRunning(false);
    setChat(null);
    if (FIXED) setMemberId('');
  };

  const choose = (next: FixedChat) => {
    newChat();
    setMode(next.mode);
    setMemberId(next.member);
    setChat(next);
  };

  const send = async (text: string) => {
    const mine = new AbortController();
    request.current = mine;
    setRunning(true);
    setTurns((all) => [...all, { message: text, events: [] }]);
    const add = (event: StreamEvent) => {
      if (request.current !== mine) return; // a new chat was started
      if (event.type === 'start') session.current = event.session_id;
      if (event.type === 'start') setActive(event.agent);
      if (event.type === 'handoff') setActive(event.target);
      if (event.type === 'start' || event.type === 'context') setContext(event.context);
      setTurns((all) => [...all.slice(0, -1), { ...all[all.length - 1], events: [...all[all.length - 1].events, event] }]);
    };
    try {
      if (chat) await playTurn(chat.turns[turns.length].events, mine.signal, add);
      else await sendMessage({ message: text, session_id: session.current, practice_rules: practice, mode, member_id: memberId }, mine.signal, add);
    } catch (error) {
      add({ type: 'error', text: message(error) });
    }
    if (request.current === mine) {
      setRunning(false);
      void refresh();
    }
  };

  return (
    <div className={`flex flex-col bg-gray-100 text-zinc-900 ${FIXED ? 'md:h-screen' : 'h-screen'}`}>
    {FIXED && <p className="px-4 pt-2 text-sm text-zinc-700">Demo with fixed chats: the requests and replies were written in advance, and no AI model runs. The lookups are real, from the 2025 GEHA dental brochure. Members and claims are made up. This is not a GEHA website.</p>}
    <main className={`flex min-h-0 flex-1 gap-2 p-2 ${FIXED ? 'max-md:flex-col-reverse' : ''}`}>
      <AgentView
        agents={agents[mode]} active={active || agents[mode][0]?.name} mode={mode} claims={claims} members={members} memberId={memberId} memories={context?.memories ?? saved} onClearMemory={clearMemory} running={running} status={status} problem={problem} turns={turns} context={context} practice={practice}
        onMode={(next) => { setMode(next); newChat(); }} onSend={send} onMember={(id) => { setMemberId(id); newChat(); }}
        onRetry={refresh} showStates={showStates} onShowStates={setShowStates} onPractice={(on) => { setPractice(on); newChat(); }}
      />
      <CustomerView chats={chats} chat={chat} onChoose={choose} mode={mode} claim={context?.claim ?? null} turns={turns} running={running} practice={practice} onSend={send} onNewChat={newChat} />
    </main>
    </div>
  );
}
