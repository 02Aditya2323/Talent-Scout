"""Running the graph: shared by the CLI and the web server.

A run is a thread. `run()` streams node updates until the graph pauses or ends; a
paused thread is continued with `run(..., resume=answer)`, which sends
Command(resume=answer) to the same thread so the checkpointer picks up where it stopped.
"""

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from langgraph.store.sqlite import SqliteStore
from langgraph.types import Command

from .graph import build_graph
from .state import ScoutContext


def open_store(path: str | None = None) -> SqliteStore:
    """Long-term memory that survives restarts: preferences per user."""
    path = path or os.getenv("SCOUT_DB", "data/scout.db")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    store = SqliteStore(sqlite3.connect(path, check_same_thread=False, isolation_level=None))
    store.setup()
    return store


class Scout:
    def __init__(self, store=None):
        self.graph = build_graph(store=store if store is not None else open_store())

    def run(
        self, thread_id: str, *, request: str | None = None, resume=None, context: ScoutContext
    ) -> Iterator[dict]:
        config = {"configurable": {"thread_id": thread_id}}
        payload = Command(resume=resume) if request is None else {"request": request}
        try:
            for chunk in self.graph.stream(payload, config, context=context, stream_mode="updates"):
                for node, update in chunk.items():
                    if node != "__interrupt__":
                        yield {"type": "step", "node": node, "detail": describe(node, update or {})}
        except Exception as exc:  # surface the failure; the thread stays resumable
            yield {"type": "error", "message": f"{exc.__class__.__name__}: {exc}"}
            return

        state = self.graph.get_state(config)
        if state.interrupts:
            yield {"type": "interrupt", "value": state.interrupts[0].value}
        elif brief := state.values.get("brief"):
            yield {
                "type": "done",
                "brief": brief.model_dump(mode="json"),
                "markdown": state.values["markdown"],
            }

    def values(self, thread_id: str) -> dict:
        return self.graph.get_state({"configurable": {"thread_id": thread_id}}).values


def describe(node: str, u: dict) -> str:
    """One line per step for the progress view."""
    if node == "intake":
        prefs = u.get("prefs")
        return f"Loaded saved preferences: {prefs}" if prefs else "No saved preferences yet"
    if node == "assess":
        a = u["assessment"]
        where = a.location or f"all of {a.country.upper()}"
        if a.is_clear:
            return f"Request is clear: {a.role} in {where}"
        return f"Request is ambiguous, asking {len(a.questions)} question(s)"
    if node == "clarify":
        return "Answers received, re-reading the request"
    if node == "plan":
        p = u["plan"]
        where = p.location or p.country.upper()
        return f"Plan: {', '.join(p.titles)} in {where}, last {p.max_days_old} days"
    if node == "review_plan":
        return (u.get("notes") or ["Plan approved"])[0]
    if node == "fetch":
        calls = u["messages"][-1].tool_calls
        return f"Attempt {u['attempt']}: model chose {len(calls)} searches"
    if node == "search":
        return f"Ran {len(u.get('messages', []))} job searches in parallel"
    if node == "collect":
        return (
            f"{u['fetched']} postings fetched, {len(u['candidates'])} match by title after dedupe"
        )
    if node == "tally":
        return (u.get("notes") or ["Counted the relevant postings"])[0]
    if node == "broaden":
        return u["notes"][0]
    if node == "analyse_batch":
        tags = u.get("tags", {}).values()
        kept = sum(t.relevant for t in tags)
        return f"Tagged {len(tags)} postings, {kept} are the requested role"
    if node == "measure":
        m = u["market"]
        n = m.facts[0].postings
        return f"Computed {len(m.facts)} facts from {n} relevant postings; outlook {m.outlook}"
    if node == "write_brief":
        return "Drafted the brief"
    if node == "check_brief":
        problems = u.get("feedback")
        return (
            f"Grounding check failed ({len(problems)}), rewriting"
            if problems
            else "Grounding check passed"
        )
    if node == "finish":
        return "Saved as JSON and Markdown"
    return node
