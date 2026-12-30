"""Pre-built extensible Multi-Agent Workflow graphs and Dify DSL exporter."""

from __future__ import annotations

from typing import Any, Dict

from .agents import CoderAgent, DocWriterAgent, FixerAgent, ReviewerAgent, TesterAgent
from .engine import END_NODE, SingleNodeSpec, WorkflowGraph
from .llm import WorkflowLLMProtocol
from .state import WorkflowState


def _route_after_review(state: WorkflowState) -> str:
    """Conditional router: approve or max rounds -> parallel finalize; else -> fixer loop."""
    if state.approved or state.review_round >= state.max_review_rounds:
        return "parallel_finalize"
    return "fixer"


def build_code_quality_workflow(
    llm: WorkflowLLMProtocol,
    node_retries: int = 1,
) -> WorkflowGraph:
    """Build the full 5-Agent SE Workflow:
    coder -> reviewer -> (conditional: fixer -> reviewer loop | parallel[tester, doc_writer]) -> END
    """
    coder = CoderAgent(llm)
    reviewer = ReviewerAgent(llm)
    fixer = FixerAgent(llm)
    tester = TesterAgent(llm)
    doc_writer = DocWriterAgent(llm)

    graph = WorkflowGraph(
        name="code_quality_workflow",
        description="端到端多 Agent 研发工作流：编码 → 审查 ⇄ 修复（条件分支+循环）→ 并行测试验证与文档生成",
    )
    graph.add_node(
        "coder",
        agent_name=coder.name,
        handler=coder.run,
        description="根据自然语言需求生成初始 Python 代码",
        retries=node_retries,
    )
    graph.add_node(
        "reviewer",
        agent_name=reviewer.name,
        handler=reviewer.run,
        description="复用项目 1 静态 AST 分析 + 通义千问深度语义代码审查",
        retries=node_retries,
    )
    graph.add_node(
        "fixer",
        agent_name=fixer.name,
        handler=fixer.run,
        description="根据审查报告缺陷列表自动修复并重构代码",
        retries=node_retries,
    )
    graph.add_parallel_node(
        "parallel_finalize",
        branches=[
            SingleNodeSpec(
                node_id="tester",
                agent_name=tester.name,
                handler=tester.run,
                description="自动生成 pytest 单元测试并真实执行验证",
                retries=node_retries,
            ),
            SingleNodeSpec(
                node_id="doc_writer",
                agent_name=doc_writer.name,
                handler=doc_writer.run,
                description="自动生成 Markdown API 与技术文档",
                retries=node_retries,
            ),
        ],
        description="并行执行测试验证 Agent 与文档生成 Agent",
    )

    graph.set_entry_point("coder")
    graph.add_edge("coder", "reviewer")
    graph.add_conditional_edge(
        "reviewer",
        router=_route_after_review,
        possible_targets=["fixer", "parallel_finalize"],
    )
    graph.add_edge("fixer", "reviewer")
    graph.add_edge("parallel_finalize", END_NODE)
    return graph


def build_review_fix_workflow(
    llm: WorkflowLLMProtocol,
    node_retries: int = 1,
) -> WorkflowGraph:
    """Build the Code Review & Repair Workflow starting from existing source code:
    reviewer -> (conditional: fixer -> reviewer loop | parallel[tester, doc_writer]) -> END
    """
    reviewer = ReviewerAgent(llm)
    fixer = FixerAgent(llm)
    tester = TesterAgent(llm)
    doc_writer = DocWriterAgent(llm)

    graph = WorkflowGraph(
        name="review_fix_workflow",
        description="已有代码审查与自动修复工作流：审查 ⇄ 修复（条件分支+循环）→ 并行测试验证与文档生成",
    )
    graph.add_node(
        "reviewer",
        agent_name=reviewer.name,
        handler=reviewer.run,
        description="静态 AST 分析 + 通义千问代码审查",
        retries=node_retries,
    )
    graph.add_node(
        "fixer",
        agent_name=fixer.name,
        handler=fixer.run,
        description="根据审查报告自动修复缺陷",
        retries=node_retries,
    )
    graph.add_parallel_node(
        "parallel_finalize",
        branches=[
            SingleNodeSpec(
                node_id="tester",
                agent_name=tester.name,
                handler=tester.run,
                description="生成并运行 pytest 单元测试",
                retries=node_retries,
            ),
            SingleNodeSpec(
                node_id="doc_writer",
                agent_name=doc_writer.name,
                handler=doc_writer.run,
                description="生成 Markdown 技术文档",
                retries=node_retries,
            ),
        ],
        description="并行执行测试验证与文档生成",
    )

    graph.set_entry_point("reviewer")
    graph.add_conditional_edge(
        "reviewer",
        router=_route_after_review,
        possible_targets=["fixer", "parallel_finalize"],
    )
    graph.add_edge("fixer", "reviewer")
    graph.add_edge("parallel_finalize", END_NODE)
    return graph


def export_dify_workflow_dsl(mode: str = "code_quality") -> Dict[str, Any]:
    """Export a Dify-compatible Workflow DSL structure representing this Multi-Agent DAG."""
    is_full = mode == "code_quality"
    nodes = [{"id": "start", "type": "start", "title": "用户输入"}]
    if is_full:
        nodes.append(
            {"id": "coder", "type": "llm", "title": "CoderAgent (编码生成)", "model": "qwen-flash"}
        )
    nodes.extend(
        [
            {"id": "reviewer", "type": "llm", "title": "ReviewerAgent (AST + Qwen 审查)", "model": "qwen-flash"},
            {"id": "review_gate", "type": "if-else", "title": "审查是否通过 / 达轮次上限"},
            {"id": "fixer", "type": "llm", "title": "FixerAgent (自动修复缺陷)", "model": "qwen-flash"},
            {"id": "tester", "type": "code", "title": "TesterAgent (生成并执行 pytest)"},
            {"id": "doc_writer", "type": "llm", "title": "DocWriterAgent (生成 Markdown 文档)", "model": "qwen-flash"},
            {"id": "end", "type": "end", "title": "输出代码、测试报告与文档"},
        ]
    )
    edges = []
    if is_full:
        edges.append({"source": "start", "target": "coder"})
        edges.append({"source": "coder", "target": "reviewer"})
    else:
        edges.append({"source": "start", "target": "reviewer"})
    edges.extend(
        [
            {"source": "reviewer", "target": "review_gate"},
            {"source": "review_gate", "target": "fixer", "condition": "approved == false"},
            {"source": "fixer", "target": "reviewer", "kind": "loop"},
            {"source": "review_gate", "target": "tester", "condition": "approved == true", "kind": "parallel"},
            {"source": "review_gate", "target": "doc_writer", "condition": "approved == true", "kind": "parallel"},
            {"source": "tester", "target": "end"},
            {"source": "doc_writer", "target": "end"},
        ]
    )
    return {
        "version": "0.1.5",
        "kind": "app",
        "app": {
            "name": f"SE-Multi-Agent-{mode}",
            "mode": "workflow",
            "description": "Multi-Agent Code Quality & Repair Workflow exported for Dify / Coze interop",
        },
        "workflow": {"graph": {"nodes": nodes, "edges": edges}},
    }
