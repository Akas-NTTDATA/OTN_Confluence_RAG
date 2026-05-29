"""Read Confluence page trees from semicolon-separated page links."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlparse

import httpx

if TYPE_CHECKING:
    from utils.confluence_workflow import ConfluenceClient, ConfluencePage, ConfluencePageNode


def parse_page_links(raw_links: str) -> list[str]:
    """Split a semicolon-separated page-link string into validated URLs."""
    links = [link.strip() for link in (raw_links or "").split(";") if link.strip()]
    if not links:
        raise ValueError("At least one Confluence page URL is required.")
    for link in links:
        extract_page_id(link)
    return links


def extract_page_id(page_url: str) -> str:
    """Extract a Confluence page ID from a page URL."""
    parsed = urlparse((page_url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Invalid Confluence page URL: {page_url}")

    page_match = re.search(r"/pages/(\d+)(?:/|$)", parsed.path)
    if page_match:
        return page_match.group(1)

    page_id = parse_qs(parsed.query).get("pageId", [""])[0].strip()
    if page_id.isdigit():
        return page_id

    raise ValueError(f"Could not extract a Confluence page ID from URL: {page_url}")


def first_page_link(raw_links: str) -> str:
    """Return the first validated page URL from a semicolon-separated string."""
    return parse_page_links(raw_links)[0]


def read_page_tree(
    confluence_client: "ConfluenceClient",
    root_page_links: str,
    *,
    max_pages: int | None = None,
) -> list["ConfluencePageNode"]:
    """Read root pages and all descendants, preserving tree shape.

    Duplicate page IDs are included only once across all supplied roots.
    """
    from utils.confluence_workflow import ConfluencePageNode

    root_page_ids = [extract_page_id(link) for link in parse_page_links(root_page_links)]
    normalized_limit = None if max_pages is None or max_pages <= 0 else max_pages
    seen_page_ids: set[str] = set()
    page_count = 0

    def can_add_page() -> bool:
        return normalized_limit is None or page_count < normalized_limit

    def describe_http_error(exc: httpx.HTTPStatusError, page_id: str) -> str:
        status_code = exc.response.status_code
        if status_code in {401, 403}:
            return f"Permission denied while reading Confluence page {page_id}."
        if status_code == 404:
            return f"Confluence page {page_id} was not found."
        return f"Failed to read Confluence page {page_id}: HTTP {status_code}."

    def build_subtree(page: "ConfluencePage") -> "ConfluencePageNode | None":
        nonlocal page_count
        if page.page_id in seen_page_ids or not can_add_page():
            return None

        seen_page_ids.add(page.page_id)
        page_count += 1
        node = ConfluencePageNode(page=page)

        if not can_add_page():
            return node

        child_limit = None if normalized_limit is None else normalized_limit - page_count
        try:
            child_pages = confluence_client.iter_child_pages(page.page_id, limit=child_limit)
            for child in child_pages:
                if child.page_id in seen_page_ids or not can_add_page():
                    continue
                child_node = build_subtree(child)
                if child_node is not None:
                    node.children.append(child_node)
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(describe_http_error(exc, page.page_id)) from exc

        return node

    def read_root(page_id: str) -> "ConfluencePageNode | None":
        if page_id in seen_page_ids or not can_add_page():
            return None

        try:
            page = confluence_client.get_page(page_id)
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(describe_http_error(exc, page_id)) from exc

        return build_subtree(page)

    roots: list[ConfluencePageNode] = []
    for root_page_id in root_page_ids:
        root = read_root(root_page_id)
        if root is not None:
            roots.append(root)
    return roots


def flatten_page_tree(roots: list["ConfluencePageNode"]) -> list["ConfluencePage"]:
    """Return pages from a tree in traversal order."""
    pages = []

    def add_node(node: "ConfluencePageNode") -> None:
        pages.append(node.page)
        for child in node.children:
            add_node(child)

    for root in roots:
        add_node(root)
    return pages
