"""AgentExecutor subclass bridging A2A tasks to the Confluence indexer agent.

The SDK handles protocol plumbing such as Agent Card serving, JSON-RPC
routing, SSE streaming, and task lifecycle management. This handler parses
incoming A2A messages, builds a ``ConfluenceIndexerRequest``, runs the
Confluence Reader / Indexer agent, and returns results as A2A artifacts.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

from google.protobuf.json_format import MessageToDict, ParseDict
from google.protobuf.struct_pb2 import Value

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import (
    Message,
    Part,
    Role,
    Task,
    TaskState,
    TaskStatus,
)

from confluence_reader.main import ConfluenceIndexerAgent
from utils.confluence_models import ConfluenceIndexerRequest

logger = logging.getLogger(__name__)


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


def _get_bool(name: str, default: bool) -> bool:
    value = os.getenv(name, "").strip().lower()
    if not value:
        return default
    return value not in {"0", "false", "no", "off"}


def _default_request_values() -> dict[str, Any]:
    return {
        "repo_path": os.getenv("CONFLUENCE_INDEXER_REPO", os.getenv("REPO_PATH", "")),
        "seed_url": os.getenv("APP_CONFLUENCE_BASE_PAGE", os.getenv("APP_CONFLUENCE_PAGE", "")),
        "page_links": os.getenv("CONFLUENCE_INDEXER_PAGE_LINKS", ""),
        "env_file": os.getenv("CONFLUENCE_ENV_FILE", ".env"),
        "max_pages": _get_int("CONFLUENCE_INDEXER_MAX_PAGES", 0),
        "max_attachments_per_page": _get_int("CONFLUENCE_INDEXER_MAX_ATTACHMENTS_PER_PAGE", 25),
        "resume_existing": _get_bool("CONFLUENCE_INDEXER_RESUME_EXISTING", True),
    }


def _message_text(text: str) -> Message:
    return Message(role=Role.ROLE_AGENT, parts=[Part(text=text)])


def _data_part(data: dict[str, Any]) -> Part:
    value = ParseDict(data, Value())
    part = Part()
    part.data.CopyFrom(value)
    return part


def _payload_from_message(message: Message | None) -> dict[str, Any]:
    """Parse an A2A message into a Confluence indexer payload.

    Supports structured JSON data parts, text parts containing JSON objects, or
    plain text containing a single Confluence seed URL.
    """
    if message is None:
        raise ValueError("No A2A message was provided.")

    for part in message.parts:
        if part.HasField("data"):
            data = MessageToDict(part.data)
            if not isinstance(data, dict):
                raise ValueError("Structured input must be a JSON object.")
            return dict(data)

        if part.text:
            text = part.text.strip()
            if not text:
                continue
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                return {"seed_url": text}
            if not isinstance(parsed, dict):
                raise ValueError("Text JSON input must be an object.")
            return dict(parsed)

    raise ValueError(
        "No valid input found. Send JSON with at least 'repo_path', or send "
        "a Confluence seed URL with CONFLUENCE_INDEXER_REPO configured."
    )


def _request_from_message(message: Message) -> ConfluenceIndexerRequest:
    payload = _default_request_values()
    payload.update(_payload_from_message(message))
    return ConfluenceIndexerRequest.from_dict(payload)


class ConfluenceIndexerTaskHandler(AgentExecutor):
    """Bridges A2A tasks to the Confluence Reader / Indexer agent."""

    def __init__(self) -> None:
        super().__init__()
        self._agent = ConfluenceIndexerAgent()

    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        """Execute the Confluence indexing workflow for an A2A task."""
        task_id = context.task_id
        context_id = context.context_id

        try:
            if not task_id or not context_id:
                raise ValueError("A2A task_id and context_id are required.")

            updater = TaskUpdater(
                event_queue=event_queue,
                task_id=task_id,
                context_id=context_id,
            )
            initial_task = Task(
                id=task_id,
                context_id=context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_SUBMITTED),
            )
            if context.message:
                initial_task.history.append(context.message)
            await event_queue.enqueue_event(initial_task)

            await updater.start_work(
                _message_text("Preparing Confluence indexing request...")
            )

            request = _request_from_message(context.message)
            logger.info(
                "Confluence indexer task %s: repo_path=%s seed_url=%s page_links=%s max_pages=%s",
                task_id,
                request.repo_path,
                request.seed_url,
                bool(request.page_links),
                request.max_pages,
            )

            await updater.start_work(
                _message_text("Fetching Confluence pages and building repository...")
            )

            response = self._agent.run(request)
            await updater.add_artifact(
                name="confluence-indexer-result",
                parts=[
                    Part(text=response.summary),
                    _data_part(response.to_dict()),
                ],
            )

            message = _message_text(response.summary)
            if response.status == "success":
                await updater.complete(message)
            else:
                await updater.failed(message)

        except ValueError as exc:
            logger.warning("Confluence indexer task %s input error: %s", task_id, exc)
            if task_id and context_id:
                updater = TaskUpdater(event_queue, task_id, context_id)
                await updater.failed(_message_text(f"Input error: {exc}"))

        except Exception as exc:
            logger.exception("Confluence indexer task %s failed: %s", task_id, exc)
            if task_id and context_id:
                updater = TaskUpdater(event_queue, task_id, context_id)
                await updater.failed(
                    _message_text(f"Failed to index Confluence content: {exc}")
                )

    async def cancel(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        """Handle task cancellation."""
        task_id = context.task_id
        context_id = context.context_id
        logger.info("Confluence indexer task %s: cancellation requested", task_id)

        if task_id and context_id:
            updater = TaskUpdater(event_queue, task_id, context_id)
            await updater.cancel(_message_text("Confluence indexing task was cancelled."))
