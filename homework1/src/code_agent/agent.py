"""Core CodeAgent implementing sync & real-time streaming ReAct/Function-Calling loop."""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterator, List, Optional

from .config import AgentConfig
from .llm import LLMCallError, LLMClientProtocol, LLMResponse, QwenLLMClient
from .memory import ConversationMemory
from .prompts import CODE_REVIEW_SYSTEM_PROMPT
from .tools import ToolRegistry, create_default_registry

logger = logging.getLogger(__name__)


@dataclass
class ToolCallRecord:
    """Trace entry for a single tool invocation."""

    tool_name: str
    arguments: Dict[str, Any]
    success: bool
    output: str
    error: Optional[str] = None
    duration_ms: int = 0


@dataclass
class AgentStep:
    """Trace entry for one reasoning/action iteration of the Agent loop."""

    step_index: int
    thought: str
    tool_calls: List[ToolCallRecord] = field(default_factory=list)
    usage: Dict[str, int] = field(default_factory=dict)


@dataclass
class AgentResult:
    """Structured output returned by CodeAgent.run()."""

    answer: str
    steps: List[AgentStep] = field(default_factory=list)
    total_tokens: int = 0
    duration_ms: int = 0
    reached_max_steps: bool = False
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "answer": self.answer,
            "total_tokens": self.total_tokens,
            "duration_ms": self.duration_ms,
            "reached_max_steps": self.reached_max_steps,
            "error": self.error,
            "steps": [
                {
                    "step_index": step.step_index,
                    "thought": step.thought,
                    "usage": step.usage,
                    "tool_calls": [
                        {
                            "tool_name": tc.tool_name,
                            "arguments": tc.arguments,
                            "success": tc.success,
                            "output": tc.output,
                            "error": tc.error,
                            "duration_ms": tc.duration_ms,
                        }
                        for tc in step.tool_calls
                    ],
                }
                for step in self.steps
            ],
        }


StepCallback = Callable[[AgentStep], None]


class CodeAgent:
    """ReAct / Function-Calling Code Assistant Agent backed by Qwen (sync + SSE streaming)."""

    def __init__(
        self,
        config: AgentConfig,
        llm_client: Optional[LLMClientProtocol] = None,
        tool_registry: Optional[ToolRegistry] = None,
        memory: Optional[ConversationMemory] = None,
        system_prompt: str = CODE_REVIEW_SYSTEM_PROMPT,
    ) -> None:
        self.config = config
        self.llm: LLMClientProtocol = llm_client or QwenLLMClient(config)
        self.tools: ToolRegistry = tool_registry or create_default_registry(
            config.workspace_root
        )
        self.memory: ConversationMemory = memory or ConversationMemory(
            system_prompt=system_prompt,
            max_messages=config.memory_window,
        )

    def reset_memory(self) -> None:
        """Clear multi-turn conversation memory."""
        self.memory.clear()

    def set_model(self, model: str) -> None:
        """Switch active Qwen model dynamically (e.g. qwen-flash / qwen-plus / qwen-max)."""
        self.config.model = model

    def set_workspace(self, workspace_root: Any) -> None:
        """Switch workspace directory and refresh sandboxed tools."""
        from pathlib import Path

        root = Path(workspace_root).resolve()
        if not root.exists() or not root.is_dir():
            raise ValueError(f"Workspace directory does not exist: {root}")
        self.config.workspace_root = root
        self.tools = create_default_registry(root)

    def run(
        self,
        user_input: str,
        on_step: Optional[StepCallback] = None,
    ) -> AgentResult:
        """Execute the Agent loop synchronously."""
        final_result: Optional[AgentResult] = None
        for event in self.run_stream(user_input):
            if event["type"] == "step_done" and on_step:
                on_step(event["step"])
            elif event["type"] == "done":
                final_result = event["result"]
        return final_result or AgentResult(answer="", error="Agent produced no result")

    def run_stream(self, user_input: str) -> Iterator[Dict[str, Any]]:
        """Execute the Agent loop and yield real-time streaming events for SSE / OpenAI API.

        Yielded event types:
          - `thinking`: {"type": "thinking", "step": int}
          - `token`: {"type": "token", "text": str, "step": int}
          - `tool_start`: {"type": "tool_start", "step": int, "tool_name": str, "arguments": dict}
          - `tool_end`: {"type": "tool_end", "step": int, "record": dict}
          - `step_done`: {"type": "step_done", "step": AgentStep}
          - `done`: {"type": "done", "result": AgentResult}
        """
        if not user_input or not user_input.strip():
            res = AgentResult(answer="请输入有效的代码问题或文件路径。", error="Empty user input")
            yield {"type": "done", "result": res}
            return

        start_time = time.perf_counter()
        self.memory.add_user_message(user_input.strip())

        steps: List[AgentStep] = []
        total_tokens = 0
        tool_schemas = self.tools.to_openai_tools()

        for step_idx in range(1, self.config.max_steps + 1):
            yield {"type": "thinking", "step": step_idx, "model": self.config.model}

            try:
                response, streamed_tokens = yield from self._call_llm_streaming(
                    messages=self.memory.get_messages(),
                    tools=tool_schemas if tool_schemas else None,
                    step_idx=step_idx,
                )
            except LLMCallError as exc:
                duration_ms = int((time.perf_counter() - start_time) * 1000)
                error_msg = f"模型调用失败：{exc}"
                logger.error(error_msg)
                res = AgentResult(
                    answer=error_msg,
                    steps=steps,
                    total_tokens=total_tokens,
                    duration_ms=duration_ms,
                    error=str(exc),
                )
                yield {"type": "done", "result": res}
                return

            total_tokens += response.usage.get("total_tokens", 0)
            step = AgentStep(
                step_index=step_idx,
                thought=response.content,
                usage=response.usage,
            )

            # Final answer without tool calls
            if not response.tool_calls:
                if not streamed_tokens and response.content:
                    yield {"type": "token", "text": response.content, "step": step_idx}
                self.memory.add_assistant_message(response.content)
                steps.append(step)
                yield {"type": "step_done", "step": step}
                duration_ms = int((time.perf_counter() - start_time) * 1000)
                res = AgentResult(
                    answer=response.content,
                    steps=steps,
                    total_tokens=total_tokens,
                    duration_ms=duration_ms,
                )
                yield {"type": "done", "result": res}
                return

            # Tool calling step: ALWAYS serialize valid JSON for `function.arguments`
            # so DashScope/OpenAI API never rejects subsequent turns with invalid_parameter_error.
            serialized_calls = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": (
                            json.dumps(tc.arguments, ensure_ascii=False)
                            if not tc.parse_error
                            else json.dumps(
                                {"_invalid_json_error": tc.parse_error},
                                ensure_ascii=False,
                            )
                        ),
                    },
                }
                for tc in response.tool_calls
            ]
            self.memory.add_assistant_message(
                content=response.content,
                tool_calls=serialized_calls,
            )

            for tc in response.tool_calls:
                yield {
                    "type": "tool_start",
                    "step": step_idx,
                    "tool_name": tc.name,
                    "arguments": tc.arguments,
                }
                tc_start = time.perf_counter()
                if tc.parse_error:
                    tool_output = f'{{"success": false, "error": "{tc.parse_error}"}}'
                    record = ToolCallRecord(
                        tool_name=tc.name,
                        arguments={},
                        success=False,
                        output="",
                        error=tc.parse_error,
                        duration_ms=int((time.perf_counter() - tc_start) * 1000),
                    )
                else:
                    exec_result = self.tools.execute(tc.name, tc.arguments)
                    tool_output = exec_result.to_message_content()
                    record = ToolCallRecord(
                        tool_name=tc.name,
                        arguments=tc.arguments,
                        success=exec_result.success,
                        output=exec_result.output,
                        error=exec_result.error,
                        duration_ms=int((time.perf_counter() - tc_start) * 1000),
                    )

                step.tool_calls.append(record)
                self.memory.add_tool_message(
                    tool_call_id=tc.id,
                    name=tc.name,
                    content=tool_output,
                )
                yield {
                    "type": "tool_end",
                    "step": step_idx,
                    "record": {
                        "tool_name": record.tool_name,
                        "arguments": record.arguments,
                        "success": record.success,
                        "output": record.output[:1500],
                        "error": record.error,
                        "duration_ms": record.duration_ms,
                    },
                }

            steps.append(step)
            yield {"type": "step_done", "step": step}

        # Max-step safeguard: force one final summarization call without tools
        try:
            self.memory.add_user_message(
                "已达到最大工具调用轮数，请根据目前已收集到的信息直接给出完整的最终分析结论。"
            )
            final_response, streamed = yield from self._call_llm_streaming(
                messages=self.memory.get_messages(),
                tools=None,
                step_idx=self.config.max_steps + 1,
            )
            total_tokens += final_response.usage.get("total_tokens", 0)
            if not streamed and final_response.content:
                yield {"type": "token", "text": final_response.content, "step": self.config.max_steps + 1}
            self.memory.add_assistant_message(final_response.content)
            answer = final_response.content
        except LLMCallError as exc:
            answer = f"已达到最大推理步数 ({self.config.max_steps})，且最终总结失败：{exc}"

        duration_ms = int((time.perf_counter() - start_time) * 1000)
        res = AgentResult(
            answer=answer,
            steps=steps,
            total_tokens=total_tokens,
            duration_ms=duration_ms,
            reached_max_steps=True,
        )
        yield {"type": "done", "result": res}

    def _call_llm_streaming(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        step_idx: int,
    ) -> Iterator[Dict[str, Any]]:
        """Invoke streaming LLM if supported, forwarding token deltas live via queue."""
        if not hasattr(self.llm, "chat_stream"):
            resp = self.llm.chat(messages=messages, tools=tools)
            return resp, False

        token_queue: "queue.Queue[Any]" = queue.Queue()
        holder: Dict[str, Any] = {}

        def _worker() -> None:
            try:
                holder["response"] = self.llm.chat_stream(  # type: ignore[attr-defined]
                    messages=messages,
                    tools=tools,
                    on_token=lambda tok: token_queue.put(("token", tok)),
                )
            except Exception as exc:
                holder["error"] = exc
            finally:
                token_queue.put(("end", None))

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        streamed_any = False
        while True:
            kind, payload = token_queue.get()
            if kind == "token":
                streamed_any = True
                yield {"type": "token", "text": payload, "step": step_idx}
            else:
                break

        thread.join()
        if "error" in holder:
            raise holder["error"]
        return holder["response"], streamed_any
