from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from google.protobuf.json_format import ParseDict
from google.protobuf.struct_pb2 import Value

from a2a.types import Message, Part, Role, Task

from confluence_reader.a2a_server import create_app
from confluence_reader.agent_card import build_confluence_indexer_agent_card
from utils.confluence_models import ConfluenceIndexerResponse
from confluence_reader.task_handler import ConfluenceIndexerTaskHandler, _request_from_message


def _data_part(data: dict) -> Part:
    value = ParseDict(data, Value())
    part = Part()
    part.data.CopyFrom(value)
    return part


class ConfluenceIndexerA2ATests(unittest.TestCase):
    def test_agent_card_describes_confluence_indexing_skill(self) -> None:
        card = build_confluence_indexer_agent_card(port=8123)

        self.assertEqual(card.name, "Confluence Reader / Indexer Agent")
        self.assertEqual(card.supported_interfaces[0].url, "http://confluence-indexer-a2a:8123")
        self.assertEqual(card.skills[0].id, "index-confluence-content")
        self.assertIn("application/json", card.default_input_modes)

    def test_create_app_wires_agent_card_and_handler(self) -> None:
        app = create_app(port=8123)

        self.assertEqual(app.agent_card.name, "Confluence Reader / Indexer Agent")
        self.assertEqual(app.agent_card.supported_interfaces[0].url, "http://confluence-indexer-a2a:8123")

    def test_request_from_structured_message(self) -> None:
        message = Message(
            role=Role.ROLE_USER,
            parts=[
                _data_part(
                    {
                        "repo_path": "data/repo",
                        "page_links": "https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page",
                        "max_pages": 2,
                    }
                )
            ],
        )

        request = _request_from_message(message)

        self.assertEqual(request.repo_path, "data/repo")
        self.assertEqual(request.max_pages, 2)
        self.assertEqual(
            request.page_links,
            "https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page",
        )

    def test_request_from_plain_text_seed_url(self) -> None:
        message = Message(
            role=Role.ROLE_USER,
            parts=[
                Part(text="https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page"),
            ],
        )

        with patch.dict("os.environ", {"CONFLUENCE_INDEXER_REPO": "data/repo"}):
            request = _request_from_message(message)

        self.assertEqual(request.repo_path, "data/repo")
        self.assertEqual(
            request.seed_url,
            "https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page",
        )

    def test_task_handler_enqueues_initial_task_before_status_events(self) -> None:
        message = Message(
            role=Role.ROLE_USER,
            parts=[
                _data_part(
                    {
                        "repo_path": "data/repo",
                        "page_links": "https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page",
                        "max_pages": 1,
                    }
                )
            ],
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
        handler = ConfluenceIndexerTaskHandler()

        with patch.object(
            handler._agent,
            "run",
            return_value=ConfluenceIndexerResponse.success(
                repo_path="data/repo",
                result={"repo_path": "data/repo", "pages_written": 1, "space_key": "ABC"},
            ),
        ):
            import asyncio

            asyncio.run(handler.execute(context, queue))

        self.assertIsInstance(queue.events[0], Task)


if __name__ == "__main__":
    unittest.main()
