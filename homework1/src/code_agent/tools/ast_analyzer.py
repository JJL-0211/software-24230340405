"""Multi-language static code analyzer (Python AST + JS node --check + Java javac + C++/Go/TS rules)."""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .base import BaseTool, ToolExecutionResult
from .file_tools import resolve_safe_path

EXT_TO_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".java": "java",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".c": "cpp",
    ".h": "cpp",
    ".hpp": "cpp",
    ".go": "go",
}


def detect_language(filename: str = "", explicit: Optional[str] = None) -> str:
    if explicit:
        raw = explicit.strip().lower()
        aliases = {"py": "python", "js": "javascript", "node": "javascript", "ts": "typescript", "c++": "cpp", "golang": "go"}
        return aliases.get(raw, raw)
    lower = filename.lower()
    for ext, lang in EXT_TO_LANG.items():
        if lower.endswith(ext):
            return lang
    return "python"


def _calc_cyclomatic_complexity(node: ast.AST) -> int:
    """Approximate McCabe cyclomatic complexity of a function/method AST node."""
    complexity = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
                ast.IfExp,
                ast.comprehension,
            ),
        ):
            complexity += 1
        elif isinstance(child, ast.BoolOp):
            complexity += max(0, len(child.values) - 1)
    return complexity


def analyze_python_source(source: str, filename: str = "<snippet>") -> Dict[str, Any]:
    """Run static AST checks on Python source code and return structured metrics & issues."""
    issues: List[Dict[str, Any]] = []
    functions: List[Dict[str, Any]] = []
    classes: List[str] = []

    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return {
            "filename": filename,
            "language": "python",
            "syntax_valid": False,
            "line_count": len(source.splitlines()),
            "issues": [
                {
                    "severity": "High",
                    "rule": "syntax-error",
                    "line": exc.lineno or 1,
                    "message": f"SyntaxError: {exc.msg}",
                }
            ],
            "functions": [],
            "classes": [],
        }

    imported_names: Dict[str, int] = {}
    used_names: Set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound = alias.asname or alias.name.split(".")[0]
                imported_names[bound] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    issues.append(
                        {
                            "severity": "Medium",
                            "rule": "wildcard-import",
                            "line": node.lineno,
                            "message": f"Avoid wildcard import 'from {node.module} import *'.",
                        }
                    )
                else:
                    bound = alias.asname or alias.name
                    imported_names[bound] = node.lineno
        elif isinstance(node, ast.Name):
            used_names.add(node.id)
        elif isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name):
                used_names.add(node.value.id)
        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)
            if ast.get_docstring(node) is None:
                issues.append(
                    {
                        "severity": "Low",
                        "rule": "missing-docstring",
                        "line": node.lineno,
                        "message": f"Class '{node.name}' is missing a docstring.",
                    }
                )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_lineno = getattr(node, "end_lineno", node.lineno)
            length = max(1, end_lineno - node.lineno + 1)
            complexity = _calc_cyclomatic_complexity(node)
            functions.append(
                {
                    "name": node.name,
                    "line": node.lineno,
                    "length": length,
                    "complexity": complexity,
                    "args_count": len(node.args.args),
                }
            )
            all_defaults = list(node.args.defaults) + [
                d for d in node.args.kw_defaults if d is not None
            ]
            for default in all_defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    issues.append(
                        {
                            "severity": "High",
                            "rule": "mutable-default-arg",
                            "line": node.lineno,
                            "message": (
                                f"Function '{node.name}' uses a mutable default argument "
                                f"({type(default).__name__}), which is shared across calls."
                            ),
                        }
                    )
            if complexity >= 8:
                issues.append(
                    {
                        "severity": "Medium",
                        "rule": "high-complexity",
                        "line": node.lineno,
                        "message": (
                            f"Function '{node.name}' has high cyclomatic complexity ({complexity}). "
                            "Consider splitting it into smaller helper functions."
                        ),
                    }
                )
            if length > 40:
                issues.append(
                    {
                        "severity": "Low",
                        "rule": "long-function",
                        "line": node.lineno,
                        "message": f"Function '{node.name}' is {length} lines long; consider refactoring.",
                    }
                )
            if ast.get_docstring(node) is None and not node.name.startswith("_"):
                issues.append(
                    {
                        "severity": "Low",
                        "rule": "missing-docstring",
                        "line": node.lineno,
                        "message": f"Public function '{node.name}' is missing a docstring.",
                    }
                )
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                issues.append(
                    {
                        "severity": "High",
                        "rule": "bare-except",
                        "line": node.lineno,
                        "message": (
                            "Bare 'except:' catches SystemExit and KeyboardInterrupt; "
                            "catch specific exception types instead."
                        ),
                    }
                )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
                issues.append(
                    {
                        "severity": "High",
                        "rule": "dangerous-eval-exec",
                        "line": node.lineno,
                        "message": f"Use of '{node.func.id}()' introduces code injection security risk.",
                    }
                )
        elif isinstance(node, ast.Compare):
            for op, comp in zip(node.ops, node.comparators):
                if (
                    isinstance(op, (ast.Eq, ast.NotEq))
                    and isinstance(comp, ast.Constant)
                    and comp.value is None
                ):
                    issues.append(
                        {
                            "severity": "Low",
                            "rule": "none-comparison",
                            "line": node.lineno,
                            "message": "Use 'is None' or 'is not None' instead of '=='/'!='.",
                        }
                    )

    for imp_name, lineno in imported_names.items():
        if imp_name not in used_names:
            issues.append(
                {
                    "severity": "Low",
                    "rule": "unused-import",
                    "line": lineno,
                    "message": f"Imported symbol '{imp_name}' appears to be unused.",
                }
            )

    issues.sort(key=lambda item: ({"High": 0, "Medium": 1, "Low": 2}[item["severity"]], item["line"]))

    return {
        "filename": filename,
        "language": "python",
        "syntax_valid": True,
        "line_count": len(source.splitlines()),
        "classes": classes,
        "functions": functions,
        "issue_count": len(issues),
        "issues": issues,
    }


def _scan_rules(source: str, rules: List[tuple[str, str, str, str]]) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for idx, line in enumerate(source.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        for pat, severity, rule, msg in rules:
            if re.search(pat, line):
                found.append({"severity": severity, "rule": rule, "line": idx, "message": msg})
    return found


def analyze_code_source(
    source: str,
    language: Optional[str] = None,
    filename: str = "<snippet>",
) -> Dict[str, Any]:
    """Perform static analysis across Python, JavaScript, TypeScript, Java, C++, Go, etc."""
    lang = detect_language(filename=filename, explicit=language)
    if lang == "python":
        return analyze_python_source(source, filename=filename)

    syntax_valid = True
    issues: List[Dict[str, Any]] = []

    if lang in {"javascript", "typescript"}:
        issues = _scan_rules(
            source,
            [
                (r"\beval\s*\(", "High", "dangerous-eval", "Use of eval() enables code injection."),
                (r"\bnew\s+Function\s*\(", "High", "dangerous-new-function", "Use of new Function() enables code injection."),
                (r"\bcatch\s*(\([^)]*\))?\s*\{\s*\}", "High", "empty-catch", "Empty catch block silently swallows errors."),
                (r"\binnerHTML\s*=", "High", "xss-innerhtml", "Assigning raw innerHTML risks XSS injection."),
                (r"(?<![=!])==(?!=)", "Low", "loose-equality", "Use strict equality '===' instead of '=='."),
                (r"\bvar\s+\w+", "Low", "prefer-const-let", "Prefer 'const' or 'let' over 'var'."),
            ],
        )
        if lang == "javascript" and shutil.which("node"):
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / (Path(filename).name if filename.endswith(".js") else "snippet.js")
                p.write_text(source, encoding="utf-8")
                proc = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, timeout=8)
                if proc.returncode != 0:
                    syntax_valid = False
                    issues.insert(0, {"severity": "High", "rule": "syntax-error", "line": 1, "message": (proc.stderr or proc.stdout).strip()[:300]})

    elif lang == "java":
        issues = _scan_rules(
            source,
            [
                (r"Runtime\.getRuntime\(\)\.exec\s*\(", "High", "command-injection", "Direct Runtime.exec() risks command injection."),
                (r"\bcatch\s*\([^)]*\)\s*\{\s*\}", "High", "empty-catch", "Empty catch block hides runtime exceptions."),
                (r'==\s*"[^"]*"|"[^"]*"\s*==', "High", "string-reference-equality", "Use .equals() or Objects.equals() instead of '==' for String comparison."),
                (r"\bSystem\.exit\s*\(", "Medium", "system-exit", "Calling System.exit() terminates the JVM abruptly."),
            ],
        )
        if shutil.which("javac"):
            m = re.search(r"\bpublic\s+class\s+([A-Za-z_][A-Za-z0-9_]*)\b", source)
            cls_name = m.group(1) if m else (Path(filename).stem if filename.endswith(".java") else "Main")
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / f"{cls_name}.java"
                p.write_text(source, encoding="utf-8")
                proc = subprocess.run(
                    ["javac", "-J-Duser.language=en", "-J-Duser.country=US", "-encoding", "UTF-8", str(p)],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc.returncode != 0:
                    syntax_valid = False
                    issues.insert(0, {"severity": "High", "rule": "compile-error", "line": 1, "message": (proc.stderr or proc.stdout).strip()[:400]})

    elif lang == "cpp":
        issues = _scan_rules(
            source,
            [
                (r"\b(gets|strcpy|strcat|sprintf)\s*\(", "High", "unsafe-c-buffer-func", "Unsafe C buffer function risks buffer overflow; prefer std::string or snprintf."),
                (r"\bsystem\s*\(", "High", "command-injection", "Calling system() introduces command injection risk."),
                (r"\bcatch\s*\(\s*\.\.\.\s*\)\s*\{\s*\}", "High", "empty-catch-all", "Empty catch(...) hides all exceptions."),
            ],
        )

    elif lang == "go":
        issues = _scan_rules(
            source,
            [
                (r"exec\.Command\s*\(", "High", "command-injection", "exec.Command() with untrusted input risks command injection."),
                (r"\bpanic\s*\(", "Medium", "avoid-panic", "Return explicit errors instead of panic() in library code."),
            ],
        )

    else:
        issues = _scan_rules(
            source,
            [
                (r"\b(eval|exec|system)\s*\(", "High", "dangerous-exec", "Potential dynamic execution / injection risk."),
                (r"(?i)(password|secret|api_key)\s*=\s*['\"][^'\"]+['\"]", "High", "hardcoded-secret", "Potential hardcoded credential detected."),
            ],
        )

    issues.sort(key=lambda item: ({"High": 0, "Medium": 1, "Low": 2}[item["severity"]], item["line"]))
    return {
        "filename": filename,
        "language": lang,
        "syntax_valid": syntax_valid,
        "line_count": len(source.splitlines()),
        "issue_count": len(issues),
        "issues": issues,
    }


class AnalyzePythonASTTool(BaseTool):
    """Tool that performs AST-based static analysis on a Python file or code snippet."""

    name = "analyze_python_ast"
    description = (
        "对指定的 Python 文件或代码片段执行静态 AST 解析与质量检查，"
        "检测语法错误、可变默认参数、裸 except、eval/exec 安全风险、高圈复杂度、未使用的导入等问题。"
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "工作区内的 Python 文件路径（与 code 二选一）"},
            "code": {"type": "string", "description": "直接传入的 Python 源代码字符串（与 path 二选一）"},
        },
        "required": [],
    }

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()

    def execute(
        self,
        path: Optional[str] = None,
        code: Optional[str] = None,
        **_: Any,
    ) -> ToolExecutionResult:
        if not path and not code:
            return ToolExecutionResult(self.name, False, "", "Please provide either 'path' or 'code' to analyze.")

        if path:
            try:
                file_path = resolve_safe_path(self.workspace_root, path)
            except PermissionError as exc:
                return ToolExecutionResult(self.name, False, "", str(exc))
            if not file_path.exists() or not file_path.is_file():
                return ToolExecutionResult(self.name, False, "", f"File not found: '{path}'")
            try:
                source = file_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                return ToolExecutionResult(self.name, False, "", f"Cannot decode file: '{path}'")
            report = analyze_python_source(
                source, filename=file_path.relative_to(self.workspace_root).as_posix()
            )
        else:
            report = analyze_python_source(code or "", filename="<inline_code>")

        return ToolExecutionResult(
            tool_name=self.name,
            success=True,
            output=json.dumps(report, ensure_ascii=False, indent=2),
            metadata={"issue_count": len(report["issues"]), "syntax_valid": report["syntax_valid"]},
        )


class AnalyzeCodeTool(BaseTool):
    """Multi-language static analyzer supporting Python, JavaScript, TypeScript, Java, C++, Go."""

    name = "analyze_code"
    description = (
        "多语言静态代码体检工具：支持 Python (AST)、JavaScript (Node 语法+安全规则)、"
        "Java (JDK javac 编译+安全规则)、TypeScript、C++、Go 等多种编程语言的语法与安全缺陷检测。"
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "工作区内的代码文件路径（自动按扩展名识别语言，与 code 二选一）"},
            "code": {"type": "string", "description": "直接传入的源代码字符串（与 path 二选一）"},
            "language": {
                "type": "string",
                "description": "可选，显式指定语言（python / javascript / typescript / java / cpp / go）",
            },
        },
        "required": [],
    }

    def __init__(self, workspace_root: Path) -> None:
        self.workspace_root = workspace_root.resolve()

    def execute(
        self,
        path: Optional[str] = None,
        code: Optional[str] = None,
        language: Optional[str] = None,
        **_: Any,
    ) -> ToolExecutionResult:
        if not path and not code:
            return ToolExecutionResult(self.name, False, "", "Please provide either 'path' or 'code' to analyze.")

        if path:
            try:
                file_path = resolve_safe_path(self.workspace_root, path)
            except PermissionError as exc:
                return ToolExecutionResult(self.name, False, "", str(exc))
            if not file_path.exists() or not file_path.is_file():
                return ToolExecutionResult(self.name, False, "", f"File not found: '{path}'")
            try:
                source = file_path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                return ToolExecutionResult(self.name, False, "", f"Cannot decode file: '{path}'")
            rel = file_path.relative_to(self.workspace_root).as_posix()
            report = analyze_code_source(source, language=language, filename=rel)
        else:
            report = analyze_code_source(code or "", language=language, filename="<inline_code>")

        return ToolExecutionResult(
            tool_name=self.name,
            success=True,
            output=json.dumps(report, ensure_ascii=False, indent=2),
            metadata={
                "language": report["language"],
                "issue_count": len(report["issues"]),
                "syntax_valid": report["syntax_valid"],
            },
        )
