"""Live integration tests hitting the real Qwen (通义千问) API."""

from __future__ import annotations

import pytest

from code_agent import AgentConfig, CodeAgent


@pytest.fixture(scope="module")
def live_config() -> AgentConfig:
    try:
        return AgentConfig.from_env()
    except ValueError:
        pytest.skip("DASHSCOPE_API_KEY not configured; skipping live Qwen API integration tests.")


@pytest.fixture(scope="module")
def live_agent(live_config: AgentConfig) -> CodeAgent:
    return CodeAgent(config=live_config)


def test_live_code_review_uses_tools_and_finds_real_bugs(live_agent: CodeAgent) -> None:
    live_agent.reset_memory()
    result = live_agent.run(
        "请读取并分析 examples/buggy_calculator.py，指出其中的主要 Bug 和安全风险，并用中文简明总结。"
    )

    assert result.error is None
    assert result.answer
    assert result.total_tokens > 0

    called_tools = [
        tc.tool_name for step in result.steps for tc in step.tool_calls
    ]
    # Verify real Input -> Reason -> Tool Call -> Output loop occurred
    assert len(called_tools) >= 1
    assert any(t in {"read_file", "analyze_python_ast", "list_files"} for t in called_tools)

    lower_ans = result.answer.lower()
    # The file has eval(), bare except, mutable default arg, ZeroDivisionError on empty list
    matched_findings = sum(
        1
        for kw in ["eval", "except", "history", "len(", "空列表", "可变默认", "默认参数", "注入"]
        if kw in lower_ans
    )
    assert matched_findings >= 2, f"Expected real bug findings in answer:\n{result.answer}"


def test_live_multi_turn_memory_context(live_agent: CodeAgent) -> None:
    # Follow-up question relying on the previous turn's conversation memory
    followup = live_agent.run(
        "刚才你审查的文件里，哪个函数存在代码注入风险？请只说出该函数名并给出一行替代方案。"
    )
    assert followup.error is None
    assert "evaluate_expression" in followup.answer


def test_live_streaming_emits_tokens_and_tool_events(live_config: AgentConfig) -> None:
    agent = CodeAgent(config=live_config)
    events = list(agent.run_stream("请列出 examples 目录下的文件名，一句话回答。"))
    event_types = [e["type"] for e in events]
    assert "thinking" in event_types
    assert "token" in event_types
    assert "done" in event_types
    done_res = [e["result"] for e in events if e["type"] == "done"][0]
    assert done_res.error is None
    assert "buggy_calculator.py" in done_res.answer


def test_live_multilang_review_javascript_and_java(live_config: AgentConfig) -> None:
    agent = CodeAgent(config=live_config)

    js_res = agent.run(
        "请读取并分析 examples/buggy_service.js，指出其中的主要安全风险与缺陷（简明回答）。"
    )
    assert js_res.error is None
    assert "eval" in js_res.answer.lower()
    called_js = [tc.tool_name for st in js_res.steps for tc in st.tool_calls]
    assert any(t in {"read_file", "analyze_code"} for t in called_js)

    agent.reset_memory()
    java_res = agent.run(
        "请读取并分析 examples/BuggyAccount.java，指出其中的主要 Bug（简明回答）。"
    )
    assert java_res.error is None
    assert any(k in java_res.answer for k in ["equals", "==", "catch", "余额"])
    called_java = [tc.tool_name for st in java_res.steps for tc in st.tool_calls]
    assert any(t in {"read_file", "analyze_code"} for t in called_java)


