"""Safe subprocess-based code executors for Python, JavaScript (Node.js), and Java (JDK)."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .base import BaseTool, ToolExecutionResult

BLOCKED_PATTERNS_BY_LANG = {
    "python": [
        r"\bsubprocess\b",
        r"\bos\.system\b",
        r"\bos\.popen\b",
        r"\bshutil\.rmtree\b",
        r"\bsocket\b",
        r"\burllib\b",
        r"\brequests\b",
        r"\bhttpx\b",
    ],
    "javascript": [
        r"\bchild_process\b",
        r"\bfs\.rmSync\b",
        r"\bfs\.unlinkSync\b",
        r"\bprocess\.exit\b",
        r"\bfetch\s*\(",
    ],
    "java": [
        r"Runtime\.getRuntime\(\)\.exec",
        r"\bProcessBuilder\b",
        r"\bjava\.net\.",
        r"\bFiles\.delete",
    ],
}


def _check_blocked(code: str, lang: str) -> str | None:
    for pattern in BLOCKED_PATTERNS_BY_LANG.get(lang, []):
        if re.search(pattern, code):
            return f"Blocked potentially unsafe {lang} operation matching pattern: {pattern}"
    return None


def _format_proc_result(
    tool_name: str,
    completed: subprocess.CompletedProcess[str],
    max_output_chars: int,
    extra_meta: dict[str, Any] | None = None,
) -> ToolExecutionResult:
    stdout = (completed.stdout or "")[:max_output_chars]
    stderr = (completed.stderr or "")[:max_output_chars]
    combined = []
    if stdout:
        combined.append(f"[STDOUT]\n{stdout.rstrip()}")
    if stderr:
        combined.append(f"[STDERR]\n{stderr.rstrip()}")
    if not combined:
        combined.append("(no output)")

    meta = {"returncode": completed.returncode}
    if extra_meta:
        meta.update(extra_meta)
    return ToolExecutionResult(
        tool_name=tool_name,
        success=completed.returncode == 0,
        output="\n\n".join(combined),
        error=None if completed.returncode == 0 else f"Exited with code {completed.returncode}",
        metadata=meta,
    )


class RunPythonSnippetTool(BaseTool):
    """Execute a short Python verification snippet in a subprocess with timeout protection."""

    name = "run_python_snippet"
    description = (
        "在受限子进程中执行一段简短的 Python 代码（可用于复现 Bug、运行断言验证修复逻辑），"
        "返回 stdout、stderr 和退出码，带有超时保护与危险系统调用拦截。"
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "code": {"type": "string", "description": "要执行的 Python 代码片段"},
            "timeout_seconds": {"type": "number", "description": "超时时间（秒），默认 5，最大 15"},
        },
        "required": ["code"],
    }

    def __init__(self, workspace_root: Path, max_output_chars: int = 4000) -> None:
        self.workspace_root = workspace_root.resolve()
        self.max_output_chars = max_output_chars

    def execute(self, code: str, timeout_seconds: float = 5.0, **_: Any) -> ToolExecutionResult:
        if not code or not code.strip():
            return ToolExecutionResult(self.name, False, "", "Code snippet cannot be empty.")

        blocked = _check_blocked(code, "python")
        if blocked:
            return ToolExecutionResult(self.name, False, "", blocked)

        timeout = max(1.0, min(float(timeout_seconds), 15.0))
        with tempfile.TemporaryDirectory() as tmp_dir:
            script_path = Path(tmp_dir) / "snippet.py"
            script_path.write_text(code, encoding="utf-8")
            try:
                completed = subprocess.run(
                    [sys.executable, str(script_path)],
                    cwd=str(self.workspace_root),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired:
                return ToolExecutionResult(
                    self.name,
                    False,
                    "",
                    f"Execution timed out after {timeout:.1f} seconds.",
                    metadata={"timed_out": True},
                )
        return _format_proc_result(self.name, completed, self.max_output_chars, {"language": "python"})


class RunCodeSnippetTool(BaseTool):
    """Multi-language safe code executor supporting Python, JavaScript (Node.js), and Java (JDK)."""

    name = "run_code_snippet"
    description = (
        "多语言受限代码执行沙箱：支持运行 Python、JavaScript (Node.js) 与 Java (JDK) 验证代码片段，"
        "带超时保护与高危系统调用拦截，返回真实 stdout/stderr 与退出码。"
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "language": {
                "type": "string",
                "enum": ["python", "javascript", "java"],
                "description": "编程语言：python / javascript / java",
            },
            "code": {"type": "string", "description": "要执行的完整验证代码片段（Java 请包含含 main 方法的 public class）"},
            "timeout_seconds": {"type": "number", "description": "超时时间（秒），默认 8，最大 15"},
        },
        "required": ["language", "code"],
    }

    def __init__(self, workspace_root: Path, max_output_chars: int = 4000) -> None:
        self.workspace_root = workspace_root.resolve()
        self.max_output_chars = max_output_chars

    def execute(
        self,
        language: str,
        code: str,
        timeout_seconds: float = 8.0,
        **_: Any,
    ) -> ToolExecutionResult:
        if not code or not code.strip():
            return ToolExecutionResult(self.name, False, "", "Code snippet cannot be empty.")

        raw = (language or "python").strip().lower()
        lang = {"py": "python", "js": "javascript", "node": "javascript"}.get(raw, raw)
        if lang not in {"python", "javascript", "java"}:
            return ToolExecutionResult(
                self.name,
                False,
                "",
                f"Unsupported execution language '{language}'. Supported: python, javascript, java.",
            )

        blocked = _check_blocked(code, lang)
        if blocked:
            return ToolExecutionResult(self.name, False, "", blocked)

        timeout = max(1.0, min(float(timeout_seconds), 15.0))

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            try:
                if lang == "python":
                    p = tmp_path / "snippet.py"
                    p.write_text(code, encoding="utf-8")
                    completed = subprocess.run(
                        [sys.executable, str(p)],
                        cwd=str(self.workspace_root),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=timeout,
                    )
                    return _format_proc_result(self.name, completed, self.max_output_chars, {"language": "python"})

                if lang == "javascript":
                    if not shutil.which("node"):
                        return ToolExecutionResult(self.name, False, "", "Node.js is not installed on this machine.")
                    p = tmp_path / "snippet.js"
                    p.write_text(code, encoding="utf-8")
                    completed = subprocess.run(
                        ["node", str(p)],
                        cwd=str(self.workspace_root),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=timeout,
                    )
                    return _format_proc_result(self.name, completed, self.max_output_chars, {"language": "javascript"})

                # Java: compile with javac and execute with java
                if not shutil.which("javac") or not shutil.which("java"):
                    return ToolExecutionResult(self.name, False, "", "JDK (javac/java) is not installed on this machine.")
                m = re.search(r"\bpublic\s+class\s+([A-Za-z_][A-Za-z0-9_]*)\b", code)
                cls_name = m.group(1) if m else "Main"
                java_file = tmp_path / f"{cls_name}.java"
                java_file.write_text(code, encoding="utf-8")
                comp = subprocess.run(
                    [
                        "javac",
                        "-J-Duser.language=en",
                        "-J-Duser.country=US",
                        "-encoding",
                        "UTF-8",
                        str(java_file),
                    ],
                    cwd=str(tmp_path),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                )
                if comp.returncode != 0:
                    return _format_proc_result(
                        self.name, comp, self.max_output_chars, {"language": "java", "stage": "compile"}
                    )
                completed = subprocess.run(
                    ["java", "-Dfile.encoding=UTF-8", "-cp", str(tmp_path), cls_name],
                    cwd=str(tmp_path),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                )
                return _format_proc_result(self.name, completed, self.max_output_chars, {"language": "java", "stage": "run"})

            except subprocess.TimeoutExpired:
                return ToolExecutionResult(
                    self.name,
                    False,
                    "",
                    f"Execution timed out after {timeout:.1f} seconds.",
                    metadata={"timed_out": True, "language": lang},
                )
