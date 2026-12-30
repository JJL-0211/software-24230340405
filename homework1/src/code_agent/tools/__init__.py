"""Tools package for Multi-Language Code Agent."""

from pathlib import Path

from .ast_analyzer import (
    AnalyzeCodeTool,
    AnalyzePythonASTTool,
    analyze_code_source,
    analyze_python_source,
)
from .base import BaseTool, ToolExecutionResult, ToolRegistry
from .code_executor import RunCodeSnippetTool, RunPythonSnippetTool
from .file_tools import ListFilesTool, ReadFileTool, SearchCodeTool
from .git_tools import GitDiffTool

__all__ = [
    "AnalyzeCodeTool",
    "AnalyzePythonASTTool",
    "BaseTool",
    "GitDiffTool",
    "ListFilesTool",
    "ReadFileTool",
    "RunCodeSnippetTool",
    "RunPythonSnippetTool",
    "SearchCodeTool",
    "ToolExecutionResult",
    "ToolRegistry",
    "analyze_code_source",
    "analyze_python_source",
    "create_default_registry",
]


def create_default_registry(workspace_root: Path) -> ToolRegistry:
    """Create a ToolRegistry populated with all built-in multi-language code tools."""
    registry = ToolRegistry()
    registry.register(ListFilesTool(workspace_root))
    registry.register(ReadFileTool(workspace_root))
    registry.register(SearchCodeTool(workspace_root))
    registry.register(AnalyzeCodeTool(workspace_root))
    registry.register(AnalyzePythonASTTool(workspace_root))
    registry.register(RunCodeSnippetTool(workspace_root))
    registry.register(RunPythonSnippetTool(workspace_root))
    registry.register(GitDiffTool(workspace_root))
    return registry
