"""Tests for the Week 1 guard. No LLM calls: fast and free."""

from agentdesk.orchestrator import week1_guard


def call(tool, agent=None, **tool_input):
    data = {"tool_name": tool, "tool_input": tool_input, "tool_use_id": "t1"}
    if agent:
        data["agent_type"] = agent
    return data


def denied(result):
    return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


async def test_orchestrator_can_delegate():
    assert not denied(await week1_guard(call("Agent"), "t1", {}))


async def test_orchestrator_cannot_use_bash():
    assert denied(await week1_guard(call("Bash", command="ls"), "t1", {}))


async def test_researcher_never_gets_a_shell():
    assert denied(await week1_guard(call("Bash", "researcher", command="ls"), "t1", {}))


async def test_analyst_can_run_python():
    assert not denied(await week1_guard(call("Bash", "analyst", command="python chart.py"), "t1", {}))


async def test_analyst_cannot_run_other_commands():
    assert denied(await week1_guard(call("Bash", "analyst", command="rm -rf ~"), "t1", {}))


async def test_analyst_cannot_chain_commands():
    cmd = "python chart.py && rm -rf ~"
    assert denied(await week1_guard(call("Bash", "analyst", command=cmd), "t1", {}))


async def test_analyst_can_write_in_workspace():
    assert not denied(await week1_guard(call("Write", "analyst", file_path="chart.py"), "t1", {}))


async def test_analyst_cannot_write_outside_workspace():
    data = call("Write", "analyst", file_path="/Users/alan/.zshrc")
    assert denied(await week1_guard(data, "t1", {}))
