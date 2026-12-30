"""Unit tests for Homework 1 Code Agent (tools, memory, retry, ReAct loop, Web API)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import APITimeoutError

from code_agent.agent import CodeAgent
from code_agent.config import AgentConfig
from code_agent.llm import LLMCallError, LLMResponse, QwenLLMClient, ToolCallRequest
from code_agent.memory import ConversationMemory
from code_agent.tools import (
    AnalyzeCodeTool,
    AnalyzePythonASTTool,
    ListFilesTool,
    ReadFileTool,
    RunCodeSnippetTool,
    RunPythonSnippetTool,
    SearchCodeTool,
    analyze_code_source,
    analyze_python_source,
    create_default_registry,
)
from code_agent.web import create_app


class FakeLLMClient:
    """Deterministic mock LLM client for testing Agent loop mechanics."""

    def __init__(self, responses: List[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: List[List[Dict[str, Any]]] = []

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        self.calls.append(messages)
        if not self._responses:
            raise AssertionError("FakeLLMClient ran out of scripted responses")
        return self._responses.pop(0)


def _make_config(tmp_path: Path) -> AgentConfig:
    return AgentConfig(
        api_key="test-key",
        workspace_root=tmp_path,
        max_steps=4,
        memory_window=10,
        max_retries=3,
        retry_base_delay=0.01,
    )


def test_file_tools_and_sandbox(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("def hello():\n    return 'world'\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123\n", encoding="utf-8")

    list_tool = ListFilesTool(tmp_path)
    res = list_tool.execute(directory=".")
    assert res.success
    assert "app.py" in res.output
    assert ".env" not in res.output

    read_tool = ReadFileTool(tmp_path)
    r_ok = read_tool.execute(path="app.py", start_line=1, end_line=2)
    assert r_ok.success
    assert "def hello()" in r_ok.output

    # Block reading .env
    r_env = read_tool.execute(path=".env")
    assert not r_env.success
    assert "forbidden" in (r_env.error or "").lower()

    # Block path traversal outside workspace
    r_escape = read_tool.execute(path="../outside.txt")
    assert not r_escape.success
    assert "outside workspace" in (r_escape.error or "").lower()

    # Search code
    search_tool = SearchCodeTool(tmp_path)
    s_res = search_tool.execute(pattern="hello", file_extension=".py")
    assert s_res.success
    assert "app.py:1:" in s_res.output


def test_ast_analyzer_detects_bugs_and_smells() -> None:
    buggy_code = """
import os

def bad(items=[]):
    try:
        return eval("1+1")
    except:
        return None
"""
    report = analyze_python_source(buggy_code, filename="buggy.py")
    rules = {item["rule"] for item in report["issues"]}
    assert report["syntax_valid"] is True
    assert "mutable-default-arg" in rules
    assert "bare-except" in rules
    assert "dangerous-eval-exec" in rules
    assert "unused-import" in rules

    bad_syntax = "def broken(:\n  pass\n"
    syntax_report = analyze_python_source(bad_syntax, filename="broken.py")
    assert syntax_report["syntax_valid"] is False
    assert syntax_report["issues"][0]["rule"] == "syntax-error"


def test_code_executor_runs_safely_and_blocks_unsafe_ops(tmp_path: Path) -> None:
    executor = RunPythonSnippetTool(tmp_path)

    ok = executor.execute(code="x = sum([1, 2, 3, 4])\nprint('sum =', x)")
    assert ok.success
    assert "sum = 10" in ok.output

    blocked = executor.execute(code="import os\nos.system('echo hi')")
    assert not blocked.success
    assert "Blocked" in (blocked.error or "")

    timeout_res = executor.execute(code="import time\ntime.sleep(3)", timeout_seconds=1)
    assert not timeout_res.success
    assert "timed out" in (timeout_res.error or "").lower()


def test_memory_sliding_window_preserves_valid_tool_boundary() -> None:
    mem = ConversationMemory(system_prompt="SYS", max_messages=4)
    mem.add_user_message("u1")
    mem.add_assistant_message(
        "",
        tool_calls=[
            {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}
        ],
    )
    mem.add_tool_message("c1", "read_file", '{"success": true}')
    mem.add_assistant_message("a1")
    mem.add_user_message("u2")
    mem.add_assistant_message("a2")

    history = mem.get_history()
    assert len(history) <= 4
    # Must never start with an orphan tool message
    assert history[0]["role"] != "tool"
    assert history[-1]["content"] == "a2"


def test_agent_react_loop_with_tool_call_and_error_recovery(tmp_path: Path) -> None:
    sample = tmp_path / "demo.py"
    sample.write_text("def add(a, b=[]):\n    return a\n", encoding="utf-8")

    fake_llm = FakeLLMClient(
        [
            # Step 1: call analyze_python_ast + malformed JSON call to test recovery
            LLMResponse(
                content="Let me inspect demo.py.",
                tool_calls=[
                    ToolCallRequest(
                        id="call_1",
                        name="analyze_python_ast",
                        raw_arguments='{"path": "demo.py"}',
                        arguments={"path": "demo.py"},
                    ),
                    ToolCallRequest(
                        id="call_2",
                        name="read_file",
                        raw_arguments="{broken-json",
                        arguments={},
                        parse_error="Invalid JSON tool arguments",
                    ),
                ],
                usage={"total_tokens": 50},
            ),
            # Step 2: final answer
            LLMResponse(
                content="Found mutable default argument in `add`.",
                tool_calls=[],
                usage={"total_tokens": 40},
            ),
        ]
    )

    config = _make_config(tmp_path)
    agent = CodeAgent(config=config, llm_client=fake_llm)
    result = agent.run("Please review demo.py")

    assert result.error is None
    assert "mutable default argument" in result.answer
    assert len(result.steps) == 2
    assert len(result.steps[0].tool_calls) == 2
    assert result.steps[0].tool_calls[0].success is True
    assert "mutable-default-arg" in result.steps[0].tool_calls[0].output
    assert result.steps[0].tool_calls[1].success is False
    assert result.total_tokens == 90

    # Critical regression check: every stored tool_call.function.arguments in memory MUST be valid JSON
    # so DashScope Qwen API never rejects the next turn with invalid_parameter_error.
    for msg in agent.memory.get_messages():
        for tc in msg.get("tool_calls", []):
            parsed = json.loads(tc["function"]["arguments"])
            assert isinstance(parsed, dict)


def test_agent_max_steps_safeguard(tmp_path: Path) -> None:
    # Always request a tool until max_steps is reached, then summarize
    loop_resp = LLMResponse(
        content="Checking...",
        tool_calls=[
            ToolCallRequest(
                id="call_loop",
                name="list_files",
                raw_arguments="{}",
                arguments={},
            )
        ],
        usage={"total_tokens": 10},
    )
    fake_llm = FakeLLMClient(
        [
            loop_resp,
            loop_resp,
            LLMResponse(content="Forced final summary.", usage={"total_tokens": 15}),
        ]
    )
    config = _make_config(tmp_path)
    config.max_steps = 2
    agent = CodeAgent(config=config, llm_client=fake_llm)
    result = agent.run("Loop test")

    assert result.reached_max_steps is True
    assert result.answer == "Forced final summary."


def test_qwen_client_retry_on_transient_timeout(tmp_path: Path) -> None:
    class FlakyOpenAIClient:
        def __init__(self) -> None:
            self.attempts = 0
            self.chat = self
            self.completions = self

        def create(self, **_: Any) -> Any:
            self.attempts += 1
            if self.attempts < 3:
                req = httpx.Request("POST", "https://example.com")
                raise APITimeoutError(request=req)

            class Msg:
                content = "Recovered after retries"
                tool_calls = None

            class Choice:
                message = Msg()
                finish_reason = "stop"

            class Usage:
                prompt_tokens = 5
                completion_tokens = 3
                total_tokens = 8

            class Completion:
                choices = [Choice()]
                model = "qwen-plus"
                usage = Usage()

            return Completion()

    sleeps: List[float] = []
    config = _make_config(tmp_path)
    flaky = FlakyOpenAIClient()
    client = QwenLLMClient(
        config=config,
        sleep_fn=lambda d: sleeps.append(d),
        openai_client=flaky,  # type: ignore[arg-type]
    )
    resp = client.chat([{"role": "user", "content": "hi"}])
    assert resp.content == "Recovered after retries"
    assert flaky.attempts == 3
    assert len(sleeps) == 2


def test_web_app_endpoints(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    app = create_app(config=config)
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "Code Agent" in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    info = client.get("/api/info")
    assert info.status_code == 200
    tool_names = {t["name"] for t in info.json()["tools"]}
    assert {
        "list_files",
        "read_file",
        "search_code",
        "analyze_python_ast",
        "run_python_snippet",
        "git_diff",
    } <= tool_names

    # OpenAI-compatible /v1/models
    models_resp = client.get("/v1/models")
    assert models_resp.status_code == 200
    model_ids = {m["id"] for m in models_resp.json()["data"]}
    assert {"code-agent", "qwen-flash", "qwen-plus"} <= model_ids

    # MCP JSON-RPC 2.0 endpoint: initialize, tools/list, tools/call
    mcp_init = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert mcp_init.status_code == 200
    assert mcp_init.json()["result"]["serverInfo"]["name"] == "code-agent-mcp"

    mcp_list = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert mcp_list.status_code == 200
    mcp_tool_names = {t["name"] for t in mcp_list.json()["result"]["tools"]}
    assert "analyze_python_ast" in mcp_tool_names

    mcp_call = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "analyze_python_ast",
                "arguments": {"code": "def f(a=[]):\n    return eval('1')\n"},
            },
        },
    )
    assert mcp_call.status_code == 200
    call_text = mcp_call.json()["result"]["content"][0]["text"]
    assert "mutable-default-arg" in call_text
    assert "dangerous-eval-exec" in call_text

    # File preview endpoint (respects .env security block)
    (tmp_path / "sample.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")
    f_ok = client.get("/api/file?path=sample.py")
    assert f_ok.status_code == 200 and "print('ok')" in f_ok.json()["content"]
    f_env = client.get("/api/file?path=.env")
    assert f_env.status_code == 400


def test_multilang_analyze_code_and_run_code_snippet(tmp_path: Path) -> None:
    # Multi-language static analysis
    js_rep = analyze_code_source("function f(x){ try{ return eval(x); } catch(e){} }", language="javascript")
    js_rules = {i["rule"] for i in js_rep["issues"]}
    assert {"dangerous-eval", "empty-catch"} <= js_rules

    java_rep = analyze_code_source('public class A { boolean f(String s){ return s == "VIP"; } }', language="java")
    assert any(i["rule"] == "string-reference-equality" for i in java_rep["issues"])

    cpp_rep = analyze_code_source("void f(char* a, const char* b){ strcpy(a, b); }", language="cpp")
    assert any(i["rule"] == "unsafe-c-buffer-func" for i in cpp_rep["issues"])

    go_rep = analyze_code_source('package p\nfunc f(){ panic("x") }', language="go")
    assert any(i["rule"] == "avoid-panic" for i in go_rep["issues"])

    # Real Node.js & JDK 25 sandbox execution + unsafe call blocking
    runner = RunCodeSnippetTool(tmp_path)
    js_ok = runner.execute(language="javascript", code="console.log('js-sum=' + (20 + 22));")
    assert js_ok.success and "js-sum=42" in js_ok.output

    js_blk = runner.execute(language="javascript", code="require('child_process').execSync('dir');")
    assert not js_blk.success and "Blocked" in (js_blk.error or "")

    java_code = (
        "public class QuickCheck {\n"
        "  public static void main(String[] args) {\n"
        "    System.out.println(\"java-sum=\" + (19 + 23));\n"
        "  }\n"
        "}\n"
    )
    java_ok = runner.execute(language="java", code=java_code)
    assert java_ok.success and "java-sum=42" in java_ok.output

    java_blk = runner.execute(language="java", code='public class X { public static void main(String[] a) throws Exception { Runtime.getRuntime().exec("calc"); } }')
    assert not java_blk.success and "Blocked" in (java_blk.error or "")

