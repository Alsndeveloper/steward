"""Audit log: an append-only record of every tool call.

Answers "who did what, when, what did the policy say, who approved it, how long
did it take?". There is deliberately no method to edit inputs or delete rows.

Two backends with the same table:
- SQLite (default): a file in the workspace, nothing to install.
- PostgreSQL: used when given a postgresql:// URL (DATABASE_URL in .env).
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .policy import Decision

try:  # optional dependency: pip install -e ".[postgres]"
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover - exercised only without the extra installed
    psycopg = None
    dict_row = None

# Data minimisation: store a summary of each input, not whole files or email bodies.
MAX_INPUT_CHARS = 2000
POSTGRES_SCHEMES = ("postgresql://", "postgres://")
SQLITE_SUFFIXES = (".db", ".sqlite", ".sqlite3")

COLUMNS = """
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
    duration_ms {real}
"""
SQLITE_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS tool_calls (\n"
    "    id INTEGER PRIMARY KEY AUTOINCREMENT," + COLUMNS.format(real="REAL") + ")"
)
POSTGRES_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS tool_calls (\n"
    "    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,"
    + COLUMNS.format(real="DOUBLE PRECISION")
    + ")"
)


class AuditConfigError(ValueError):
    """The audit target can't be used (e.g. PostgreSQL URL without psycopg installed)."""


def is_postgres_url(target: Path | str) -> bool:
    return isinstance(target, str) and target.lower().startswith(POSTGRES_SCHEMES)


def get_audit_target(database_url: str | None, workspace: Any) -> Path | str:
    """The one place that decides where the audit log lives. Anything that isn't a
    postgresql:// URL is refused, so a typo can't silently create a stray SQLite file."""
    if not database_url:
        return workspace.db_path
    if is_postgres_url(database_url):
        return database_url
    raise AuditConfigError("DATABASE_URL must start with postgresql:// (or be unset for SQLite)")


class AuditLog:
    def __init__(self, target: Path | str, profile: str) -> None:
        """`target` is a SQLite file path or a postgresql:// URL."""
        self.profile = profile
        self._started: dict[str, float] = {}
        self.is_postgres = is_postgres_url(target)
        if self.is_postgres:
            if psycopg is None:
                raise AuditConfigError('PostgreSQL needs psycopg: pip install -e ".[postgres]"')
            try:
                # autocommit: a failed insert never leaves an aborted transaction behind.
                self._conn = psycopg.connect(str(target), row_factory=dict_row, autocommit=True)
                self._conn.execute(POSTGRES_SCHEMA)
            except psycopg.Error as exc:
                # Class name only: the URL may contain a password.
                raise AuditConfigError(
                    f"cannot connect to the audit database ({exc.__class__.__name__})"
                ) from None
        else:
            if not str(target).endswith(SQLITE_SUFFIXES):
                raise AuditConfigError("SQLite audit file must end in .db, .sqlite or .sqlite3")
            self._conn = sqlite3.connect(target)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute(SQLITE_SCHEMA)
            self._conn.commit()

    def _execute(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        """Run one statement. Queries use ? placeholders, swapped to %s for psycopg, so SQL in
        this file must never contain a literal ? or % (values always go in as params)."""
        if self.is_postgres:
            return self._conn.execute(sql.replace("?", "%s"), params)
        cursor = self._conn.execute(sql, params)
        self._conn.commit()
        return cursor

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
        self._execute(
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
        if not blocked:
            self._started[tool_use_id] = time.monotonic()

    def record_finish(self, tool_use_id: str, status: str = "ok") -> None:
        started = self._started.pop(tool_use_id, None)
        if started is None:
            return
        self._execute(
            "UPDATE tool_calls SET status = ?, duration_ms = ? "
            "WHERE tool_use_id = ? AND status = 'running'",
            (status, (time.monotonic() - started) * 1000, tool_use_id),
        )

    def find_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._execute(
            "SELECT * FROM tool_calls ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(row) for row in rows]

    def count_rows(self) -> int:
        row = self._execute("SELECT COUNT(*) AS n FROM tool_calls").fetchone()
        return int(row["n"])

    def close(self) -> None:
        self._conn.close()


def summarise_input(tool_input: dict[str, Any]) -> str:
    text = json.dumps(tool_input, sort_keys=True, default=str)
    if len(text) <= MAX_INPUT_CHARS:
        return text
    return text[:MAX_INPUT_CHARS] + f"... [truncated, {len(text)} chars]"
