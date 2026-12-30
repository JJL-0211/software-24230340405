"""CLI entry point for Homework 2 Multi-Language Multi-Agent Workflow MVP."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table

from .config import WorkflowConfig
from .engine import WorkflowEngine
from .languages import (
    SUPPORTED_LANGUAGES,
    detect_language_from_path,
    get_language_spec,
    normalize_language,
)
from .llm import QwenWorkflowLLM
from .state import WorkflowState
from .workflows import build_code_quality_workflow, build_review_fix_workflow

console = Console()


def _on_event(evt: Dict[str, Any]) -> None:
    kind = evt.get("event", "")
    if kind == "node_started":
        console.print(f"  [cyan]▶ Running node:[/cyan] [bold]{evt['node_id']}[/bold]")
    elif kind == "parallel_branch_completed":
        console.print(
            f"    [green]✓ Parallel branch done:[/green] {evt['branch_id']} — {evt.get('summary', '')}"
        )
    elif kind == "node_completed":
        console.print(
            f"  [green]✔ Completed node:[/green] [bold]{evt['node_id']}[/bold] → next: [yellow]{evt.get('next_node')}[/yellow]"
        )
    elif kind == "node_error":
        console.print(
            f"  [red]✖ Node error ({evt['node_id']}, attempt {evt['attempt']}):[/red] {evt.get('error')}"
        )


def _render_summary(state: WorkflowState, messages: list[dict[str, Any]], cp_path: Optional[Path]) -> None:
    spec = get_language_spec(state.language)
    log_table = Table(
        title=f"Workflow Execution Summary (run_id={state.run_id}, lang={spec.key})"
    )
    log_table.add_column("Node", style="cyan")
    log_table.add_column("Agent", style="magenta")
    log_table.add_column("Status")
    log_table.add_column("Duration (ms)", justify="right")
    log_table.add_column("Tokens", justify="right")
    log_table.add_column("Summary")

    for entry in state.execution_logs:
        color = "green" if entry.status == "completed" else "red"
        log_table.add_row(
            entry.node_id,
            entry.agent_name,
            f"[{color}]{entry.status}[/{color}]",
            str(entry.duration_ms),
            str(entry.tokens_used),
            entry.summary or (entry.error or ""),
        )
    console.print(log_table)

    msg_table = Table(title="Inter-Agent MessageBus Audit")
    msg_table.add_column("From", style="cyan")
    msg_table.add_column("To", style="yellow")
    msg_table.add_column("Type", style="green")
    msg_table.add_column("Message")
    for m in messages:
        msg_table.add_row(m["sender"], m["receiver"], m["msg_type"], m["content"])
    console.print(msg_table)

    if state.current_code:
        console.print(
            Panel(
                Syntax(state.current_code, spec.key, line_numbers=True),
                title=f"Final Code ({spec.source_filename(state.module_name)} · v{len(state.code_revisions)})",
            )
        )

    if state.test_result:
        badge = "[green]PASSED[/green]" if state.test_result.passed else "[red]FAILED[/red]"
        console.print(
            Panel(
                state.test_result.stdout or state.test_result.stderr,
                title=f"{spec.test_framework} Verification: {badge}",
            )
        )

    if cp_path:
        console.print(f"[dim]Checkpoint saved at: {cp_path}[/dim]")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="workflow-mvp",
        description="Multi-Language Multi-Agent Code Quality & Repair Workflow MVP (Qwen)",
    )
    parser.add_argument(
        "--language",
        "-l",
        type=str,
        default=None,
        choices=list(SUPPORTED_LANGUAGES.keys()),
        help="Target programming language (python, javascript, java, cpp, go).",
    )
    parser.add_argument(
        "--task",
        type=str,
        default=None,
        help="Natural language coding requirement (runs full coder -> reviewer ⇄ fixer -> parallel[tester, doc]).",
    )
    parser.add_argument(
        "--file",
        type=str,
        default=None,
        help="Existing source file (.py/.js/.java/.cpp/.go) to review, repair, test, and document.",
    )
    parser.add_argument(
        "--module-name",
        type=str,
        default="solution",
        help="Module/Class name used for testing and documentation.",
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=None,
        help="Maximum review-fix loop rounds.",
    )
    parser.add_argument(
        "--resume",
        type=str,
        default=None,
        help="Path to a checkpoint.json file to resume a failed/interrupted workflow run.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON result instead of rich terminal tables.",
    )

    args = parser.parse_args(argv)
    config = WorkflowConfig.from_env()
    if args.max_rounds is not None:
        config.max_review_rounds = max(1, args.max_rounds)

    llm = QwenWorkflowLLM(config)

    if args.resume:
        cp_path = Path(args.resume)
        raw = json.loads(cp_path.read_text(encoding="utf-8"))
        wf_name = raw.get("state", {}).get("workflow_name", "code_quality_workflow")
        graph = (
            build_review_fix_workflow(llm, node_retries=config.node_retries)
            if wf_name == "review_fix_workflow"
            else build_code_quality_workflow(llm, node_retries=config.node_retries)
        )
        engine = WorkflowEngine(graph=graph, runs_dir=config.runs_dir)
        state, bus = engine.resume(cp_path, on_event=None if args.json else _on_event)
    elif args.file:
        src_path = Path(args.file)
        if not src_path.exists():
            console.print(f"[red]File not found: {src_path}[/red]")
            return 1
        code = src_path.read_text(encoding="utf-8")
        lang = normalize_language(args.language or detect_language_from_path(src_path.name))
        graph = build_review_fix_workflow(llm, node_retries=config.node_retries)
        engine = WorkflowEngine(graph=graph, runs_dir=config.runs_dir)
        state = WorkflowState(
            language=lang,
            requirement=args.task or f"审查并修复 {src_path.name} 中的全部缺陷，保持清晰可测的接口。",
            module_name=src_path.stem,
            max_review_rounds=config.max_review_rounds,
        )
        state.add_code_revision("user", code, f"Loaded from {src_path.name}")
        state, bus = engine.run(state, on_event=None if args.json else _on_event)
    else:
        lang = normalize_language(args.language or "python")
        requirement = (
            args.task
            or "实现一个简易的银行账户管理模块 BankAccount，支持存款 deposit、取款 withdraw、转账 transfer、查询余额，要求校验非负金额、余额不足抛错。"
        )
        graph = build_code_quality_workflow(llm, node_retries=config.node_retries)
        engine = WorkflowEngine(graph=graph, runs_dir=config.runs_dir)
        state = WorkflowState(
            language=lang,
            requirement=requirement,
            module_name=args.module_name,
            max_review_rounds=config.max_review_rounds,
        )
        state, bus = engine.run(state, on_event=None if args.json else _on_event)

    cp = engine.get_checkpoint_path(state.run_id)
    if args.json:
        print(
            json.dumps(
                {
                    "state": state.to_dict(),
                    "messages": bus.to_list(),
                    "checkpoint_path": str(cp) if cp else None,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _render_summary(state, bus.to_list(), cp)

    return 0 if state.status == "completed" else 1


if __name__ == "__main__":
    sys.exit(main())
