"""AgentDesk's own tools, served in-process over MCP (names: mcp__agentdesk__<tool>).

- list_inputs / read_data: the data_reader's read-only view of workspace/inputs.
- save_report: summary agents write Markdown/CSV/text into workspace/outputs.
- send_email: a MOCK sender that writes to workspace/outbox. It refuses unless
  this exact email was approved (checked against the approval ledger).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool

from .approvals import ApprovalLedger
from .config import Workspace
from .policy import find_recipient_domains
from .untrusted import wrap_untrusted

SERVER_NAME = "agentdesk"
TABULAR_SUFFIXES = {".csv", ".xlsx", ".json"}
TEXT_SUFFIXES = {".txt", ".md"}
MAX_TEXT_CHARS = 20_000
MAX_SAMPLE_ROWS = 50
REPORT_NAME = re.compile(r"[\w][\w.-]{0,80}\.(md|txt|csv)")


class ToolInputError(ValueError):
    """A tool was called with input it must refuse."""


def build_tool_name(name: str) -> str:
    return f"mcp__{SERVER_NAME}__{name}"


def find_input_file(workspace: Workspace, relative: str) -> Path:
    path = (workspace.inputs / relative).resolve()
    if not path.is_relative_to(workspace.inputs.resolve()):
        raise ToolInputError(f"'{relative}' is outside the inputs folder")
    if not path.is_file():
        raise ToolInputError(f"no such input file: '{relative}'")
    return path


def list_input_files(workspace: Workspace) -> list[dict[str, Any]]:
    root = workspace.inputs
    return [
        {"path": str(p.relative_to(root)), "bytes": p.stat().st_size}
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.name.startswith(".")
    ]


def build_data_profile(path: Path, sample_rows: int = 10) -> str:
    """Describe a data file: shape, columns, types, missing values, stats and a sample."""
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        text = path.read_text(errors="replace")
        clipped = text[:MAX_TEXT_CHARS]
        note = (
            f"\n[clipped: showing {MAX_TEXT_CHARS} of {len(text)} chars]"
            if len(text) > MAX_TEXT_CHARS
            else ""
        )
        return f"Text file, {len(text)} characters.\n\n{clipped}{note}"
    if suffix not in TABULAR_SUFFIXES:
        raise ToolInputError(f"unsupported file type '{suffix}'")
    if suffix == ".csv":
        frame = pd.read_csv(path)
    elif suffix == ".json":
        frame = pd.json_normalize(json.loads(path.read_text()))
    else:
        frame = pd.read_excel(path)
    rows = max(1, min(int(sample_rows), MAX_SAMPLE_ROWS))
    columns = "\n".join(
        f"- {col}: {dtype}, {int(frame[col].isna().sum())} missing"
        for col, dtype in frame.dtypes.items()
    )
    numeric = frame.select_dtypes("number")
    stats = numeric.describe().round(2).to_csv() if not numeric.empty else "(no numeric columns)\n"
    profile = (
        f"Table: {len(frame)} rows x {len(frame.columns)} columns\n\n"
        f"Columns:\n{columns}\n\nNumeric summary (CSV):\n{stats}\n"
        f"First {rows} rows (CSV):\n{frame.head(rows).to_csv(index=False)}"
    )
    if len(profile) > MAX_TEXT_CHARS:
        return profile[:MAX_TEXT_CHARS] + f"\n[clipped: {len(profile)} chars in full profile]"
    return profile


def save_report_file(workspace: Workspace, filename: str, content: str) -> Path:
    if not REPORT_NAME.fullmatch(filename):
        raise ToolInputError("filename must be a plain name ending .md, .txt or .csv")
    path = workspace.outputs / filename
    # A script could plant outputs/brief.md -> ~/.zshrc; never write through a link.
    if path.is_symlink() or not path.resolve().is_relative_to(workspace.outputs.resolve()):
        raise ToolInputError("refusing to write through a link")
    path.write_text(content)
    return path


def write_outbox_email(workspace: Workspace, to: list[str], subject: str, body: str) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    path = workspace.outbox / f"email-{stamp}.txt"
    path.write_text(f"To: {', '.join(to)}\nSubject: {subject}\n\n{body}\n")
    return path


def build_text_result(message: str, is_error: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"content": [{"type": "text", "text": message}]}
    if is_error:
        result["is_error"] = True
    return result


def build_tools(workspace: Workspace, ledger: ApprovalLedger) -> list[SdkMcpTool[Any]]:
    @tool("list_inputs", "List the data files available in the inputs folder.", {})
    async def list_inputs(args: dict[str, Any]) -> dict[str, Any]:
        files = list_input_files(workspace)
        return build_text_result(
            json.dumps(files, indent=2) if files else "The inputs folder is empty."
        )

    @tool(
        "read_data",
        "Read a CSV, Excel (.xlsx), JSON, text or Markdown file from the inputs folder and "
        "return its structure (columns, types, missing values, numeric summary) and a "
        "sample of rows.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path relative to the inputs folder"},
                "sample_rows": {"type": "integer", "description": "Rows to show (max 50)"},
            },
            "required": ["path"],
        },
    )
    async def read_data(args: dict[str, Any]) -> dict[str, Any]:
        try:
            path = find_input_file(workspace, args["path"])
            profile = build_data_profile(path, args.get("sample_rows", 10))
            source = f"inputs/{path.relative_to(workspace.inputs.resolve())}"
        except (ToolInputError, ValueError, OSError) as exc:
            return build_text_result(f"Could not read data: {exc}", is_error=True)
        return build_text_result(wrap_untrusted(source, profile))

    @tool(
        "save_report",
        "Save a report or summary to the outputs folder (Markdown, text or CSV).",
        {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "e.g. executive_summary.md"},
                "content": {"type": "string"},
            },
            "required": ["filename", "content"],
        },
    )
    async def save_report(args: dict[str, Any]) -> dict[str, Any]:
        try:
            path = save_report_file(workspace, args["filename"], args["content"])
        except ToolInputError as exc:
            return build_text_result(str(exc), is_error=True)
        return build_text_result(f"Saved outputs/{path.name}")

    @tool(
        "send_email",
        "Send an email (mock: written to the outbox). Always needs human approval.",
        {
            "type": "object",
            "properties": {
                "to": {"type": "array", "items": {"type": "string"}},
                "subject": {"type": "string"},
                "body": {"type": "string"},
            },
            "required": ["to", "subject", "body"],
        },
    )
    async def send_email(args: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(args.get("to"), list):
            return build_text_result("Refused: 'to' must be a list of addresses.", is_error=True)
        unknown = set(args) - {"to", "subject", "body"}
        if unknown:
            return build_text_result(f"Refused: unknown field(s) {sorted(unknown)}.", is_error=True)
        if re.search(r"[\r\n]", str(args.get("subject", ""))):
            return build_text_result("Refused: the subject must be one line.", is_error=True)
        # Same parser as the policy, so the gate and the sender can't read an address differently.
        if "" in find_recipient_domains(args):
            return build_text_result(
                "Refused: every recipient must be one valid email address.", is_error=True
            )
        if not ledger.consume(build_tool_name("send_email"), args):
            return build_text_result("Refused: this exact email was not approved.", is_error=True)
        path = write_outbox_email(workspace, list(args["to"]), args["subject"], args["body"])
        return build_text_result(f"Email placed in outbox/{path.name}")

    return [list_inputs, read_data, save_report, send_email]


def build_tool_server(workspace: Workspace, ledger: ApprovalLedger) -> McpSdkServerConfig:
    return create_sdk_mcp_server(SERVER_NAME, tools=build_tools(workspace, ledger))
