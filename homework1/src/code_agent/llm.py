"""Qwen (通义千问) OpenAI-compatible LLM client with retry, error handling & real-time streaming."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol

from openai import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)

from .config import AgentConfig

logger = logging.getLogger(__name__)

RETRYABLE_EXCEPTIONS = (
    APIConnectionError,
    APITimeoutError,
    RateLimitError,
    InternalServerError,
)

TokenCallback = Callable[[str], None]


@dataclass
class ToolCallRequest:
    """Normalized representation of a tool call requested by the LLM."""

    id: str
    name: str
    raw_arguments: str
    arguments: Dict[str, Any] = field(default_factory=dict)
    parse_error: Optional[str] = None


@dataclass
class LLMResponse:
    """Normalized LLM chat completion response."""

    content: str
    tool_calls: List[ToolCallRequest] = field(default_factory=list)
    finish_reason: str = "stop"
    model: str = ""
    usage: Dict[str, int] = field(default_factory=dict)


class LLMClientProtocol(Protocol):
    """Protocol allowing both real Qwen client and mock clients in tests."""

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        ...


class LLMCallError(RuntimeError):
    """Raised when an LLM call fails after retries or due to a non-retryable error."""


def _parse_tool_arguments(raw_args: str) -> tuple[Dict[str, Any], Optional[str]]:
    """Parse JSON arguments returned by LLM, capturing malformed JSON gracefully."""
    if not raw_args or not raw_args.strip():
        return {}, None
    try:
        parsed = json.loads(raw_args)
        if not isinstance(parsed, dict):
            return {}, f"Tool arguments must be a JSON object, got {type(parsed).__name__}"
        return parsed, None
    except json.JSONDecodeError as exc:
        return {}, f"Invalid JSON tool arguments: {exc}"


class QwenLLMClient:
    """OpenAI-compatible client for Alibaba Cloud DashScope Qwen models (sync + streaming)."""

    def __init__(
        self,
        config: AgentConfig,
        sleep_fn: Callable[[float], None] = time.sleep,
        openai_client: Optional[OpenAI] = None,
    ) -> None:
        self.config = config
        self._sleep = sleep_fn
        self._client = openai_client or OpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.timeout_seconds,
            max_retries=0,
        )

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> LLMResponse:
        """Call Qwen chat completions with exponential backoff retry."""
        kwargs: Dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        last_error: Optional[Exception] = None
        attempts = max(1, self.config.max_retries)

        for attempt in range(1, attempts + 1):
            try:
                completion = self._client.chat.completions.create(**kwargs)
                return self._normalize_response(completion)
            except RETRYABLE_EXCEPTIONS as exc:
                last_error = exc
                logger.warning(
                    "Qwen API transient error (attempt %d/%d): %s",
                    attempt,
                    attempts,
                    exc,
                )
                if attempt < attempts:
                    delay = self.config.retry_base_delay * (2 ** (attempt - 1))
                    self._sleep(delay)
            except APIError as exc:
                raise LLMCallError(f"Qwen API error: {exc}") from exc
            except Exception as exc:  # pragma: no cover
                raise LLMCallError(f"Unexpected error calling Qwen API: {exc}") from exc

        raise LLMCallError(
            f"Qwen API failed after {attempts} attempts: {last_error}"
        ) from last_error

    def chat_stream(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        on_token: Optional[TokenCallback] = None,
    ) -> LLMResponse:
        """Stream tokens in real time while reassembling any function-calling tool requests."""
        kwargs: Dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        last_error: Optional[Exception] = None
        attempts = max(1, self.config.max_retries)

        for attempt in range(1, attempts + 1):
            try:
                stream = self._client.chat.completions.create(**kwargs)
                content_parts: List[str] = []
                tc_map: Dict[int, Dict[str, str]] = {}
                finish_reason = "stop"
                model_name = self.config.model
                usage: Dict[str, int] = {}

                for chunk in stream:
                    if getattr(chunk, "model", None):
                        model_name = chunk.model
                    usage_obj = getattr(chunk, "usage", None)
                    if usage_obj is not None:
                        usage = {
                            "prompt_tokens": int(getattr(usage_obj, "prompt_tokens", 0) or 0),
                            "completion_tokens": int(getattr(usage_obj, "completion_tokens", 0) or 0),
                            "total_tokens": int(getattr(usage_obj, "total_tokens", 0) or 0),
                        }
                    choices = getattr(chunk, "choices", None) or []
                    if not choices:
                        continue
                    choice = choices[0]
                    if choice.finish_reason:
                        finish_reason = choice.finish_reason
                    delta = choice.delta
                    if delta is None:
                        continue

                    delta_text = getattr(delta, "content", None)
                    if delta_text:
                        content_parts.append(delta_text)
                        if on_token:
                            on_token(delta_text)

                    delta_tcs = getattr(delta, "tool_calls", None) or []
                    for dtc in delta_tcs:
                        idx = int(getattr(dtc, "index", 0) or 0)
                        entry = tc_map.setdefault(
                            idx,
                            {"id": "", "name": "", "arguments": ""},
                        )
                        if getattr(dtc, "id", None):
                            entry["id"] = dtc.id
                        fn = getattr(dtc, "function", None)
                        if fn is not None:
                            if getattr(fn, "name", None):
                                entry["name"] += fn.name
                            if getattr(fn, "arguments", None):
                                entry["arguments"] += fn.arguments

                tool_calls: List[ToolCallRequest] = []
                for idx in sorted(tc_map.keys()):
                    entry = tc_map[idx]
                    raw_args = entry["arguments"] or "{}"
                    parsed_args, parse_error = _parse_tool_arguments(raw_args)
                    tool_calls.append(
                        ToolCallRequest(
                            id=entry["id"] or f"call_{idx}",
                            name=entry["name"],
                            raw_arguments=raw_args,
                            arguments=parsed_args,
                            parse_error=parse_error,
                        )
                    )

                return LLMResponse(
                    content="".join(content_parts),
                    tool_calls=tool_calls,
                    finish_reason=finish_reason,
                    model=model_name,
                    usage=usage,
                )
            except RETRYABLE_EXCEPTIONS as exc:
                last_error = exc
                logger.warning(
                    "Qwen streaming transient error (attempt %d/%d): %s",
                    attempt,
                    attempts,
                    exc,
                )
                if attempt < attempts:
                    self._sleep(self.config.retry_base_delay * (2 ** (attempt - 1)))
            except APIError as exc:
                raise LLMCallError(f"Qwen API error: {exc}") from exc
            except Exception as exc:  # pragma: no cover
                raise LLMCallError(f"Unexpected error calling Qwen streaming API: {exc}") from exc

        raise LLMCallError(
            f"Qwen streaming API failed after {attempts} attempts: {last_error}"
        ) from last_error

    @staticmethod
    def _normalize_response(completion: Any) -> LLMResponse:
        choice = completion.choices[0]
        message = choice.message
        content = message.content or ""

        tool_calls: List[ToolCallRequest] = []
        raw_tool_calls = getattr(message, "tool_calls", None) or []
        for tc in raw_tool_calls:
            raw_args = tc.function.arguments or "{}"
            parsed_args, parse_error = _parse_tool_arguments(raw_args)
            tool_calls.append(
                ToolCallRequest(
                    id=tc.id,
                    name=tc.function.name,
                    raw_arguments=raw_args,
                    arguments=parsed_args,
                    parse_error=parse_error,
                )
            )

        usage_obj = getattr(completion, "usage", None)
        usage: Dict[str, int] = {}
        if usage_obj is not None:
            usage = {
                "prompt_tokens": int(getattr(usage_obj, "prompt_tokens", 0) or 0),
                "completion_tokens": int(getattr(usage_obj, "completion_tokens", 0) or 0),
                "total_tokens": int(getattr(usage_obj, "total_tokens", 0) or 0),
            }

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            finish_reason=choice.finish_reason or "stop",
            model=getattr(completion, "model", ""),
            usage=usage,
        )
