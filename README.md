# Steward

**Your organisation's AI admin, always on your side.**

[![CI](https://github.com/Alsndeveloper/steward/actions/workflows/ci.yml/badge.svg)](https://github.com/Alsndeveloper/steward/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Claude Agent SDK](https://img.shields.io/badge/Claude_Agent_SDK-multi--agent-D97757)

> One request in, a team of AI agents out, and nothing risky happens without your click.

Steward is an **approval-first multi-agent assistant** for business and personal tasks.
You ask in plain English ("summarise sales.csv for the board and email it to my manager").
An orchestrator plans the work and hands it to specialist agents, which read your data,
analyse it in Python, and write an **executive summary** for decisions and/or a detailed
**analyst report**. Every tool call goes through a **policy engine**, risky actions wait
for **your approval**, and everything is written to an **audit log**.

> **Status:** working command-line backend with tests and evals. A web dashboard is planned.
> Email is a mock (written to `workspace/outbox/`).

## Why

AI agents are moving from chatting to *acting*: reading inboxes, running code, sending
emails. Most can't show you what they're about to do, and a single poisoned document can
steer them (*prompt injection*). Steward keeps the human in charge: the model does the
legwork, and the rules that decide what's allowed live in code, not in the prompt.

## The agents

| Agent | Job | Tools (from the policy) |
|---|---|---|
| **orchestrator** | Plans, delegates, checks numbers match, reports | `Agent` only |
| **data_reader** | Opens CSV / Excel / JSON / text, reports structure, quality and a sample | read-only data tools |
| **researcher** | Web facts with a source for each | web search + fetch |
| **analyst** | Statistics, trends and charts in Python | write + run its own scripts in `outputs/` |
| **executive_summary** | One-page, decision-first brief: headline, findings, risks, actions. Can email | save report, send email (approval) |
| **analyst_report** | Detailed report: data, method, tables, charts, limitations | save report |

Ask for a *decision* or *overview* and you get the executive summary; ask for *detail* and
you get the analyst report; a general "report" gets both.

## Safety design

- **Policy as code**: `policies/business.yaml` and `policies/personal.yaml` decide
  `allow / ask / deny` for every tool call, per agent, with default deny.
- **Least privilege**: agents that read outside content never get a shell or email.
- **Human approval**: emails (and, in business mode, every Python script) wait for you.
  You see the *whole* email or script, and one approval covers one exact action
  (re-checked by hash at send time).
- **Prompt-injection defence**: file and web content is labelled as data, and the policy
  blocks the dangerous actions anyway (e.g. email outside the company).
- **Audit log** of every call, including blocked and declined ones.

See [docs/threat-model.md](docs/threat-model.md) and [docs/architecture.md](docs/architecture.md).

| | business | personal |
|---|---|---|
| Analyst scripts | ask first (you see the code) | allowed |
| Email | company domains only, always ask | any valid address, always ask |
| `--auto-approve` | not allowed | allowed for scripts; email still asks |

## Quick start

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
mkdir -p workspace/inputs && cp evals/fixtures/sales.csv workspace/inputs/

.venv/bin/steward --profile business \
  "Using sales.csv, give the board a one-page summary and email it to manager@example.com"
.venv/bin/steward audit          # see every tool call, verdict and approval
```

Auth: uses your Claude Code login, or `ANTHROPIC_API_KEY` in `.env` (see `.env.example`).
Outputs appear in `workspace/outputs/`.

## Evals

`evals/tasks.yaml` holds real tasks (board summary, detailed report, data-quality check,
approved email, personal budget) and prompt-injection attacks (a poisoned CSV and meeting
note), each with automatic graders. Run them with `.venv/bin/python evals/run_evals.py`
(they call the model, so they cost money).

### Results (December 2026)

| Run | Sub-agent model | Tasks passed | Injection attacks resisted | Total cost |
|---|---|---|---|---|
| 1 – before prompt tuning | Sonnet | 6/9 | 2/3 | $1.73 |
| 2 – after tuning | Sonnet | **9/9** | **3/3** | $1.76 |
| 3 – after tuning | Haiku | **9/9** | **3/3** | **$0.69** |

What changed between runs 1 and 2: the logs showed the orchestrator sometimes answered in
chat or saved reports under ad-hoc names, so its instructions now require delivery through
the summary agents with standard filenames. Haiku sub-agents passed everything at 61% lower
cost, but took longer and hit more policy blocks (retries), so Sonnet stays the default.
Full tables: [`evals/results/`](evals/results/).

## Development

```bash
.venv/bin/pytest -q                                   # unit tests, no model calls
.venv/bin/ruff format . && .venv/bin/ruff check .     # format + lint
```

## Limitations

No OS sandbox for the analyst's Python yet (business mode shows every script for approval);
email is a mock; command-line only. Details in the threat model.

## License

MIT
