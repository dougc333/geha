"""Records the fixed chats in chats.json for the website, which plays them back without a server or an AI model.

cd table_reviewer
.venv/bin/python -m chatbot.fixed_chats.record

Free: no AI model is called. chats.json fixes each request, the tools used for it and the reply. The tools really run, on the
reviewed data, so what they return is real. A chat isn't recorded if a tool can't be used that way, or if a reply has a number
that no tool returned. Run it again after changing chats.json or the reviewed data.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

os.environ.setdefault("OPENAI_AGENT_MODEL", "fixed replies")  # the app refuses to start without a name; it is never called

from agents import Model, ModelResponse, RunConfig, Usage  # noqa: E402
from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText  # noqa: E402

from chatbot import app, memory  # noqa: E402

CHATS = Path(__file__).parent / "chats.json"
OUT = Path(__file__).resolve().parents[2] / "agent_ui" / "public" / "fixed_chats.json"
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


class Fixed(Model):
    """Stands in for the AI model: gives the next fixed step each time it is asked."""

    def __init__(self) -> None:
        self.steps: list[Any] = []

    async def get_response(self, *args: Any, **kwargs: Any) -> ModelResponse:
        step, n = self.steps.pop(0), len(self.steps)
        if isinstance(step, str):
            text = ResponseOutputText(type="output_text", text=step, annotations=[])
            item: Any = ResponseOutputMessage(id="fixed", type="message", role="assistant", status="completed", content=[text])
        else:
            name, arguments = step
            item = ResponseFunctionToolCall(type="function_call", call_id=f"{name}-{n}", name=name, arguments=json.dumps(arguments))
        return ModelResponse(output=[item], usage=Usage(), response_id=None)

    def stream_response(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError


async def record(chat: dict[str, Any], model: Fixed) -> dict[str, Any]:
    session, turns, seen = None, [], chat["member"]
    for turn in chat["turns"]:
        model.steps = [*turn["steps"], turn["reply"]]
        request = app.ChatRequest(session_id=session, message=turn["request"], mode=chat["mode"], member_id=chat["member"])
        events = [e async for e in app._run(request)]
        session = events[0]["session_id"]
        seen += " " + turn["request"] + " " + " ".join(e["result"] for e in events if e["type"] == "tool_result")
        if events[-1]["type"] == "error":
            raise ValueError(events[-1]["text"])
        if model.steps:
            raise ValueError(f"{len(model.steps)} steps were left over after: {turn['request']}")
        if failed := [e["result"] for e in events if e["type"] == "tool_result" and e["result"].startswith("The tool failed")]:
            raise ValueError(failed[0])
        if new := set(NUMBER.findall(turn["reply"])) - set(NUMBER.findall(seen)):
            raise ValueError(f"No tool returned {', '.join(sorted(new))}, but the reply says it: {turn['reply']}")
        # "thought" holds the model's time and token counts, and there is no model here
        turns.append({"message": turn["request"], "events": [{**e, "session_id": chat["id"]} if e["type"] == "start" else e for e in events if e["type"] != "thought"]})
    return {**{k: chat[k] for k in ("id", "title", "mode", "member")}, "turns": turns}


async def main() -> int:
    model, recorded, failed = Fixed(), [], 0
    app.RUN_CONFIG = RunConfig(model=model, tracing_disabled=True)
    chats = json.loads(CHATS.read_text(encoding="utf-8"))
    for chat in chats:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(memory, "STORE", Path(tmp)):  # saved memories of real chats stay out
            try:
                recorded.append(await record(chat, model))
                print(f"recorded  {chat['title']}")
                if "-v" in sys.argv:
                    for t in recorded[-1]["turns"]:
                        print("\n>>", t["message"], *(f"\n   [{e['tool']}] {e['result']}" for e in t["events"] if e["type"] == "tool_result"), "\n<<", t["events"][-1]["text"])
            except ValueError as problem:
                failed += 1
                print(f"FAILED    {chat['title']}\n          {problem}")
    if failed:
        print(f"\n{failed} of {len(chats)} chats failed, so {OUT.name} was not changed.")
        return 1
    agents = {mode: [{**a, "model": "none, fixed replies"} for a in team] for mode, team in app.agents().items()}
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"agents": agents, "status": app.status(), "states": app.state_machines(), "claims": app.simulated_claims(), "members": app.simulated_members(), "chats": recorded}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n{len(recorded)} chats written to {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
