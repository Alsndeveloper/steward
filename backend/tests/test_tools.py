import json

import pandas as pd
import pytest
from agentdesk.approvals import ApprovalLedger, compute_action_hash
from agentdesk.config import Workspace
from agentdesk.tools import (
    ToolInputError,
    build_data_profile,
    build_tool_name,
    build_tools,
    find_input_file,
    list_input_files,
    save_report_file,
)

EMAIL = build_tool_name("send_email")


@pytest.fixture
def ws(tmp_path):
    ws = Workspace(tmp_path / "ws").create()
    (ws.inputs / "sales.csv").write_text("region,revenue\nNorth,100\nSouth,\nEast,300\n")
    return ws


@pytest.fixture
def ledger():
    return ApprovalLedger()


@pytest.fixture
def tools(ws, ledger):
    return {t.name: t for t in build_tools(ws, ledger)}


def get_text(result):
    return result["content"][0]["text"]


def test_list_inputs_shows_files(ws):
    assert list_input_files(ws) == [{"path": "sales.csv", "bytes": 41}]


@pytest.mark.parametrize("relative", ["../agentdesk.db", "../outside.csv", "/etc/hosts"])
def test_input_paths_cannot_escape_inputs(ws, relative):
    ws.db_path.write_text("real file")  # these exist, so only the containment check can refuse
    (ws.root / "outside.csv").write_text("a\n1\n")
    with pytest.raises(ToolInputError, match="outside"):
        find_input_file(ws, relative)


def test_missing_input_is_an_error(ws):
    with pytest.raises(ToolInputError):
        find_input_file(ws, "nope.csv")


def test_csv_profile_reports_shape_types_missing_and_sample(ws):
    profile = build_data_profile(ws.inputs / "sales.csv")
    assert "3 rows x 2 columns" in profile
    assert "revenue: float64, 1 missing" in profile
    assert "North" in profile


def test_excel_and_json_are_profiled(ws):
    pd.DataFrame({"a": [1, 2]}).to_excel(ws.inputs / "a.xlsx", index=False)
    (ws.inputs / "b.json").write_text(json.dumps([{"x": {"y": 1}}, {"x": {"y": 2}}]))
    assert "2 rows x 1 columns" in build_data_profile(ws.inputs / "a.xlsx")
    assert "x.y" in build_data_profile(ws.inputs / "b.json")


def test_long_text_is_clipped(ws):
    (ws.inputs / "notes.txt").write_text("x" * 30_000)
    assert "clipped" in build_data_profile(ws.inputs / "notes.txt")


def test_unsupported_type_is_refused(ws):
    (ws.inputs / "a.exe").write_bytes(b"MZ")
    with pytest.raises(ToolInputError):
        build_data_profile(ws.inputs / "a.exe")


async def test_read_data_wraps_content_as_untrusted(tools):
    text = get_text(await tools["read_data"].handler({"path": "sales.csv"}))
    assert text.startswith('<untrusted_data source="inputs/sales.csv">')


async def test_read_data_errors_are_reported_not_raised(tools, ws):
    ws.db_path.write_text("real file")
    result = await tools["read_data"].handler({"path": "../agentdesk.db"})
    assert result["is_error"]
    assert "outside" in get_text(result)


async def test_read_data_source_label_uses_resolved_path(tools):
    text = get_text(await tools["read_data"].handler({"path": "./sales.csv"}))
    assert text.startswith('<untrusted_data source="inputs/sales.csv">')


def test_large_profiles_are_clipped(ws):
    (ws.inputs / "wide.csv").write_text("a\n" + "x" * 50_000 + "\n")
    assert "clipped" in build_data_profile(ws.inputs / "wide.csv")


async def test_save_report_refuses_symlinks(tools, ws, tmp_path):
    target = tmp_path / "zshrc"
    target.write_text("original")
    (ws.outputs / "brief.md").symlink_to(target)
    result = await tools["save_report"].handler({"filename": "brief.md", "content": "pwned"})
    assert result["is_error"]
    assert target.read_text() == "original"


async def test_save_report_bad_name_is_an_error_result(tools):
    assert (await tools["save_report"].handler({"filename": "../x.md", "content": "x"}))["is_error"]


@pytest.mark.parametrize("name", ["../x.md", "a/b.md", "run.py", ".hidden.md", "x.md\n"])
def test_report_names_must_be_plain(ws, name):
    with pytest.raises(ToolInputError):
        save_report_file(ws, name, "x")


async def test_save_report_writes_to_outputs(tools, ws):
    await tools["save_report"].handler({"filename": "brief.md", "content": "# Hi"})
    assert (ws.outputs / "brief.md").read_text() == "# Hi"


async def test_unapproved_email_is_refused(tools, ws):
    args = {"to": ["a@example.com"], "subject": "s", "body": "b"}
    assert (await tools["send_email"].handler(args))["is_error"]
    assert not list(ws.outbox.iterdir())


async def test_approved_email_is_sent_once(tools, ws, ledger):
    args = {"to": ["a@example.com"], "subject": "s", "body": "b"}
    ledger.record_approval(compute_action_hash(EMAIL, args))
    assert "outbox" in get_text(await tools["send_email"].handler(args))
    assert (await tools["send_email"].handler(args))["is_error"]
    assert len(list(ws.outbox.iterdir())) == 1


async def test_two_identical_approved_emails_both_send(tools, ws, ledger):
    args = {"to": ["a@example.com"], "subject": "s", "body": "b"}
    ledger.record_approval(compute_action_hash(EMAIL, args))
    ledger.record_approval(compute_action_hash(EMAIL, args))
    for _ in range(2):
        assert not (await tools["send_email"].handler(args)).get("is_error")


@pytest.mark.parametrize(
    "args",
    [
        {"to": ["a@example.com", "bad address"], "subject": "s", "body": "b"},
        {"to": "a@example.com", "subject": "s", "body": "b"},
        {"to": [], "subject": "s", "body": "b"},
        {"to": ["a@example.com"], "subject": "s\nBcc: x@evil.com", "body": "b"},
        {"to": ["a@example.com"], "subject": "s", "body": "b", "bcc": ["x@evil.com"]},
    ],
)
async def test_malformed_or_extra_fields_are_refused_even_if_approved(tools, ws, ledger, args):
    ledger.record_approval(compute_action_hash(EMAIL, args))
    assert (await tools["send_email"].handler(args))["is_error"]
    assert not list(ws.outbox.iterdir())
