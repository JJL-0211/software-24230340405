"""Interactive CLI entry point for Homework 1 Code Agent."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from .agent import AgentStep, CodeAgent
from .config import AgentConfig

console = Console()


def _print_step(step: AgentStep) -> None:
    if not step.tool_calls:
        return
    for tc in step.tool_calls:
        status = "[green]OK[/green]" if tc.success else f"[red]ERR: {tc.error}[/red]"
        args_str = json.dumps(tc.arguments, ensure_ascii=False)
        console.print(
            f"  [cyan]Step {step.step_index}[/cyan] -> [bold]{tc.tool_name}[/bold]({args_str}) "
            f"[{tc.duration_ms}ms] {status}"
        )


def _print_tools(agent: CodeAgent) -> None:
    table = Table(title="Registered Agent Tools")
    table.add_column("Tool Name", style="cyan", no_wrap=True)
    table.add_column("Description", style="white")
    for tool in agent.tools.list_tools():
        table.add_row(tool.name, tool.description)
    console.print(table)


def run_interactive(agent: CodeAgent) -> int:
    """Start a multi-turn REPL chat session."""
    console.print(
        Panel.fit(
            f"[bold cyan]Code Review & Analysis Agent (Qwen: {agent.config.model})[/bold cyan]\n"
            f"Workspace: [green]{agent.config.workspace_root}[/green]\n"
            "Commands: [yellow]/tools[/yellow], [yellow]/reset[/yellow], "
            "[yellow]/history[/yellow], [yellow]/exit[/yellow]",
            title="Homework 1 · Code Agent",
        )
    )

    while True:
        try:
            user_input = console.input("\n[bold green]You>[/bold green] ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\nBye!")
            return 0

        if not user_input:
            continue
        if user_input in {"/exit", "/quit", "exit", "quit"}:
            console.print("Bye!")
            return 0
        if user_input == "/reset":
            agent.reset_memory()
            console.print("[yellow]Conversation memory cleared.[/yellow]")
            continue
        if user_input == "/tools":
            _print_tools(agent)
            continue
        if user_input == "/history":
            console.print(f"[dim]Messages in memory: {len(agent.memory)}[/dim]")
            continue

        result = agent.run(user_input, on_step=_print_step)
        console.print(
            Panel(
                Markdown(result.answer),
                title=(
                    f"Agent Response · {len(result.steps)} step(s) · "
                    f"{result.total_tokens} tokens · {result.duration_ms}ms"
                ),
                border_style="blue" if not result.error else "red",
            )
        )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="code-agent",
        description="Code Review & Analysis Agent powered by Qwen (通义千问)",
    )
    parser.add_argument(
        "-p",
        "--prompt",
        type=str,
        default=None,
        help="Run a single query and exit (non-interactive mode).",
    )
    parser.add_argument(
        "-w",
        "--workspace",
        type=str,
        default=None,
        help="Workspace root directory for file/search/AST tools.",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Override Qwen model name (e.g., qwen-plus, qwen-turbo).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON result in single-prompt mode.",
    )

    args = parser.parse_args(argv)
    config = AgentConfig.from_env(workspace_root=Path(args.workspace) if args.workspace else None)
    if args.model:
        config.model = args.model

    agent = CodeAgent(config=config)

    if args.prompt:
        result = agent.run(args.prompt, on_step=None if args.json else _print_step)
        if args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            console.print(Markdown(result.answer))
        return 1 if result.error else 0

    return run_interactive(agent)


if __name__ == "__main__":
    sys.exit(main())
