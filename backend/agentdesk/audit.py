"""Audit log: a permanent record of every tool call. YOU write this file (Week 1).

Goal: every time any agent uses a tool, save one row to a SQLite database so you
can answer "who did what, when, and how long did it take?"

The orchestrator already calls these two functions for you:
    - start_tool_call(...)   from the PreToolUse hook  (just BEFORE a tool runs)
    - finish_tool_call(...)  from the PostToolUse hook (just AFTER it finishes)

Suggested steps (do them one at a time, run the tests after each):

1. Import the standard-library `sqlite3`, `json` and `time` modules.
   No pip install needed: SQLite is built into Python.

2. Decide the table columns. Spec, Week 1: timestamp, agent, tool, input, duration.
   Hint: also store `tool_use_id`. It is the key that links the "start" event
   to the matching "finish" event.

3. Write `init_db(path)`: connect, run `CREATE TABLE IF NOT EXISTS ...`, and
   return the connection.

4. Write `start_tool_call`: INSERT a row with the start time
   (use time.time()) and the tool input as JSON text (json.dumps).

5. Write `finish_tool_call`: UPDATE the row WHERE tool_use_id = ?, setting
   duration_ms = (now - start) * 1000.
   Always use `?` placeholders, never f-strings, in SQL. (Why? Ask me, and
   look up "SQL injection".)

6. Write `recent_calls(limit)`: SELECT the newest rows. The CLI prints these
   at the end of a run, so you can SEE the delegation.

Stuck? Ask Mini-JARVIS to explain a step. Don't ask it to write the code.
"""

from __future__ import annotations

from typing import Any

DB_PATH = "agentdesk.db"  # git-ignored (*.db in .gitignore)


def init_db(path: str = DB_PATH) -> Any:
    """Create the database and the tool_calls table if they don't exist."""
    # TODO(Alan): step 3
    return None


def start_tool_call(
    tool_use_id: str, agent: str, tool: str, tool_input: dict[str, Any]
) -> None:
    """Record that a tool call is about to start."""
    # TODO(Alan): step 4
    pass


def finish_tool_call(tool_use_id: str) -> None:
    """Record that a tool call finished, and how long it took."""
    # TODO(Alan): step 5
    pass


def recent_calls(limit: int = 20) -> list[dict[str, Any]]:
    """Return the newest audit rows (newest first)."""
    # TODO(Alan): step 6
    return []
