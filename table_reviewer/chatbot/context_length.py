"""How long the text sent to the model is, and what fills it.

Counted as in assignment1-harness (tokens.py): 4 characters are one token, plus 4 for each message. It is an estimate; the
model provider's own count is shown beside it.
"""

from __future__ import annotations

import json
import math
from typing import Any


def tokens(text: str) -> int:
    return math.ceil(len(text) / 4)


def of_agent(agent: Any, instructions: str) -> dict[str, int]:
    """What an agent sends before anyone says anything: its instructions and the descriptions of its tools and handoffs."""
    tools = [{"name": t.name, "description": t.description, "parameters": t.params_json_schema} for t in agent.tools]
    handoffs = [f"transfer_to_{other.name} {other.handoff_description}" for other in agent.handoffs]
    return {"instructions": tokens(instructions), "tools": tokens(json.dumps(tools)) + sum(map(tokens, handoffs)) if tools or handoffs else 0}


def of_call(agent: Any, instructions: str, memories: str, items: list[Any]) -> dict[str, int]:
    """What fills one model call."""
    count = {**of_agent(agent, instructions.removesuffix(memories) if memories else instructions), "memories": tokens(memories), "messages": 0, "tool_results": 0}
    for item in items:
        item = item if isinstance(item, dict) else item.model_dump()
        if item.get("role"):
            content = item.get("content") or ""
            text = content if isinstance(content, str) else "".join(part.get("text") or "" for part in content)
            count["messages"] += tokens(text) + 4
        else:
            count["tool_results"] += tokens(str(item.get("arguments") or "") + str(item.get("output") or "")) + 4
    return {**count, "total": sum(count.values())}
