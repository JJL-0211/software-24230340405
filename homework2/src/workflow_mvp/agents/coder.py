"""CoderAgent: generates initial source implementation in Python/JS/Java/C++/Go."""

from __future__ import annotations

from typing import Tuple

from ..languages import get_language_spec, normalize_language, sanitize_module_name
from ..llm import WorkflowLLMProtocol, extract_code_block
from ..state import MessageBus, WorkflowState
from .base import BaseAgent

CODER_SYSTEM_PROMPT = """你是一位精通多语言软件工程实践的高级开发工程师（Coder Agent）。
请根据用户的需求与指定的目标编程语言，编写一个结构清晰、可独立运行、无第三方外部依赖的源代码模块。

要求：
1. 只输出完整可执行的目标语言源代码，放在单个对应语言的 Markdown 代码块中（如 ```python / ```javascript / ```java / ```cpp / ```go）。
2. 包含清晰的注释、参数与边界条件校验、规范的错误处理。
3. 严禁使用危险的动态代码执行（如 eval / exec / Runtime.exec / system）或交互式控制台输入。
"""

LANG_CODING_GUIDELINES = {
    "python": "使用标准 Python 3，包含类型注解与 docstring，避免可变默认参数。",
    "javascript": "使用 Node.js CommonJS 规范（末尾使用 `module.exports = { ... };` 导出类或函数），使用 const/let 与严格相等 ===，不使用 eval/new Function。",
    "java": "编写无 package 声明的单个 `public class <ClassName>`，仅使用 JDK 标准库（如 java.util.*），不要调用 System.exit。",
    "cpp": "编写现代 C++17 代码（使用 std::string / std::vector / 异常等），避免 gets/strcpy/sprintf 等不安全 C 函数。",
    "go": "编写规范 Go 代码（含明确 `package` 名，如 `package solution`），使用多返回值 `(val, error)` 处理错误而非 panic。",
}


class CoderAgent(BaseAgent):
    """Generates initial source code from `state.requirement` in `state.language`."""

    name = "coder_agent"
    role = "编码 Agent"

    def __init__(self, llm: WorkflowLLMProtocol) -> None:
        self.llm = llm

    def run(self, state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        lang = normalize_language(state.language)
        state.language = lang
        spec = get_language_spec(lang)
        filename = spec.source_filename(state.module_name)
        guideline = LANG_CODING_GUIDELINES.get(lang, "")

        extra = ""
        if lang == "java":
            cls_name = sanitize_module_name(state.module_name, "java")
            extra = f"类名必须为 `public class {cls_name}`（与文件名 `{filename}` 一致，不要写 `package` 声明）。\n"

        user_prompt = (
            f"目标语言：{spec.key}\n"
            f"请实现文件 `{filename}`，满足以下需求：\n\n"
            f"{state.requirement}\n\n"
            f"语言规范：{guideline}\n{extra}"
            f"请直接输出完整的 {spec.key} 源代码。"
        )
        resp = self.llm.generate(CODER_SYSTEM_PROMPT, user_prompt)
        code = extract_code_block(resp.content, language=lang)
        rev = state.add_code_revision(
            author=self.name,
            code=code,
            summary=f"Initial {lang} implementation generated from requirement",
        )
        bus.send(
            sender=self.name,
            receiver="reviewer_agent",
            msg_type="code_submission",
            content=f"已生成第 {rev.version} 版 {lang} 代码（{len(code.splitlines())} 行），请进行代码审查。",
            payload={"version": rev.version, "language": lang, "line_count": len(code.splitlines())},
        )
        tokens = resp.usage.get("total_tokens", 0)
        return f"Generated {lang} code v{rev.version} ({len(code.splitlines())} lines)", tokens
