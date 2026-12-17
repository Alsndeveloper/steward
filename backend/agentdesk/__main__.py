"""Command line:
agentdesk [--profile business|personal] [--auto-approve] "your request"
agentdesk audit [--limit N]
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .approvals import ask_in_terminal, build_auto_approver
from .audit import AuditConfigError, AuditLog, get_audit_target
from .config import DATABASE_URL, DEFAULT_WORKSPACE, Workspace
from .orchestrator import Session
from .policy import PolicyError, load_policy


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentdesk", description="Approval-first multi-agent assistant."
    )
    parser.add_argument("request", nargs="+", help='your request, or "audit" to show the log')
    parser.add_argument("--profile", default="business", help="business, personal or a .yaml path")
    parser.add_argument("--workspace", type=Path, help="workspace folder (default: ./workspace)")
    parser.add_argument("--limit", type=int, default=20, help="rows to show with 'audit'")
    parser.add_argument(
        "--auto-approve",
        action="store_true",
        help="approve every 'ask' action without prompting (only if the profile allows it)",
    )
    return parser


def print_audit(workspace: Workspace, limit: int, database_url: str | None) -> None:
    target = get_audit_target(database_url, workspace)
    if not database_url and not workspace.db_path.exists():
        print("No audit log yet.")
        return
    log = AuditLog(target, profile="-")
    try:
        for row in reversed(log.find_recent(limit)):
            ms = f"{row['duration_ms']:.0f}ms" if row["duration_ms"] is not None else "-"
            print(
                f"{row['started_at']} [{row['profile']}] {row['agent']:<17} {row['tool']:<30} "
                f"{row['verdict']:<5} {row['approved_by'] or '':<8} {row['status']:<8} {ms}"
            )
    finally:
        log.close()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    workspace = Workspace(args.workspace.resolve()) if args.workspace else DEFAULT_WORKSPACE
    if args.request == ["audit"]:
        try:
            print_audit(workspace, args.limit, DATABASE_URL)
        except AuditConfigError as exc:
            print(f"Setup error: {exc}", file=sys.stderr)
            return 2
        return 0
    try:
        policy = load_policy(args.profile)
    except PolicyError as exc:
        print(f"Policy error: {exc}", file=sys.stderr)
        return 2
    if args.auto_approve and not policy.is_auto_approve_allowed:
        print(f"The '{policy.profile}' profile does not allow --auto-approve.", file=sys.stderr)
        return 2
    approver = build_auto_approver() if args.auto_approve else ask_in_terminal
    try:
        session = Session(policy, workspace, approver, database_url=DATABASE_URL)
    except (PolicyError, AuditConfigError) as exc:
        print(f"Setup error: {exc}", file=sys.stderr)
        return 2
    print(f"AgentDesk | profile: {policy.profile} | workspace: {workspace.root}")
    result = asyncio.run(session.run(" ".join(args.request)))
    print(
        f"\nDone: {result.subtype} | {result.num_turns} turns | {result.duration_s:.1f}s | "
        f"~${result.cost_usd:.4f} | approvals asked: {len(result.approval_requests)} | "
        f"declined: {len(result.declined)} | blocked by policy: {len(result.denials)}"
    )
    return 0 if result.subtype == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
