"""Qwen LLM client with exponential backoff retry and JSON/code extraction helpers."""

from __future__ import annotations

import json
import logging
import re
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

from .config import WorkflowConfig

logger = logging.getLogger(__name__)

RETRYABLE_ERRORS = (
    APIConnectionError,
    APITimeoutError,
    RateLimitError,
    InternalServerError,
)


@dataclass
class LLMTextResponse:
    """Normalized text completion response."""

    content: str
    model: str = ""
    usage: Dict[str, int] = field(default_factory=dict)


class WorkflowLLMProtocol(Protocol):
    """Protocol allowing real Qwen client and deterministic mock clients in tests."""

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
    ) -> LLMTextResponse:
        ...


class LLMInvocationError(RuntimeError):
    """Raised when an LLM request fails after retries."""


class QwenWorkflowLLM:
    """DashScope Qwen OpenAI-compatible LLM client adapted from Homework 1."""

    def __init__(
        self,
        config: WorkflowConfig,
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

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: Optional[float] = None,
    ) -> LLMTextResponse:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        attempts = max(1, self.config.llm_max_retries)
        last_error: Optional[Exception] = None

        for attempt in range(1, attempts + 1):
            try:
                completion = self._client.chat.completions.create(
                    model=self.config.model,
                    messages=messages,
                    temperature=self.config.temperature if temperature is None else temperature,
                )
                content = completion.choices[0].message.content or ""
                usage_obj = getattr(completion, "usage", None)
                usage = {}
                if usage_obj is not None:
                    usage = {
                        "prompt_tokens": int(getattr(usage_obj, "prompt_tokens", 0) or 0),
                        "completion_tokens": int(getattr(usage_obj, "completion_tokens", 0) or 0),
                        "total_tokens": int(getattr(usage_obj, "total_tokens", 0) or 0),
                    }
                return LLMTextResponse(
                    content=content,
                    model=getattr(completion, "model", self.config.model),
                    usage=usage,
                )
            except RETRYABLE_ERRORS as exc:
                last_error = exc
                logger.warning(
                    "Qwen API transient failure (attempt %d/%d): %s", attempt, attempts, exc
                )
                if attempt < attempts:
                    self._sleep(self.config.retry_base_delay * (2 ** (attempt - 1)))
            except APIError as exc:
                raise LLMInvocationError(f"Qwen API error: {exc}") from exc
            except Exception as exc:
                raise LLMInvocationError(f"Unexpected Qwen call error: {exc}") from exc

        raise LLMInvocationError(
            f"Qwen API failed after {attempts} attempts: {last_error}"
        ) from last_error


def extract_code_block(text: str, language: str = "python") -> str:
    """Extract the primary fenced code block for any language (selecting longest block)."""
    lang_map = {
        "python": r"(?:python|py)",
        "javascript": r"(?:javascript|js|node)",
        "java": r"(?:java)",
        "cpp": r"(?:cpp|c\+\+|cc|cxx)",
        "go": r"(?:go|golang)",
    }
    tag = lang_map.get(language.lower(), r"[a-zA-Z0-9_+-]*")
    fenced = re.findall(
        rf"```(?:{tag})?\s*\n(.*?)```",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not fenced:
        fenced = re.findall(r"```[a-zA-Z0-9_+-]*\s*\n(.*?)```", text, flags=re.DOTALL)
    if fenced:
        longest = max(fenced, key=lambda block: len(block.strip()))
        return longest.strip() + "\n"
    return text.strip() + "\n"


def extract_python_code(text: str) -> str:
    """Backward-compatible helper extracting the primary Python code block."""
    return extract_code_block(text, language="python")


def extract_json_object(text: str) -> Dict[str, Any]:
    """Robustly extract a JSON object from LLM text (handling ```json fences)."""
    cleaned = text.strip()
    fenced = re.findall(r"```(?:json)?\s*\n(.*?)```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    candidates = fenced + [cleaned]
    for candidate in candidates:
        candidate = candidate.strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            start = candidate.find("{")
            end = candidate.rfind("}")
            if start != -1 and end > start:
                try:
                    parsed = json.loads(candidate[start : end + 1])
                    if isinstance(parsed, dict):
                        return parsed
                except json.JSONDecodeError:
                    continue
    raise ValueError(f"Could not parse JSON object from LLM response: {text[:200]}")
