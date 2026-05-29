"""LLM helpers used by the QA flow.

The public ``call_llm`` function is kept as a stable compatibility entry point,
but all LLM requests are sent to Azure OpenAI.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logger = logging.getLogger(__name__)

def _parse_env_file(path: str | Path) -> dict[str, str]:
    values: dict[str, str] = {}
    env_path = Path(path)
    if not env_path.is_file():
        return values

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key.strip()] = value
    return values


def load_llm_env(env_path: str | Path | None = None) -> None:
    """Load Azure OpenAI configuration from an env file without overwriting env vars."""
    selected_path = env_path or os.getenv("AZURE_OPENAI_ENV_FILE") or ".env"
    os.environ.setdefault("AZURE_OPENAI_ENV_FILE", str(selected_path))

    for key, value in _parse_env_file(selected_path).items():
        os.environ.setdefault(key, value)


def load_ai_factory_env(env_path: str | Path | None = None) -> None:
    """Backward-compatible alias for loading the QA LLM env file."""
    load_llm_env(env_path)


_LLM_RECORDING_CONTEXT: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "llm_recording_context",
    default=None,
)


def configure_llm_recording(
    *,
    repo_path: str,
    session_id: str,
    run_id: str,
) -> None:
    """Enable per-call LLM payload recording for the current execution context."""
    repo_root = Path(repo_path)
    recording_dir = repo_root / "qa_llm_calls" / session_id / run_id
    recording_dir.mkdir(parents=True, exist_ok=True)
    _LLM_RECORDING_CONTEXT.set(
        {
            "repo_path": str(repo_root),
            "session_id": session_id,
            "run_id": run_id,
            "recording_dir": str(recording_dir),
            "call_index": 0,
        }
    )


def clear_llm_recording() -> None:
    """Disable LLM payload recording for the current execution context."""
    _LLM_RECORDING_CONTEXT.set(None)


def _record_llm_call(record: dict) -> None:
    context = _LLM_RECORDING_CONTEXT.get()
    if not context:
        return

    context["call_index"] += 1
    call_index = context["call_index"]
    record["call_index"] = call_index
    record["session_id"] = context["session_id"]
    record["run_id"] = context["run_id"]
    record["recorded_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    output_path = Path(context["recording_dir"]) / f"call-{call_index:03d}.json"
    output_path.write_text(
        json.dumps(record, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def record_llm_call(record: dict) -> None:
    """Persist a provider-specific LLM call record when recording is enabled."""
    _record_llm_call(record)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def call_llm(
    prompt: str | list[dict],
    system_prompt: str = "You are a helpful assistant.",
    max_tokens: int = 4096,
    temperature: float = 0.7,
) -> str:
    """Send a prompt to Azure OpenAI and return the generated text.

    Parameters
    ----------
    prompt:
        The user message to send to the model. Can be a plain text string
        or a structured content-parts array for multimodal requests.
    system_prompt:
        A system-level instruction prepended to the conversation.
    max_tokens:
        Maximum number of tokens the model may generate.
    temperature:
        Sampling temperature (0.0 = deterministic, higher = more creative).

    Returns
    -------
    str
        The text content of the model's response.

    Raises
    ------
    RuntimeError
        If the Azure OpenAI request fails.
    """
    load_llm_env()

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": prompt},
    ]

    from utils.azure_openai_client import call_azure_openai

    logger.info("Sending QA LLM request to Azure OpenAI")
    text = call_azure_openai(
        messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    logger.debug("LLM response length: %d characters.", len(text))
    return text


# ---------------------------------------------------------------------------
# Quick smoke-test when run directly
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG, format="%(levelname)s  %(name)s  %(message)s")
    test_prompt = "Hello, how are you?"
    print("Making call...")
    response = call_llm(test_prompt)
    print(f"Response: {response}")
