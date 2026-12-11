import pytest
from agentdesk.audit import MAX_INPUT_CHARS, AuditLog, summarise_input
from agentdesk.policy import Decision

ALLOW = Decision("allow", "rule 'x'", "x")
DENY = Decision("deny", "nope", "least-privilege")


@pytest.fixture
def log(tmp_path):
    audit = AuditLog(tmp_path / "a.db", "business")
    yield audit
    audit.close()


def test_allowed_call_is_recorded_and_finished(log):
    log.record_start("t1", "analyst", "Write", {"file_path": "outputs/a.py"}, ALLOW)
    log.record_finish("t1")
    row = log.find_recent()[0]
    assert (row["agent"], row["tool"], row["verdict"], row["status"]) == (
        "analyst",
        "Write",
        "allow",
        "ok",
    )
    assert row["duration_ms"] >= 0
    assert row["profile"] == "business"


def test_denied_call_is_logged_as_blocked_and_never_finishes(log):
    log.record_start("t1", "researcher", "Bash", {"command": "ls"}, DENY)
    log.record_finish("t1")
    row = log.find_recent()[0]
    assert row["status"] == "blocked"
    assert row["duration_ms"] is None


def test_declined_approval_is_logged_as_blocked(log):
    log.record_start("t1", "executive_summary", "send", {}, Decision("ask", "r", "r"), "denied")
    assert log.find_recent()[0]["status"] == "blocked"


def test_failed_call_records_error(log):
    log.record_start("t1", "analyst", "Bash", {}, ALLOW)
    log.record_finish("t1", "error")
    assert log.find_recent()[0]["status"] == "error"


def test_recent_calls_are_newest_first(log):
    for i in range(3):
        log.record_start(f"t{i}", "a", "Read", {}, ALLOW)
    assert [r["tool_use_id"] for r in log.find_recent(2)] == ["t2", "t1"]


def test_sql_injection_in_input_is_stored_as_text(log):
    evil = {"file_path": "x'); DROP TABLE tool_calls; --"}
    log.record_start("t1", "a", "Read", evil, ALLOW)
    assert "DROP TABLE" in log.find_recent()[0]["input_json"]


def test_long_inputs_are_truncated():
    text = summarise_input({"body": "x" * (MAX_INPUT_CHARS * 2)})
    assert len(text) < MAX_INPUT_CHARS + 50
    assert "truncated" in text
