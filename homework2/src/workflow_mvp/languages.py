"""Language registry and filename/formatting helpers for Multi-Language Workflow MVP."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class LanguageSpec:
    """Metadata describing a supported target programming language."""

    key: str
    label: str
    extension: str
    fence_names: tuple[str, ...]
    test_framework: str

    def source_filename(self, module_name: str) -> str:
        clean = sanitize_module_name(module_name, self.key)
        return f"{clean}{self.extension}"

    def test_filename(self, module_name: str) -> str:
        clean = sanitize_module_name(module_name, self.key)
        if self.key == "python":
            return f"test_{clean}.py"
        if self.key == "javascript":
            return f"{clean}.test.js"
        if self.key == "java":
            return f"{clean}Test.java"
        if self.key == "cpp":
            return f"test_{clean}.cpp"
        if self.key == "go":
            return f"{clean}_test.go"
        return f"test_{clean}{self.extension}"


SUPPORTED_LANGUAGES: Dict[str, LanguageSpec] = {
    "python": LanguageSpec(
        key="python",
        label="Python (pytest 真跑验证)",
        extension=".py",
        fence_names=("python", "py"),
        test_framework="pytest",
    ),
    "javascript": LanguageSpec(
        key="javascript",
        label="JavaScript / Node.js (node --test 真跑验证)",
        extension=".js",
        fence_names=("javascript", "js", "node"),
        test_framework="node --test",
    ),
    "java": LanguageSpec(
        key="java",
        label="Java (JDK javac/java 真实编译运行)",
        extension=".java",
        fence_names=("java",),
        test_framework="javac + java",
    ),
    "cpp": LanguageSpec(
        key="cpp",
        label="C++ (静态审查 + 单元测试生成)",
        extension=".cpp",
        fence_names=("cpp", "c++", "cc", "cxx"),
        test_framework="g++ / assert",
    ),
    "go": LanguageSpec(
        key="go",
        label="Go (静态审查 + go test 生成)",
        extension=".go",
        fence_names=("go", "golang"),
        test_framework="go test",
    ),
}

EXTENSION_TO_LANGUAGE: Dict[str, str] = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".java": "java",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".h": "cpp",
    ".hpp": "cpp",
    ".go": "go",
}


def normalize_language(language: str | None) -> str:
    """Normalize user-supplied language aliases to canonical key."""
    raw = (language or "python").strip().lower()
    aliases = {
        "py": "python",
        "python3": "python",
        "js": "javascript",
        "node": "javascript",
        "nodejs": "javascript",
        "c++": "cpp",
        "cxx": "cpp",
        "golang": "go",
    }
    key = aliases.get(raw, raw)
    return key if key in SUPPORTED_LANGUAGES else "python"


def detect_language_from_path(filename: str) -> str:
    """Infer language key from a source filename extension."""
    lower = filename.lower()
    for ext, lang in EXTENSION_TO_LANGUAGE.items():
        if lower.endswith(ext):
            return lang
    return "python"


def get_language_spec(language: str | None) -> LanguageSpec:
    return SUPPORTED_LANGUAGES[normalize_language(language)]


def sanitize_module_name(module_name: str, language: str) -> str:
    """Ensure module/class filename is valid for the target language (e.g. PascalCase for Java)."""
    base = re.sub(r"[^a-zA-Z0-9_]", "_", (module_name or "solution").strip())
    if not base or base[0].isdigit():
        base = "Solution" if language == "java" else "solution"
    if language == "java":
        # Java public class name must match file name; convert snake_case to PascalCase
        parts = [p for p in base.split("_") if p]
        if len(parts) > 1 or base[0].islower():
            return "".join(p[0].upper() + p[1:] for p in parts)
    return base


def extract_java_public_class_name(source: str, fallback: str = "Solution") -> str:
    """Extract `public class <Name>` from Java code if present, else fallback."""
    match = re.search(r"\bpublic\s+class\s+([A-Za-z_][A-Za-z0-9_]*)\b", source)
    if match:
        return match.group(1)
    match2 = re.search(r"\bclass\s+([A-Za-z_][A-Za-z0-9_]*)\b", source)
    if match2:
        return match2.group(1)
    return sanitize_module_name(fallback, "java")


def list_language_options() -> List[Dict[str, str]]:
    return [
        {
            "key": spec.key,
            "label": spec.label,
            "extension": spec.extension,
            "test_framework": spec.test_framework,
        }
        for spec in SUPPORTED_LANGUAGES.values()
    ]
