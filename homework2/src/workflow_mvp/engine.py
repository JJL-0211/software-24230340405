"""Extensible Workflow Engine supporting sequential, conditional, loop, parallel execution,
structured event logging, node retries, and checkpoint/resume failure recovery.
"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .state import MessageBus, NodeExecutionLog, WorkflowState

logger = logging.getLogger(__name__)

END_NODE = "__END__"

# Node handler receives (state, bus) and returns (summary, tokens_used)
NodeCallable = Callable[[WorkflowState, MessageBus], Tuple[str, int]]
RouterCallable = Callable[[WorkflowState], str]
EventCallback = Callable[[Dict[str, Any]], None]


@dataclass
class SingleNodeSpec:
    """A standard single-agent node in the workflow graph."""

    node_id: str
    agent_name: str
    handler: NodeCallable
    description: str = ""
    retries: int = 1


@dataclass
class ParallelNodeSpec:
    """A fork-join parallel node executing multiple child nodes concurrently."""

    node_id: str
    branches: List[SingleNodeSpec]
    description: str = ""
    retries: int = 1


NodeSpec = Union[SingleNodeSpec, ParallelNodeSpec]


@dataclass
class ConditionalEdgeSpec:
    """Conditional routing rule evaluated after a node completes."""

    source: str
    router: RouterCallable
    possible_targets: List[str] = field(default_factory=list)


class WorkflowGraph:
    """Declarative directed graph defining nodes, sequential edges, conditional branches & loops."""

    def __init__(self, name: str, description: str = "") -> None:
        self.name = name
        self.description = description
        self.entry_node: Optional[str] = None
        self.nodes: Dict[str, NodeSpec] = {}
        self.edges: Dict[str, str] = {}
        self.conditional_edges: Dict[str, ConditionalEdgeSpec] = {}

    def add_node(
        self,
        node_id: str,
        agent_name: str,
        handler: NodeCallable,
        description: str = "",
        retries: int = 1,
    ) -> "WorkflowGraph":
        self.nodes[node_id] = SingleNodeSpec(
            node_id=node_id,
            agent_name=agent_name,
            handler=handler,
            description=description,
            retries=retries,
        )
        if self.entry_node is None:
            self.entry_node = node_id
        return self

    def add_parallel_node(
        self,
        node_id: str,
        branches: List[SingleNodeSpec],
        description: str = "",
        retries: int = 1,
    ) -> "WorkflowGraph":
        if not branches:
            raise ValueError("Parallel node must have at least one branch.")
        self.nodes[node_id] = ParallelNodeSpec(
            node_id=node_id,
            branches=branches,
            description=description,
            retries=retries,
        )
        if self.entry_node is None:
            self.entry_node = node_id
        return self

    def set_entry_point(self, node_id: str) -> "WorkflowGraph":
        if node_id not in self.nodes:
            raise ValueError(f"Entry node '{node_id}' is not registered in graph.")
        self.entry_node = node_id
        return self

    def add_edge(self, source: str, target: str) -> "WorkflowGraph":
        if source not in self.nodes:
            raise ValueError(f"Unknown source node: '{source}'")
        if target != END_NODE and target not in self.nodes:
            raise ValueError(f"Unknown target node: '{target}'")
        self.edges[source] = target
        return self

    def add_conditional_edge(
        self,
        source: str,
        router: RouterCallable,
        possible_targets: Optional[List[str]] = None,
    ) -> "WorkflowGraph":
        if source not in self.nodes:
            raise ValueError(f"Unknown source node: '{source}'")
        self.conditional_edges[source] = ConditionalEdgeSpec(
            source=source,
            router=router,
            possible_targets=possible_targets or [],
        )
        return self

    def describe_topology(self) -> Dict[str, Any]:
        """Export graph structure for UI visualization and documentation."""
        node_list = []
        for nid, spec in self.nodes.items():
            if isinstance(spec, ParallelNodeSpec):
                node_list.append(
                    {
                        "id": nid,
                        "type": "parallel",
                        "label": nid,
                        "description": spec.description,
                        "branches": [
                            {"id": b.node_id, "agent": b.agent_name, "description": b.description}
                            for b in spec.branches
                        ],
                    }
                )
            else:
                node_list.append(
                    {
                        "id": nid,
                        "type": "agent",
                        "label": spec.agent_name,
                        "description": spec.description,
                    }
                )

        edge_list = [
            {"from": src, "to": dst, "kind": "sequential"}
            for src, dst in self.edges.items()
        ]
        for src, cond in self.conditional_edges.items():
            for target in cond.possible_targets:
                edge_list.append({"from": src, "to": target, "kind": "conditional"})

        return {
            "name": self.name,
            "description": self.description,
            "entry_node": self.entry_node,
            "nodes": node_list,
            "edges": edge_list,
        }


class WorkflowExecutionError(RuntimeError):
    """Raised when a workflow node fails after exhausting retries."""


class WorkflowEngine:
    """Executes a WorkflowGraph with state persistence, event logging, retries, and resume."""

    def __init__(
        self,
        graph: WorkflowGraph,
        runs_dir: Optional[Path] = None,
        max_transitions: int = 25,
        retry_delay_seconds: float = 0.2,
    ) -> None:
        self.graph = graph
        self.runs_dir = runs_dir
        self.max_transitions = max_transitions
        self.retry_delay_seconds = retry_delay_seconds

    def run(
        self,
        state: WorkflowState,
        bus: Optional[MessageBus] = None,
        on_event: Optional[EventCallback] = None,
        start_node: Optional[str] = None,
    ) -> Tuple[WorkflowState, MessageBus]:
        """Run the workflow from entry_node (or a specified resume node)."""
        if self.graph.entry_node is None:
            raise ValueError("WorkflowGraph has no entry node.")

        msg_bus = bus or MessageBus()
        state.workflow_name = self.graph.name
        state.status = "running"
        state.error = None

        current_node_id: Optional[str] = start_node or self.graph.entry_node
        transitions = 0

        self._emit_event(
            state,
            {"event": "workflow_started", "run_id": state.run_id, "start_node": current_node_id},
            on_event,
        )

        while current_node_id and current_node_id != END_NODE:
            transitions += 1
            if transitions > self.max_transitions:
                state.status = "failed"
                state.error = f"Exceeded maximum workflow transitions ({self.max_transitions})."
                self._save_checkpoint(state, msg_bus)
                raise WorkflowExecutionError(state.error)

            spec = self.graph.nodes.get(current_node_id)
            if spec is None:
                state.status = "failed"
                state.error = f"Unknown workflow node '{current_node_id}'."
                self._save_checkpoint(state, msg_bus)
                raise WorkflowExecutionError(state.error)

            state.current_node = current_node_id
            self._save_checkpoint(state, msg_bus)
            self._emit_event(
                state,
                {"event": "node_started", "node_id": current_node_id},
                on_event,
            )

            try:
                if isinstance(spec, ParallelNodeSpec):
                    self._execute_parallel_node(spec, state, msg_bus, on_event)
                else:
                    self._execute_single_node(spec, state, msg_bus, on_event)
            except Exception as exc:
                state.status = "failed"
                state.error = f"Node '{current_node_id}' failed: {exc}"
                self._save_checkpoint(state, msg_bus)
                self._emit_event(
                    state,
                    {"event": "workflow_failed", "node_id": current_node_id, "error": str(exc)},
                    on_event,
                )
                raise WorkflowExecutionError(state.error) from exc

            state.completed_nodes.append(current_node_id)
            next_node_id = self._resolve_next_node(current_node_id, state)
            state.current_node = next_node_id if next_node_id != END_NODE else None
            self._save_checkpoint(state, msg_bus)
            self._emit_event(
                state,
                {
                    "event": "node_completed",
                    "node_id": current_node_id,
                    "next_node": next_node_id,
                },
                on_event,
            )
            current_node_id = next_node_id

        state.status = "completed"
        state.current_node = None
        self._save_checkpoint(state, msg_bus)
        self._emit_event(
            state,
            {
                "event": "workflow_completed",
                "run_id": state.run_id,
                "total_tokens": state.total_tokens,
            },
            on_event,
        )
        return state, msg_bus

    def resume(
        self,
        checkpoint_path: Path | str,
        on_event: Optional[EventCallback] = None,
    ) -> Tuple[WorkflowState, MessageBus]:
        """Recover a failed or interrupted run from its saved checkpoint JSON."""
        path = Path(checkpoint_path)
        data = json.loads(path.read_text(encoding="utf-8"))
        state = WorkflowState.from_dict(data["state"])
        bus = MessageBus.from_list(data.get("messages", []))

        if state.status == "completed":
            return state, bus

        resume_node = state.current_node or self.graph.entry_node
        self._emit_event(
            state,
            {"event": "workflow_resumed", "run_id": state.run_id, "resume_node": resume_node},
            on_event,
        )
        return self.run(state=state, bus=bus, on_event=on_event, start_node=resume_node)

    def _execute_single_node(
        self,
        spec: SingleNodeSpec,
        state: WorkflowState,
        bus: MessageBus,
        on_event: Optional[EventCallback],
    ) -> None:
        max_attempts = max(1, spec.retries + 1)
        last_exc: Optional[Exception] = None

        for attempt in range(1, max_attempts + 1):
            t0 = time.perf_counter()
            try:
                summary, tokens = spec.handler(state, bus)
                duration_ms = int((time.perf_counter() - t0) * 1000)
                state.total_tokens += int(tokens)
                state.execution_logs.append(
                    NodeExecutionLog(
                        node_id=spec.node_id,
                        agent_name=spec.agent_name,
                        status="completed",
                        attempt=attempt,
                        duration_ms=duration_ms,
                        summary=summary,
                        tokens_used=int(tokens),
                    )
                )
                return
            except Exception as exc:
                last_exc = exc
                duration_ms = int((time.perf_counter() - t0) * 1000)
                status = "retried" if attempt < max_attempts else "failed"
                state.execution_logs.append(
                    NodeExecutionLog(
                        node_id=spec.node_id,
                        agent_name=spec.agent_name,
                        status=status,
                        attempt=attempt,
                        duration_ms=duration_ms,
                        error=str(exc),
                    )
                )
                self._emit_event(
                    state,
                    {
                        "event": "node_error",
                        "node_id": spec.node_id,
                        "attempt": attempt,
                        "will_retry": attempt < max_attempts,
                        "error": str(exc),
                    },
                    on_event,
                )
                if attempt < max_attempts:
                    time.sleep(self.retry_delay_seconds * attempt)

        assert last_exc is not None
        raise last_exc

    def _execute_parallel_node(
        self,
        spec: ParallelNodeSpec,
        state: WorkflowState,
        bus: MessageBus,
        on_event: Optional[EventCallback],
    ) -> None:
        """Run all branch nodes concurrently in a ThreadPoolExecutor and join results."""
        errors: List[str] = []

        def run_branch(branch: SingleNodeSpec) -> Tuple[SingleNodeSpec, str, int, int]:
            t0 = time.perf_counter()
            last_exc: Optional[Exception] = None
            max_attempts = max(1, branch.retries + 1)
            for attempt in range(1, max_attempts + 1):
                try:
                    summary, tokens = branch.handler(state, bus)
                    return branch, summary, int(tokens), int((time.perf_counter() - t0) * 1000)
                except Exception as exc:
                    last_exc = exc
                    if attempt < max_attempts:
                        time.sleep(self.retry_delay_seconds * attempt)
            assert last_exc is not None
            raise last_exc

        with ThreadPoolExecutor(max_workers=len(spec.branches)) as pool:
            future_map = {pool.submit(run_branch, br): br for br in spec.branches}
            for future in as_completed(future_map):
                br = future_map[future]
                try:
                    branch_spec, summary, tokens, duration_ms = future.result()
                    state.total_tokens += tokens
                    state.execution_logs.append(
                        NodeExecutionLog(
                            node_id=branch_spec.node_id,
                            agent_name=branch_spec.agent_name,
                            status="completed",
                            attempt=1,
                            duration_ms=duration_ms,
                            summary=summary,
                            tokens_used=tokens,
                        )
                    )
                    self._emit_event(
                        state,
                        {
                            "event": "parallel_branch_completed",
                            "parent_node": spec.node_id,
                            "branch_id": branch_spec.node_id,
                            "summary": summary,
                        },
                        on_event,
                    )
                except Exception as exc:
                    state.execution_logs.append(
                        NodeExecutionLog(
                            node_id=br.node_id,
                            agent_name=br.agent_name,
                            status="failed",
                            attempt=1,
                            duration_ms=0,
                            error=str(exc),
                        )
                    )
                    errors.append(f"{br.node_id}: {exc}")

        if errors:
            raise RuntimeError("; ".join(errors))

    def _resolve_next_node(self, node_id: str, state: WorkflowState) -> str:
        if node_id in self.graph.conditional_edges:
            return self.graph.conditional_edges[node_id].router(state)
        return self.graph.edges.get(node_id, END_NODE)

    def _run_dir(self, run_id: str) -> Optional[Path]:
        if self.runs_dir is None:
            return None
        d = self.runs_dir / run_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def get_checkpoint_path(self, run_id: str) -> Optional[Path]:
        d = self._run_dir(run_id)
        return (d / "checkpoint.json") if d else None

    def _save_checkpoint(self, state: WorkflowState, bus: MessageBus) -> None:
        cp = self.get_checkpoint_path(state.run_id)
        if cp is None:
            return
        payload = {
            "state": state.to_dict(),
            "messages": bus.to_list(),
        }
        cp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _emit_event(
        self,
        state: WorkflowState,
        event: Dict[str, Any],
        callback: Optional[EventCallback],
    ) -> None:
        enriched = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **event,
        }
        run_dir = self._run_dir(state.run_id)
        if run_dir is not None:
            log_path = run_dir / "events.jsonl"
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(enriched, ensure_ascii=False) + "\n")
        if callback:
            callback(enriched)
