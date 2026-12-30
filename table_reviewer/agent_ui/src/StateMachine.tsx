import dagre from '@dagrejs/dagre';
import {
  Background, BaseEdge, Controls, type Edge, EdgeLabelRenderer, type EdgeProps, Handle, MarkerType, type Node, type NodeProps, Position, ReactFlow, ReactFlowProvider, useReactFlow,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import { useEffect, useMemo, useState } from 'react';
import { type Answer, getMachines, type Machine, type State, type StreamEvent } from './api';
import type { Turn } from './App';

const WIDTH = 230;
const LINES = 5;
const COLORS: Record<string, string> = {
  ASK: 'border-blue-300 bg-white', YES: 'border-emerald-400 bg-emerald-50', NO: 'border-red-300 bg-red-50',
  "CAN'T TELL": 'border-amber-400 bg-amber-50', 'NOT IN BROCHURE': 'border-amber-400 bg-amber-50',
};
const NAMES: Record<string, string> = { ASK: 'Question', YES: 'Yes', NO: 'No', "CAN'T TELL": "Can't tell", 'NOT IN BROCHURE': 'Not in the brochure' };

type StateNode = Node<{ state: State; start: boolean; on: boolean; here: boolean }, 'state'>;
type AnswerEdge = Edge<{ points: { x: number; y: number }[]; at: { x: number; y: number }; labels: string[]; on: boolean }, 'answer'>;

function StateCard({ data: { state, start, on, here } }: NodeProps<StateNode>) {
  return (
    <div className={`h-full rounded-lg border-2 px-3 py-2 text-xs text-zinc-900 ${COLORS[state.outcome]} ${on ? 'border-blue-600!' : ''} ${here ? 'ring-4 ring-blue-400' : ''}`} style={{ width: WIDTH }} title={state.text}>
      <Handle type="target" position={Position.Left} className="invisible" />
      <p className="font-semibold">{NAMES[state.outcome]}{start && ', start'}{here && ', the chat is here'}</p>
      <p className="line-clamp-5">{state.text}</p>
      <Handle type="source" position={Position.Right} className="invisible" />
    </div>
  );
}

function AnswerLine({ data, markerEnd, style }: EdgeProps<AnswerEdge>) {
  const { points: p, at, labels, on } = data!;
  const curve = p.slice(1, -1).map((a, i, inner) => { // through the layout's points, rounded at each one
    const next = i + 1 < inner.length ? { x: (a.x + inner[i + 1].x) / 2, y: (a.y + inner[i + 1].y) / 2 } : p[p.length - 1];
    return `Q ${a.x} ${a.y} ${next.x} ${next.y}`;
  });
  return (
    <>
      <BaseEdge path={`M ${p[0].x} ${p[0].y} ${curve.join(' ')}`} markerEnd={markerEnd} style={style} />
      <EdgeLabelRenderer>
        <div className={`absolute w-[130px] text-center text-[11px] leading-tight ${on ? 'font-semibold text-blue-800' : 'text-zinc-700'}`} style={{ zIndex: on ? 2 : 0, transform: `translate(-50%, -50%) translate(${at.x}px, ${at.y}px)` }}>
          <span className="bg-gray-50 box-decoration-clone px-1">{labels.join(', ')}</span>
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

const nodeTypes = { state: StateCard };
const edgeTypes = { answer: AnswerLine };

/** Which answer a tool call gave to a question, if any. */
function given(answers: Answer[], args: Record<string, unknown>, result: string) {
  return answers.find((a) => {
    const value = args[a.param];
    if (a.event) return result.includes(`"${a.event}"`) || result.includes(`(${a.event})`);
    if (value === undefined || value === '' || value === 'not_known') return !!a.unsaid;
    if (a.any) return true;
    if (a.min !== undefined) return Number(value) >= a.min && Number(value) <= a.max!;
    return a.is === value;
  });
}

/** The states one tool call went through, found from its arguments. It ends at the question the tool asked or at its answer. */
function walk(machine: Machine, call: { arguments: string }, result: string): string[] {
  const states = new Map(machine.states.map((s) => [s.id, s]));
  let args: Record<string, unknown> = {};
  try { args = JSON.parse(call.arguments || '{}'); } catch { /* the tool refused it too */ }
  const path = [machine.start];
  for (;;) {
    const state = states.get(path[path.length - 1])!;
    if (result.startsWith(`ASK: ${state.text}`)) return path;
    const answer = given(state.answers, args, result);
    if (!answer) return path;
    path.push(answer.to);
  }
}

function layout(machine: Machine) {
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({ rankdir: 'LR', nodesep: 18, ranksep: 40, edgesep: 14 });
  const height = (s: State) => 40 + 16 * Math.min(LINES, Math.ceil(s.text.length / 30));
  for (const s of machine.states) graph.setNode(s.id, { width: WIDTH, height: height(s) });
  const labels = new Map<string, string[]>(); // several answers can lead to the same state
  for (const s of machine.states) for (const a of s.answers) labels.set(`${s.id}>${a.to}`, [...(labels.get(`${s.id}>${a.to}`) ?? []), a.label]);
  for (const [key, all] of labels) {
    const [from, to] = key.split('>');
    graph.setEdge(from, to, { width: 134, height: 14 * Math.ceil(all.join(', ').length / 21), labelpos: 'c' });
  }
  dagre.layout(graph);
  return { graph, labels };
}

function Graph({ machine, path, onOpen }: { machine: Machine; path: string[]; onOpen: (state: State | null) => void }) {
  const flow = useReactFlow();
  const drawn = useMemo(() => layout(machine), [machine]);
  const { nodes, edges } = useMemo(() => {
    const here = path[path.length - 1];
    const taken = new Set(path.slice(1).map((id, i) => `${path[i]}>${id}`));
    return {
      nodes: machine.states.map((state): StateNode => {
        const n = drawn.graph.node(state.id);
        return { id: state.id, type: 'state', position: { x: n.x - n.width / 2, y: n.y - n.height / 2 }, width: n.width, height: n.height, data: { state, start: state.id === machine.start, on: path.includes(state.id), here: state.id === here } };
      }),
      edges: [...drawn.labels].map(([key, labels]): AnswerEdge => {
        const [source, target] = key.split('>');
        const e = drawn.graph.edge(source, target);
        const on = taken.has(key);
        const color = on ? '#2563eb' : '#a1a1aa';
        return { id: key, source, target, type: 'answer', zIndex: on ? 1 : 0, style: { stroke: color, strokeWidth: on ? 3 : 1.25 }, markerEnd: { type: MarkerType.ArrowClosed, color, width: on ? 10 : 16, height: on ? 10 : 16 }, data: { points: e.points, at: { x: e.x!, y: e.y! }, labels, on } };
      }),
    };
  }, [machine, path, drawn]);

  const here = path.join();
  useEffect(() => { // follow the chat; without one, show the whole graph
    const last = path.slice(-2).map((id) => ({ id }));
    const timer = setTimeout(() => void flow.fitView(last.length ? { nodes: last, maxZoom: 1, duration: 500, padding: 0.25 } : { padding: 0.1 }), 60);
    return () => clearTimeout(timer);
  }, [flow, machine, here]);

  return (
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes} minZoom={0.1} maxZoom={1.75} onNodeClick={(_, node) => onOpen(node.data.state)} onPaneClick={() => onOpen(null)} nodesDraggable={false} nodesConnectable={false} edgesFocusable={false} proOptions={{ hideAttribution: false }}>
      <Background />
      <Controls showInteractive={false} />
    </ReactFlow>
  );
}

const NO_PATH: string[] = [];

export default function StateMachine({ turns, practice }: { turns: Turn[]; practice: boolean }) {
  const [machines, setMachines] = useState<Machine[]>([]);
  const [problem, setProblem] = useState('');
  const [tool, setTool] = useState('check_eligibility');
  const [open, setOpen] = useState<State | null>(null); // the clicked box, shown in full
  useEffect(() => setOpen(null), [tool]);
  useEffect(() => { getMachines().then(setMachines, (error: Error) => setProblem(error.message)); }, []);

  const events = useMemo(() => turns.flatMap((turn) => turn.events), [turns]);
  const finished = events.filter((e): e is Extract<StreamEvent, { type: 'tool_result' }> => e.type === 'tool_result' && machines.some((m) => m.tool === e.tool));
  const count = finished.length;
  const latest = finished[count - 1]?.tool;
  useEffect(() => { if (latest) setTool(latest); }, [latest, count]); // go to the graph of the tool that was just used

  const machine = machines.find((m) => m.tool === tool);
  const path = useMemo(() => {
    const at = events.findLastIndex((e) => e.type === 'tool_result' && e.tool === tool);
    const result = events[at];
    if (!machine || practice || result?.type !== 'tool_result') return NO_PATH;
    const call = events.slice(0, at).findLast((e) => e.type === 'tool_call' && e.id === result.id);
    return call?.type === 'tool_call' ? walk(machine, call, result.result) : NO_PATH;
  }, [events, machine, tool, practice]);

  return (
    <div className="flex min-h-0 flex-1 flex-col max-md:h-[75dvh] max-md:flex-none">
      <div className="space-y-2 border-b border-gray-200 px-4 py-3">
        <div className="flex flex-wrap gap-2" role="group" aria-label="Which state machine">
          {machines.map((m) => (
            <button key={m.tool} type="button" aria-pressed={m.tool === tool} onClick={() => setTool(m.tool)}
              className={`rounded-md border px-3 py-1 text-sm ${m.tool === tool ? 'border-blue-600 bg-blue-50 font-semibold text-blue-800' : 'border-gray-300 text-zinc-700 hover:bg-gray-50'}`}>{m.title}</button>
          ))}
        </div>
        <p className="text-sm text-zinc-600">
          {practice ? 'These are the approved rules. The chat uses the practice rules, so its path is not shown.' : path.length ? 'The blue path is where this chat has got to.' : 'Drawn from the code. When a chat uses these rules, its path turns blue.'} Click a box to read all of it.
        </p>
      </div>
      {problem && <p role="alert" className="m-4 rounded-lg bg-red-50 p-3 text-sm text-red-800">{problem}</p>}
      <div className="min-h-0 flex-1 bg-gray-50">
        {machine && <ReactFlowProvider key={tool}><Graph machine={machine} path={path} onOpen={setOpen} /></ReactFlowProvider>}
      </div>
      {open && <p className="max-h-40 shrink-0 overflow-y-auto border-t border-gray-200 px-4 py-3 text-sm"><strong>{NAMES[open.outcome]}.</strong> {open.text}</p>}
    </div>
  );
}
