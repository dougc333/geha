"""The chatbot's web server.   .venv/bin/python -m uvicorn chatbot.app:app --host 127.0.0.1 --port 8701"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from agents import RunHooks, Runner
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from chatbot import claims, context_length, data, enrollment, members, memory, states
from chatbot.agent import _NAME, MODEL, Conversation, agent, today
from chatbot.plan_year import years_in
from chatbot.suggest import next_steps
from chatbot.team import AGENTS, INSTRUCTIONS, memory_dir

if not MODEL:
    raise RuntimeError(f"No AI model is set. {data.REVIEWER / '.env'} needs OPENAI_BASE_URL, OPENAI_API_KEY and OPENAI_AGENT_MODEL.")
data.connect().close()  # refuse to start without reviewed data

app = FastAPI(title="GEHA Dental Chatbot")
_SESSIONS: dict[str, dict[str, Any]] = {}  # kept in memory only
RUN_CONFIG = None  # fixed_chats/record.py sets this to use fixed replies instead of the AI model
MODES = {"simple": [agent], "multi": AGENTS}  # the first agent in each list takes the first message


class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str
    mode: Literal["simple", "multi"] = "simple"  # fixed by a conversation's first message
    member_id: str = ""  # multi-agent mode only: the simulated member who is chatting, also fixed by the first message
    practice_rules: bool = False  # debugging only: also use the unreviewed test copy of the 2027 rules


class Steps(RunHooks[Conversation]):
    """Reports each step of a run as it happens."""

    def __init__(self, send):
        self.send, self.started, self.last = send, {}, ("", "")  # last: the latest tool and its result

    def _ms(self, key: str) -> int:
        return round((time.monotonic() - self.started.pop(key, time.monotonic())) * 1000)

    async def on_llm_start(self, context, agent, system_prompt, input_items) -> None:
        self.started["llm"] = time.monotonic()
        self.send(type="thinking", agent=agent.name, context_length=context_length.of_call(agent, system_prompt or "", context.context.memories, input_items))

    async def on_llm_end(self, context, agent, response) -> None:
        self.send(type="thought", agent=agent.name, ms=self._ms("llm"), tokens_in=response.usage.input_tokens, tokens_out=response.usage.output_tokens)

    async def on_handoff(self, context, from_agent, to_agent) -> None:
        self.send(type="handoff", source=from_agent.name, target=to_agent.name)

    async def on_tool_start(self, context, agent, tool) -> None:
        call = getattr(context, "tool_call_id", tool.name)
        self.started[call] = time.monotonic()
        self.send(type="tool_call", id=call, tool=tool.name, arguments=getattr(context, "tool_arguments", ""))

    async def on_tool_end(self, context, agent, tool, result) -> None:
        call = getattr(context, "tool_call_id", tool.name)
        if tool.name not in ("remember", "recall") or "this chat only" in str(result):
            self.last = (tool.name, str(result))
        self.send(type="tool_result", id=call, tool=tool.name, ms=self._ms(call), result=str(result))
        self.send(type="context", context=_context(context.context))


def _context(about: Conversation) -> dict[str, Any]:
    return {**({"today": now.isoformat()} if (now := today()) else {}), **asdict(about), "memories": memory.load_facts(memory_dir(about)) if about.member else about.this_chat}


async def _run(req: ChatRequest) -> AsyncIterator[dict[str, Any]]:
    """One message: its steps as they happen, then the reply or an error."""
    sid = req.session_id or uuid.uuid4().hex[:12]
    if sid not in _SESSIONS:
        member = members.find(req.member_id) if req.mode == "multi" else None
        about = Conversation(member=members.card(member), signed_in=True, memories=memory.prompt(memory.folder(member["member_id"]))) if member else Conversation()
        _SESSIONS[sid] = {"items": [], "asked": [], "about": about, "agent": MODES[req.mode][0]}
    session = _SESSIONS[sid]
    about: Conversation = session["about"]
    about.years_stated += [y for y in years_in(req.message, today()) if y not in about.years_stated]
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    send = lambda **event: queue.put_nowait(event)  # noqa: E731

    async def work() -> None:
        enrollment.PRACTICE_RULES.set(req.practice_rules)
        steps = Steps(send)
        try:
            result = await Runner.run(session["agent"], [*session["items"], {"role": "user", "content": req.message}], context=about, max_turns=15, hooks=steps, run_config=RUN_CONFIG)
            session["items"], session["agent"] = result.to_input_list(), result.last_agent  # the same specialist takes the next message
            session["asked"].append(req.message)
            send(type="reply", text=str(result.final_output), suggestions=next_steps(*steps.last, about, session["asked"], req.mode == "multi"))
        except Exception as problem:  # shown in the chat; the conversation so far is kept
            send(type="error", text=f"{type(problem).__name__}: {problem}")
        finally:
            queue.put_nowait(None)

    yield {"type": "start", "session_id": sid, "agent": session["agent"].name, "context": _context(about)}
    task = asyncio.create_task(work())
    try:
        while (event := await queue.get()) is not None:
            yield event
    finally:
        task.cancel()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/api/status")
def status() -> dict[str, Any]:
    """What reviewed data the chatbot has now, and saved box changes it doesn't have yet."""
    try:
        return data.status()
    except data.DataError as problem:
        raise HTTPException(status_code=503, detail=str(problem)) from problem


@app.get("/api/agents")
def agents() -> dict[str, list[dict[str, Any]]]:
    """The agents in each mode. Each agent is shown as the model sees it: instructions, tools with their arguments, and who it can hand over to."""
    return {mode: [{
        "name": agent.name, "description": agent.handoff_description, "model": _NAME, "instructions": instructions,
        "context_length": context_length.of_agent(agent, instructions),
        "tools": [{"name": t.name, "description": t.description, "parameters": t.params_json_schema.get("properties", {})} for t in agent.tools],
        "handoffs": [other.name for other in agent.handoffs],
    } for agent in team for instructions in [INSTRUCTIONS[agent.name] if mode == "multi" else agent.instructions]] for mode, team in MODES.items()}


@app.get("/api/states")
def state_machines() -> list[dict[str, Any]]:
    """The four enrollment tools as state machines, worked out from the code."""
    return states.machines()


@app.get("/api/claims")
def simulated_claims() -> list[dict[str, Any]]:
    """The six made-up claims."""
    return claims.CLAIMS


@app.get("/api/members")
def simulated_members() -> list[dict[str, Any]]:
    """The seven made-up members, with what each has used."""
    return [members.card(m) for m in members.MEMBERS]


def _member_folder(member_id: str) -> Path:
    if (member := members.find(member_id)) is None:
        raise HTTPException(status_code=422, detail=f"There is no simulated member {member_id}.")
    return memory.folder(member["member_id"])


@app.get("/api/memory/{member_id}")
def saved_memories(member_id: str) -> list[str]:
    return memory.load_facts(_member_folder(member_id))


@app.delete("/api/memory/{member_id}")
def clear_memories(member_id: str) -> list[str]:
    memory.clear(_member_folder(member_id))
    return []


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    """One JSON object per line, sent as each step happens."""
    async def lines() -> AsyncIterator[str]:
        async for event in _run(req):
            yield json.dumps(event, ensure_ascii=False) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.post("/api/chat")
async def chat(req: ChatRequest) -> dict[str, Any]:
    out: dict[str, Any] = {"steps": [], "error": False}
    async for e in _run(req):
        if e["type"] == "start":
            out["session_id"] = e["session_id"]
        elif e["type"] == "tool_call":
            out["steps"].append({"tool": e["tool"], "asked": e["arguments"]})
        elif e["type"] == "tool_result":
            out["steps"].append({"answer": e["result"]})
        elif e["type"] in ("reply", "error"):
            out |= {"reply": e["text"] if e["type"] == "reply" else f"Error: {e['text']}", "error": e["type"] == "error"}
    return out


@app.post("/api/reset")
def reset(session_id: str) -> dict[str, bool]:
    _SESSIONS.pop(session_id, None)
    return {"ok": True}
