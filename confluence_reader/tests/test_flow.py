from __future__ import annotations

import unittest
from unittest.mock import patch

from confluence_reader.flow import create_confluence_reader_flow
from utils.confluence_workflow import build_repository


class FakeClient:
    def __init__(self) -> None:
        self.closed = False

    def close(self) -> None:
        self.closed = True


class FakeFlow:
    def __init__(self) -> None:
        self.client = FakeClient()
        self.shared = None

    def run(self, shared: dict) -> None:
        self.shared = shared
        shared["client"] = self.client
        shared["result"] = {
            "repo_path": shared["request"].repo_path,
            "space_key": "DOC",
            "pages_written": 2,
        }


class ConfluenceReaderFlowTests(unittest.TestCase):
    def test_create_confluence_reader_flow_returns_flow(self) -> None:
        flow = create_confluence_reader_flow()

        self.assertEqual(type(flow).__name__, "Flow")

    def test_build_repository_runs_pocketflow(self) -> None:
        fake_flow = FakeFlow()

        with patch("confluence_reader.flow.create_confluence_reader_flow", return_value=fake_flow):
            result = build_repository(
                seed_url="https://example.atlassian.net/wiki/spaces/DOC/pages/123/Page",
                repo_path="local_confluence_repo",
                env_file=".env",
                max_pages=2,
            )

        self.assertEqual(result["repo_path"], "local_confluence_repo")
        self.assertEqual(result["pages_written"], 2)
        self.assertIsNotNone(fake_flow.shared)
        self.assertTrue(fake_flow.client.closed)


if __name__ == "__main__":
    unittest.main()
