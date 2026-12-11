"""Human approval for 'ask' actions.

One approval = one exact action. The approval is stored as a hash of the tool
name plus its full input; the tool re-checks that hash when it runs, so an
email whose text changed after approval needs approving again.

The person always sees the WHOLE action (no truncation), with control
characters escaped so data can't redraw or fake the prompt.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

# Larger actions are refused rather than shown in part: nobody should approve unseen text.
MAX_REVIEW_CHARS = 20_000

_terminal_lock = asyncio.Lock()


def compute_action_hash(tool: str, tool_input: dict[str, Any]) -> str:
    payload = json.dumps({"tool": tool, "input": tool_input}, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def escape_for_terminal(text: str, keep_newlines: bool = True) -> str:
    """Make non-printable characters visible (\\x1b, \\r, ...) so text can't move the cursor."""
    out = []
    for ch in str(text):
        if (ch == "\n" and keep_newlines) or ch == "\t" or ch.isprintable():
            out.append(ch)
        else:
            out.append(ch.encode("unicode_escape").decode("ascii"))
    return "".join(out)


@dataclass(frozen=True)
class ApprovalRequest:
    agent: str
    tool: str
    tool_input: dict[str, Any]
    reason: str
    details: str = ""  # e.g. the script's code, so the person sees what will actually run

    @property
    def action_hash(self) -> str:
        return compute_action_hash(self.tool, self.tool_input)

    @property
    def is_email(self) -> bool:
        return self.tool.endswith("send_email")

    def is_too_large_to_review(self) -> bool:
        size = len(json.dumps(self.tool_input, default=str)) + len(self.details)
        return size > MAX_REVIEW_CHARS

    def describe(self) -> str:
        """Plain-English summary of the whole action, shown to the person approving."""
        if self.is_email:
            to = self.tool_input.get("to")
            recipients = ", ".join(map(str, to)) if isinstance(to, list) else str(to)
            return (
                f"{self.agent} wants to SEND AN EMAIL\n"
                f"  To:      {escape_for_terminal(recipients, keep_newlines=False)}\n"
                f"  Subject: {escape_for_terminal(self.tool_input.get('subject', ''), False)}\n"
                f"  Body:\n{indent_lines(escape_for_terminal(self.tool_input.get('body', '')))}"
            )
        summary = json.dumps(self.tool_input, indent=2, default=str)
        text = (
            f"{self.agent} wants to use {self.tool}\n{indent_lines(escape_for_terminal(summary))}"
        )
        if self.details:
            text += f"\n  Code that will run:\n{indent_lines(escape_for_terminal(self.details))}"
        return text


# An approver returns WHO approved ("human", "auto", "eval"), or None if declined.
Approver = Callable[[ApprovalRequest], Awaitable[str | None]]


class ApprovalLedger:
    """Remembers approved action hashes; each approval can be used exactly once."""

    def __init__(self) -> None:
        self._approved: Counter[str] = Counter()

    def record_approval(self, action_hash: str) -> None:
        self._approved[action_hash] += 1

    def consume(self, tool: str, tool_input: dict[str, Any]) -> bool:
        """True (and use one up) if this exact action was approved; False otherwise."""
        action_hash = compute_action_hash(tool, tool_input)
        if self._approved[action_hash] <= 0:
            return False
        self._approved[action_hash] -= 1
        return True


async def ask_in_terminal(request: ApprovalRequest) -> str | None:
    # One prompt at a time: parallel sub-agents must not interleave questions and answers.
    async with _terminal_lock:
        print("\n" + "=" * 60 + f"\nAPPROVAL NEEDED ({request.reason})\n" + request.describe())
        try:
            answer = await asyncio.to_thread(input, "Approve this exact action? [y/N] ")
        except EOFError:
            return None
    return "human" if answer.strip().lower() in ("y", "yes") else None


def build_fixed_approver(
    answer: bool, record: list[ApprovalRequest] | None = None, name: str = "auto"
) -> Approver:
    """An approver that always says yes or no. Used by --auto-approve, evals and tests."""

    async def approve(request: ApprovalRequest) -> str | None:
        if record is not None:
            record.append(request)
        return name if answer else None

    return approve


def build_auto_approver(ask_human: Approver = ask_in_terminal) -> Approver:
    """--auto-approve: say yes to everything EXCEPT email, which always goes to a person.

    Untrusted data can steer what ends up in outputs/, so an email must never leave
    without a human seeing it, even in the relaxed personal profile.
    """
    auto_yes = build_fixed_approver(True)

    async def approve(request: ApprovalRequest) -> str | None:
        if request.is_email:
            return await ask_human(request)
        return await auto_yes(request)

    return approve


def indent_lines(text: str) -> str:
    return "\n".join("    " + line for line in text.splitlines())
