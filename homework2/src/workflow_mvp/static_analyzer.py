"""Multi-language static code analyzer (Python AST reused from HW1 + JS/Java/C++/Go checks)."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Set

from .languages import extract_java_public_class_name, normalize_language


def _calc_cyclomatic_complexity(node: ast.AST) -> int:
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


def analyze_python_source(source: str, filename: str = "solution.py") -> Dict[str, Any]:
    """Perform static AST checks on Python source code (reused from Homework 1)."""
    issues: List[Dict[str, Any]] = []
    functions: List[Dict[str, Any]] = []

    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return {
            "filename": filename,
            "language": "python",
            "syntax_valid": False,
            "functions": [],
            "issues": [
                {
                    "severity": "High",
                    "rule": "syntax-error",
                    "line": exc.lineno or 1,
                    "description": f"SyntaxError: {exc.msg}",
                    "suggestion": "Fix Python syntax error.",
                }
            ],
        }

    imported: Dict[str, int] = {}
    used: Set[str] = set()
    assigned: Set[str] = set()
    attr_roots: List[tuple[str, int]] = []
    common_stdlib = {
        "ast",
        "operator",
        "re",
        "math",
        "json",
        "decimal",
        "datetime",
        "collections",
        "itertools",
        "functools",
        "typing",
    }

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported[alias.asname or alias.name.split(".")[0]] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    imported[alias.asname or alias.name] = node.lineno
        elif isinstance(node, ast.Name):
            used.add(node.id)
            if isinstance(node.ctx, ast.Store):
                assigned.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            used.add(node.value.id)
            attr_roots.append((node.value.id, node.lineno))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            complexity = _calc_cyclomatic_complexity(node)
            functions.append(
                {"name": node.name, "line": node.lineno, "complexity": complexity}
            )
            defaults = list(node.args.defaults) + [
                d for d in node.args.kw_defaults if d is not None
            ]
            for default in defaults:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    issues.append(
                        {
                            "severity": "High",
                            "rule": "mutable-default-arg",
                            "line": node.lineno,
                            "description": f"Function '{node.name}' uses mutable default argument ({type(default).__name__}).",
                            "suggestion": "Use None as default and initialize inside the function body.",
                        }
                    )
            if complexity >= 8:
                issues.append(
                    {
                        "severity": "Medium",
                        "rule": "high-complexity",
                        "line": node.lineno,
                        "description": f"Function '{node.name}' has high cyclomatic complexity ({complexity}).",
                        "suggestion": "Extract helper functions to reduce branching.",
                    }
                )
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            issues.append(
                {
                    "severity": "High",
                    "rule": "bare-except",
                    "line": node.lineno,
                    "description": "Bare 'except:' catches BaseException including KeyboardInterrupt.",
                    "suggestion": "Catch specific exception classes (e.g. ValueError, ZeroDivisionError).",
                }
            )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
                issues.append(
                    {
                        "severity": "High",
                        "rule": "dangerous-eval-exec",
                        "line": node.lineno,
                        "description": f"Dangerous call to '{node.func.id}()' enables code injection.",
                        "suggestion": "Replace with safe parsing (e.g., ast.parse + operator evaluator).",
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
                            "description": "Comparing with None using '==' or '!='.",
                            "suggestion": "Use 'is None' or 'is not None'.",
                        }
                    )

    reported_missing: Set[str] = set()
    for root_name, lineno in attr_roots:
        if (
            root_name in common_stdlib
            and root_name not in imported
            and root_name not in assigned
            and root_name not in reported_missing
        ):
            reported_missing.add(root_name)
            issues.append(
                {
                    "severity": "High",
                    "rule": "missing-import",
                    "line": lineno,
                    "description": f"Module '{root_name}' is referenced but never imported (causes NameError).",
                    "suggestion": f"Add 'import {root_name}' at the top of the file.",
                }
            )

    for name, lineno in imported.items():
        if name not in used:
            issues.append(
                {
                    "severity": "Low",
                    "rule": "unused-import",
                    "line": lineno,
                    "description": f"Unused import '{name}'.",
                    "suggestion": f"Remove unused import '{name}'.",
                }
            )

    return {
        "filename": filename,
        "language": "python",
        "syntax_valid": True,
        "functions": functions,
        "issues": issues,
    }


def _scan_regex_rules(
    source: str,
    rules: List[tuple[str, str, str, str, str]],
) -> List[Dict[str, Any]]:
    """Scan lines against (pattern, severity, rule_id, description, suggestion)."""
    found: List[Dict[str, Any]] = []
    lines = source.splitlines()
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        for pattern, severity, rule_id, desc, suggestion in rules:
            if re.search(pattern, line):
                found.append(
                    {
                        "severity": severity,
                        "rule": rule_id,
                        "line": idx,
                        "description": desc,
                        "suggestion": suggestion,
                    }
                )
    return found


def analyze_javascript_source(source: str, filename: str = "solution.js") -> Dict[str, Any]:
    """Run real `node --check` syntax check + static JS security/quality rules."""
    issues = _scan_regex_rules(
        source,
        [
            (
                r"\beval\s*\(",
                "High",
                "dangerous-eval",
                "Use of eval() enables arbitrary code execution.",
                "Replace eval() with a safe parser or explicit arithmetic evaluator.",
            ),
            (
                r"\bnew\s+Function\s*\(",
                "High",
                "dangerous-new-function",
                "Use of new Function() enables code injection.",
                "Avoid dynamic code evaluation.",
            ),
            (
                r"\bcatch\s*(\([^)]*\))?\s*\{\s*\}",
                "High",
                "empty-catch",
                "Empty catch block silently swallows errors.",
                "Handle or rethrow specific errors explicitly.",
            ),
            (
                r"(?<![=!])==(?!=)",
                "Low",
                "loose-equality",
                "Loose equality '==' can cause unexpected type coercion.",
                "Use strict equality '===' instead.",
            ),
            (
                r"\bvar\s+\w+",
                "Low",
                "prefer-const-let",
                "Use of 'var' has function-scoping pitfalls.",
                "Use 'const' or 'let' instead.",
            ),
        ],
    )

    # Catch non-builtin third-party require('...') that would fail with MODULE_NOT_FOUND
    node_builtins = {
        "assert", "buffer", "crypto", "events", "fs", "http", "https", "os", "path", "stream", "timers", "url", "util"
    }
    for idx, line in enumerate(source.splitlines(), start=1):
        for m in re.finditer(r"""\brequire\s*\(\s*['"]([^'"]+)['"]\s*\)""", line):
            mod = m.group(1)
            if not mod.startswith(".") and not mod.startswith("node:") and mod not in node_builtins:
                issues.append(
                    {
                        "severity": "High",
                        "rule": "external-dependency",
                        "line": idx,
                        "description": f"Requires external npm package '{mod}' which is not installed.",
                        "suggestion": "Remove third-party require() and implement with pure native JavaScript.",
                    }
                )

    syntax_valid = True
    if shutil.which("node"):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / filename
            p.write_text(source, encoding="utf-8")
            proc = subprocess.run(
                ["node", "--check", str(p)],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode != 0:
                syntax_valid = False
                issues.insert(
                    0,
                    {
                        "severity": "High",
                        "rule": "syntax-error",
                        "line": 1,
                        "description": f"Node syntax error: {(proc.stderr or proc.stdout).strip()[:300]}",
                        "suggestion": "Fix JavaScript syntax error.",
                    },
                )

    return {
        "filename": filename,
        "language": "javascript",
        "syntax_valid": syntax_valid,
        "functions": [],
        "issues": issues,
    }


def analyze_java_source(source: str, filename: str = "Solution.java") -> Dict[str, Any]:
    """Run real `javac` compilation check (if JDK installed) + static Java rules."""
    issues = _scan_regex_rules(
        source,
        [
            (
                r"Runtime\.getRuntime\(\)\.exec\s*\(",
                "High",
                "command-injection",
                "Direct Runtime.exec() introduces command injection vulnerability.",
                "Avoid dynamic shell execution or strictly validate input.",
            ),
            (
                r"\bcatch\s*\([^)]*\)\s*\{\s*\}",
                "High",
                "empty-catch",
                "Empty catch block hides runtime failures.",
                "Log or throw a meaningful exception.",
            ),
            (
                r'==\s*"[^"]*"|"[^"]*"\s*==',
                "High",
                "string-reference-equality",
                "Comparing Java String with '==' compares references instead of content.",
                "Use Objects.equals(a, b) or a.equals(b).",
            ),
            (
                r"\bSystem\.exit\s*\(",
                "Medium",
                "system-exit",
                "Calling System.exit() terminates the entire JVM and breaks tests.",
                "Throw an exception instead.",
            ),
        ],
    )

    syntax_valid = True
    if shutil.which("javac"):
        cls_name = extract_java_public_class_name(source, fallback=Path(filename).stem)
        with tempfile.TemporaryDirectory() as td:
            java_file = Path(td) / f"{cls_name}.java"
            java_file.write_text(source, encoding="utf-8")
            proc = subprocess.run(
                ["javac", "-encoding", "UTF-8", str(java_file)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode != 0:
                syntax_valid = False
                issues.insert(
                    0,
                    {
                        "severity": "High",
                        "rule": "compile-error",
                        "line": 1,
                        "description": f"javac compile error: {(proc.stderr or proc.stdout).strip()[:400]}",
                        "suggestion": "Fix Java compilation/type error.",
                    },
                )

    return {
        "filename": filename,
        "language": "java",
        "syntax_valid": syntax_valid,
        "functions": [],
        "issues": issues,
    }


def analyze_cpp_source(source: str, filename: str = "solution.cpp") -> Dict[str, Any]:
    """Static security & safety rules for C++."""
    issues = _scan_regex_rules(
        source,
        [
            (
                r"\b(gets|strcpy|strcat|sprintf)\s*\(",
                "High",
                "unsafe-c-buffer-func",
                "Unsafe C string function risks buffer overflow.",
                "Use std::string, snprintf, or bounded alternatives.",
            ),
            (
                r"\bsystem\s*\(",
                "High",
                "command-injection",
                "Calling system() introduces command injection risk.",
                "Avoid system() shell execution.",
            ),
            (
                r"\bcatch\s*\(\s*\.\.\.\s*\)\s*\{\s*\}",
                "High",
                "empty-catch-all",
                "Empty catch(...) silently hides all exceptions.",
                "Catch specific std::exception types and handle properly.",
            ),
        ],
    )
    return {
        "filename": filename,
        "language": "cpp",
        "syntax_valid": True,
        "functions": [],
        "issues": issues,
    }


def analyze_go_source(source: str, filename: str = "solution.go") -> Dict[str, Any]:
    """Static security & safety rules for Go."""
    issues = _scan_regex_rules(
        source,
        [
            (
                r"exec\.Command\s*\(",
                "High",
                "command-injection",
                "exec.Command() with untrusted input risks command injection.",
                "Avoid shell execution or strictly whitelist commands.",
            ),
            (
                r"\bpanic\s*\(",
                "Medium",
                "avoid-panic",
                "Prefer returning an error instead of panic() in library code.",
                "Return (value, error) idiomatic Go errors.",
            ),
        ],
    )
    return {
        "filename": filename,
        "language": "go",
        "syntax_valid": True,
        "functions": [],
        "issues": issues,
    }


def analyze_source(
    source: str,
    language: str = "python",
    filename: str = "",
) -> Dict[str, Any]:
    """Dispatch static analysis according to target programming language."""
    lang = normalize_language(language)
    if lang == "python":
        return analyze_python_source(source, filename=filename or "solution.py")
    if lang == "javascript":
        return analyze_javascript_source(source, filename=filename or "solution.js")
    if lang == "java":
        return analyze_java_source(source, filename=filename or "Solution.java")
    if lang == "cpp":
        return analyze_cpp_source(source, filename=filename or "solution.cpp")
    if lang == "go":
        return analyze_go_source(source, filename=filename or "solution.go")
    return analyze_python_source(source, filename=filename or "solution.py")
