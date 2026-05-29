"""Read Confluence root pages and descendants."""

from __future__ import annotations

import logging

from pocketflow import Node

from utils.confluence_page_tree import read_page_tree
from utils.confluence_workflow import collect_page_tree

logger = logging.getLogger(__name__)


class ReadPageTreeNode(Node):
    """Fetch page trees from explicit page links or configured base page."""

    def prep(self, shared: dict) -> dict:
        return {
            "client": shared["client"],
            "space_key": shared["space_key"],
            "homepage_id": shared.get("homepage_id"),
            "page_id": shared.get("page_id"),
            "page_links": shared.get("page_links", ""),
            "max_pages": shared.get("max_pages", 0),
        }

    def exec(self, prep_res: dict) -> dict:
        if prep_res["page_links"]:
            roots = read_page_tree(
                prep_res["client"],
                prep_res["page_links"],
                max_pages=prep_res["max_pages"],
            )
            scope = "page_link_subtrees"
        else:
            roots = collect_page_tree(
                client=prep_res["client"],
                space_key=prep_res["space_key"],
                homepage_id=prep_res["homepage_id"],
                root_page_id=prep_res["page_id"],
                max_pages=prep_res["max_pages"],
            )
            scope = "base_page_subtree"

        logger.info("Selected %d root page(s) for Confluence ingestion", len(roots))
        return {"page_tree_roots": roots, "scope": scope}

    def post(self, shared: dict, prep_res: dict, exec_res: dict) -> str:
        shared.update(exec_res)
        return "default"
