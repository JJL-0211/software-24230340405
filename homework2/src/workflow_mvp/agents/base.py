"""Abstract base class for all Workflow Agents."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Tuple

from ..state import MessageBus, WorkflowState


class BaseAgent(ABC):
    """Base contract for pluggable Agents in WorkflowGraph."""

    name: str = "base_agent"
    role: str = "Generic Agent"

    @abstractmethod
    def run(self, state: WorkflowState, bus: MessageBus) -> Tuple[str, int]:
        """Execute this agent's step, updating state & publishing messages to bus.

        Returns:
            A tuple of `(short_summary, tokens_used)`.
        """
