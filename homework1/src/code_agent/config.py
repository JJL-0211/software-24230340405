"""Configuration loader for Code Agent."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv


def _find_project_root() -> Path:
    """Locate the homework1_code_agent project root."""
    return Path(__file__).resolve().parents[2]


SUPPORTED_MODELS = ["qwen-flash", "qwen-plus", "qwen-max"]


@dataclass
class AgentConfig:
    """Runtime configuration for CodeAgent and Qwen LLM client."""

    api_key: str
    base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    model: str = "qwen-flash"
    temperature: float = 0.2
    max_steps: int = 8
    memory_window: int = 20
    timeout_seconds: float = 60.0
    max_retries: int = 3
    retry_base_delay: float = 1.0
    workspace_root: Path = field(default_factory=_find_project_root)

    @classmethod
    def from_env(
        cls,
        env_file: Optional[Path | str] = None,
        workspace_root: Optional[Path | str] = None,
    ) -> "AgentConfig":
        """Load configuration from `.env` and environment variables."""
        root = Path(workspace_root).resolve() if workspace_root else _find_project_root()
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
            max_steps=int(os.getenv("AGENT_MAX_STEPS", "8")),
            memory_window=int(os.getenv("AGENT_MEMORY_WINDOW", "20")),
            timeout_seconds=float(os.getenv("AGENT_TIMEOUT_SECONDS", "60")),
            max_retries=int(os.getenv("AGENT_MAX_RETRIES", "3")),
            workspace_root=root,
        )
