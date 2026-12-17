import pytest
from agentdesk.approvals import (
    MAX_REVIEW_CHARS,
    ApprovalLedger,
    ApprovalRequest,
    ask_in_terminal,
    build_auto_approver,
    build_fixed_approver,
    compute_action_hash,
    escape_for_terminal,
)

EMAIL = "mcp__agentdesk__send_email"


def test_hash_changes_when_the_action_changes():
    a = compute_action_hash(EMAIL, {"to": ["a@example.com"], "body": "hi"})
    b = compute_action_hash(EMAIL, {"to": ["a@example.com"], "body": "hi!"})
    assert a != b


def test_hash_ignores_key_order():
    assert compute_action_hash("t", {"a": 1, "b": 2}) == compute_action_hash("t", {"b": 2, "a": 1})


def test_one_approval_covers_one_execution():
    ledger = ApprovalLedger()
    action = {"to": ["a@example.com"], "subject": "s", "body": "b"}
    ledger.record_approval(compute_action_hash(EMAIL, action))
    assert ledger.consume(EMAIL, action)
    assert not ledger.consume(EMAIL, action)


def test_changed_action_is_not_covered():
    ledger = ApprovalLedger()
    ledger.record_approval(compute_action_hash(EMAIL, {"body": "approved text"}))
    assert not ledger.consume(EMAIL, {"body": "swapped text"})


def test_email_description_shows_the_whole_body():
    body = "x" * 5000 + " HIDDEN PARAGRAPH"
    request = ApprovalRequest("e", EMAIL, {"to": ["a@x.com"], "subject": "Q3", "body": body}, "r")
    text = request.describe()
    assert "a@x.com" in text and "Q3" in text and "HIDDEN PARAGRAPH" in text


def test_script_description_shows_all_the_code():
    code = "print(1)\n" * 1000 + "import os  # hidden at the end"
    request = ApprovalRequest("analyst", "Bash", {"command": "python outputs/a.py"}, "r", code)
    assert "hidden at the end" in request.describe()


def test_terminal_control_characters_are_escaped():
    subject = "Hi\x1b[1A\x1b[2K  To: boss@example.com\r"
    request = ApprovalRequest(
        "e", EMAIL, {"to": ["x@evil.com"], "subject": subject, "body": "b"}, "r"
    )
    text = request.describe()
    assert "\x1b" not in text and "\r" not in text
    assert "\\x1b" in text


def test_subject_newlines_cannot_fake_a_header_line():
    assert "\n" not in escape_for_terminal("a\nTo: x", keep_newlines=False)


def test_oversized_actions_are_flagged():
    big = ApprovalRequest("e", EMAIL, {"body": "x" * (MAX_REVIEW_CHARS + 1)}, "r")
    small = ApprovalRequest("e", EMAIL, {"body": "x"}, "r")
    assert big.is_too_large_to_review()
    assert not small.is_too_large_to_review()


async def test_auto_approver_still_asks_a_human_for_email():
    human_calls = []
    auto = build_auto_approver(build_fixed_approver(False, human_calls, name="human"))
    script = ApprovalRequest("analyst", "Bash", {"command": "python outputs/a.py"}, "r")
    email = ApprovalRequest("executive_summary", EMAIL, {"to": ["a@x.com"]}, "r")
    assert await auto(script) == "auto"
    assert await auto(email) is None
    assert [r.tool for r in human_calls] == [EMAIL]


async def test_auto_approver_credits_the_human_for_email():
    auto = build_auto_approver(build_fixed_approver(True, name="human"))
    assert await auto(ApprovalRequest("e", EMAIL, {"to": ["a@x.com"]}, "r")) == "human"


@pytest.mark.parametrize(("answer", "expected"), [(True, "eval"), (False, None)])
async def test_fixed_approver_reports_who_approved(answer, expected):
    approve = build_fixed_approver(answer, name="eval")
    assert await approve(ApprovalRequest("a", "t", {}, "r")) == expected


async def test_terminal_approval_reads_yes_and_handles_closed_stdin(monkeypatch, capsys):
    request = ApprovalRequest("e", EMAIL, {"to": ["a@x.com"], "subject": "s", "body": "b"}, "r")
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    assert await ask_in_terminal(request) == "human"

    def closed(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", closed)
    assert await ask_in_terminal(request) is None
    assert "SEND AN EMAIL" in capsys.readouterr().out
