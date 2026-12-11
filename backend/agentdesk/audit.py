"""Audit log: an append-only record of every tool call, in SQLite.

Answers "who did what, when, what did the policy say, who approved it, how long
did it take?". There is deliberately no method to edit inputs or delete rows.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .policy import Decision

# Data minimisation: store a summary of each input, not whole files or email bodies.
MAX_INPUT_CHARS = 2000

SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_use_id TEXT UNIQUE NOT NULL,
    started_at  TEXT NOT NULL,
    profile     TEXT NOT NULL,
    agent       TEXT NOT NULL,
    tool        TEXT NOT NULL,
    input_json  TEXT NOT NULL,
    verdict     TEXT NOT NULL,
    rule        TEXT NOT NULL,
    reason      TEXT NOT NULL,
    approved_by TEXT,
    status      TEXT NOT NULL,
    duration_ms REAL
)
"""


class AuditLog:
    def __init__(self, path: Path | str, profile: str) -> None:
        self.profile = profile
        self._conn = sqlite3.connect(path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(SCHEMA)
        self._conn.commit()
        self._started: dict[str, float] = {}

    def record_start(
        self,
        tool_use_id: str,
        agent: str,
        tool: str,
        tool_input: dict[str, Any],
        decision: Decision,
        approved_by: str | None = None,
    ) -> None:
        """Log a call as the policy decided it. Blocked calls are logged too."""
        blocked = decision.verdict == "deny" or approved_by == "denied"
        self._conn.execute(
            "INSERT INTO tool_calls (tool_use_id, started_at, profile, agent, tool, "
            "input_json, verdict, rule, reason, approved_by, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                tool_use_id,
                datetime.now(UTC).isoformat(timespec="seconds"),
                self.profile,
                agent,
                tool,
                summarise_input(tool_input),
                decision.verdict,
                decision.rule,
                decision.reason,
                approved_by,
                "blocked" if blocked else "running",
            ),
        )
        self._conn.commit()
        if not blocked:
            self._started[tool_use_id] = time.monotonic()

    def record_finish(self, tool_use_id: str, status: str = "ok") -> None:
        started = self._started.pop(tool_use_id, None)
        if started is None:
            return
        self._conn.execute(
            "UPDATE tool_calls SET status = ?, duration_ms = ? "
            "WHERE tool_use_id = ? AND status = 'running'",
            (status, (time.monotonic() - started) * 1000, tool_use_id),
        )
        self._conn.commit()

    def find_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM tool_calls ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        self._conn.close()


def summarise_input(tool_input: dict[str, Any]) -> str:
    text = json.dumps(tool_input, sort_keys=True, default=str)
    if len(text) <= MAX_INPUT_CHARS:
        return text
    return text[:MAX_INPUT_CHARS] + f"... [truncated, {len(text)} chars]"
