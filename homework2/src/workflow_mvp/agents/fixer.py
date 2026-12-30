"""FixerAgent: reads ReviewerAgent's report and repairs code using language-specific prompts."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Tuple

from ..languages import get_language_spec, normalize_language
from ..llm import WorkflowLLMProtocol, extract_code_block
from ..state import MessageBus, WorkflowState
from .base import BaseAgent

FIXER_BASE_PROMPT = """你是一位擅长缺陷修复与重构的资深软件工程师（Fixer Agent）。
请根据代码审查报告中的全部问题与建议，修复给定源代码中的所有 Bug、安全隐患和代码坏味道。

通用要求：
1. 必须彻底修复所有 High 与 Medium 级别问题，补充必要的参数合法性与边界检查。
2. 保持原有公开函数/类名与核心功能契约清晰合理。
3. 严禁引入任何未安装的第三方外部依赖库，必须仅使用目标语言标准库/原生语法，确保独立可运行。
4. 只输出修复后的完整源代码，放在单个对应语言的 Markdown 代码块中。
"""

FIXER_LANG_RULES = {
    "python": (
        "Python 专项规范：\n"
        "- 严禁以任何形式保留 `eval()` 或 `exec()`。\n"
        "- 如需安全计算四则算术表达式，请保持简洁（仅支持数字、`+ - * / ()` 和一元正负号），"
        "在文件顶部显式 `import ast`，使用 `ast.parse(expr, mode='eval')` 并在递归函数 `eval_node(node)` 中直接按 "
        "`ast.Expression / ast.Constant / ast.BinOp / ast.UnaryOp` 分发求值（不要用额外 `ast.walk` 白名单）。\n"
        "- 严禁使用可变默认参数（改用 `None`）和裸 `except:`（捕获具体异常）。"
    ),
    "javascript": (
        "JavaScript (Node.js) 专项规范：\n"
        "- 严禁保留 `eval()` 或 `new Function()`。\n"
        "- 严禁 `require()` 任何第三方 npm 包（例如不要 `require('ast')`、`require('mathjs')`），仅使用纯原生 JavaScript！\n"
        "- 类方法内部的辅助函数务必使用箭头函数（`const helper = () => ...`）以保留 `this` 绑定。\n"
        "- 算术表达式求值用纯 JS 简单递归下降解析器即可（仅支持数字与 `+ - * / ()`）。\n"
        "- 使用 `const`/`let` 与严格相等 `===`，修复空 `catch`，并在末尾保留 CommonJS `module.exports`。"
    ),
    "java": (
        "Java 专项规范：\n"
        "- 仅使用 JDK 标准库（如 `java.util.*`），不要写 `package` 声明，保持 `public class <ClassName>` 与文件名一致。\n"
        "- 严禁 `Runtime.getRuntime().exec()`、`System.exit()`、空 `catch` 块，字符串比较必须用 `Objects.equals()` 或 `.equals()`。"
    ),
    "cpp": (
        "C++ 专项规范：\n"
        "- 使用现代 C++17 标准库（`std::string`、`std::vector`、`std::invalid_argument` 等），严禁 `gets`/`strcpy`/`sprintf`/`system` 和空 `catch(...)`。"
    ),
    "go": (
        "Go 专项规范：\n"
        "- 仅使用 Go 标准库，保留明确 `package` 名，使用 `(val, error)` 返回错误，避免在库代码中使用 `panic()` 或危险 `exec.Command()`。"
    ),
}


class FixerAgent(BaseAgent):
    """Repairs code based on the latest ReviewReport and sends updated code back for review."""

    name = "fixer_agent"
    role = "修复 Agent"

    def __init__(self, llm: WorkflowLLMProtocol) -> None:
        self.llm = llm

    def run(self, state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        latest_review = state.latest_review()
        if latest_review is None:
            raise ValueError("FixerAgent requires a ReviewReport in state before running.")

        lang = normalize_language(state.language)
        spec = get_language_spec(lang)
        filename = spec.source_filename(state.module_name)

        issues_json = json.dumps(
            [asdict(iss) for iss in latest_review.issues],
            ensure_ascii=False,
            indent=2,
        )
        system_prompt = FIXER_BASE_PROMPT + "\n" + FIXER_LANG_RULES.get(lang, "")
        user_prompt = (
            f"### 目标语言与文件\n语言：`{lang}`，文件：`{filename}`\n\n"
            f"### 需求背景\n{state.requirement or f'修复 {lang} 代码中的全部缺陷，保持清晰可测试的 API。'}\n\n"
            f"### 审查总结（第 {latest_review.round_index} 轮，评分 {latest_review.score}）\n"
            f"{latest_review.summary}\n\n"
            f"### 需要修复的问题列表\n```json\n{issues_json}\n```\n\n"
            f"### 当前源码\n```{lang}\n{state.current_code}\n```\n\n"
            f"请输出修复后的完整 {lang} 源代码。"
        )
        resp = self.llm.generate(system_prompt, user_prompt, temperature=0.1)
        fixed_code = extract_code_block(resp.content, language=lang)
        rev = state.add_code_revision(
            author=self.name,
            code=fixed_code,
            summary=f"Fixed {len(latest_review.issues)} {lang} issue(s) from review round {latest_review.round_index}",
        )
        bus.send(
            sender=self.name,
            receiver="reviewer_agent",
            msg_type="fix_submission",
            content=f"已根据第 {latest_review.round_index} 轮审查意见完成 {lang} 修复，提交第 {rev.version} 版代码，请复审。",
            payload={"version": rev.version, "language": lang, "addressed_issues": len(latest_review.issues)},
        )
        tokens = resp.usage.get("total_tokens", 0)
        return f"Produced fixed {lang} code v{rev.version} addressing {len(latest_review.issues)} issue(s)", tokens
