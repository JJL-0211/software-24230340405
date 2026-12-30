"""ReviewerAgent: combines multi-language static analysis + Qwen LLM semantic review."""

from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

from ..languages import get_language_spec, normalize_language
from ..llm import WorkflowLLMProtocol, extract_json_object
from ..state import MessageBus, ReviewIssue, ReviewReport, WorkflowState
from ..static_analyzer import analyze_source
from .base import BaseAgent

REVIEWER_SYSTEM_PROMPT = """你是一位严谨的多语言代码审查专家（Reviewer Agent）。
你将收到待审查的源代码、目标编程语言、需求背景以及静态分析报告。

请结合静态分析结果与语义逻辑审查，严格以 JSON 格式输出审查结论（不要附加额外解释）：
```json
{
  "approved": true 或 false,
  "score": 0到100的整数,
  "summary": "简明的中文审查总结",
  "issues": [
    {
      "severity": "High" | "Medium" | "Low",
      "rule": "简短英文规则名，例如 syntax-error / dangerous-eval / empty-catch / logic-bug",
      "line": 整数行号,
      "description": "具体问题描述",
      "suggestion": "明确的修复建议"
    }
  ]
}
```

评审原则：
- 如果存在任何 High 级别的 Bug、编译/语法错误、安全漏洞（如 eval/exec/Runtime.exec/strcpy）、空 catch/裸 except、可变默认参数或明显逻辑/边界缺陷，必须将 `approved` 设为 `false`。
- 如果代码结构良好、已修复全部 High/Medium 缺陷且无明显逻辑漏洞（即便仅有轻微 Low 风格建议），请将 `approved` 设为 `true`。
"""


class ReviewerAgent(BaseAgent):
    """Performs deterministic static analysis (Python AST / Node check / javac / security rules) + LLM review."""

    name = "reviewer_agent"
    role = "审查 Agent"

    def __init__(self, llm: WorkflowLLMProtocol) -> None:
        self.llm = llm

    def run(self, state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        if not state.current_code.strip():
            raise ValueError("ReviewerAgent received empty source code.")

        lang = normalize_language(state.language)
        state.language = lang
        spec = get_language_spec(lang)
        filename = spec.source_filename(state.module_name)

        state.review_round += 1
        static_report = analyze_source(
            state.current_code, language=lang, filename=filename
        )
        static_issues = static_report.get("issues", [])
        has_high_static_issue = (not static_report.get("syntax_valid", True)) or any(
            item.get("severity") == "High" for item in static_issues
        )

        inbox = bus.get_inbox(self.name)
        latest_note = inbox[-1].content if inbox else "无前置消息"

        numbered_code = "\n".join(
            f"{idx:4d} | {line}"
            for idx, line in enumerate(state.current_code.splitlines(), start=1)
        )
        user_prompt = (
            f"### 目标语言与文件\n语言：`{lang}`，文件：`{filename}`\n\n"
            f"### 需求背景\n{state.requirement or f'审查并确保给定 {lang} 代码正确、安全、健壮。'}\n\n"
            f"### 上游消息\n{latest_note}\n\n"
            f"### 当前轮次\n第 {state.review_round} 轮审查（上限 {state.max_review_rounds} 轮）\n\n"
            f"### 静态分析报告\n```json\n{json.dumps(static_report, ensure_ascii=False, indent=2)}\n```\n\n"
            f"### 待审查源码（带行号）\n```{lang}\n{numbered_code}\n```\n\n"
            "请严格返回 JSON 格式审查报告。"
        )

        resp = self.llm.generate(REVIEWER_SYSTEM_PROMPT, user_prompt, temperature=0.1)
        parsed = self._parse_or_fallback(resp.content, static_issues)

        issues: List[ReviewIssue] = []
        for raw_issue in parsed.get("issues", []):
            issues.append(
                ReviewIssue(
                    severity=str(raw_issue.get("severity", "Medium")),
                    rule=str(raw_issue.get("rule", "code-issue")),
                    line=int(raw_issue.get("line", 1) or 1),
                    description=str(raw_issue.get("description", "")),
                    suggestion=str(raw_issue.get("suggestion", "")),
                )
            )

        # Enforce hard safety gate: never approve if static analyzer detected syntax/compile or High bugs
        approved = bool(parsed.get("approved", False))
        if has_high_static_issue:
            approved = False
            existing_rules = {i.rule for i in issues}
            for s_iss in static_issues:
                if s_iss.get("severity") == "High" and s_iss.get("rule") not in existing_rules:
                    issues.insert(
                        0,
                        ReviewIssue(
                            severity="High",
                            rule=str(s_iss.get("rule", "static-issue")),
                            line=int(s_iss.get("line", 1)),
                            description=str(s_iss.get("description", "")),
                            suggestion=str(s_iss.get("suggestion", "")),
                        ),
                    )

        score = max(0, min(100, int(parsed.get("score", 85 if approved else 55))))
        summary = str(parsed.get("summary", "审查完成"))

        report = ReviewReport(
            round_index=state.review_round,
            approved=approved,
            score=score,
            summary=summary,
            issues=issues,
            ast_issue_count=len(static_issues),
        )
        state.review_reports.append(report)
        state.approved = approved

        receiver = "parallel_finalize" if approved else "fixer_agent"
        bus.send(
            sender=self.name,
            receiver=receiver,
            msg_type="review_report",
            content=(
                f"第 {report.round_index} 轮 {lang} 审查结论：{'通过' if approved else '需修复'} "
                f"（评分 {score}/100，共 {len(issues)} 个问题）。{summary}"
            ),
            payload={
                "round_index": report.round_index,
                "language": lang,
                "approved": approved,
                "score": score,
                "issue_count": len(issues),
            },
        )
        tokens = resp.usage.get("total_tokens", 0)
        verdict = "APPROVED" if approved else "CHANGES_REQUESTED"
        return f"Round {report.round_index} ({lang}): {verdict} (score={score}, issues={len(issues)})", tokens

    @staticmethod
    def _parse_or_fallback(raw_text: str, static_issues: List[Dict[str, Any]]) -> Dict[str, Any]:
        try:
            return extract_json_object(raw_text)
        except ValueError:
            high_issues = [i for i in static_issues if i.get("severity") == "High"]
            return {
                "approved": len(high_issues) == 0,
                "score": 80 if not high_issues else 50,
                "summary": raw_text[:300],
                "issues": static_issues,
            }
