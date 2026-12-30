"""Configuration management for Homework 2 Multi-Agent Workflow MVP."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


def _find_project_root() -> Path:
    return Path(__file__).resolve().parents[2]


SUPPORTED_MODELS = ["qwen-flash", "qwen-plus", "qwen-max"]


@dataclass
class WorkflowConfig:
    """Runtime settings for WorkflowEngine and Qwen LLM agents."""

    api_key: str
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    model: str = "qwen-flash"
    temperature: float = 0.2
    timeout_seconds: float = 60.0
    llm_max_retries: int = 3
    retry_base_delay: float = 1.0
    max_review_rounds: int = 2
    node_retries: int = 2
    runs_dir: Path = field(default_factory=lambda: _find_project_root() / "runs")

    @classmethod
    def from_env(cls, env_file: Optional[Path | str] = None) -> "WorkflowConfig":
        root = _find_project_root()
        candidate_env = Path(env_file) if env_file else root / ".env"
        if candidate_env.exists():
            load_dotenv(candidate_env, override=True)
        else:
            load_dotenv(override=False)

        api_key = (
            os.getenv("DASHSCOPE_API_KEY")
            or os.getenv("QWEN_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip()

        if not api_key:
            raise ValueError(
                "Missing API key. Please set DASHSCOPE_API_KEY in your .env file or environment."
            )

        return cls(
            api_key=api_key,
            base_url=os.getenv(
                "DASHSCOPE_BASE_URL",
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            ).strip(),
            model=os.getenv("QWEN_MODEL", "qwen-flash").strip(),
            temperature=float(os.getenv("QWEN_TEMPERATURE", "0.2")),
            timeout_seconds=float(os.getenv("WORKFLOW_TIMEOUT_SECONDS", "60")),
            llm_max_retries=int(os.getenv("LLM_MAX_RETRIES", "3")),
            max_review_rounds=int(os.getenv("WORKFLOW_MAX_REVIEW_ROUNDS", "2")),
            node_retries=int(os.getenv("WORKFLOW_NODE_RETRIES", "2")),
            runs_dir=root / "runs",
        )
