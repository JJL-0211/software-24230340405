"""Unit tests for Homework 2 WorkflowEngine, MessageBus, checkpoint recovery, extensibility & Web API."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import List, Optional, Tuple

import pytest
from fastapi.testclient import TestClient

from workflow_mvp.agents.base import BaseAgent
from workflow_mvp.config import WorkflowConfig
from workflow_mvp.engine import (
    END_NODE,
    SingleNodeSpec,
    WorkflowEngine,
    WorkflowExecutionError,
    WorkflowGraph,
)
from workflow_mvp.llm import LLMTextResponse, extract_python_code
from workflow_mvp.state import MessageBus, WorkflowState
from workflow_mvp.web import create_app
from workflow_mvp.workflows import build_code_quality_workflow


class ScriptedLLM:
    """Deterministic mock LLM matching prompts by agent role."""

    def __init__(self) -> None:
        self.review_calls = 0

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
    ) -> LLMTextResponse:
        if "Coder Agent" in system_prompt:
            # Deliberately include a mutable default bug on v1 to trigger the review->fix loop
            code = (
                "```python\n"
                "def append_score(score, scores=[]):\n"
                "    scores.append(score)\n"
                "    return scores\n"
                "```"
            )
            return LLMTextResponse(content=code, usage={"total_tokens": 30})

        if "Reviewer Agent" in system_prompt:
            self.review_calls += 1
            if self.review_calls == 1:
                report = {
                    "approved": False,
                    "score": 55,
                    "summary": "Found mutable default argument.",
                    "issues": [
                        {
                            "severity": "High",
                            "rule": "mutable-default-arg",
                            "line": 1,
                            "description": "Mutable default list in append_score",
                            "suggestion": "Use scores=None",
                        }
                    ],
                }
            else:
                report = {
                    "approved": True,
                    "score": 96,
                    "summary": "All issues fixed; code is clean.",
                    "issues": [],
                }
            return LLMTextResponse(
                content=f"```json\n{json.dumps(report)}\n```",
                usage={"total_tokens": 40},
            )

        if "Fixer Agent" in system_prompt:
            fixed = (
                "```python\n"
                "from typing import List, Optional\n\n"
                "def append_score(score: int, scores: Optional[List[int]] = None) -> List[int]:\n"
                "    \"\"\"Append a score to a list safely without shared mutable defaults.\"\"\"\n"
                "    result = list(scores) if scores is not None else []\n"
                "    result.append(score)\n"
                "    return result\n"
                "```"
            )
            return LLMTextResponse(content=fixed, usage={"total_tokens": 35})

        if "Tester Agent" in system_prompt:
            mod = "solution" if "solution.py" in user_prompt else "demo_mod"
            test_code = (
                "```python\n"
                f"from {mod} import append_score\n\n"
                "def test_append_score_no_shared_state():\n"
                "    assert append_score(10) == [10]\n"
                "    assert append_score(20) == [20]\n\n"
                "def test_append_score_existing():\n"
                "    assert append_score(30, [10, 20]) == [10, 20, 30]\n"
                "```"
            )
            return LLMTextResponse(content=test_code, usage={"total_tokens": 45})

        if "Doc Writer Agent" in system_prompt:
            return LLMTextResponse(
                content="# demo_mod 文档\n\n提供安全的 `append_score` 函数。",
                usage={"total_tokens": 25},
            )

        raise AssertionError(f"Unexpected system prompt: {system_prompt[:60]}")


def test_full_workflow_sequential_conditional_loop_and_parallel(tmp_path: Path) -> None:
    llm = ScriptedLLM()
    graph = build_code_quality_workflow(llm, node_retries=0)
    engine = WorkflowEngine(graph=graph, runs_dir=tmp_path / "runs", retry_delay_seconds=0.01)

    state = WorkflowState(
        requirement="Write append_score function",
        module_name="demo_mod",
        max_review_rounds=3,
    )
    final_state, bus = engine.run(state)

    assert final_state.status == "completed"
    assert final_state.approved is True
    assert final_state.review_round == 2
    assert len(final_state.code_revisions) == 2  # coder v1 + fixer v2
    assert final_state.completed_nodes == [
        "coder",
        "reviewer",
        "fixer",
        "reviewer",
        "parallel_finalize",
    ]
    assert final_state.test_result is not None
    assert final_state.test_result.passed is True
    assert "demo_mod 文档" in final_state.documentation
    assert final_state.total_tokens == 30 + 40 + 35 + 40 + 45 + 25

    # Verify inter-agent messages on MessageBus
    all_msgs = bus.get_all()
    msg_types = [m.msg_type for m in all_msgs]
    assert "code_submission" in msg_types
    assert "review_report" in msg_types
    assert "fix_submission" in msg_types
    assert "test_report" in msg_types
    assert "doc_report" in msg_types

    # Verify checkpoint & events log persisted
    cp_path = engine.get_checkpoint_path(final_state.run_id)
    assert cp_path is not None and cp_path.exists()
    events_path = cp_path.parent / "events.jsonl"
    assert events_path.exists()


def test_parallel_node_runs_concurrently() -> None:
    def slow_branch_a(state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        time.sleep(0.15)
        state.custom_data["a"] = True
        bus.send("branch_a", "*", "parallel_done", "A done")
        return "A done", 5

    def slow_branch_b(state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        time.sleep(0.15)
        state.custom_data["b"] = True
        bus.send("branch_b", "*", "parallel_done", "B done")
        return "B done", 7

    graph = WorkflowGraph("parallel_test")
    graph.add_parallel_node(
        "par",
        branches=[
            SingleNodeSpec("a", "agent_a", slow_branch_a),
            SingleNodeSpec("b", "agent_b", slow_branch_b),
        ],
    )
    graph.add_edge("par", END_NODE)

    engine = WorkflowEngine(graph)
    t0 = time.perf_counter()
    st, bus = engine.run(WorkflowState())
    elapsed = time.perf_counter() - t0

    assert st.status == "completed"
    assert st.custom_data == {"a": True, "b": True}
    assert st.total_tokens == 12
    assert len(bus.get_all()) == 2
    # Both slept 0.15s; parallel execution should complete faster than 0.28s
    assert elapsed < 0.28


def test_checkpoint_and_resume_recovery_on_node_failure(tmp_path: Path) -> None:
    calls: List[str] = []
    should_fail = {"step2": True}

    def step1(state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        calls.append("step1")
        state.custom_data["step1"] = "ok"
        return "step1 ok", 10

    def step2(state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        calls.append("step2")
        if should_fail["step2"]:
            raise RuntimeError("Simulated transient crash")
        state.custom_data["step2"] = "recovered"
        return "step2 ok", 20

    def step3(state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        calls.append("step3")
        state.custom_data["step3"] = "done"
        return "step3 ok", 5

    graph = WorkflowGraph("recovery_test")
    graph.add_node("s1", "agent_1", step1, retries=0)
    graph.add_node("s2", "agent_2", step2, retries=0)
    graph.add_node("s3", "agent_3", step3, retries=0)
    graph.add_edge("s1", "s2").add_edge("s2", "s3").add_edge("s3", END_NODE)

    engine = WorkflowEngine(graph, runs_dir=tmp_path / "runs", retry_delay_seconds=0.01)
    state = WorkflowState()

    with pytest.raises(WorkflowExecutionError):
        engine.run(state)

    cp_path = engine.get_checkpoint_path(state.run_id)
    assert cp_path is not None and cp_path.exists()
    assert calls == ["step1", "step2"]

    # Now resolve the fault and resume from checkpoint
    should_fail["step2"] = False
    resumed_state, _ = engine.resume(cp_path)

    assert resumed_state.status == "completed"
    # step1 must NOT be re-executed after resume
    assert calls == ["step1", "step2", "step2", "step3"]
    assert resumed_state.custom_data == {
        "step1": "ok",
        "step2": "recovered",
        "step3": "done",
    }
    assert resumed_state.total_tokens == 35


def test_extensibility_adding_custom_agent() -> None:
    class LicenseHeaderAgent(BaseAgent):
        name = "license_agent"
        role = "版权头检查 Agent"

        def run(self, state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
            header = "# SPDX-License-Identifier: MIT\n"
            if not state.current_code.startswith(header):
                state.add_code_revision(self.name, header + state.current_code, "Added MIT header")
            bus.send(self.name, "*", "license_checked", "MIT header ensured")
            return "License header applied", 0

    agent = LicenseHeaderAgent()
    graph = WorkflowGraph("custom_ext_workflow")
    graph.add_node("license", agent.name, agent.run).add_edge("license", END_NODE)

    st = WorkflowState()
    st.add_code_revision("user", "print('hello')\n", "init")
    final_state, bus = WorkflowEngine(graph).run(st)

    assert final_state.current_code.startswith("# SPDX-License-Identifier: MIT")
    assert bus.get_all()[0].sender == "license_agent"


def test_web_app_endpoints_with_mock_llm(tmp_path: Path) -> None:
    config = WorkflowConfig(api_key="test-key", runs_dir=tmp_path / "runs")
    app = create_app(config=config, llm_client=ScriptedLLM())
    client = TestClient(app)

    assert client.get("/").status_code == 200
    assert client.get("/api/health").json()["status"] == "ok"

    topo = client.get("/api/topology").json()
    assert "code_quality" in topo and "review_fix" in topo

    resp = client.post(
        "/api/workflows/run",
        json={
            "mode": "code_quality",
            "module_name": "demo_mod",
            "requirement": "Write append_score",
            "max_rounds": 2,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["state"]["status"] == "completed"
    assert data["state"]["test_result"]["passed"] is True

    # SSE streaming endpoint
    stream_resp = client.post(
        "/api/workflows/stream",
        json={
            "mode": "code_quality",
            "module_name": "demo_mod",
            "requirement": "Write append_score",
            "max_rounds": 2,
        },
    )
    assert stream_resp.status_code == 200
    assert "node_started" in stream_resp.text
    assert "final_result" in stream_resp.text

    # Dify DSL export
    dsl = client.get("/api/workflows/dify-dsl?mode=code_quality").json()
    assert dsl["app"]["mode"] == "workflow"
    node_ids = {n["id"] for n in dsl["workflow"]["graph"]["nodes"]}
    assert {"start", "coder", "reviewer", "review_gate", "fixer", "tester", "doc_writer", "end"} <= node_ids

    # OpenAI-compatible /v1/models and /v1/chat/completions
    models_res = client.get("/v1/models").json()
    assert {m["id"] for m in models_res["data"]} >= {"workflow-code-quality", "workflow-review-fix"}

    oai_res = client.post(
        "/v1/chat/completions",
        json={
            "model": "workflow-code-quality",
            "messages": [{"role": "user", "content": "Write append_score"}],
            "stream": False,
        },
    )
    assert oai_res.status_code == 200
    assert "PASSED" in oai_res.json()["choices"][0]["message"]["content"]

    # Checkpoint resume API endpoint
    cp = data["checkpoint_path"]
    res_resume = client.post("/api/workflows/resume", json={"checkpoint_path": cp})
    assert res_resume.status_code == 200
    assert res_resume.json()["state"]["status"] == "completed"


def test_extract_python_code_selects_longest_block() -> None:
    response = (
        "Bug was in this snippet:\n"
        "```python\nx = 1\n```\n"
        "Here is the complete fixed file:\n"
        "```python\nimport pytest\n\ndef test_ok():\n    assert 1 + 1 == 2\n```\n"
    )
    extracted = extract_python_code(response)
    assert "def test_ok():" in extracted
    assert "import pytest" in extracted


def test_multilang_static_analyzer_js_java_cpp_go() -> None:
    from workflow_mvp.static_analyzer import analyze_source

    js_rep = analyze_source("function f(x) { try { return eval(x); } catch (e) {} }", language="javascript")
    js_rules = {i["rule"] for i in js_rep["issues"]}
    assert "dangerous-eval" in js_rules
    assert "empty-catch" in js_rules

    java_rep = analyze_source(
        'public class Bad { boolean f(String s) { return s == "VIP"; } }',
        language="java",
    )
    java_rules = {i["rule"] for i in java_rep["issues"]}
    assert "string-reference-equality" in java_rules

    cpp_rep = analyze_source("void f(char* a, const char* b){ strcpy(a, b); }", language="cpp")
    assert any(i["rule"] == "unsafe-c-buffer-func" for i in cpp_rep["issues"])

    go_rep = analyze_source('package p\nfunc f(){ panic("boom") }', language="go")
    assert any(i["rule"] == "avoid-panic" for i in go_rep["issues"])


def test_multilang_sample_code_endpoints(tmp_path: Path) -> None:
    config = WorkflowConfig(api_key="test-key", runs_dir=tmp_path / "runs")
    app = create_app(config=config, llm_client=ScriptedLLM())
    client = TestClient(app)

    health = client.get("/api/health").json()
    lang_keys = {item["key"] for item in health["supported_languages"]}
    assert {"python", "javascript", "java", "cpp", "go"} <= lang_keys

    js_sample = client.get("/api/sample-code?language=javascript").json()
    assert "eval(" in js_sample["code"]

    java_sample = client.get("/api/sample-code?language=java").json()
    assert "public class BuggyInventory" in java_sample["code"]


