# Architecture

```
 You ──► agentdesk CLI ──► Orchestrator (Claude Agent SDK, plans + delegates only)
                               │ Agent tool
        ┌──────────────┬───────┴──────┬──────────────┬───────────────────┐
   data_reader     researcher      analyst     executive_summary   analyst_report
   list/read data  web search      Python +    1-page brief,       detailed report
   (read-only)     + fetch         charts      email (approval)
        │               │             │               │                   │
        └───────────────┴─────────────┴───────┬───────┴───────────────────┘
                                              ▼
              PreToolUse gate (every call, every agent)
              policy.yaml → allow │ ask → human approval │ deny
                                              ▼
                       audit log (SQLite)   +   tools (MCP in-process)
```

## Request flow

1. `agentdesk --profile business "..."` builds a `Session` (policy + workspace + approver).
2. The orchestrator plans and delegates with the `Agent` tool. The gate only lets it start the
   five AgentDesk agents, and never with a different model.
3. Each sub-agent call goes through `Session.check_tool_call`:
   policy decision → (if *ask*) human approval → audit row → allow or deny.
4. Tool results from files, the web and `Read` carry an "untrusted data" notice.
5. `record_tool_result` closes the audit row (ok / error).
6. Outputs land in `workspace/outputs/`; emails in `workspace/outbox/` (mock).

## Business vs personal

| | business | personal |
|---|---|---|
| Analyst scripts | ask (you see the code) | allowed |
| Email | company domains only, always ask | any valid address, always ask |
| `--auto-approve` | refused | allowed (scripts only; email still asks) |

## Agents (how they are "trained")

The model isn't fine-tuned. Each agent's behaviour comes from
1. its **instructions** (`agents.py`),
2. the **tools** the policy gives it,
3. **evals** (`evals/tasks.yaml`) that check real outcomes. Prompts are changed when an eval
   or the audit log shows wasted or wrong steps, then the evals are re-run.
