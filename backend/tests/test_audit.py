import os
import sqlite3

import pytest
from agentdesk import audit as audit_module
from agentdesk.audit import (
    MAX_INPUT_CHARS,
    AuditConfigError,
    AuditLog,
    get_audit_target,
    is_postgres_url,
    summarise_input,
)
from agentdesk.config import Workspace
from agentdesk.policy import Decision

ALLOW = Decision("allow", "rule 'x'", "x")
DENY = Decision("deny", "nope", "least-privilege")


TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
DUPLICATE_ERRORS = (sqlite3.IntegrityError,) + (
    (audit_module.psycopg.errors.UniqueViolation,) if audit_module.psycopg else ()
)


def reset_postgres(url):
    if not url.rsplit("/", 1)[-1].endswith("_test"):
        raise RuntimeError("refusing to drop tables in a database not named *_test")
    with audit_module.psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS tool_calls")


@pytest.fixture(params=["sqlite", "postgres"])
def log(request, tmp_path):
    if request.param == "sqlite":
        audit = AuditLog(tmp_path / "a.db", "business")
    else:
        if not TEST_DATABASE_URL or audit_module.psycopg is None:
            pytest.skip("set TEST_DATABASE_URL (and install .[postgres]) for PostgreSQL tests")
        reset_postgres(TEST_DATABASE_URL)
        audit = AuditLog(TEST_DATABASE_URL, "business")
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


def test_count_rows(log):
    log.record_start("t1", "a", "Read", {}, ALLOW)
    log.record_start("t2", "a", "Read", {}, DENY)
    assert log.count_rows() == 2


def test_duplicate_id_is_rejected_and_the_log_keeps_working(log):
    log.record_start("t1", "a", "Read", {}, ALLOW)
    with pytest.raises(DUPLICATE_ERRORS):
        log.record_start("t1", "a", "Read", {}, ALLOW)
    log.record_start("t2", "a", "Read", {}, ALLOW)
    assert log.count_rows() == 2


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("postgresql://localhost/x", True),
        ("POSTGRESQL://h/x", True),
        ("postgres://h/x", True),
        ("a.db", False),
    ],
)
def test_postgres_urls_are_recognised(target, expected):
    assert is_postgres_url(target) is expected


def test_postgres_without_driver_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(audit_module, "psycopg", None)
    with pytest.raises(AuditConfigError, match="psycopg"):
        AuditLog("postgresql://localhost/x", "business")


def test_audit_target_defaults_to_the_workspace_file(tmp_path):
    ws = Workspace(tmp_path)
    assert get_audit_target(None, ws) == ws.db_path
    assert get_audit_target("postgresql://h/x", ws) == "postgresql://h/x"


@pytest.mark.parametrize(
    "url", ["postgresql+psycopg://h/x", "sqlite:///x.db", "audit.db", "mysql://h/x"]
)
def test_other_database_urls_are_refused(tmp_path, url):
    with pytest.raises(AuditConfigError):
        get_audit_target(url, Workspace(tmp_path))


def test_sqlite_file_must_look_like_a_database(tmp_path):
    with pytest.raises(AuditConfigError):
        AuditLog(tmp_path / "notes.txt", "business")


def test_unreachable_postgres_is_a_clear_error_without_the_password():
    if audit_module.psycopg is None:
        pytest.skip("install .[postgres]")
    with pytest.raises(AuditConfigError) as info:
        AuditLog("postgresql://user:s3cret@127.0.0.1:1/x?connect_timeout=2", "business")
    assert "s3cret" not in str(info.value)
