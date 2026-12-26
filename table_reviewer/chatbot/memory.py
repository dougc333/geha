"""Facts that last from one chat to the next: remember(fact) and recall(query) over a JSON file.

Follows the memory design in assignment1-harness (cs329z_hw1/agent/memory.py): one memories.json per memory folder, the saved
facts loaded into the instructions when a chat starts, and recall searching the file with BM25. Here each simulated member has
their own folder, so one member's facts never reach another's chat.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

STORE = Path(__file__).parent / "memory_store"
FILENAME = "memories.json"
_PRIVATE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b(?:\d[ -]?){13,16}\b|\b\d{9}\b")  # Social Security, card and bank routing numbers


def folder(member_id: str) -> Path:
    return STORE / member_id


def load_facts(memory_dir: Path | None) -> list[str]:
    if memory_dir is None or not (path := memory_dir / FILENAME).exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))  # a damaged file is an error, not an empty memory


def remember(memory_dir: Path | None, fact: str, this_chat: list[str]) -> str:
    """Save one fact. Without a folder it is kept in `this_chat` only."""
    fact = fact.strip()
    if not fact:
        return "NOT SAVED: the fact was empty."
    if _PRIVATE.search(fact):
        return "NOT SAVED: it looks like a Social Security, card or bank number. Tell the member those are never saved."
    facts = load_facts(memory_dir) if memory_dir else this_chat
    if fact in facts:
        facts.remove(fact)  # said again, so it becomes the latest
    facts.append(fact)
    if memory_dir is None:
        return f"Remembered for this chat only, because we don't know who the member is: {fact}"
    memory_dir.mkdir(parents=True, exist_ok=True)
    (memory_dir / FILENAME).write_text(json.dumps(facts, indent=2, ensure_ascii=False), encoding="utf-8")
    return f"Remembered: {fact}"


def recall(memory_dir: Path | None, query: str, this_chat: list[str], k: int = 8) -> str:
    facts = load_facts(memory_dir) if memory_dir else this_chat
    if not facts:
        return "No memories stored yet."
    found = [facts[i] for i in _bm25(facts, query)[:k]] or facts[-k:]  # a broad question gets the latest facts
    return "Recalled memories:\n" + "\n".join(f"- {f}" for f in found)


def prompt(memory_dir: Path | None, max_facts: int = 30) -> str:
    """The block added to every agent's instructions when a chat starts."""
    facts = load_facts(memory_dir)[-max_facts:]
    return "\n\nSaved memories from earlier chats, oldest first:\n" + "\n".join(f"- {f}" for f in facts) if facts else ""


def clear(memory_dir: Path) -> None:
    (memory_dir / FILENAME).unlink(missing_ok=True)


def _bm25(facts: list[str], query: str, k1: float = 1.5, b: float = 0.75) -> list[int]:
    """Positions of the facts that share words with the query, best first."""
    words = [Counter(re.findall(r"[a-z0-9]+", f.lower())) for f in facts]
    average = sum(w.total() for w in words) / len(words)
    scores = [0.0] * len(facts)
    for term in set(re.findall(r"[a-z0-9]+", query.lower())):
        n = sum(term in w for w in words)
        idf = math.log(1 + (len(words) - n + 0.5) / (n + 0.5))
        for i, w in enumerate(words):
            scores[i] += idf * w[term] * (k1 + 1) / (w[term] + k1 * (1 - b + b * w.total() / average)) if w[term] else 0
    return sorted((i for i, s in enumerate(scores) if s > 0), key=lambda i: (-scores[i], i))
