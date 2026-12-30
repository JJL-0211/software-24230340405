"""Conversation memory with sliding window that preserves tool-call integrity."""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Dict, List


class ConversationMemory:
    """Stores multi-turn messages and safely trims old turns while keeping tool chains valid."""

    def __init__(self, system_prompt: str, max_messages: int = 20) -> None:
        if max_messages < 2:
            raise ValueError("max_messages must be at least 2")
        self.system_prompt = system_prompt
        self.max_messages = max_messages
        self._messages: List[Dict[str, Any]] = []

    def add_user_message(self, content: str) -> None:
        self._messages.append({"role": "user", "content": content})
        self._trim()

    def add_assistant_message(
        self,
        content: str,
        tool_calls: List[Dict[str, Any]] | None = None,
    ) -> None:
        msg: Dict[str, Any] = {"role": "assistant", "content": content}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        self._messages.append(msg)
        self._trim()

    def add_tool_message(self, tool_call_id: str, name: str, content: str) -> None:
        self._messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call_id,
                "name": name,
                "content": content,
            }
        )
        self._trim()

    def get_messages(self) -> List[Dict[str, Any]]:
        """Return messages formatted for OpenAI-compatible chat API."""
        return [{"role": "system", "content": self.system_prompt}] + deepcopy(
            self._messages
        )

    def get_history(self) -> List[Dict[str, Any]]:
        """Return conversation history excluding the system message."""
        return deepcopy(self._messages)

    def clear(self) -> None:
        """Clear all conversation turns while keeping the system prompt."""
        self._messages.clear()

    def __len__(self) -> int:
        return len(self._messages)

    def _trim(self) -> None:
        """Trim oldest messages while never starting the window with an orphan tool message."""
        if len(self._messages) <= self.max_messages:
            return

        # Keep at most max_messages, then advance past any leading tool or assistant-with-tool-calls
        # so the conversation window always starts cleanly on a user turn when possible.
        trimmed = self._messages[-self.max_messages :]
        first_user_idx = next(
            (idx for idx, msg in enumerate(trimmed) if msg.get("role") == "user"),
            None,
        )
        if first_user_idx is not None and first_user_idx > 0:
            trimmed = trimmed[first_user_idx:]
        else:
            # Never leave an orphan tool message at index 0
            while trimmed and trimmed[0].get("role") == "tool":
                trimmed.pop(0)
        self._messages = trimmed
