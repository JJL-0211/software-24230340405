"""Shared WorkflowState and typed inter-agent MessageBus with checkpoint serialization."""

from __future__ import annotations

import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class AgentMessage:
    """Explicit structured message passed between Agents via MessageBus."""

    sender: str
    receiver: str
    msg_type: str  # e.g., "code_submission", "review_report", "fix_submission", "test_report", "doc_report"
    content: str
    payload: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=_utc_now_iso)
    message_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AgentMessage":
        return cls(**data)


class MessageBus:
    """Thread-safe message bus supporting inter-agent communication & full audit history."""

    def __init__(self, initial_messages: Optional[List[AgentMessage]] = None) -> None:
        self._lock = threading.Lock()
        self._messages: List[AgentMessage] = list(initial_messages or [])

    def publish(self, message: AgentMessage) -> None:
        with self._lock:
            self._messages.append(message)

    def send(
        self,
        sender: str,
        receiver: str,
        msg_type: str,
        content: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> AgentMessage:
        msg = AgentMessage(
            sender=sender,
            receiver=receiver,
            msg_type=msg_type,
            content=content,
            payload=payload or {},
        )
        self.publish(msg)
        return msg

    def get_inbox(self, receiver: str) -> List[AgentMessage]:
        """Return messages addressed to `receiver` or broadcast (`*`)."""
        with self._lock:
            return [
                m for m in self._messages if m.receiver in {receiver, "*"}
            ]

    def get_all(self) -> List[AgentMessage]:
        with self._lock:
            return list(self._messages)

    def to_list(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [m.to_dict() for m in self._messages]

    @classmethod
    def from_list(cls, items: List[Dict[str, Any]]) -> "MessageBus":
        return cls([AgentMessage.from_dict(item) for item in items])


@dataclass
class CodeRevision:
    """A versioned snapshot of the source code as it progresses through the workflow."""

    version: int
    author: str
    code: str
    summary: str
    timestamp: str = field(default_factory=_utc_now_iso)


@dataclass
class ReviewIssue:
    """Single issue reported by ReviewerAgent."""

    severity: str  # High / Medium / Low
    rule: str
    line: int
    description: str
    suggestion: str = ""


@dataclass
class ReviewReport:
    """Structured review verdict produced by ReviewerAgent."""

    round_index: int
    approved: bool
    score: int
    summary: str
    issues: List[ReviewIssue] = field(default_factory=list)
    ast_issue_count: int = 0
    timestamp: str = field(default_factory=_utc_now_iso)


@dataclass
class TestRunResult:
    """Output of generating and executing pytest tests on the finalized code."""

    test_code: str
    passed: bool
    exit_code: int
    stdout: str
    stderr: str
    timestamp: str = field(default_factory=_utc_now_iso)


@dataclass
class NodeExecutionLog:
    """Execution audit entry for a single workflow node invocation."""

    node_id: str
    agent_name: str
    status: str  # completed | failed | retried
    attempt: int
    duration_ms: int
    summary: str = ""
    error: Optional[str] = None
    tokens_used: int = 0
    timestamp: str = field(default_factory=_utc_now_iso)


@dataclass
class WorkflowState:
    """Typed shared state carried across all Agents and persisted in checkpoints."""

    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    workflow_name: str = "code_quality_workflow"
    language: str = "python"
    requirement: str = ""
    module_name: str = "solution"
    current_code: str = ""
    code_revisions: List[CodeRevision] = field(default_factory=list)
    review_reports: List[ReviewReport] = field(default_factory=list)
    review_round: int = 0
    max_review_rounds: int = 2
    approved: bool = False
    test_result: Optional[TestRunResult] = None
    documentation: str = ""
    custom_data: Dict[str, Any] = field(default_factory=dict)

    # Runtime tracking & recovery metadata
    status: str = "pending"  # pending | running | completed | failed
    current_node: Optional[str] = None
    completed_nodes: List[str] = field(default_factory=list)
    execution_logs: List[NodeExecutionLog] = field(default_factory=list)
    total_tokens: int = 0
    error: Optional[str] = None
    created_at: str = field(default_factory=_utc_now_iso)
    updated_at: str = field(default_factory=_utc_now_iso)

    def add_code_revision(self, author: str, code: str, summary: str) -> CodeRevision:
        version = len(self.code_revisions) + 1
        rev = CodeRevision(version=version, author=author, code=code, summary=summary)
        self.code_revisions.append(rev)
        self.current_code = code
        self.updated_at = _utc_now_iso()
        return rev

    def latest_review(self) -> Optional[ReviewReport]:
        return self.review_reports[-1] if self.review_reports else None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowState":
        revs = [CodeRevision(**r) for r in data.get("code_revisions", [])]
        reports = [
            ReviewReport(
                round_index=rep["round_index"],
                approved=rep["approved"],
                score=rep["score"],
                summary=rep["summary"],
                issues=[ReviewIssue(**iss) for iss in rep.get("issues", [])],
                ast_issue_count=rep.get("ast_issue_count", 0),
                timestamp=rep.get("timestamp", _utc_now_iso()),
            )
            for rep in data.get("review_reports", [])
        ]
        tr_raw = data.get("test_result")
        test_res = TestRunResult(**tr_raw) if tr_raw else None
        logs = [NodeExecutionLog(**l) for l in data.get("execution_logs", [])]
        return cls(
            run_id=data["run_id"],
            workflow_name=data.get("workflow_name", "code_quality_workflow"),
            language=data.get("language", "python"),
            requirement=data.get("requirement", ""),
            module_name=data.get("module_name", "solution"),
            current_code=data.get("current_code", ""),
            code_revisions=revs,
            review_reports=reports,
            review_round=data.get("review_round", 0),
            max_review_rounds=data.get("max_review_rounds", 2),
            approved=data.get("approved", False),
            test_result=test_res,
            documentation=data.get("documentation", ""),
            custom_data=data.get("custom_data", {}),
            status=data.get("status", "pending"),
            current_node=data.get("current_node"),
            completed_nodes=list(data.get("completed_nodes", [])),
            execution_logs=logs,
            total_tokens=data.get("total_tokens", 0),
            error=data.get("error"),
            created_at=data.get("created_at", _utc_now_iso()),
            updated_at=data.get("updated_at", _utc_now_iso()),
        )
