"""Workspace-sandboxed file listing, reading, and code search tools."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, List, Optional

from .base import BaseTool, ToolExecutionResult

IGNORED_DIRS = {
    ".git",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
    "node_modules",
    ".idea",
    ".vscode",
}


def resolve_safe_path(workspace_root: Path, target_path: str) -> Path:
    """Resolve a relative or absolute path and ensure it stays within workspace_root."""
    root = workspace_root.resolve()
    raw = Path(target_path) if target_path else Path(".")
    candidate = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise PermissionError(
            f"Access denied: '{target_path}' resolves outside workspace '{root}'."
        ) from exc
    return candidate


class ListFilesTool(BaseTool):
    """List files in a directory inside the workspace."""

    name = "list_files"
    description = (
        "列出工作区指定目录下的文件和子目录（自动忽略 .git、__pycache__ 等缓存目录）。"
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "directory": {
                "type": "string",
                "description": "相对于工作区根目录的路径，默认为 '.'",
            },
            "max_depth": {
                "type": "integer",
                "description": "最大递归深度，默认为 3",
            },
        },
        "required": [],
    }

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()

    def execute(self, directory: str = ".", max_depth: int = 3, **_: Any) -> ToolExecutionResult:
        try:
            target_dir = resolve_safe_path(self.workspace_root, directory)
        except PermissionError as exc:
            return ToolExecutionResult(self.name, False, "", str(exc))

        if not target_dir.exists():
            return ToolExecutionResult(
                self.name, False, "", f"Directory does not exist: '{directory}'"
            )
        if not target_dir.is_dir():
            return ToolExecutionResult(
                self.name, False, "", f"Path is not a directory: '{directory}'"
            )

        max_depth = max(1, min(int(max_depth), 6))
        entries: List[str] = []
        base_parts = len(target_dir.parts)

        for current_root, dirs, files in os.walk(target_dir):
            current_path = Path(current_root)
            depth = len(current_path.parts) - base_parts
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            if depth >= max_depth:
                dirs[:] = []
            for fname in sorted(files):
                if fname == ".env":
                    continue  # Never leak local secrets through file listings
                rel = (current_path / fname).relative_to(self.workspace_root)
                entries.append(rel.as_posix())
                if len(entries) >= 200:
                    break
            if len(entries) >= 200:
                break

        output = "\n".join(entries) if entries else "(empty directory)"
        return ToolExecutionResult(
            tool_name=self.name,
            success=True,
            output=output,
            metadata={"count": len(entries), "directory": directory},
        )


class ReadFileTool(BaseTool):
    """Read a text/source file from the workspace with line numbers."""

    name = "read_file"
    description = "读取工作区内的源代码或文本文件，返回带行号的内容，支持指定起始行和结束行。"
    parameters_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "文件路径（相对于工作区根目录），例如 'examples/buggy_calculator.py'",
            },
            "start_line": {
                "type": "integer",
                "description": "起始行号（从 1 开始，可选）",
            },
            "end_line": {
                "type": "integer",
                "description": "结束行号（包含该行，可选）",
            },
        },
        "required": ["path"],
    }

    def __init__(self, workspace_root: Path, max_chars: int = 12000) -> None:
        self.workspace_root = workspace_root.resolve()
        self.max_chars = max_chars

    def execute(
        self,
        path: str,
        start_line: Optional[int] = None,
        end_line: Optional[int] = None,
        **_: Any,
    ) -> ToolExecutionResult:
        try:
            file_path = resolve_safe_path(self.workspace_root, path)
        except PermissionError as exc:
            return ToolExecutionResult(self.name, False, "", str(exc))

        if file_path.name == ".env":
            return ToolExecutionResult(
                self.name, False, "", "Access denied: reading '.env' secrets file is forbidden."
            )
        if not file_path.exists():
            return ToolExecutionResult(
                self.name, False, "", f"File not found: '{path}'"
            )
        if not file_path.is_file():
            return ToolExecutionResult(
                self.name, False, "", f"Path is not a regular file: '{path}'"
            )

        try:
            content = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return ToolExecutionResult(
                self.name, False, "", f"Cannot read binary or non-UTF-8 file: '{path}'"
            )

        lines = content.splitlines()
        total_lines = len(lines)
        start = max(1, int(start_line)) if start_line is not None else 1
        end = min(total_lines, int(end_line)) if end_line is not None else total_lines

        if start > total_lines and total_lines > 0:
            return ToolExecutionResult(
                self.name,
                False,
                "",
                f"start_line ({start}) exceeds total lines ({total_lines}).",
            )

        numbered = [f"{i:4d} | {lines[i - 1]}" for i in range(start, end + 1)]
        result_text = "\n".join(numbered)
        truncated = False
        if len(result_text) > self.max_chars:
            result_text = result_text[: self.max_chars] + "\n... [truncated]"
            truncated = True

        return ToolExecutionResult(
            tool_name=self.name,
            success=True,
            output=result_text,
            metadata={
                "path": file_path.relative_to(self.workspace_root).as_posix(),
                "total_lines": total_lines,
                "start_line": start,
                "end_line": end,
                "truncated": truncated,
            },
        )


class SearchCodeTool(BaseTool):
    """Search for keywords or regex patterns across source files in the workspace."""

    name = "search_code"
    description = "在工作区代码文件中按关键词或正则表达式搜索匹配行，返回文件名、行号与内容。"
    parameters_schema = {
        "type": "object",
        "properties": {
            "pattern": {
                "type": "string",
                "description": "要搜索的关键词或正则表达式",
            },
            "directory": {
                "type": "string",
                "description": "限定搜索的子目录，默认 '.'",
            },
            "file_extension": {
                "type": "string",
                "description": "限定文件扩展名，例如 '.py'（可选）",
            },
        },
        "required": ["pattern"],
    }

    def __init__(self, workspace_root: Path, max_matches: int = 50) -> None:
        self.workspace_root = workspace_root.resolve()
        self.max_matches = max_matches

    def execute(
        self,
        pattern: str,
        directory: str = ".",
        file_extension: Optional[str] = None,
        **_: Any,
    ) -> ToolExecutionResult:
        if not pattern:
            return ToolExecutionResult(self.name, False, "", "Search pattern cannot be empty.")

        try:
            target_dir = resolve_safe_path(self.workspace_root, directory)
        except PermissionError as exc:
            return ToolExecutionResult(self.name, False, "", str(exc))

        if not target_dir.exists() or not target_dir.is_dir():
            return ToolExecutionResult(
                self.name, False, "", f"Invalid search directory: '{directory}'"
            )

        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            return ToolExecutionResult(self.name, False, "", f"Invalid regex pattern: {exc}")

        matches: List[str] = []
        for current_root, dirs, files in os.walk(target_dir):
            dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
            for fname in sorted(files):
                if fname == ".env":
                    continue
                if file_extension and not fname.endswith(file_extension):
                    continue
                fpath = Path(current_root) / fname
                try:
                    text = fpath.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                rel = fpath.relative_to(self.workspace_root).as_posix()
                for idx, line in enumerate(text.splitlines(), start=1):
                    if regex.search(line):
                        matches.append(f"{rel}:{idx}: {line.strip()}")
                        if len(matches) >= self.max_matches:
                            break
                if len(matches) >= self.max_matches:
                    break
            if len(matches) >= self.max_matches:
                break

        output = "\n".join(matches) if matches else "No matches found."
        return ToolExecutionResult(
            tool_name=self.name,
            success=True,
            output=output,
            metadata={"match_count": len(matches), "pattern": pattern},
        )
