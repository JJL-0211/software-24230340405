"""Live integration tests running full Multi-Agent Workflows against Qwen (通义千问)."""

from __future__ import annotations

from pathlib import Path

import pytest

from workflow_mvp import (
    QwenWorkflowLLM,
    WorkflowConfig,
    WorkflowEngine,
    WorkflowState,
    build_code_quality_workflow,
    build_review_fix_workflow,
)
from workflow_mvp.static_analyzer import analyze_python_source


@pytest.fixture(scope="module")
def live_config() -> WorkflowConfig:
    try:
        return WorkflowConfig.from_env()
    except ValueError:
        pytest.skip("DASHSCOPE_API_KEY not configured; skipping live Qwen API integration tests.")


def test_live_review_fix_workflow_repairs_buggy_inventory_and_passes_pytest(
    tmp_path: Path,
    live_config: WorkflowConfig,
) -> None:
    llm = QwenWorkflowLLM(live_config)
    graph = build_review_fix_workflow(llm, node_retries=1)
    engine = WorkflowEngine(graph=graph, runs_dir=tmp_path / "runs")

    sample_path = Path(__file__).resolve().parents[1] / "examples" / "buggy_inventory.py"
    buggy_code = sample_path.read_text(encoding="utf-8")

    state = WorkflowState(
        requirement=(
            "修复 InventoryManager 中的所有缺陷（移除危险的 eval、修复裸 except、修复可变默认参数、"
            "移除未使用的导入、修复 == None、补充库存数量合法性校验）。"
        ),
        module_name="inventory_manager",
        max_review_rounds=2,
    )
    state.add_code_revision("user", buggy_code, "Loaded buggy_inventory.py")

    final_state, bus = engine.run(state)

    assert final_state.status == "completed"
    assert final_state.total_tokens > 0
    # Round 1 must reject buggy code (AST hard gate detects eval, bare except, mutable default)
    assert final_state.review_reports[0].approved is False
    # FixerAgent must have executed and produced a repaired code revision
    assert "fixer" in final_state.completed_nodes
    assert len(final_state.code_revisions) >= 2
    final_ast = analyze_python_source(final_state.current_code)
    assert final_ast["syntax_valid"] is True
    high_rules = {iss["rule"] for iss in final_ast["issues"] if iss["severity"] == "High"}
    assert "dangerous-eval-exec" not in high_rules
    assert "bare-except" not in high_rules
    assert "mutable-default-arg" not in high_rules
    # Parallel finalize must have produced both real pytest result and Markdown documentation
    assert final_state.test_result is not None
    assert final_state.test_result.passed is True, (
        f"Generated pytest failed:\n{final_state.test_result.stdout}\n{final_state.test_result.stderr}"
    )
    assert len(final_state.documentation) > 50
    # MessageBus recorded collaboration across multiple agents
    senders = {m.sender for m in bus.get_all()}
    assert {"reviewer_agent", "fixer_agent", "tester_agent", "doc_writer_agent"} <= senders


def test_live_full_se_workflow_from_requirement_to_verified_code(
    tmp_path: Path,
    live_config: WorkflowConfig,
) -> None:
    llm = QwenWorkflowLLM(live_config)
    graph = build_code_quality_workflow(llm, node_retries=1)
    engine = WorkflowEngine(graph=graph, runs_dir=tmp_path / "runs")

    state = WorkflowState(
        requirement=(
            "实现一个极简的购物车模块 shopping_cart，包含 ShoppingCart 类，支持："
            "add_item(name: str, price: float, qty: int = 1)、"
            "remove_item(name: str)、get_total() -> float（保留两位小数）和 item_count() -> int。"
            "要求对负数价格或非正数量抛出 ValueError。"
        ),
        module_name="shopping_cart",
        max_review_rounds=2,
    )

    final_state, bus = engine.run(state)

    assert final_state.status == "completed"
    assert "coder" in final_state.completed_nodes
    assert "reviewer" in final_state.completed_nodes
    assert "parallel_finalize" in final_state.completed_nodes
    assert "class ShoppingCart" in final_state.current_code
    assert final_state.test_result is not None
    assert final_state.test_result.passed is True, (
        f"Generated pytest failed:\n{final_state.test_result.stdout}\n{final_state.test_result.stderr}"
    )
    assert len(final_state.documentation) > 50
    assert len(bus.get_all()) >= 4


def test_live_javascript_workflow_with_real_node_test(
    tmp_path: Path,
    live_config: WorkflowConfig,
) -> None:
    llm = QwenWorkflowLLM(live_config)
    graph = build_review_fix_workflow(llm, node_retries=1)
    engine = WorkflowEngine(graph=graph, runs_dir=tmp_path / "runs")

    js_path = Path(__file__).resolve().parents[1] / "examples" / "buggy_inventory.js"
    buggy_js = js_path.read_text(encoding="utf-8")

    state = WorkflowState(
        language="javascript",
        requirement="修复 JavaScript InventoryManager 中的 eval 漏洞、空 catch、var 与 == null 问题，保留 CommonJS module.exports。",
        module_name="inventory_manager",
        max_review_rounds=2,
    )
    state.add_code_revision("user", buggy_js, "Loaded buggy_inventory.js")

    final_state, bus = engine.run(state)

    assert final_state.status == "completed"
    assert final_state.review_reports[0].approved is False
    assert "fixer" in final_state.completed_nodes
    assert final_state.test_result is not None
    assert final_state.test_result.passed is True, (
        f"Node --test failed:\n{final_state.test_result.stdout}\n{final_state.test_result.stderr}"
    )
    assert len(final_state.documentation) > 50


def test_live_java_workflow_with_real_javac_and_java(
    tmp_path: Path,
    live_config: WorkflowConfig,
) -> None:
    llm = QwenWorkflowLLM(live_config)
    graph = build_code_quality_workflow(llm, node_retries=1)
    engine = WorkflowEngine(graph=graph, runs_dir=tmp_path / "runs")

    state = WorkflowState(
        language="java",
        requirement="编写一个 Java 类 GradeCalculator（无 package 声明），支持 addScore(int score)（仅允许 0~100，否则抛出 IllegalArgumentException）、getAverage() -> double 和 getMax() -> int（空集合抛出 IllegalStateException）。",
        module_name="GradeCalculator",
        max_review_rounds=2,
    )

    final_state, bus = engine.run(state)

    assert final_state.status == "completed"
    assert "class GradeCalculator" in final_state.current_code
    assert final_state.test_result is not None
    assert final_state.test_result.passed is True, (
        f"Java compile/run failed:\n{final_state.test_result.stdout}\n{final_state.test_result.stderr}"
    )
    assert len(final_state.documentation) > 50

