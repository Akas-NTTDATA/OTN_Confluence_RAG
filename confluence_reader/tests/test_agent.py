from __future__ import annotations

import unittest
from contextlib import contextmanager
from unittest.mock import patch

from confluence_reader.main import ConfluenceIndexerAgent, index_confluence_content
from utils.confluence_models import ConfluenceIndexerRequest, ConfluenceIndexerResponse


class ConfluenceIndexerAgentTests(unittest.TestCase):
    def test_agent_indexes_valid_request(self) -> None:
        with patch("confluence_reader.main.index_confluence_content") as index_content:
            index_content.return_value = ConfluenceIndexerResponse.success(
                repo_path="local_confluence_repo",
                result={
                    "repo_path": "local_confluence_repo",
                    "space_key": "DOC",
                    "pages_written": 2,
                },
            )
            response = ConfluenceIndexerAgent().run(
                {
                    "repo_path": "local_confluence_repo",
                    "seed_url": "https://example.atlassian.net/wiki/spaces/DOC/pages/123/Page",
                    "max_pages": 2,
                }
            )

        self.assertEqual(response.status, "success")
        self.assertEqual(response.indexed_page_count, 2)
        request = index_content.call_args.args[0]
        self.assertEqual(request.repo_path, "local_confluence_repo")
        self.assertEqual(request.max_pages, 2)

    def test_agent_returns_structured_validation_error(self) -> None:
        with patch("confluence_reader.main.index_confluence_content") as index_content:
            response = ConfluenceIndexerAgent().run(
                {"seed_url": "https://example.atlassian.net/wiki/spaces/DOC/pages/123/Page"}
            )

        self.assertEqual(response.status, "failed")
        self.assertIn("'repo_path' is required", response.errors[0])
        index_content.assert_not_called()

    def test_request_accepts_common_payload_aliases(self) -> None:
        request = ConfluenceIndexerRequest.from_dict(
            {
                "target_storage_path": "local_confluence_repo",
                "root_page_links": "https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page",
                "fresh": True,
            }
        )

        self.assertEqual(request.repo_path, "local_confluence_repo")
        self.assertEqual(
            request.page_links,
            "https://company.atlassian.net/wiki/spaces/ABC/pages/123/Page",
        )
        self.assertFalse(request.resume_existing)


class ConfluenceIndexerWorkflowTests(unittest.TestCase):
    def test_index_confluence_content_wraps_build_repository_result(self) -> None:
        @contextmanager
        def fake_log_capture(repo_path: str):
            yield f"{repo_path}/query_logs/build.log"

        request = ConfluenceIndexerRequest(
            repo_path="local_confluence_repo",
            seed_url="https://example.atlassian.net/wiki/spaces/DOC/pages/123/Page",
            max_pages=1,
        )

        with patch("confluence_reader.main._query_log_capture", fake_log_capture):
            with patch("confluence_reader.main.build_repository") as build_repository:
                build_repository.return_value = {
                    "repo_path": "local_confluence_repo",
                    "space_key": "DOC",
                    "pages_written": 3,
                    "images_processed": 4,
                }

                response = index_confluence_content(request)

        self.assertEqual(response.status, "success")
        self.assertEqual(response.indexed_page_count, 3)
        self.assertEqual(response.output_location, "local_confluence_repo")
        self.assertEqual(response.log_path, "local_confluence_repo/query_logs/build.log")
        build_repository.assert_called_once()

    def test_index_confluence_content_warns_when_seed_url_is_missing(self) -> None:
        @contextmanager
        def fake_log_capture(repo_path: str):
            yield f"{repo_path}/query_logs/build.log"

        request = ConfluenceIndexerRequest(repo_path="local_confluence_repo")

        with patch("confluence_reader.main._query_log_capture", fake_log_capture):
            with patch("confluence_reader.main.build_repository") as build_repository:
                build_repository.return_value = {
                    "repo_path": "local_confluence_repo",
                    "space_key": "DOC",
                    "pages_written": 1,
                }
                response = index_confluence_content(request)

        self.assertEqual(response.status, "success")
        self.assertEqual(len(response.warnings), 1)


if __name__ == "__main__":
    unittest.main()
