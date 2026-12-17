from unittest.mock import patch

from agentdesk.__main__ import main
from agentdesk.audit import AuditLog
from agentdesk.config import Workspace
from agentdesk.orchestrator import RunResult, Session
from agentdesk.policy import Decision


def test_business_profile_refuses_auto_approve(capsys, tmp_path):
    code = main(["--profile", "business", "--auto-approve", "--workspace", str(tmp_path), "hi"])
    assert code == 2
    assert "does not allow --auto-approve" in capsys.readouterr().err


def test_unknown_profile_is_an_error(capsys, tmp_path):
    assert main(["--profile", "nope", "--workspace", str(tmp_path), "hi"]) == 2


def test_audit_with_no_log(capsys, tmp_path):
    assert main(["--workspace", str(tmp_path), "audit"]) == 0
    assert "No audit log yet" in capsys.readouterr().out


def test_audit_prints_rows(capsys, tmp_path):
    ws = Workspace(tmp_path).create()
    log = AuditLog(ws.db_path, "business")
    log.record_start("t1", "analyst", "Write", {}, Decision("allow", "r", "write-outputs"))
    log.close()
    assert main(["--workspace", str(tmp_path), "audit"]) == 0
    assert "analyst" in capsys.readouterr().out


def test_run_path_reports_summary(capsys, tmp_path):
    async def fake_run(self, prompt, on_event=print):
        return RunResult(subtype="success", num_turns=2, cost_usd=0.1)

    with patch.object(Session, "run", autospec=True, side_effect=fake_run):
        code = main(["--profile", "personal", "--workspace", str(tmp_path), "do", "it"])
    assert code == 0
    assert "profile: personal" in capsys.readouterr().out


def test_bad_database_url_is_a_setup_error(capsys, monkeypatch, tmp_path):
    monkeypatch.setattr("agentdesk.__main__.DATABASE_URL", "mysql://h/x")
    assert main(["--workspace", str(tmp_path), "audit"]) == 2
    assert main(["--profile", "personal", "--workspace", str(tmp_path), "hi"]) == 2
    assert "DATABASE_URL" in capsys.readouterr().err
