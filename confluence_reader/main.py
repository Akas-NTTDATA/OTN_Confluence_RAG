"""Confluence Reader / Indexer agent entry point."""

from __future__ import annotations

import argparse
import json
import logging
from typing import Any

from utils.confluence_models import (
    ConfluenceIndexerRequest,
    ConfluenceIndexerResponse,
    ConfluenceIndexerValidationError,
)
from utils.confluence_workflow import _query_log_capture, build_repository

logger = logging.getLogger(__name__)


def index_confluence_content(
    request: ConfluenceIndexerRequest,
) -> ConfluenceIndexerResponse:
    """Run the Confluence PocketFlow pipeline and normalize its result."""
    request.validate()
    logger.info(
        "Starting Confluence indexing repo_path=%s indexing_mode=%s max_pages=%s",
        request.repo_path,
        request.indexing_mode,
        request.max_pages,
    )

    warnings: list[str] = []
    if not request.seed_url and not request.page_links:
        warnings.append(
            "No seed_url was provided; Confluence scope will be resolved from "
            "environment variables or the env file."
        )

    with _query_log_capture(request.repo_path) as log_path:
        result = build_repository(
            seed_url=request.seed_url,
            repo_path=request.repo_path,
            env_file=request.env_file,
            page_links=request.page_links,
            max_pages=request.max_pages,
            max_attachments_per_page=request.max_attachments_per_page,
            resume_existing=request.resume_existing,
        )
        result["log_path"] = log_path

    logger.info(
        "Completed Confluence indexing repo_path=%s pages_written=%s",
        request.repo_path,
        result.get("pages_written"),
    )
    return ConfluenceIndexerResponse.success(
        repo_path=request.repo_path,
        result=result,
        warnings=warnings,
    )


class ConfluenceIndexerAgent:
    """Agent facade over the Confluence Reader / Indexer PocketFlow pipeline."""

    def run(
        self,
        request: ConfluenceIndexerRequest | dict[str, Any],
    ) -> ConfluenceIndexerResponse:
        """Validate a request, call the workflow, and return a structured response."""
        try:
            if isinstance(request, dict):
                request = ConfluenceIndexerRequest.from_dict(request)
            else:
                request.validate()

            logger.info("ConfluenceIndexerAgent received request repo_path=%s", request.repo_path)
            return index_confluence_content(request)
        except ConfluenceIndexerValidationError as exc:
            logger.warning("Invalid Confluence indexer request: %s", exc)
            return ConfluenceIndexerResponse.failed(error=str(exc))
        except Exception as exc:
            logger.exception("Confluence indexer workflow failed: %s", exc)
            return ConfluenceIndexerResponse.failed(error=str(exc))

    index = run


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="confluence-indexer-agent",
        description="Run the Confluence Reader / Indexer agent.",
    )
    parser.add_argument("--repo", required=True, help="Output repository path.")
    parser.add_argument("--seed-url", default="", help="Confluence page or space URL.")
    parser.add_argument("--page-links", default="", help="One or more Confluence page URLs separated by semicolons.")
    parser.add_argument("--env-file", default=".env", help="Env file containing Confluence configuration.")
    parser.add_argument("--max-pages", type=int, default=0, help="Maximum pages to fetch. Use 0 for the full subtree.")
    parser.add_argument("--max-attachments-per-page", type=int, default=25, help="Maximum attachments to inspect per page.")
    parser.add_argument("--fresh", action="store_true", help="Ignore existing local Confluence repo state.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """CLI entry point for the agent facade."""
    args = _parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    )
    response = ConfluenceIndexerAgent().run(
        ConfluenceIndexerRequest(
            repo_path=args.repo,
            seed_url=args.seed_url,
            page_links=args.page_links,
            env_file=args.env_file,
            max_pages=args.max_pages,
            max_attachments_per_page=args.max_attachments_per_page,
            resume_existing=not args.fresh,
        )
    )
    print(json.dumps(response.to_dict(), indent=2))


if __name__ == "__main__":
    main()
