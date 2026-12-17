import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from agentdesk import audit as audit_module
from agentdesk import orchestrator
from agentdesk.approvals import build_fixed_approver
from agentdesk.config import Workspace
from agentdesk.orchestrator import Session, SessionUsedError
from agentdesk.policy import load_policy
from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

EMAIL = "mcp__agentdesk__send_email"
EMAIL_ARGS = {"to": ["boss@example.com"], "subject": "s", "body": "b"}


def make_session(tmp_path, profile="business", answer=True, name="human"):
    seen = []
    approver = build_fixed_approver(answer, seen, name=name)
    return Session(load_policy(profile), Workspace(tmp_path / "ws"), approver), seen


def hook_input(tool, agent=None, call_id="t1", **tool_input):
    data = {"tool_name": tool, "tool_input": tool_input, "tool_use_id": call_id}
    if agent:
        data["agent_type"] = agent
        data["agent_id"] = "a1"
    return data


async def check(session, data):
    out = await session.check_tool_call(data, data.get("tool_use_id"), {})
    return out["hookSpecificOutput"]["permissionDecision"], out


async def test_delegating_to_a_known_agent_is_allowed_and_audited(tmp_path):
    session, seen = make_session(tmp_path)
    verdict, _ = await check(session, hook_input("Agent", subagent_type="data_reader"))
    assert verdict == "allow"
    assert seen == []
    assert session.audit.find_recent()[0]["agent"] == "orchestrator"


@pytest.mark.parametrize(
    "tool_input",
    [
        {"subagent_type": "general-purpose"},
        {"subagent_type": "orchestrator"},
        {},
        {"subagent_type": "analyst", "model": "opus"},
    ],
)
async def test_only_agentdesk_agents_can_be_started(tmp_path, tool_input):
    session, _ = make_session(tmp_path)
    verdict, _ = await check(session, hook_input("Agent", **tool_input))
    assert verdict == "deny"


async def test_builtin_sub_agent_tools_are_denied(tmp_path):
    session, _ = make_session(tmp_path)
    verdict, _ = await check(session, hook_input("Read", "general-purpose", file_path="outputs/x"))
    assert verdict == "deny"


async def test_sub_agent_without_a_type_is_denied(tmp_path):
    session, _ = make_session(tmp_path)
    data = {
        "tool_name": "Agent",
        "tool_input": {"subagent_type": "analyst"},
        "tool_use_id": "t1",
        "agent_id": "x",
    }
    verdict, _ = await check(session, data)
    assert verdict == "deny"


async def test_denied_call_is_blocked_and_recorded(tmp_path):
    session, _ = make_session(tmp_path)
    verdict, _ = await check(session, hook_input("Bash", "researcher", command="ls"))
    assert verdict == "deny"
    assert session.result.denials[0].rule == "least-privilege"
    assert session.audit.find_recent()[0]["status"] == "blocked"


async def test_approved_email_is_recorded_with_who_approved(tmp_path):
    session, seen = make_session(tmp_path)
    verdict, _ = await check(session, hook_input(EMAIL, "executive_summary", **EMAIL_ARGS))
    assert verdict == "allow"
    assert len(seen) == 1
    assert session.ledger.consume(EMAIL, EMAIL_ARGS)
    assert session.audit.find_recent()[0]["approved_by"] == "human"


async def test_declined_email_is_blocked_and_kept_apart_from_policy_denials(tmp_path):
    session, _ = make_session(tmp_path, answer=False)
    verdict, out = await check(session, hook_input(EMAIL, "executive_summary", **EMAIL_ARGS))
    assert verdict == "deny"
    assert "declined" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert len(session.result.declined) == 1
    assert session.result.denials == []
    assert not session.ledger.consume(EMAIL, EMAIL_ARGS)


async def test_oversized_email_is_denied_without_asking(tmp_path):
    session, seen = make_session(tmp_path)
    big = {**EMAIL_ARGS, "body": "x" * 30_000}
    verdict, _ = await check(session, hook_input(EMAIL, "executive_summary", **big))
    assert verdict == "deny"
    assert seen == []


async def test_script_approval_shows_the_script_and_importable_helpers(tmp_path):
    session, seen = make_session(tmp_path)
    (session.workspace.outputs / "stats.py").write_text("import helper")
    (session.workspace.outputs / "helper.py").write_text("print('side effect')")
    await check(session, hook_input("Bash", "analyst", command="python outputs/stats.py"))
    assert "import helper" in seen[0].details
    assert "side effect" in seen[0].details


async def test_python_files_are_frozen_while_a_script_awaits_approval(tmp_path):
    session, _ = make_session(tmp_path)
    (session.workspace.outputs / "stats.py").write_text("print(1)")
    writes = []

    async def approver(request):
        writes.append(
            await check(session, hook_input("Write", "analyst", "t9", file_path="outputs/stats.py"))
        )
        return "human"

    session.approver = approver
    await check(session, hook_input("Bash", "analyst", command="python outputs/stats.py"))
    assert writes[0][0] == "deny"
    verdict, _ = await check(
        session, hook_input("Write", "analyst", "t10", file_path="outputs/stats.py")
    )
    assert verdict == "allow"


async def test_gate_errors_fail_closed(tmp_path):
    session, _ = make_session(tmp_path)
    await check(session, hook_input("Agent", subagent_type="analyst"))
    verdict, out = await check(session, hook_input("Agent", subagent_type="analyst"))  # same id
    assert verdict == "deny"
    assert "gate error" in out["hookSpecificOutput"]["permissionDecisionReason"]


async def test_result_hook_marks_failures_and_adds_untrusted_reminders(tmp_path):
    session, _ = make_session(tmp_path)
    await check(session, hook_input("Read", "analyst", file_path="inputs/a.csv"))
    out = await session.record_tool_result({"tool_name": "Read", "tool_use_id": "t1"}, "t1", {})
    assert "DATA" in out["hookSpecificOutput"]["additionalContext"]
    await check(session, hook_input("Agent", call_id="t2", subagent_type="analyst"))
    failure = {"tool_name": "Agent", "tool_use_id": "t2", "hook_event_name": "PostToolUseFailure"}
    await session.record_tool_result(failure, "t2", {})
    assert session.audit.find_recent()[0]["status"] == "error"


def test_options_lock_the_run_down(tmp_path):
    session, _ = make_session(tmp_path)
    options = session.build_options()
    assert options.cwd == str(session.workspace.root)
    assert options.setting_sources == []
    assert options.permission_mode == "dontAsk"
    assert options.strict_mcp_config
    assert set(options.tools) == {"Agent", "WebSearch", "WebFetch", "Read", "Write", "Bash"}
    gate = options.hooks["PreToolUse"][0]
    assert gate.matcher is None
    assert gate.on_failure == "block"
    assert gate.timeout >= 600
    assert set(options.agents) == {
        "researcher",
        "data_reader",
        "analyst",
        "executive_summary",
        "analyst_report",
    }


@pytest.mark.parametrize("profile", ["business", "personal"])
def test_sub_agents_get_exactly_the_policy_tools(tmp_path, profile):
    session, _ = make_session(tmp_path, profile)
    for name, agent in session.build_options().agents.items():
        assert tuple(agent.tools) == session.policy.agent_tools[name]


def test_agents_shell_uses_this_projects_python(tmp_path):
    session, _ = make_session(tmp_path)
    first = session.build_options().env["PATH"].split(os.pathsep)[0]
    assert Path(first) == Path(sys.executable).parent


async def test_run_collects_events_and_result(tmp_path):
    session, _ = make_session(tmp_path)
    messages = [
        AssistantMessage(
            content=[ToolUseBlock(id="1", name="Agent", input={"subagent_type": "analyst"})],
            model="m",
        ),
        AssistantMessage(content=[TextBlock(text="All done.")], model="m"),
        ResultMessage(
            subtype="success",
            duration_ms=2500,
            duration_api_ms=2000,
            is_error=False,
            num_turns=3,
            session_id="s",
            total_cost_usd=0.42,
            result="All done.",
        ),
    ]

    async def fake_query(prompt, options):
        for message in messages:
            yield message

    events = []
    with patch.object(orchestrator, "query", autospec=True, side_effect=fake_query):
        result = await session.run("hi", on_event=events.append)
    assert events == ["  [orchestrator] -> Agent analyst", "All done."]
    assert (result.subtype, result.num_turns, result.cost_usd, result.duration_s) == (
        "success",
        3,
        0.42,
        2.5,
    )
    with pytest.raises(SessionUsedError):
        await session.run("again")


async def test_all_writes_are_frozen_while_a_script_awaits_approval(tmp_path):
    session, _ = make_session(tmp_path)
    (session.workspace.outputs / "stats.py").write_text("print(1)")
    results = []

    async def approver(request):
        for i, path in enumerate(["outputs/STATS.PY", "outputs/data.csv"]):
            results.append(
                await check(session, hook_input("Write", "analyst", f"w{i}", file_path=path))
            )
        return "human"

    session.approver = approver
    await check(session, hook_input("Bash", "analyst", command="python outputs/stats.py"))
    assert [r[0] for r in results] == ["deny", "deny"]


async def test_missing_script_is_denied_with_a_clear_reason(tmp_path):
    session, seen = make_session(tmp_path)
    verdict, out = await check(
        session, hook_input("Bash", "analyst", command="python outputs/nope.py")
    )
    assert verdict == "deny"
    assert "not found" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert seen == []


async def test_gate_errors_are_audited(tmp_path):
    session, _ = make_session(tmp_path)
    await check(session, hook_input("Agent", subagent_type="analyst"))
    await check(session, hook_input("Agent", subagent_type="analyst"))  # duplicate id -> error
    assert session.audit.find_recent()[0]["rule"] == "gate-error"
    assert session.result.denials[-1].rule == "gate-error"


async def test_untyped_sub_agent_is_logged_as_unknown(tmp_path):
    session, _ = make_session(tmp_path)
    data = {"tool_name": "Read", "tool_input": {}, "tool_use_id": "t1", "agent_id": "x"}
    await check(session, data)
    assert session.audit.find_recent()[0]["agent"] == "unknown-subagent"


def test_session_uses_postgres_when_given_a_url(tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url or audit_module.psycopg is None:
        pytest.skip("set TEST_DATABASE_URL (and install .[postgres]) for PostgreSQL tests")
    session = Session(
        load_policy("business"),
        Workspace(tmp_path / "ws"),
        build_fixed_approver(True),
        database_url=url,
    )
    try:
        assert session.audit.is_postgres
        assert not session.workspace.db_path.exists()
    finally:
        session.audit.close()
