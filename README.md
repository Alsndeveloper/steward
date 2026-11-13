# AgentDesk

> One command in, many agents out — and nothing risky happens without your click.

A local-first multi-agent assistant built on the Claude Agent SDK. See
[PROJECT_SPEC.md](PROJECT_SPEC.md) for the full plan.

**Status:** Week 1 — core orchestrator (CLI).

## Quickstart

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[analyst,dev]"
python -m agentdesk "compare 3 Python web frameworks and chart their GitHub stars"
```

Auth: uses your Claude Code login, or `ANTHROPIC_API_KEY` in `.env` (see `.env.example`).
