from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from google.protobuf.json_format import ParseDict
from google.protobuf.struct_pb2 import Value

from a2a.types import Message, Part, Role, Task

from qa.a2a_server import create_app
from qa.agent_card import build_qa_agent_card
from qa.task_handler import QATaskHandler, _extract_question_and_repo


def _data_part(data: dict) -> Part:
    value = ParseDict(data, Value())
    part = Part()
    part.data.CopyFrom(value)
    return part


class QAA2ATests(unittest.TestCase):
    def test_agent_card_uses_installed_sdk_shape(self) -> None:
        card = build_qa_agent_card(port=8124)

        self.assertEqual(card.name, "Website Q&A Agent")
        self.assertEqual(card.supported_interfaces[0].url, "http://qa-a2a:8124")
        self.assertEqual(card.skills[0].id, "answer-question")

    def test_create_app_wires_agent_card_and_handler(self) -> None:
        app = create_app(port=8124)

        self.assertEqual(app.agent_card.name, "Website Q&A Agent")
        self.assertEqual(app.agent_card.supported_interfaces[0].url, "http://qa-a2a:8124")

    def test_extract_question_from_structured_message(self) -> None:
        message = Message(
            role=Role.ROLE_USER,
            parts=[_data_part({"question": "What is this?", "repo_name": "repo-one"})],
        )

        question, repo_name, repo_path = _extract_question_and_repo(message)

        self.assertEqual(question, "What is this?")
        self.assertEqual(repo_name, "repo-one")
        self.assertIsNone(repo_path)

    def test_task_handler_enqueues_initial_task_before_status_events(self) -> None:
        message = Message(
            role=Role.ROLE_USER,
            parts=[_data_part({"question": "What is this?"})],
        )
        context = SimpleNamespace(
            task_id="task-1",
            context_id="context-1",
            message=message,
        )
        queue = SimpleNamespace(events=[])

        async def enqueue_event(event):
            queue.events.append(event)

        queue.enqueue_event = enqueue_event
        handler = QATaskHandler()

        class FakeFlow:
            def run(self, shared: dict) -> None:
                shared["final_answer"] = "It is a test answer."
                shared["source_references"] = []

        with patch("qa.task_handler.create_qa_flow", return_value=FakeFlow()):
            with patch("qa.task_handler.configure_llm_recording"):
                with patch("qa.task_handler.clear_llm_recording"):
                    asyncio.run(handler.execute(context, queue))

        self.assertIsInstance(queue.events[0], Task)

    def test_task_handler_reuses_conversation_for_same_context(self) -> None:
        handler = QATaskHandler()

        class FakeFlow:
            def run(self, shared: dict) -> None:
                shared["final_answer"] = (
                    f"Answer {shared['qa_run_counter']} with "
                    f"{len(shared['conversation_history'])} previous turns."
                )
                shared["source_references"] = []

        async def run_task(task_id: str, question: str) -> None:
            message = Message(
                role=Role.ROLE_USER,
                parts=[_data_part({"question": question, "repo_path": "data/repo"})],
            )
            context = SimpleNamespace(
                task_id=task_id,
                context_id="context-1",
                message=message,
            )
            queue = SimpleNamespace(events=[])

            async def enqueue_event(event):
                queue.events.append(event)

            queue.enqueue_event = enqueue_event
            await handler.execute(context, queue)

        with patch("qa.task_handler.create_qa_flow", return_value=FakeFlow()):
            with patch("qa.task_handler.configure_llm_recording"):
                with patch("qa.task_handler.clear_llm_recording"):
                    asyncio.run(run_task("task-1", "First question?"))
                    asyncio.run(run_task("task-2", "Follow-up question?"))

        self.assertEqual(len(handler._context_conversations), 1)
        shared = handler._context_conversations["context-1"]
        self.assertEqual(shared["qa_run_counter"], 2)
        self.assertEqual(
            shared["conversation_history"],
            [
                {"role": "user", "content": "First question?"},
                {
                    "role": "assistant",
                    "content": "Answer 1 with 0 previous turns.",
                },
                {"role": "user", "content": "Follow-up question?"},
                {
                    "role": "assistant",
                    "content": "Answer 2 with 2 previous turns.",
                },
            ],
        )


if __name__ == "__main__":
    unittest.main()
