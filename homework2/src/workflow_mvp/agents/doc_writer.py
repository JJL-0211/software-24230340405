"""DocWriterAgent: generates concise Markdown API & technical documentation for any language."""

from __future__ import annotations

from typing import Tuple

from ..languages import get_language_spec, normalize_language
from ..llm import WorkflowLLMProtocol
from ..state import MessageBus, WorkflowState
from .base import BaseAgent

DOC_SYSTEM_PROMPT = """你是一位技术文档工程师（Doc Writer Agent）。
请根据最终代码与审查记录，输出一份**简洁、重点突出、通俗易懂**的中文 Markdown 技术文档（总长度控制在 400~800 字以内，不要冗长啰嗦），包含：
1. 模块简介（2~3 句话）
2. 核心 API 速查表（函数/方法名、参数、返回值与异常）
3. 最小可运行示例（对应目标语言，10 行以内）
4. 审查与质量改进要点（如有）
"""


class DocWriterAgent(BaseAgent):
    """Generates Markdown documentation in parallel with TesterAgent."""

    name = "doc_writer_agent"
    role = "文档生成 Agent"

    def __init__(self, llm: WorkflowLLMProtocol) -> None:
        self.llm = llm

    def run(self, state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        lang = normalize_language(state.language)
        spec = get_language_spec(lang)
        filename = spec.source_filename(state.module_name)

        review_history = "\n".join(
            f"- 第 {r.round_index} 轮：评分 {r.score}/100，通过={r.approved}，问题数={len(r.issues)}，摘要：{r.summary}"
            for r in state.review_reports
        )
        user_prompt = (
            f"### 目标语言与文件：`{lang}` · `{filename}`\n"
            f"### 需求描述\n{state.requirement or '详见源代码'}\n\n"
            f"### 审查演化记录\n{review_history or '无'}\n\n"
            f"### 最终代码\n```{lang}\n{state.current_code}\n```\n\n"
            "请输出 Markdown 技术文档。"
        )
        resp = self.llm.generate(DOC_SYSTEM_PROMPT, user_prompt, temperature=0.2)
        state.documentation = resp.content.strip()

        bus.send(
            sender=self.name,
            receiver="*",
            msg_type="doc_report",
            content=f"已生成 {lang} 技术文档（{len(state.documentation)} 字符）。",
            payload={"language": lang, "doc_length": len(state.documentation)},
        )
        tokens = resp.usage.get("total_tokens", 0)
        return f"Generated {lang} Markdown docs ({len(state.documentation)} chars)", tokens
