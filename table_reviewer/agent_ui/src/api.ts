export type Tool = { name: string; description: string; parameters: Record<string, unknown> };
export type Agent = { name: string; description: string; model: string; instructions: string; tools: Tool[]; handoffs: string[]; context_length: { instructions: number; tools: number } };
export type ContextLength = { instructions: number; tools: number; memories: number; messages: number; tool_results: number; total: number };
export type Mode = 'simple' | 'multi';
export type Claim = {
  claim_id: string; title: string; status: string; today: string; member: string; option: string; network: string; service: string; service_date: string;
  billed: number; allowed: number | null; geha_paid: number | null; member_owes: number | null; next: string; deadline: string; deadline_for: string;
};
export type Member = {
  member_id: string; name: string; zip: string; group: string; option: string; enrollment: string; covered_since: string; medical_plan: string; family: string[];
  as_of: string; in_network: number; out_of_network: number; limit: number | null; used: number; left: number | null; claims: string[];
};
export type Status = { holds: Record<string, Record<string, number>>; not_extracted_yet: string[] };
export type Context = { today?: string; years_stated: string[]; eligibility_facts: Record<string, string>; claim: Claim | null; member: Member | null; memories: string[] };

/** What the server sends, one per line, while the agent works on a message. */
export type StreamEvent =
  | { type: 'start'; session_id: string; agent: string; context: Context }
  | { type: 'thinking'; agent: string; context_length: ContextLength }
  | { type: 'thought'; agent: string; ms: number; tokens_in: number; tokens_out: number }
  | { type: 'handoff'; source: string; target: string }
  | { type: 'tool_call'; id: string; tool: string; arguments: string }
  | { type: 'tool_result'; id: string; tool: string; ms: number; result: string }
  | { type: 'context'; context: Context }
  | { type: 'reply'; text: string; suggestions: string[] }
  | { type: 'error'; text: string };

async function get<T>(path: string, method = 'GET'): Promise<T> {
  const response = await fetch(path, { method });
  if (response.status === 404) throw new Error('The chatbot server is running older code. Restart it.');
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(body?.detail ?? 'The chatbot server on port 8701 is not answering.');
  }
  return response.json();
}

export const getAgents = async () => {
  const modes = await get<Record<Mode, Agent[]>>('/api/agents');
  if (!modes.multi) throw new Error('The chatbot server is running older code. Restart it.');
  return modes;
};
export const getMemories = (memberId: string) => get<string[]>(`/api/memory/${memberId}`);
export const clearMemories = (memberId: string) => get<string[]>(`/api/memory/${memberId}`, 'DELETE');
export const getMembers = () => get<Member[]>('/api/members');
export const getClaims = () => get<Claim[]>('/api/claims');
export const getStatus = () => get<Status>('/api/status');

export async function sendMessage(
  body: { message: string; session_id: string | null; practice_rules: boolean; mode: Mode; member_id: string },
  signal: AbortSignal,
  onEvent: (event: StreamEvent) => void,
) {
  const response = await fetch('/api/chat/stream', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal,
  });
  if (!response.ok || !response.body) throw new Error('The chatbot server on port 8701 is not answering.');
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = '';
  let finished = false;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    const lines = (waiting + value).split('\n');
    waiting = lines.pop()!;
    for (const line of lines) {
      const event = JSON.parse(line) as StreamEvent;
      finished ||= event.type === 'reply' || event.type === 'error';
      onEvent(event);
    }
  }
  if (!finished) throw new Error('The chatbot server stopped before it replied.');
}
