"""Paths and model settings shared by every module."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = REPO_ROOT / "policies"

ORCHESTRATOR_MODEL = os.environ.get("AGENTDESK_ORCHESTRATOR_MODEL", "claude-sonnet-5-5")
SUBAGENT_MODEL = os.environ.get("AGENTDESK_SUBAGENT_MODEL", "sonnet")
# PostgreSQL audit log when set (postgresql://...); otherwise SQLite in the workspace.
DATABASE_URL = os.environ.get("DATABASE_URL") or None


@dataclass(frozen=True)
class Workspace:
    """The only folders agents may touch. Everything lives under one root (git-ignored)."""

    root: Path

    @property
    def inputs(self) -> Path:
        return self.root / "inputs"

    @property
    def outputs(self) -> Path:
        return self.root / "outputs"

    @property
    def outbox(self) -> Path:
        return self.root / "outbox"

    @property
    def db_path(self) -> Path:
        return self.root / "agentdesk.db"

    def create(self) -> Workspace:
        for folder in (self.root, self.inputs, self.outputs, self.outbox):
            folder.mkdir(parents=True, exist_ok=True)
        return self


DEFAULT_WORKSPACE = Workspace(
    Path(os.environ.get("AGENTDESK_WORKSPACE", REPO_ROOT / "workspace")).resolve()
)
