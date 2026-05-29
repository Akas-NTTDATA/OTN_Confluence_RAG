"""Resolve Confluence configuration and repository paths."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from pocketflow import Node

from utils.confluence_models import ConfluenceIndexerRequest
from utils.confluence_page_tree import first_page_link, parse_page_links
from utils.confluence_workflow import ConfluenceClient, _build_auth
from utils.repository import FileBasedRepository

logger = logging.getLogger(__name__)


class ResolveConfigNode(Node):
    """Validate request input and prepare shared Confluence/repository objects."""

    def prep(self, shared: dict) -> ConfluenceIndexerRequest:
        request = shared.get("request")
        if not isinstance(request, ConfluenceIndexerRequest):
            raise ValueError("shared['request'] must be a ConfluenceIndexerRequest")
        request.validate()
        return request

    def exec(self, request: ConfluenceIndexerRequest) -> dict:
        if request.env_file:
            os.environ.setdefault("AZURE_OPENAI_ENV_FILE", request.env_file)

        page_links = request.page_links.strip()
        parsed_page_links = parse_page_links(page_links) if page_links else []
        auth_seed_url = first_page_link(page_links) if page_links else request.seed_url
        auth, space_key, homepage_id, page_id = _build_auth(auth_seed_url, request.env_file)
        repo_root = Path(request.repo_path).resolve()
        repo_root.mkdir(parents=True, exist_ok=True)

        logger.info(
            "Resolved Confluence config space_key=%s base_url=%s repo_path=%s",
            space_key,
            auth.base_url,
            request.repo_path,
        )

        return {
            "started_at": time.perf_counter(),
            "repo": FileBasedRepository(request.repo_path),
            "repo_root": repo_root,
            "auth": auth,
            "client": ConfluenceClient(auth),
            "space_key": space_key,
            "homepage_id": homepage_id,
            "page_id": page_id,
            "parsed_page_links": parsed_page_links,
        }

    def post(self, shared: dict, prep_res: ConfluenceIndexerRequest, exec_res: dict) -> str:
        shared.update(exec_res)
        shared["repo_path"] = prep_res.repo_path
        shared["seed_url"] = prep_res.seed_url
        shared["page_links"] = prep_res.page_links.strip()
        shared["env_file"] = prep_res.env_file
        shared["max_pages"] = prep_res.max_pages
        shared["max_attachments_per_page"] = prep_res.max_attachments_per_page
        shared["resume_existing"] = prep_res.resume_existing
        return "default"
