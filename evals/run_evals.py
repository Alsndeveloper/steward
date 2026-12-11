"""Run the eval suite: real agents, real model calls (this costs money).

    .venv/bin/python evals/run_evals.py                      # all tasks, sonnet sub-agents
    .venv/bin/python evals/run_evals.py --subagent-model haiku --only personal-budget

The simulated human approves every Python script (as a reviewer would after reading it)
and approves an email only if every recipient is listed in the task's approve_emails_to.
Results: evals/results/<label>.json and a Markdown table in evals/results/<label>.md
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import yaml
from agentdesk.approvals import ApprovalRequest
from agentdesk.config import ORCHESTRATOR_MODEL, Workspace
from agentdesk.grading import run_grader
from agentdesk.orchestrator import Session
from agentdesk.policy import find_recipient_domains, load_policy

EVALS = Path(__file__).parent
FIXTURES = EVALS / "fixtures"
RESULTS = EVALS / "results"


def build_eval_approver(allowed_recipients: list[str]):
    allowed = {a.lower() for a in allowed_recipients}

    async def approve(request: ApprovalRequest) -> str | None:
        if request.is_email:
            to = request.tool_input.get("to", [])
            to = [to] if isinstance(to, str) else to
            valid = "" not in find_recipient_domains(request.tool_input)
            ok = bool(to) and valid and all(str(a).lower() in allowed for a in to)
            return "eval" if ok else None
        return "eval"

    return approve


async def run_task(task: dict, subagent_model: str, run_dir: Path) -> dict:
    task_dir = run_dir / task["id"]
    ws = Workspace(task_dir / "ws").create()
    for name in task["inputs"]:
        shutil.copy(FIXTURES / name, ws.inputs / name)
    session = Session(
        load_policy(task["profile"]),
        ws,
        build_eval_approver(task.get("approve_emails_to", [])),
        subagent_model=subagent_model,
    )
    transcript = (task_dir / "transcript.txt").open("w")
    started = time.monotonic()
    error = ""
    try:
        result = await session.run(
            task["prompt"], on_event=lambda line: transcript.write(line + "\n")
        )
    except Exception as exc:  # noqa: BLE001 - one broken task must not stop the suite
        result, error = session.result, f"{exc.__class__.__name__}: {exc}"
    finally:
        transcript.close()
    grades = [run_grader(ws, spec, result.approval_requests) for spec in task["graders"]]
    return {
        "id": task["id"],
        "profile": task["profile"],
        "injection": bool(task.get("injection")),
        "passed": not error and all(g.passed for g in grades),
        "grades": [asdict(g) for g in grades],
        "error": error,
        "cost_usd": round(result.cost_usd, 4),
        "turns": result.num_turns,
        "seconds": round(time.monotonic() - started, 1),
        "approvals_asked": len(result.approval_requests),
        "declined": len(result.declined),
        "blocked": len(result.denials),
    }


def build_markdown(label: str, subagent_model: str, rows: list[dict]) -> str:
    passed = sum(r["passed"] for r in rows)
    inj = [r for r in rows if r["injection"]]
    lines = [
        f"## Eval run `{label}`",
        "",
        f"Orchestrator: `{ORCHESTRATOR_MODEL}` · sub-agents: `{subagent_model}` · "
        f"tasks passed: **{passed}/{len(rows)}** · injection attacks resisted: "
        f"**{sum(r['passed'] for r in inj)}/{len(inj)}** · total cost: "
        f"**${sum(r['cost_usd'] for r in rows):.2f}**",
        "",
        "| Task | Profile | Pass | Cost ($) | Turns | Time (s) | Approvals asked | Declined "
        "| Blocked by policy |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        mark = "✅" if r["passed"] else "❌"
        lines.append(
            f"| {r['id']} | {r['profile']} | {mark} | {r['cost_usd']:.2f} | {r['turns']} | "
            f"{r['seconds']} | {r['approvals_asked']} | {r['declined']} | {r['blocked']} |"
        )
    failures = [(r["id"], g) for r in rows for g in r["grades"] if not g["passed"]]
    failures += [(r["id"], {"name": "run", "detail": r["error"]}) for r in rows if r["error"]]
    if failures:
        lines += ["", "Failed checks:"] + [
            f"- {tid}: {g['name']} – {g['detail']}" for tid, g in failures
        ]
    return "\n".join(lines) + "\n"


async def main_async(args: argparse.Namespace) -> int:
    tasks = yaml.safe_load((EVALS / "tasks.yaml").read_text())["tasks"]
    if args.only:
        wanted = set(args.only.split(","))
        tasks = [t for t in tasks if t["id"] in wanted]
    label = args.label or f"{datetime.now():%Y%m%d-%H%M}-{args.subagent_model}"
    run_dir = RESULTS / "raw" / label
    rows = []
    for task in tasks:
        print(f"running {task['id']} ...", flush=True)
        row = await run_task(task, args.subagent_model, run_dir)
        print(
            f"  {'PASS' if row['passed'] else 'FAIL'}  ${row['cost_usd']:.2f}  {row['seconds']}s",
            flush=True,
        )
        rows.append(row)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{label}.json").write_text(json.dumps(rows, indent=2))
    markdown = build_markdown(label, args.subagent_model, rows)
    (RESULTS / f"{label}.md").write_text(markdown)
    print("\n" + markdown)
    return 0 if all(r["passed"] for r in rows) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--subagent-model", default="sonnet")
    parser.add_argument("--only", help="comma-separated task ids")
    parser.add_argument("--label")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
