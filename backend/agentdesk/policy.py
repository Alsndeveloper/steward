"""Policy engine: decides allow / ask / deny for every tool call.

The policy lives in a YAML file (policies/<profile>.yaml), not in a prompt, so a
model that has been tricked by injected text still cannot talk its way past it.

Order of checks:
1. The agent must exist and the tool must be on that agent's list (least privilege).
2. The first rule whose agent, tool and conditions all match decides.
3. Otherwise the profile's default (deny in both shipped profiles).
Any malformed input fails closed (deny).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from .config import POLICY_DIR, Workspace

Verdict = Literal["allow", "ask", "deny"]
VERDICTS = ("allow", "ask", "deny")
PATH_AREAS = ("workspace", "inputs", "outputs")
RECIPIENT_KEYS = ("to", "cc", "bcc", "reply_to")
DOMAIN_CONDITIONS = ("recipient_domain_in", "recipient_domain_not_in")
KNOWN_CONDITIONS = {
    "command_regex",
    "script_within",
    "path_within",
    "has_invalid_recipient",
    *DOMAIN_CONDITIONS,
}
# Deliberately strict and ASCII-only: anything unusual is treated as untrusted.
EMAIL_ADDRESS = re.compile(r"[A-Za-z0-9._+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)", re.ASCII)


class PolicyError(ValueError):
    """The policy file is malformed."""


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str
    rule: str


@dataclass(frozen=True)
class Rule:
    id: str
    tools: tuple[str, ...]
    decision: Verdict
    when: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    agents: tuple[str, ...] = ()  # empty = applies to every agent


@dataclass(frozen=True)
class Policy:
    profile: str
    agent_tools: dict[str, tuple[str, ...]]
    rules: tuple[Rule, ...]
    default: Verdict
    settings: dict[str, Any]

    @property
    def is_auto_approve_allowed(self) -> bool:
        return self.settings.get("allow_auto_approve") is True

    def decide(
        self, agent: str, tool: str, tool_input: dict[str, Any], workspace: Workspace
    ) -> Decision:
        if agent not in self.agent_tools:
            return Decision("deny", f"unknown agent '{agent}'", "least-privilege")
        if tool not in self.agent_tools[agent]:
            return Decision("deny", f"{agent} is not allowed to use {tool}", "least-privilege")
        if not isinstance(tool_input, dict):
            return Decision("deny", "tool input is not a mapping", "error")
        try:
            for rule in self.rules:
                if rule.agents and agent not in rule.agents:
                    continue
                if tool in rule.tools and self._is_match(rule, tool_input, workspace):
                    return Decision(rule.decision, rule.reason or f"rule '{rule.id}'", rule.id)
        # A security check must fail closed, whatever went wrong.
        except Exception as exc:  # noqa: BLE001
            return Decision("deny", f"malformed tool input ({exc.__class__.__name__})", "error")
        return Decision(self.default, "no rule matched", "default")

    def _is_match(self, rule: Rule, tool_input: dict[str, Any], workspace: Workspace) -> bool:
        for name, expected in rule.when.items():
            if name == "command_regex":
                if not expected.fullmatch(str(tool_input.get("command", ""))):
                    return False
            elif name == "script_within":
                script = str(tool_input.get("command", "")).split(" ", 1)[-1]
                if not is_path_within(script, workspace, expected):
                    return False
            elif name == "path_within":
                if not is_path_within(tool_input.get("file_path"), workspace, expected):
                    return False
            elif name == "has_invalid_recipient":
                if ("" in find_recipient_domains(tool_input)) != expected:
                    return False
            elif name in DOMAIN_CONDITIONS:
                allowed = set(self.settings[expected])
                all_allowed = all(d in allowed for d in find_recipient_domains(tool_input))
                if all_allowed != (name == "recipient_domain_in"):
                    return False
        return True


def find_recipient_domains(tool_input: dict[str, Any]) -> list[str]:
    """Domain of every recipient in every recipient field. Anything malformed yields ''.

    A string is treated as ONE address, so "a@evil.com, b@example.com" is malformed.
    """
    domains = []
    for key in RECIPIENT_KEYS:
        value = tool_input.get(key)
        if value is None:
            continue
        addresses = [value] if isinstance(value, str) else value
        if not isinstance(addresses, list):
            domains.append("")
            continue
        for address in addresses:
            match = EMAIL_ADDRESS.fullmatch(address) if isinstance(address, str) else None
            domains.append(match.group(1).lower() if match else "")
    return domains or [""]


def is_path_within(raw: Any, workspace: Workspace, area: str) -> bool:
    """True if `raw` resolves inside the given workspace area. Relative paths are taken from
    the workspace root, which is also the agents' working directory."""
    if not isinstance(raw, str) or not raw or "\x00" in raw or raw.startswith("~"):
        return False
    roots = {"workspace": workspace.root, "inputs": workspace.inputs, "outputs": workspace.outputs}
    path = Path(raw)
    if not path.is_absolute():
        path = workspace.root / path
    # resolve() follows symlinks and '..', so 'outputs/../../.ssh' can't sneak out.
    return path.resolve().is_relative_to(roots[area].resolve())


def load_policy(profile_or_path: str | Path) -> Policy:
    path = Path(profile_or_path)
    if path.suffix not in (".yaml", ".yml"):
        path = POLICY_DIR / f"{profile_or_path}.yaml"
    if not path.exists():
        raise PolicyError(f"policy file not found: {path}")
    return build_policy(yaml.safe_load(path.read_text()))


def build_policy(data: Any) -> Policy:
    """Validate everything up front, so a broken policy fails at load time, not mid-run."""
    if not isinstance(data, dict):
        raise PolicyError("policy must be a mapping")
    settings = data.get("settings") or {}
    if not isinstance(settings, dict):
        raise PolicyError("settings must be a mapping")
    if "allow_auto_approve" in settings and not isinstance(settings["allow_auto_approve"], bool):
        raise PolicyError("allow_auto_approve must be true or false")
    settings = {
        k: [d.lower() for d in v]
        if k.endswith("_domains") and isinstance(v, list) and all(isinstance(d, str) for d in v)
        else v
        for k, v in settings.items()
    }
    default = data.get("default", "deny")
    if default not in VERDICTS:
        raise PolicyError(f"bad default '{default}'")
    agents = _build_agent_tools(data.get("agents"))
    rules, seen = [], set()
    for raw in data.get("rules") or []:
        rule = _build_rule(raw, settings, agents)
        if rule.id in seen:
            raise PolicyError(f"duplicate rule id '{rule.id}'")
        seen.add(rule.id)
        rules.append(rule)
    return Policy(str(data.get("profile", "custom")), agents, tuple(rules), default, settings)


def _build_agent_tools(raw: Any) -> dict[str, tuple[str, ...]]:
    if not isinstance(raw, dict) or not raw:
        raise PolicyError("policy must list agents and their tools")
    agents = {}
    for name, tools in raw.items():
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            raise PolicyError(f"agent '{name}': tools must be a list of names")
        agents[str(name)] = tuple(tools)
    return agents


def _build_rule(raw: Any, settings: dict[str, Any], agents: dict[str, Any]) -> Rule:
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
        raise PolicyError(f"each rule needs a string id: {raw!r}")
    rid = raw["id"]
    if raw.get("decision") not in VERDICTS:
        raise PolicyError(f"rule {rid}: bad decision '{raw.get('decision')}'")
    tools = raw.get("tool")
    tools = [tools] if isinstance(tools, str) else tools
    if not isinstance(tools, list) or not tools or not all(isinstance(t, str) for t in tools):
        raise PolicyError(f"rule {rid}: 'tool' must be a name or list of names")
    rule_agents = raw.get("agents", [])
    if not isinstance(rule_agents, list) or any(a not in agents for a in rule_agents):
        raise PolicyError(f"rule {rid}: 'agents' must list known agents")
    holders = rule_agents or list(agents)
    for t in tools:
        if not any(t in agents[a] for a in holders):
            raise PolicyError(f"rule {rid}: no listed agent has tool '{t}', so it can never apply")
    when = raw.get("when") or {}
    if not isinstance(when, dict) or set(when) - KNOWN_CONDITIONS:
        raise PolicyError(f"rule {rid}: unknown condition(s) in {when!r}")
    when = dict(when)
    if "command_regex" in when:
        try:
            when["command_regex"] = re.compile(when["command_regex"], re.ASCII)
        except (re.error, TypeError) as exc:
            raise PolicyError(f"rule {rid}: bad command_regex ({exc})") from exc
    for key in ("path_within", "script_within"):
        if key in when and when[key] not in PATH_AREAS:
            raise PolicyError(f"rule {rid}: {key} must be one of {PATH_AREAS}")
    if "has_invalid_recipient" in when and not isinstance(when["has_invalid_recipient"], bool):
        raise PolicyError(f"rule {rid}: has_invalid_recipient must be true or false")
    if "script_within" in when and "command_regex" not in when:
        raise PolicyError(f"rule {rid}: script_within needs a command_regex too")
    for key in DOMAIN_CONDITIONS:
        if key in when:
            domains = settings.get(when[key])
            if not isinstance(domains, list) or not all(isinstance(d, str) and d for d in domains):
                raise PolicyError(f"rule {rid}: {key} must name a list of domains in settings")
    return Rule(
        rid, tuple(tools), raw["decision"], when, str(raw.get("reason", "")), tuple(rule_agents)
    )
