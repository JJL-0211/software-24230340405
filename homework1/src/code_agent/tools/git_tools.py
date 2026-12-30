"""Git status & diff inspection tool for reviewing real local repository changes."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from .base import BaseTool, ToolExecutionResult


class GitDiffTool(BaseTool):
    """Inspect uncommitted Git changes in the current workspace (for PR / pre-commit review)."""

    name = "git_diff"
    description = (
        "查看当前工作区 Git 仓库的变更状态（git status）和未提交的代码差异（git diff），"
        "适合在提交代码前对本地修改做自动 Code Review。"
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "staged": {
                "type": "boolean",
                "description": "是否仅查看已 git add 暂存的改动，默认 false",
            },
            "file_path": {
                "type": "string",
                "description": "可选，限定查看某个文件的 diff",
            },
        },
        "required": [],
    }

    def __init__(self, workspace_root: Path, max_chars: int = 10000) -> None:
        self.workspace_root = workspace_root.resolve()
        self.max_chars = max_chars

    def execute(
        self,
        staged: bool = False,
        file_path: str = "",
        **_: Any,
    ) -> ToolExecutionResult:
        try:
            status_proc = subprocess.run(
                ["git", "status", "--short"],
                cwd=str(self.workspace_root),
                capture_output=True,
                text=True,
                timeout=8,
            )
        except FileNotFoundError:
            return ToolExecutionResult(self.name, False, "", "Git is not installed on this machine.")
        except subprocess.TimeoutExpired:
            return ToolExecutionResult(self.name, False, "", "Git status timed out.")

        if status_proc.returncode != 0:
            return ToolExecutionResult(
                self.name,
                False,
                "",
                f"Current workspace is not a Git repository: {status_proc.stderr.strip()}",
            )

        diff_cmd = ["git", "diff"]
        if staged:
            diff_cmd.append("--cached")
        if file_path:
            diff_cmd.extend(["--", file_path])

        diff_proc = subprocess.run(
            diff_cmd,
            cwd=str(self.workspace_root),
            capture_output=True,
            text=True,
            timeout=10,
        )

        status_text = status_proc.stdout.strip() or "(clean working tree)"
        diff_text = diff_proc.stdout.strip() or "(no uncommitted diff)"
        sections = [
            f"=== git status ===\n{status_text}",
            f"=== git diff ===\n{diff_text}",
        ]
        if diff_text == "(no uncommitted diff)":
            log_proc = subprocess.run(
                ["git", "log", "-n", "3", "--stat"],
                cwd=str(self.workspace_root),
                capture_output=True,
                text=True,
                timeout=8,
            )
            if log_proc.returncode == 0 and log_proc.stdout.strip():
                sections.append(f"=== recent commits (git log -n 3 --stat) ===\n{log_proc.stdout.strip()}")
        combined = "\n\n".join(sections)
        if len(combined) > self.max_chars:
            combined = combined[: self.max_chars] + "\n... [diff truncated]"

        return ToolExecutionResult(
            tool_name=self.name,
            success=True,
            output=combined,
            metadata={"staged": staged},
        )
