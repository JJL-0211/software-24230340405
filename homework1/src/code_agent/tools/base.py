"""Tool base abstraction and ToolRegistry for function-calling agents."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolExecutionResult:
    """Standardized output returned by any tool execution."""

    tool_name: str
    success: bool
    output: str
    error: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_message_content(self) -> str:
        """Serialize result as compact JSON text for the LLM tool message."""
        payload: Dict[str, Any] = {
            "success": self.success,
            "output": self.output,
        }
        if self.error:
            payload["error"] = self.error
        if self.metadata:
            payload["metadata"] = self.metadata
        return json.dumps(payload, ensure_ascii=False)


class BaseTool(ABC):
    """Abstract base class for Agent tools."""

    name: str = ""
    description: str = ""
    parameters_schema: Dict[str, Any] = {
        "type": "object",
        "properties": {},
        "required": [],
    }

    @abstractmethod
    def execute(self, **kwargs: Any) -> ToolExecutionResult:
        """Execute the tool with validated keyword arguments."""

    def to_openai_schema(self) -> Dict[str, Any]:
        """Export tool definition in OpenAI / DashScope function-calling format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters_schema,
            },
        }


class ToolRegistry:
    """Registry managing all tools exposed to the CodeAgent."""

    def __init__(self) -> None:
        self._tools: Dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        if not tool.name:
            raise ValueError("Tool must define a non-empty `name`")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[BaseTool]:
        return self._tools.get(name)

    def list_tools(self) -> List[BaseTool]:
        return list(self._tools.values())

    def to_openai_tools(self) -> List[Dict[str, Any]]:
        return [tool.to_openai_schema() for tool in self._tools.values()]

    def execute(self, name: str, arguments: Dict[str, Any]) -> ToolExecutionResult:
        """Look up and execute a tool safely, converting exceptions into structured errors."""
        tool = self._tools.get(name)
        if tool is None:
            available = ", ".join(sorted(self._tools.keys()))
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                output="",
                error=f"Unknown tool '{name}'. Available tools: {available}",
            )
        try:
            return tool.execute(**arguments)
        except TypeError as exc:
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                output="",
                error=f"Invalid arguments for tool '{name}': {exc}",
            )
        except Exception as exc:
            return ToolExecutionResult(
                tool_name=name,
                success=False,
                output="",
                error=f"Tool '{name}' raised an unexpected error: {exc}",
            )
