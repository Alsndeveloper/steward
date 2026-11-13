"""The orchestrator: takes one request, delegates to sub-agents, reports back.

Flow: plan -> delegate (Agent tool) -> verify -> report.
Two hooks run on EVERY tool call:
    PreToolUse  -> week1_guard (least-privilege check) + audit start
    PostToolUse -> audit finish
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    HookContext,
    HookMatcher,
    ResultMessage,
    TextBlock,
    ToolUseBlock,
    query,
)

from . import audit
from .agents import AGENT_TOOLS, AGENTS, ORCHESTRATOR_TOOLS

MODEL = "claude-opus-5-5"

# Sub-agents may only create and run files in here (git-ignored).
WORKSPACE = Path(__file__).resolve().parents[2] / "workspace"

SHELL_METACHARACTERS = (";", "&", "|", ">", "<", "$", "`", "\n")

ORCHESTRATOR_PROMPT = """You are the AgentDesk orchestrator.
You never do the work yourself: you plan, delegate, check, and report.

1. Break the user's request into short numbered steps.
2. Delegate each step to a sub-agent with the Agent tool:
   - researcher: web searches and reading pages
   - analyst: calculations, Python scripts, charts
   Pass each agent everything it needs (e.g. give the analyst the researcher's numbers).
3. Check the results make sense before reporting.
4. Finish with a short summary: what was done, which files were created.
"""


def _deny(reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


async def week1_guard(
    input_data: dict[str, Any], tool_use_id: str | None, context: HookContext
) -> dict[str, Any]:
    """Temporary safety net until Week 2's policy engine replaces it.

    Enforces least privilege: each agent may only use its own tool list, and
    the analyst may only run `python ...` commands.
    """
    agent = input_data.get("agent_type") or "orchestrator"
    tool = input_data["tool_name"]
    allowed = AGENT_TOOLS.get(agent, ORCHESTRATOR_TOOLS)

    if tool not in allowed:
        return _deny(f"{agent} is not allowed to use {tool}")

    if tool == "Bash":
        command = input_data["tool_input"].get("command", "").strip()
        if not command.startswith(("python ", "python3 ")):
            return _deny("Week 1 rule: the analyst may only run `python <script>.py`")
        # Block chaining tricks like `python x.py && rm -rf ~` or `python x.py; curl ...`
        if any(ch in command for ch in SHELL_METACHARACTERS):
            return _deny("Week 1 rule: one plain python command, no ; & | > < $ or backticks")

    if tool == "Write":
        target = (WORKSPACE / input_data["tool_input"].get("file_path", "")).resolve()
        if not target.is_relative_to(WORKSPACE):
            return _deny(f"Writes are only allowed inside {WORKSPACE}")

    return {}


async def audit_start(
    input_data: dict[str, Any], tool_use_id: str | None, context: HookContext
) -> dict[str, Any]:
    audit.start_tool_call(
        tool_use_id=input_data["tool_use_id"],
        agent=input_data.get("agent_type") or "orchestrator",
        tool=input_data["tool_name"],
        tool_input=input_data["tool_input"],
    )
    return {}


async def audit_finish(
    input_data: dict[str, Any], tool_use_id: str | None, context: HookContext
) -> dict[str, Any]:
    audit.finish_tool_call(tool_use_id=input_data["tool_use_id"])
    return {}


def build_options() -> ClaudeAgentOptions:
    WORKSPACE.mkdir(exist_ok=True)
    return ClaudeAgentOptions(
        model=MODEL,
        system_prompt=ORCHESTRATOR_PROMPT,
        agents=AGENTS,
        cwd=str(WORKSPACE),
        # Auto-approve only these; week1_guard still checks WHO is calling.
        allowed_tools=sorted({t for tools in AGENT_TOOLS.values() for t in tools} | {"Agent"}),
        setting_sources=[],  # don't load your personal ~/.claude settings into the app
        max_turns=30,
        hooks={
            # Guard runs first: if it denies, the call never happens.
            "PreToolUse": [HookMatcher(hooks=[week1_guard, audit_start])],
            "PostToolUse": [HookMatcher(hooks=[audit_finish])],
        },
    )


async def run(prompt: str) -> None:
    """Run one request end to end and print progress as it happens."""
    audit.init_db()
    async for message in query(prompt=prompt, options=build_options()):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, ToolUseBlock):
                    who = "sub-agent" if message.parent_tool_use_id else "orchestrator"
                    print(f"  [{who}] -> {block.name}")
                elif isinstance(block, TextBlock) and not message.parent_tool_use_id:
                    print(block.text)
        elif isinstance(message, ResultMessage):
            cost = message.total_cost_usd or 0.0
            print(f"\nDone: {message.subtype} | {message.num_turns} turns | "
                  f"{message.duration_ms / 1000:.1f}s | ~${cost:.4f}")

    rows = audit.recent_calls()
    print(f"\nAudit log: {len(rows)} recent tool calls")
    for row in rows:
        print(f"  {row}")
