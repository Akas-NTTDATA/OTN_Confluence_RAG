"""Azure OpenAI client helpers for multimodal answer generation."""

from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openai import AzureOpenAI

from utils.call_llm import record_llm_call

logger = logging.getLogger(__name__)

DEFAULT_AZURE_API_VERSION = "2024-12-01-preview"
DEFAULT_TEMPERATURE = 0
DEFAULT_MAX_TOKENS = 30000
ENV_FILE_NAME = ".env"


def _candidate_env_paths() -> list[Path]:
    candidates: list[Path] = []
    explicit = os.getenv("AZURE_OPENAI_ENV_FILE", "").strip()
    if explicit:
        candidates.append(Path(explicit))
    candidates.append(Path(__file__).with_name(ENV_FILE_NAME))
    return candidates


def load_dotenv_file(env_path: str | Path | None = None) -> None:
    candidates = [Path(env_path)] if env_path else _candidate_env_paths()
    for resolved_path in candidates:
        if not resolved_path.exists():
            continue
        for raw_line in resolved_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
        return


@dataclass(frozen=True)
class AzureOpenAIConfig:
    endpoint: str
    api_key: str
    api_version: str = DEFAULT_AZURE_API_VERSION
    model: str = "gpt-4.1"

    @classmethod
    def from_env(cls) -> "AzureOpenAIConfig":
        load_dotenv_file()
        endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
        api_key = os.getenv("AZURE_OPENAI_API_KEY")
        api_version = os.getenv("AZURE_OPENAI_API_VERSION", DEFAULT_AZURE_API_VERSION)
        model = os.getenv("AZURE_OPENAI_MODEL", "gpt-4.1")

        missing = [
            name
            for name, value in (
                ("AZURE_OPENAI_ENDPOINT", endpoint),
                ("AZURE_OPENAI_API_KEY", api_key),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                f"Missing Azure OpenAI configuration: {', '.join(missing)}"
            )

        return cls(
            endpoint=endpoint,
            api_key=api_key,
            api_version=api_version,
            model=model,
        )


def get_azure_openai_client(config: AzureOpenAIConfig | None = None) -> AzureOpenAI:
    resolved_config = config or AzureOpenAIConfig.from_env()
    return AzureOpenAI(
        azure_endpoint=resolved_config.endpoint,
        api_key=resolved_config.api_key,
        api_version=resolved_config.api_version,
    )


def call_azure_openai(
    messages: list[dict[str, Any]],
    *,
    config: AzureOpenAIConfig | None = None,
    model: str | None = None,
    temperature: int | float = DEFAULT_TEMPERATURE,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> str:
    resolved_config = config or AzureOpenAIConfig.from_env()
    client = get_azure_openai_client(resolved_config)

    logger.info("Sending Azure OpenAI request with %d messages", len(messages))
    call_record = {
        "call_id": uuid.uuid4().hex,
        "provider": "azure_openai",
        "endpoint": resolved_config.endpoint,
        "request": {
            "model": model or resolved_config.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "api_version": resolved_config.api_version,
        },
    }

    try:
        response = client.chat.completions.create(
            model=model or resolved_config.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        usage = response.usage
        content = response.choices[0].message.content or ""
        call_record["response"] = {
            "content": content,
            "usage": {
                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                "completion_tokens": getattr(usage, "completion_tokens", None),
                "total_tokens": getattr(usage, "total_tokens", None),
            },
        }
        record_llm_call(call_record)
        return content
    except Exception as exc:
        call_record["error"] = repr(exc)
        call_record["recorded_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        record_llm_call(call_record)
        raise
