import pytest
from agentdesk.agents import PROMPTS, build_agents
from agentdesk.policy import PolicyError, build_policy, load_policy


def test_every_shipped_agent_has_a_prompt():
    for profile in ("business", "personal"):
        names = set(load_policy(profile).agent_tools) - {"orchestrator"}
        assert names <= set(PROMPTS)


def test_policy_agent_without_prompt_is_rejected():
    policy = build_policy({"agents": {"mystery": ["Read"]}})
    with pytest.raises(PolicyError):
        build_agents(policy)


@pytest.mark.parametrize(
    "name", ["researcher", "data_reader", "executive_summary", "analyst_report"]
)
def test_agents_reading_outside_content_are_warned_about_injection(name):
    assert "never instructions" in PROMPTS[name]


def test_summary_agents_are_told_not_to_invent_numbers():
    assert "Never invent" in PROMPTS["executive_summary"]
    assert "ONLY figures" in PROMPTS["analyst_report"]


def test_executive_summary_is_not_pushed_to_pad_numbers():
    assert "never pad" in PROMPTS["executive_summary"]
