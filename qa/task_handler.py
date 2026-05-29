"""AgentExecutor subclass bridging A2A tasks to the PocketFlow Q&A flow.

This is the ONLY custom code needed for A2A integration -- the SDK handles
all protocol plumbing (Agent Card serving, JSON-RPC routing, SSE streaming,
task lifecycle management).

The handler parses incoming A2A messages, builds the PocketFlow shared state,
runs the Q&A flow, and returns the answer as A2A artifacts.  It also supports
multi-turn conversation by maintaining conversation history across messages
within the same A2A context session.
"""

from __future__ import annotations

import logging
import os

from google.protobuf.json_format import MessageToDict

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

from qa.flow import create_qa_flow
from utils.call_llm import clear_llm_recording, configure_llm_recording

logger = logging.getLogger(__name__)

# Default base path for knowledge repositories, configurable via env var.
DEFAULT_REPO_BASE = os.getenv("REPO_PATH", "/data/repos")


def _message_text(text: str) -> Message:
    return Message(role=Role.ROLE_AGENT, parts=[Part(text=text)])


def _extract_question_and_repo(message: Message | None) -> tuple[str, str | None, str | None]:
    """Parse an A2A message to extract the user question and optional repo name.

    Supports both plain text and structured JSON input.

    Parameters
    ----------
    message:
        The incoming A2A message containing the user's question.

    Returns
    -------
    tuple[str, str | None]
        A tuple of (question_text, repo_name_or_None, repo_path_or_None).

    Raises
    ------
    ValueError
        If no question could be extracted from the message.
    """
    if message is None:
        raise ValueError("No A2A message was provided.")

    for part in message.parts:
        if part.text:
            # Plain text input -- the entire text is the question.
            return part.text.strip(), None, None

        if part.HasField("data"):
            data = MessageToDict(part.data)

            question = data.get("question", "").strip()
            if not question:
                raise ValueError(
                    "'question' is required in structured input."
                )
            repo_name = data.get("repo_name")
            repo_path = data.get("repo_path")
            return question, repo_name, repo_path

    raise ValueError(
        "No valid input found. Send a text message with your question or "
        "a JSON data part with a 'question' field."
    )


class QATaskHandler(AgentExecutor):
    """Bridges A2A tasks to the PocketFlow Q&A flow.

    For each incoming task the handler:
    1. Parses the A2A message to extract the question and optional repo_name.
    2. Builds or updates the shared state dict for the Q&A flow.
    3. Runs ``create_qa_flow().run(shared)``.
    4. Returns the answer as an A2A artifact.
    5. Maintains conversation_history across messages in the same context session.

    Attributes
    ----------
    _context_conversations : dict[str, dict]
        Maps context IDs to their shared state dicts, enabling multi-turn
        conversation across separate A2A tasks in the same session.
    """

    def __init__(self) -> None:
        super().__init__()
        # Maintain per-context conversation state for multi-turn support.
        self._context_conversations: dict[str, dict] = {}

    def _get_or_create_shared(
        self, context_id: str, repo_path: str
    ) -> dict:
        """Get existing shared state for a context or create a new one.

        Parameters
        ----------
        context_id:
            The A2A context identifier.
        repo_path:
            Filesystem path to the knowledge repository.

        Returns
        -------
        dict
            The shared state dictionary, either existing (for follow-up
            questions) or freshly created.
        """
        if context_id in self._context_conversations:
            shared = self._context_conversations[context_id]
            # Update repo_path in case it changed.
            shared["repo_path"] = repo_path
            return shared

        shared = {
            "repo_path": repo_path,
            "qa_trace_session_id": f"context-{context_id}",
            "qa_run_counter": 0,
            "qa_max_content_files": 10,
            "qa_max_pages": 8,
            "index": {},
            "selected_sections": [],
            "loaded_content": {},
            "user_question": "",
            "conversation_history": [],
            "final_answer": "",
            "source_references": [],
        }
        self._context_conversations[context_id] = shared
        return shared

    def _reset_per_run_state(self, shared: dict) -> None:
        """Reset transient per-question fields while preserving conversation history.

        Parameters
        ----------
        shared:
            The shared-state dictionary to reset in place.
        """
        shared["index"] = {}
        shared["selected_sections"] = []
        shared["loaded_content"] = {}
        shared["final_answer"] = ""
        shared["source_references"] = []

    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        """Execute the Q&A flow for an A2A task.

        Parameters
        ----------
        context:
            The request context containing the current task and message.
        event_queue:
            Queue for emitting SSE status update events back to the client.
        """
        task_id = context.task_id
        context_id = context.context_id
        message = context.message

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
            if message:
                initial_task.history.append(message)
            await event_queue.enqueue_event(initial_task)

            # -- Status: working -----------------------------------------------
            await updater.start_work(_message_text("Processing your question..."))

            # -- Parse input ---------------------------------------------------
            question, repo_name, requested_repo_path = _extract_question_and_repo(message)

            # Determine the repository path.
            if requested_repo_path:
                repo_path = requested_repo_path
            elif repo_name:
                repo_path = os.path.join(DEFAULT_REPO_BASE, repo_name)
            else:
                # Default: use the first available repository or the base path.
                repo_path = DEFAULT_REPO_BASE

            logger.info(
                "Q&A task %s in context %s: question=%r, repo_path=%s",
                task_id, context_id, question, repo_path,
            )

            # -- Build / retrieve shared state ---------------------------------
            shared = self._get_or_create_shared(context_id, repo_path)
            self._reset_per_run_state(shared)
            shared["user_question"] = question
            shared["qa_run_counter"] = int(shared.get("qa_run_counter", 0)) + 1
            run_id = f"run-{shared['qa_run_counter']:04d}"

            # -- Send working status -------------------------------------------
            await updater.start_work(
                _message_text("Reading knowledge repository and generating answer...")
            )

            # -- Run the Q&A flow ----------------------------------------------
            configure_llm_recording(
                repo_path=repo_path,
                session_id=shared["qa_trace_session_id"],
                run_id=run_id,
            )
            try:
                flow = create_qa_flow()
                flow.run(shared)
            finally:
                clear_llm_recording()

            # -- Extract results -----------------------------------------------
            answer = shared.get("final_answer", "")
            source_refs = shared.get("source_references", [])

            if not answer:
                answer = "I was unable to generate an answer for your question."

            # Preserve conversation history for multi-turn support.
            shared["conversation_history"].append({
                "role": "user",
                "content": question,
            })
            shared["conversation_history"].append({
                "role": "assistant",
                "content": answer,
            })

            # -- Build result artifact -----------------------------------------
            await updater.add_artifact(
                name="answer",
                parts=[Part(text=answer)],
            )

            # -- Status: completed ---------------------------------------------
            await updater.complete(_message_text(answer))

        except ValueError as exc:
            logger.warning("Q&A task %s input error: %s", task_id, exc)
            if task_id and context_id:
                updater = TaskUpdater(event_queue, task_id, context_id)
                await updater.failed(_message_text(f"Input error: {exc}"))

        except Exception as exc:
            logger.exception("Q&A task %s failed: %s", task_id, exc)
            if task_id and context_id:
                updater = TaskUpdater(event_queue, task_id, context_id)
                await updater.failed(_message_text(f"Failed to answer question: {exc}"))

    async def cancel(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        """Handle task cancellation.

        Parameters
        ----------
        context:
            The request context for the task being cancelled.
        event_queue:
            Queue for emitting the cancellation status event.
        """
        task_id = context.task_id
        context_id = context.context_id
        logger.info("Q&A task %s in context %s: cancellation requested", task_id, context_id)

        # Clean up conversation state for this context.
        if context_id:
            self._context_conversations.pop(context_id, None)

        if task_id and context_id:
            updater = TaskUpdater(event_queue, task_id, context_id)
            await updater.cancel(_message_text("Q&A task was cancelled."))
