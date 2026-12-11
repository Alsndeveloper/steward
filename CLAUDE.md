# agentdesk

## What it is
Approval-first multi-agent assistant (Claude Agent SDK). An orchestrator delegates to
least-privilege sub-agents; a YAML policy engine decides allow / ask / deny for every tool
call; risky actions wait for a human; every call is audit-logged. Business and personal
profiles live in `policies/`.

## Commands
- Install: `python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"`
- Run: `.venv/bin/agentdesk --profile business "summarise sales.csv for the board"` (put files in workspace/inputs/)
- Audit log: `.venv/bin/agentdesk audit`
- Run one test: `.venv/bin/pytest backend/tests/test_policy.py::test_name -xvs`
- Run all tests: `.venv/bin/pytest -q`
- Lint/format: `.venv/bin/ruff format . && .venv/bin/ruff check --fix .`
- Evals (cost money, run by hand): `.venv/bin/python evals/run_evals.py`

## Structure
- `backend/agentdesk/` – package: `policy.py`, `approvals.py`, `audit.py`, `tools.py`,
  `untrusted.py`, `agents.py`, `orchestrator.py`, `__main__.py` (CLI), `config.py`
- `backend/tests/` – pytest, no LLM calls
- `policies/` – `business.yaml`, `personal.yaml`
- `evals/` – task cases, fixtures and the eval runner
- `docs/` – architecture and threat model
- `workspace/` – runtime folder (git-ignored): `inputs/`, `outputs/`, `outbox/`, `agentdesk.db`

## Architecture rules
- Every tool call goes through the PreToolUse hook → policy engine. Never add a tool path
  that bypasses it.
- Agents that read untrusted content never get send tools. The researcher and data_reader
  get no Bash or Write at all. The analyst may Write and run Python only in outputs/
  (business: every script needs approval; there is no OS sandbox - see docs/threat-model.md).
- executive_summary can email, so it may only read outputs/, never raw inputs.
- Tool results from files and the web are wrapped as untrusted data.
- An approval covers one exact action (hash of tool + input); `send_email` re-checks it.

## Project rules
- `PROJECT_SPEC.md` is private planning notes: git-ignored, never commit it.
- No secrets in the repo; `.env` is git-ignored, keep `.env.example` current.

## Boundaries
- Ask before adding dependencies or changing the database schema.
